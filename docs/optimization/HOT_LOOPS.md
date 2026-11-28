# Hot-Loop Report — iterative hot paths audit

**Date:** 2026-11-28 · **Branch:** `arena/1f53bff1-p2unrealscript` ·
**Scope:** every `for` / `foreach` / `while` loop reachable from per-frame or
per-think contexts (`Tick`, `Timer`, `PostRender`, HUD draw paths, and the
functions they call), across all 2,325 `.uc` files.

## 0. Method

* Static scan (Python, stdlib only) of every `Tick`/`Timer`/HUD-draw function
  body for loop keywords, then a call-graph pass for loop-bearing functions
  invoked from those contexts (e.g. `Tick → DealDamage`).
* Second scan for the five engine iterator forms
  (`AllActors`, `DynamicActors`, `RadiusActors`, `CollidingActors`,
  `VisibleCollidingActors`, `TraceActors`, `TouchingActors`) classified by
  enclosing function frequency: `AllActors`/`DynamicActors` walk every actor
  in the level and are the most expensive iterators in UE2; radius/colliding
  variants use spatial hashes and are cheaper; `TraceActors` cost is
  trace-dominated.
* Third scan for active `log(...)`/`warn(...)` calls (not commented out) inside
  hot contexts — every one is a string allocation plus file I/O on the game
  thread, per iteration.
* Rank candidates by (iterations) × (per-iteration cost) × (call frequency).
* No UE2 compiler or runtime exists in this environment; all findings are
  static analysis. Impact estimates are engineering judgment, not measurements.

## 1. What was fixed

### HL1 — `MapScreen.DrawTrailMarker`: full level scan per trail marker per frame
**The dominant script-side per-frame loop found in this pass.**

* **Where:** `Postal2Game/Classes/MapScreen.uc::DrawTrailMarker`, called in a
  loop from `DrawTrail` (up to `ArrayCount(Trail)` = **10 markers**), from the
  map screen `PostRender` — i.e. every frame while the map is on screen
  (including fade-in/fade-out transitions, `bFancyMapFade`).
* **Cost:** each marker call ran `ForEach ViewportOwner.Actor.AllActors(
  class'MapPoint', mp)` — a scan of **every actor in the level** ( Postal 2
  levels hold thousands of actors: pawns, pathnodes, decorations, emitters) —
  plus, per MapPoint, a `Sqrt` and a 2-slot insertion, and per insertion a
  `FindMapPointPos` linear scan of the level's `MapPositions` array with name
  string compares. Worst case ≈ 10 full level scans + ~10×(#MapPoints) sqrt
  + string compares, **per rendered frame**, while the player looks at the map.
* **Fix:**
  1. New `MapPointCache` (`array<MapPoint>`) + `RefreshMapPointCache()` —
     one `AllActors` pass builds the list **in AllActors order** (so
     tie-breaking in the closest-point selection is identical to the old
     per-frame scan) and computes each `mp.Pos` once.
  2. `DrawTrailMarker` iterates the cache; rebuild is triggered only when the
     cache is invalid or older than `MAPPOINT_CACHE_REFRESH` (5.0 s of level
     time), so runtime-spawned/destroyed MapPoints (mods) are still picked up
     and destroyed entries are skipped via `bDeleteMe` until pruned.
  3. The per-MapPoint `Sqrt` is gone: only relative ordering matters, so the
     comparison uses squared distances against a parallel local array
     (`pointdists[]`); ordering is identical (monotonic map of `x → x²`).
  4. `FindMapPointPos` (name-compare linear scan) no longer runs in the hot
     path — its result is cached in `mp.Pos` at rebuild time. The "Can't find
     position for MapPoint" `Warn` now fires once per rebuild instead of once
     per insertion per marker per frame (strictly less spam, same diagnostic).
* **Expected benefit:** eliminates up to 10 full-level actor scans and the
  per-marker sqrt/lookup work per frame while the map HUD is visible — the
  script-side share of the map-screen frame spike. (Map draw cost itself is
  mostly canvas `DrawTile` work, which is untouched.)

### HL2 — Per-frame/per-event log-file I/O on hot paths
Active (uncommented) `log(...)` calls found inside hot contexts; every one is
a transient string allocation plus disk I/O on the game thread per hit:

| File | Site | Frequency | Done |
| --- | --- | --- | --- |
| `GameTypes/Classes/AWDynaFOV.uc` | `Tick` | **once per rendered frame** while a triggered FOV cycle runs | commented out |
| `GameTypes/Classes/AWDynaFOV.uc` | `Timer`, `Trigger` | one-shot | commented out |
| `AIPack/Classes/BystanderController.uc` | `CheckForObstacle` (state `ShootAttackerBehindFire` → `ShootAtAttacker` chain) | per obstacle-trace hit during AI chases; stacks up with many NPCs around the same blockers | commented out |

This matches the repo's existing convention (the vast majority of debug logs
in this tree are `//log(...)`); diagnostics are preserved in the comments.

## 2. Examined and deliberately not changed

| Candidate | Why not |
| --- | --- |
| `BaseFX/FireEmitter.Tick → DealDamage` (per burning emitter per tick) | body is a gated native `HurtRadius` call; the loop cost is inside the native engine (see HOTSPOT_REPORT.md H7 / REMAINING_WORK.md W2) |
| `FX/FluidPosFeeder.Tick` (3 loops: drip emission, integration, per-segment `FeederTrace`) | loops are bounded by `ArcMax` (~8 segments); the per-segment cost is a native `Trace` call — script-side loop body is already minimal |
| `FX/FluidPuddle.CheckToDissolve` (radius iterator over fluids) | event-driven (puddle placement/merge), uses the spatial-hash `RadiusActors` iterator, not per-frame |
| `Engine/HUD.RenderOverlays / DisplayMessages` (8 + 6 loops per frame) | bounded by message/overlay slot counts (4–8); engine base package — blast-radius policy from the previous pass applies (W8) |
| `MultiGame/MpHUD.DrawPawnTrackers` (`DynamicActors` per HUD frame in MP) | MP-only; already dot-cone-prefiltered before its `FastTrace`; `PawnIsValid` stub makes it draw nothing. Reordering checks would change nothing observable — noted for a future MP pass |
| `Postal2Game/HolidaySpawnerBase.Timer` (3 iterator scans + 8 loops) | holiday content, 10 s interval |
| `P2WeaponSelector.Tick` / carousel draw loops | menu-only; iterates `LocalInteractions` (handful) or `WeaponGroups.Length` while the wheel is open (W4 defers the trig, loop is bounded) |
| `P2Player.HandleStuckPlayer` (radius iterator + warp loop) | error path — runs only when the player is already stuck |
| `P2GameInfoSingle.Tick → GetPlayer`, `DaveController.Tick → GetPlayer` | `Level.ControllerList` walk — a few hops per frame, not a scan |
| `Postal2Extras/P2EWeedActor.Tick → HealPawns` | interval-gated (`WeedHealInterval` accumulator), iterator is radius-based |
| `Wind.Timer → AllActors(Wemitter)` | every 4 s (default), and `Wemitter` count is tiny |
| AI perception O(n²) pairing (`BystanderController` etc.) | pre-existing REMAINING_WORK.md W10 — behavior-verification risk too large for this pass |

## 3. Behavior-compatibility analysis (HL1)

| Aspect | Analysis |
| --- | --- |
| Selection result | Identical: squared-distance ordering equals distance ordering (both non-negative); cache preserves `AllActors` iteration order, so ties break the same way; insertion algorithm unchanged |
| `MapPoint.Pos` | Same value, computed once per rebuild instead of per insertion (depends only on the level-static `MapPositions` mapping) |
| `MapPoint.Distance` | No longer written (only in-tree reader was this comparison; verified by repo-wide grep). The var is kept on the class for external compatibility but now stays at its last pre-change value |
| Destroyed MapPoints | Skipped via `bDeleteMe` between rebuilds; pruned at rebuild — previously a destroyed actor would never appear from `AllActors` either |
| No-MapPoint levels | One `AllActors` pass per refresh interval instead of per marker per frame (`bMapPointCacheValid` prevents re-scanning every call) |
| Networking / save state | None: client-side HUD interaction; new vars are not replicated, not saved |
| Compile surface | New locals only at function top; new var/const/function on `MapScreen` (extends `P2Screen` extends `Interaction`); `var array<MapPoint>` and `Arr[Arr.Length] = v` both have in-tree precedent (`InterestPoint.uc`, `SitAssist.uc`, `GameReplicationInfo.uc:135`) |

## 4. How to verify in game (no UE2 toolchain available here)

1. Structural checks (done): balanced delimiters, locals declared at function
   top, unique edit contexts — same procedure as the previous pass.
2. `ucc make` rebuild of `Postal2Game`, `GameTypes`, `AIPack` (W12 procedure).
3. Gameplay check: open the map (Tab) with the trail enabled
   (`ShowTrail`); the trail markers, player arrow and "dude is lost"
   comment must behave as before. Compare `stat fps`/`stat unit` with the
   map open before/after — this is the scenario the fix targets.
4. AI check: chase an NPC through doorways/furniture (obstacle pathing) and
   confirm logs no longer grow from `this was in my way!` lines.
