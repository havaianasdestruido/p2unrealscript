# Hotspot Report — POSTAL 2 UnrealScript Mathematical Audit

**Date:** 2026-11-28 · **Branch:** `arena/b95f6794-p2unrealscript` ·
**Scope:** entire repository (2,325 `.uc` files, 2,305 classes, ~411k lines,
44 package folders, 2,145 `defaultproperties` blocks, 1,129 `state` declarations).

## 0. Method and environment

* Systematic search (`grep`) for every occurrence of expensive math ops
  (`Sin/Cos/Tan/ATan/ASin/ACos/Sqrt/Normal/VSize/dot`, `**`), then
  triage by *call-site frequency* (per-frame `Tick`, per-think timers,
  per-shot, per-menu-event) rather than raw match count.
* Every candidate was traced to its enclosing function and the function's
  typical invocation rate before being ranked.
* No UnrealScript compiler or UE2 runtime exists in this environment;
  findings are static-analysis results. Ranked impact estimates are
  engineering judgment, not measured timings. See BENCHMARK.md.
* Native (C/C++) engine source is **not** in this repository; engine-internal
  hotspots could not be changed (COMPATIBILITY.md).

## 1. Codebase map (what is where)

| Area | Contents | Mathematical character |
| --- | --- | --- |
| `Core/Classes/Object.uc` | root object; native declarations (`Sin` n187, `Cos` n188, `Tan` n189, `Sqrt` n193, `Square` n194, `Dot` n219, `%` n173, …) | declarations only |
| `Engine/Classes/*.uc` | engine UnrealScript (pawn, player controller, actors) — 208 files | per-frame `Tick`, movement, physics glue (mostly native inside) |
| `FPSGame`, `GameTypes` | game framework, rules, HUD (130 + 57 files) | AI glue, weapon traces, UI |
| `Postal2Game` | P2-specific game (P2Pawn, PersonController ~17k lines, MapScreen) | main AI + HUD math load |
| `AIPack` | NPC controllers (Bystander, Dog, Cashier, … ~44 files) | per-think distance checks |
| `AIPack`/`BasePeople`/`AWPawns` animal+cow controllers | duplicated `DodgeThinWall` etc. | per-motion-check velocity magnitude |
| `FX`, `BaseFX`, `AWEffects`, `FX2`, `Fire` | effects (379 files) | fire/fluid simulation, mostly native emitters |
| `UWindow`, `UBrowser`, `UWeb`, `Shell` | UI/network (~330 files) | negligible float math |
| `Postal2Extras` | extension math library (`P2EMath`, `P2EAIController`) | ballistics helpers, interpolation engine |
| `Postal2Holidays` | holiday content (`SkeletonBase` duplicates `P2EMath`) | ballistics helpers (copied) |

## 2. Ranked findings

Legend — **Freq**: H = every frame per actor, T = think-timer (≈0.1–0.5 s),
E = per event/shot, U = menu-only. **Conf**: confidence the change is safe,
1–5. **Done**: what this pass did.

### H1 — Comparison-only `VSize(A-B)` in AI think paths → native sqrt discarded
* **Where:** 591 `VSize(...)` call sites repo-wide; ~210 were pure comparisons
  (`VSize(...) <op> constant|local`). Hottest replicated instance:
  `VSize(Pawn.Velocity) < MIN_VELOCITY_FOR_REAL_MOVEMENT` in
  `DodgeThinWall()`, duplicated across 7 controller files.
* **Freq:** T (motion-check timers, per stuck-check) · **Conf:** 5
* **Fix:** dot-squared comparison `(v dot v) < Square(bound)` — mathematically
  identical predicate for non-negative bounds (float-rounding can flip the
  outcome only within 1 ulp of the boundary; gameplay-invisible here).
* **Done:** 19 sites converted (dog ×2, cat ×2, cow ×2, elephant ×2,
  AWCow ×1, AWCowBoss ×1, lamb ×2, PersonController ×7:
  `DetectAttacker` ×2, `SetupMoveForRunner`, `SetupSideStep`,
  `TooCloseWithWeapon`, `DoKickingDamage`, `RunToTarget`).
* **Remaining:** ~191 comparison sites (see REMAINING_WORK.md W1).

### H2 — Per-tick script trigonometry in pawn interpolation
* **Where:** `Postal2Extras/Classes/P2EAIController.uc`
  (`UpdateSpeedInterpolation`, `UpdateLocationInterpolation` — called from
  `Tick` every frame while an NPC eases speed or follows an arc) →
  `P2EMath.SineEaseIn/Out` → native `sin`. Only per-frame script-trig in the
  codebase.
* **Freq:** H (only for interpolating actors) · **Conf:** 5
* **Fix:** bounded domain (`A/B ∈ [0,1]`, `|arg| ≤ π`); routed through the
  deterministic 256-entry `P2EMathLUT.FastSin` (max abs err 7.53e-5).
* **Done:** 3 call sites (SineEaseIn, SineEaseOut, parabolic arc term).
* **Note:** deliberately NOT used for ballistics/aim (see LUT.md and W4).

### H3 — Projectile-trajectory helpers: duplicated invariant work
* **Where (3 identical copies):** `Postal2Extras/Classes/P2EMath.uc`,
  `Postal2Game/Classes/PersonController.uc`,
  `Postal2Holidays/Classes/SkeletonBase.uc`
  (`GetProjectileTrajectory`; ~120 lines each, copied verbatim).
* **Inefficiency:** `VSize(ProjEnd - ProjStart)` evaluated in both arc-selection
  branches; `CanHitTarget`/`GetTrajectoryPitch` each recompute the same
  quadratic discriminant `g*dx² + 2*dy*S²` (4× per shot in lead mode).
* **Freq:** E (per projectile launch) · **Conf:** 5 ·
* **Done:** `VSize(ProjEnd - ProjStart)` hoisted to a single evaluation
  (`FullDistToTarget`) in all 3 copies. Trajectory callers not restructured
  (see REMAINING_WORK.md W3).

### H4 — `GetAxes(rot(0,0,0), ...)` inside a double grid loop
* **Where:** `PersonController.uc::GetCoverFlushLocation` and
  `SkeletonBase.uc` (verbatim copy) — `rot(0,0,0)` is constant, so
  `GetAxes` (native, computes full rotator→axes basis) ran `GridXSize × GridYSize`
  times with identical arguments.
* **Freq:** E (cover-flush decisions) · **Conf:** 5 ·
* **Done:** hoisted before the loops in both files.
* **Caveat:** **this function has no callers in the repository** (both copies,
  verified by search); it is effectively dead gameplay code, kept compiling.
  The fix is still correct and worth landing; impact is currently nil.

### H5 — `MapScreen.CalcLineInfo`: ACos domain violation → NaN angles
* **Where:** `Postal2Game/Classes/MapScreen.uc:CalcLineInfo`
  (map/HUD helper). `ACos(dx/length)` produces NaN for a zero-length input
  and can produce NaN when `|dx/length|` rounds above 1.0f.
* **Freq:** U · **Conf:** 5
* **Done:** zero-length guard + `FClamp(dx/length, -1, 1)` (the exact idiom
  the engine already uses at `Engine/Classes/PlayerController.uc:3301`).
  This is a **correctness** fix, not a speedup.

### H6 — Fire-emitter neighbor scan (already fixed upstream; verified)
* **Where:** `BaseFX/Classes/FireEmitter.uc::DoSoundAndLight`.
  `ForEach CollidingActors(class'FireEmitter', fe, 1024, Location)` per
  ignition; prior pass short-circuits once both light/sound decisions are
  fixed and no longer computes the (unused) distance. Code confirmed in tree.
* **Freq:** per ignition (E, but can storm during napalm/gasoline use —
  see repo `TODO.md`: "Fix lag spikes when setting stuff in fire") ·
  **Conf:** already landed · **Done:** none (no regression found; residual
  `ForEach` cost is engine-side iteration, cannot be replaced from script).

### H7 — `HurtRadiusEX` / damage falloff internals
* **Where:** all `HurtRadiusEX` users (fire, explosions, anth). It is
  `native` (`Engine/Classes/Actor.uc:1317`), executing
  collect → distance → falloff → `TakeDamage` per overlapping pawn.
* **Freq:** H during fire/explosion clusters (exactly the TODO.md fire-lag
  scenario) · **Conf:** N/A
* **Done:** none possible — implementation is inside the native engine, which
  is not in this repository. Only call-site frequency can be reduced from
  script; `FireEmitter.DealDamage` already runs from `Tick` with
  `Damage != 0` gating. See REMAINING_WORK.md W2.

### H8 — Rotator→vector conversions are native and already table-driven
* `vector(rotator)`, `rotator(vector)`, `GetAxes`, `Normalize(rotator)` are
  engine natives (`Core.Object`, n217–n230 classes); UE2 engines evaluate
  these with internal fast-trig tables. Replacing them from script would add
  VM overhead. **Deliberately not changed.**

### H9 — Per-tick `Speed2D = Sqrt(v.X² + v.Y²)` (×3 copies)
* **Where:** `Engine/Classes/Pawn.uc:498`, `Postal2Game/Classes/P2Pawn.uc:846`,
  `Postal2Game/Classes/P2MoCapPawn.uc:463` — one sqrt per tick per pawn,
  result feeds animation-state thresholds.
* **Freq:** H · **Conf:** 3
* **Done:** not changed — converting the *consumers* to squared thresholds is
  the correct fix and touches base-class contracts shared by hundreds of
  subclasses; needs runtime validation. See REMAINING_WORK.md W4.

### H10 — UI per-frame trig (weapon wheel, map screen)
* **Where:** `GameTypes/Classes/P2WeaponSelector.uc:915-916` (Sin/Cos per
  visible group per frame while the wheel is open),
  `Postal2Game/Classes/MapScreen.uc` (markers).
* **Freq:** U · **Conf:** 4
* **Done:** not changed (menu-only; error tolerance acceptable but benefit
  trivial). Candidate for the same LUT later; call sites noted in W5.

### H11 — `Normal()` after `VSize()` on the same vector
* **Where:** e.g. `FX/Classes/FluidFeeder.uc:645-646`,
  `FX/Classes/FluidPuddle.uc`, ~473 `Normal(...)` sites. `Normal` natively
  re-computes the length, doubling the sqrt when a caller also needed it.
* **Freq:** T/E ·
* **Done:** none — rewriting pairs as `v/dist` vs `Normal(v)` trades VM
  overhead differently and the sites are timer-driven, not per-frame.
  Pattern documented for future passes (W6).

## 3. Duplicated-code observation (cross-cutting)

`GetProjectileTrajectory` + `GetTrajectoryPitch` + `CanHitTargetWithProjectile`
(+ `GetMaxProjectileHeight` + `GetCoverFlushLocation`) exist as **three
identical copies** (`P2EMath`, `PersonController`, `SkeletonBase`, each
~250 lines). This triples maintenance and any per-call constant overhead.
Consolidation (e.g. `SkeletonBase`/`PersonController` delegating to
`P2EMath`'s statics) was **not** done: package dependency order for
Postal2Holidays → Postal2Extras is not declared anywhere in this source tree
(no build scripts are present), so delegation could fail at link time.
Documented as REMAINING_WORK.md W7; the copies were kept in sync for the two
safe hoists instead.

## 4. Summary of changes (see README.md for the file table)

| # | Change | Risk | Expected benefit |
| --- | --- | --- | --- |
| 1 | Embedded sine LUT + 3 per-tick call sites routed to it | low (bounded err) | eliminates per-frame native `sin` boundary crossings while pawns interpolate |
| 2 | 19 comparison-only `VSize` → dot-squared | minimal | removes per-call native sqrt in AI think paths |
| 3 | `GetAxes` hoist out of double loop (2 files) | minimal | removes N×M native calls in cover-flush grid (currently uncalled code) |
| 4 | `VSize(ProjEnd-ProjStart)` hoist (3 files, 2 branches each) | minimal | removes one native sqrt per lead-target arc selection |
| 5 | `MapScreen.CalcLineInfo` NaN guard + clamp | minimal (correctness) | eliminates NaN map-marker angles |
| 6 | Test/reference tooling (`tools/lut/generate_luts.py`) | none | reproducible, verifiable table |

All performance expectations are **unverified at runtime**; see BENCHMARK.md.
