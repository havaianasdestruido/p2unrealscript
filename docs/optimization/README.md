# POSTAL 2 / UnrealScript — Math & LUT Optimization (2026-11-28)

This directory documents the mathematical-performance audit and optimization
pass requested in `POSTAL2_UnrealScript_Math_LUT_Optimization.md`.

## Contents

| File | Purpose |
| --- | --- |
| [HOTSPOT_REPORT.md](HOTSPOT_REPORT.md) | Full codebase audit: every hotspot found, its location, execution context, priority, and what was done about it |
| [HOT_LOOPS.md](HOT_LOOPS.md) | Second pass: audit of every loop reachable from per-frame/per-think contexts (iterators, log I/O) and what was done about each |
| [LUT.md](LUT.md) | Design, error analysis, generation and verification of the source-embedded sine lookup table (`P2EMathLUT`) |
| [BENCHMARK.md](BENCHMARK.md) | Methodology, measured results (host-side verification), why UE2 frame-time gains are **unverified**, and exact in-game steps to measure |
| [COMPATIBILITY.md](COMPATIBILITY.md) | UnrealScript/UE2 toolchain constraints discovered, what could and could not be changed, and why |
| [REMAINING_WORK.md](REMAINING_WORK.md) | Bottlenecks documented but deliberately not changed, with concrete reasons and next steps |
| [TEXTURES.md](TEXTURES.md) | Texture-asset pass (2026-11-28): mild lossy DXT recompression of the uncompressed sources, −46 % texture bytes, per-file quality gates, `#exec` reference rewrites |

## What changed (code)

| File | Change | Kind |
| --- | --- | --- |
| `Postal2Extras/Classes/P2EMathLUT.uc` | **New.** `P2EMathLUT`: 256-entry sine LUT embedded in source (`FastSin`/`FastCos`), plus `SelfTestMaxAbsError()` dev aid | LUT |
| `Postal2Extras/Classes/P2EMath.uc` | `SineEaseIn`/`SineEaseOut` use `P2EMathLUT.FastSin` (err ≤ 7.6e-5, path tolerance invisible); duplicated `VSize(ProjEnd - ProjStart)` hoisted in `GetProjectileTrajectory` | LUT call site + hoist |
| `Postal2Extras/Classes/P2EAIController.uc` | Per-tick parabolic arc term uses `P2EMathLUT.FastSin` | LUT call site |
| `Postal2Game/Classes/PersonController.uc` | `DetectAttacker`, `SetupMoveForRunner`, `SetupSideStep`, `TooCloseWithWeapon`, `DoKickingDamage`: comparison-only `VSize(...)` → `dot`-squared form (19 sites repo-wide, see report); `GetAxes(rot(0,0,0),...)` hoisted out of `GetCoverFlushLocation` double loop; duplicated `VSize(ProjEnd - ProjStart)` hoisted | Algo |
| `Postal2Game/Classes/MapScreen.uc` | `CalcLineInfo`: ACos domain clamp via `FClamp` + zero-length-line guard (NaN fix; engine idiom already used in `PlayerController.uc:3301`) | Correctness |
| `Postal2Holidays/Classes/SkeletonBase.uc` | Same two hoists in its copy of `GetProjectileTrajectory` / `GetCoverFlushLocation` | Algo |
| `AIPack/Classes/{Cat,Cow,Dog,Elephant}Controller.uc`, `AWPawns/Classes/{AWCow,AWCowBoss}Controller.uc`, `Postal2Game/Classes/LambController.uc` | `VSize(Pawn.Velocity) < MIN_VELOCITY_FOR_REAL_MOVEMENT` → `(Pawn.Velocity dot Pawn.Velocity) < Square(...)` (`DodgeThinWall`, runs on motion-check timers in 6 AI packages) | Algo |
| `tools/lut/generate_luts.py` | **New.** Deterministic generator + verifier for the embedded table (stdlib-only Python 3) | Tooling |
| `Postal2Game/Classes/MapScreen.uc` | **Hot loop:** `DrawTrailMarker` ran `AllActors` (full level scan) once *per trail marker per frame* while the map was open → cached `MapPointCache` rebuilt every 5 s; squared-distance compare (Sqrt dropped); `FindMapPointPos` cached into `mp.Pos` at rebuild | Cache |
| `GameTypes/Classes/AWDynaFOV.uc` | **Hot loop:** `log()` once per rendered frame while a triggered FOV cycle ran (+ one-shot `Trigger`/`Timer` logs) → commented out (disk I/O on game thread) | Log I/O |
| `AIPack/Classes/BystanderController.uc` | **Hot loop:** active `log()` on every obstacle hit during AI chases → commented out | Log I/O |
| `docs/optimization/HOT_LOOPS.md` | **New.** Hot-loop audit: method, fixes, examined-but-not-changed table, compatibility analysis, in-game verification steps | Docs |
| `.jules/math-lut-optimization.md` | Working note, matching the repo's existing `.jules` convention | Meta |

Script-level trigonometry outside comments totals ~30 real call sites; the
per-tick subset (the only gameplay-relevant destinations) was routed through
the LUT. No WebAssembly, JavaScript, browser runtime, transpilation, or
alternative runtime was introduced. No native (C/C++) engine code was
modified — none exists in this repository (see COMPATIBILITY.md).

## Reproduce the verification

```sh
python3 tools/lut/generate_luts.py verify   # table == generator output; error bounds
python3 tools/lut/generate_luts.py generate  # print table to stdout (byte-identical to file)
```

## Honesty labels

* **Measured here:** the table matches its deterministic generator exactly; the
  FastSin/FastCos approximation error across 2,000,000 dense domain samples
  (max abs 7.529e-5, theory bound 7.530e-5); host-side microbenchmark of the
  LUT *algorithm* in CPython (explicitly not representative of the UE2 VM);
  structural checks of every edited `.uc` file (balanced braces/parens,
  declared locals, unique edit contexts).
* **Unverified here:** any frame-time / FPS / CPU impact in the actual game.
  No UnrealScript compiler or UE2 runtime is available in this environment.
  See BENCHMARK.md for the exact procedure to measure it.
