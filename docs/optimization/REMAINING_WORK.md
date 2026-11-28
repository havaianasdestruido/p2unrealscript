# Remaining Work — documented but deliberately not done

Each item lists the bottleneck, why it was deferred in this pass, and the
concrete next step. "Deferred" never means forgotten: every item has a file
and a measurable acceptance criterion.

## W1 — Convert the remaining ~191 comparison-only `VSize` sites
* **Where:** whole tree; densest in `Postal2Game/Classes/PersonController.uc`
  (~50 remaining: e.g. `VSize(InterestPawn.Location - MyPawn.Location)`
  personal-space checks, `CurrentDist = VSize(dir)` feeding thresholds),
  `Engine/Classes/PlayerController.uc`, `MultiBase/Classes/Bot.uc`,
  `Postal2Holidays/Classes/SkeletonBase.uc`, cartridge/door/patrol code in
  several packages.
* **Why deferred:** mechanical but voluminous; needs the UE2 compiler to
  validate each edit, and several sites mix distance *values* (not only
  comparisons) where conversion is invalid.
* **Next step:** scripted codemod that (a) finds `VSize(expr) <op> BOUND`
  where BOUND ≥ 0 provably, (b) rewrites as dot-squared form with a fresh
  local at function top, (c) leaves mixed uses untouched; then full package
  rebuild + soak test (BENCHMARK.md §4). Acceptance: same AI fights resolved
  identically on recordings; frame time via `stat unit` not worse.

## W2 — Fire/damage-over-time CPU cost (repo TODO.md: fire lag)
* **Where:** `BaseFX/Classes/FireEmitter.uc` (`DealDamage` per `Tick` →
  native `HurtRadiusEX` every tick for every burning emitter),
  `FireStreak` startup → `DoSoundAndLight` light/sound scan (already
  short-circuited in the prior pass, see `FX/Classes/FireStreak.uc` and
  `BaseFX/Classes/FireEmitter.uc`).
* **Why deferred:** the expensive loop is inside native `HurtRadiusEX`
  (engine source absent). Reducing script call frequency (e.g. damage
  cadence divisor) changes gameplay balance — requires a design decision,
  not just an optimization.
* **Next step:** profile with `stat unit` + temporary `StopWatch*` around
  `HurtRadiusEX` in a gasoline+match scenario; if native cost dominates,
  escalate to the engine owner for a native-side fix (population cap,
  distance-sorted early-out, or fixed-point damage cadence); if script
  cadence dominates, implement a damage-accumulator in `FireEmitter.Tick`
  (apply every 0.1–0.2 s instead of every tick, integrate `Damage*dt`),
  preserving total damage exactly.

## W3 — Collapse the three `GetProjectileTrajectory` copies
* **Where:** `Postal2Extras/Classes/P2EMath.uc`,
  `Postal2Game/Classes/PersonController.uc` (~3900),
  `Postal2Holidays/Classes/SkeletonBase.uc` (~240) — verbatim copies.
* **Why deferred:** consolidation requires declaring `Postal2Extras` as a
  dependency of the other two packages (no build scripts exist in the tree,
  so link order is unverifiable here).
* **Next step:** add the dependency in the toolchain project files; delete
  the copies; call the statics (`class'P2EMath'.static.GetProjectileTrajectory`).
  Acceptance: all package compiles; grenade arcs byte-identical pitch for the
  same inputs on a test save.
* **Partial done in this pass:** identical invariant hoists applied to all
  three copies instead.

## W4 — LUT widening: apply `FastSin/FastCos` only after measurement
* **Where:** candidates — `P2WeaponSelector` weapon-wheel carousel
  (per-frame × #groups, menu-only), `MapScreen` marker transforms,
  `FluidPuddle` ripple placement (timer), `Wind` (timer),
  `Engine` camera `Sin` (rare branch — skip).
* **Why deferred:** menu/timer paths benefit negligibly, and each new LUT
  consumer extends the "is FastSin actually faster in the UE2 VM" question.
* **Next step:** after BENCHMARK.md §4 measurements confirm the LUT wins
  (or at worst breaks even) in `UpdateLocationInterpolation`, convert the
  carousel call sites behind the same class; otherwise keep native.
* **Hard exclusions:** ballistics (`GetTrajectoryPitch` Atan/Sqrt,
  `GetMaxProjectileHeight` sin), aim resolution — never LUT without
  per-decision gameplay validation.

## W5 — Squared-length conversions for `VSize(Velocity) == 0`-style checks
* **Where:** `DogController.uc:1625` `VSize(Hero.Velocity) == 0`,
  `PersonController.uc` `MIN_VELOCITY_FOR_REAL_MOVEMENT` twins already done,
  plus equality-to-zero checks (trivially safe for squared form) in several
  controllers.
* **Next step:** fold into W1's codemod.

## W6 — `Normal(v)` immediately after `VSize(v)` (duplicate sqrt)
* **Where:** exemplar `FX/Classes/FluidFeeder.uc:645-646`
  (`vdist2 = VSize(v2); v2 = Normal(v2);` — `Normal` recomputes the length
  internally). ~dozens of similar pairs; also `Anth.uc`,
  `FireNapalmStreak`, wound/blood direction code.
* **Next step:** rewrite as `vdist = v dot v; vdist = Sqrt(vdist); v = v / vdist;`
  only where both uses occur in the same block and `vdist > 0` is guaranteed
  (or guarded); validate with the fire/blood visuals; measure via StopWatch.

## W7 — Trajectory discriminant computed multiple times per call
* **Where:** `GetProjectileTrajectory` / `CanHitTargetWithProjectile` /
  `GetTrajectoryPitch` all recompute `g*dx² + 2*dy*S²` (up to 4× per lead-arc
  decision), plus the lead-mode double `CanHitTarget` call with different
  arguments (not redundant — different target).
* **Why deferred:** sharing the discriminant across the helper-function
  boundary changes those functions' signatures or requires a reference out
  parameter; behavior-identical but touches the shared call graph used by
  both gameplay and (currently dead) cover-flush code.
* **Next step:** pass a precomputed `discriminant`/`dx` into
  `GetTrajectoryPitch` via optional out params; verify pitch bits match
  before/after on a test matrix (dx 100..4000, dy −200..400, ProjSpeed
  500..1500, g 350..980) quantized to 16384-units.

## W8 — `Engine/Classes/PlayerController.uc` per-frame micro-sqrt reductions
* **Where:** six `VSize(NewAccel) < 1.0` sites in `PlayerMove` variants
  (PlayerWalking/PlayerFlying/…) and `VSize(Pawn.Acceleration) < 1.0`.
* **Why deferred:** base package (`Engine`) — highest blast radius in the
  tree; per-frame benefit for one local player is ~µs.
* **Next step:** convert to `(NewAccel dot NewAccel) < 1.0` with rebuild
  verification; accept only if `stat unit` shows a win or parity.

## W9 — `Speed2D = Sqrt(v.X² + v.Y²)` per-pawn per-tick (×3 copies)
* **Where:** `Engine/Classes/Pawn.uc:498`, `Postal2Game/Classes/P2Pawn.uc:846`,
  `Postal2Game/Classes/P2MoCapPawn.uc:463`.
* **Why deferred:** `Speed2D` feeds animation thresholds compared as a full
  float in many subclasses; squaring the consumers changes a replicated
  base-class property contract.
* **Next step:** audit every `Speed2D` reader; where only threshold compares
  exist, add a `Speed2DSq` member updated alongside, convert readers, deprecate
  `Speed2D` reads at call sites (keep the var for compatibility).

## W10 — AI O(n²) perception pairing
* **Where:** `AIPack/Classes/BystanderController.uc` (4,666 lines) and
  siblings iterate candidate pawns with `VSize` per candidate per think —
  effectively O(n²) across NPC pairs for proximity reactions.
* **Why deferred:** requires a shared spatial-partition or at least a
  squared-distance prefilter pass plus behavior verification; largest-impact
  item on the list but also the largest risk to crowd behavior consistency.
* **Next step:** prefilter with dot-squared compares (W1 codemod already
  produces the pattern), then profile a busy street scene; consider bucketing
  by actor `ReachSpec` node or a coarse grid only if prefiltering is
  insufficient.

## W11 — Table-driven `Atan`/`ACos`? (rejected for now, recorded)
* Reviewed: script call sites are per-shot (trajectory) or commented out;
  native `Atan` dominates nothing. No table proposed. Revisit only if a
  per-frame inverse-trig consumer appears.

## W12 — Compiler-warned verification of every edit
* This pass could not run `UCC make`. Required before merge-to-master if the
  project maintains a release pipeline: rebuild `Postal2Extras`,
  `Postal2Game`, `Postal2Holidays`, `AIPack`, `AWPawns`, `GameTypes`,
  `Postal2Extras` dependents; confirm zero new warnings; run the
  BENCHMARK.md §4 scenario suite.

## W13 — `MapScreen` remaining math hazards
* Fixed: `CalcLineInfo` ACos domain (this pass).
* Open: `AverageX += (4/3) * PlayerMapX;` asymmetry between X and Y weights
  (likely intentional for 4:3 map aspect, but Y is not scaled — worth a
  source-archaeology check); `cos/sin` marker path (W4); divide-by-`WorldLen`
  unchecked (`WorldLen == 0` → inf/NaN markers). Not changed: cosmetic/UX
  risk vs. unclear intent.
