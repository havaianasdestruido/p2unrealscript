# Benchmark & Verification Report

**Date:** 2026-11-28 · **Environment:** Linux sandbox, Python 3.11.2, no
UnrealScript compiler, no UE2 runtime, no package build tooling (the repo is
source-only; see COMPATIBILITY.md).

## 1. What was measured, and what was not

| Claim | Status | Evidence |
| --- | --- | --- |
| Committed LUT table == deterministic generator output | **Measured** | `tools/lut/generate_luts.py verify` (byte-exact parse of committed `.uc`) |
| FastSin/FastCos max abs error | **Measured** | 2,000,000-sample scan of `[0,2π)`: max abs **7.529e-5** (bound 7.530e-5); max rel err ≤ 1.002e-4 for \|sin\| ≥ 1e-3 (`verify`) |
| FastSin/FastCos edge behavior | **Measured** | negative, wrapped, >2π and near-±2π inputs checked in `verify()` edge set |
| Structure of edited `.uc` files (braces, parens, locals) | **Measured** | custom strip-and-balance check over all 13 edited files: OK; each `vdiff` declared exactly once per enclosing function |
| Algorithmic cost of the LUT lookup in isolation | **Measured (host, CPython)** | see §3 — *not* representative of the UE2 VM |
| Compile success of the modified packages | **Not available** | UE2 toolchain (UnrealEd / `ucc`) absent; no native sources present |
| In-game frame time / FPS / CPU | **Unverified** | cannot be measured here; §4 gives the exact procedure |
| Numerical identity of unchanged behavior | **Argued by construction** | every edit either removes provably redundant work (same expression recomputed), or replaces a comparison with its monotone equivalent (VSize vs squared), or swaps sin() for ≤7.6e-5-accurate sine in ease/arc paths, or clamps an ACos argument into domain (a NaN fix) |

## 2. Correctness verification detail

* **LUT vs libm:** full-domain dense scan, plus signed-wrap edge cases. Zero
  entries deviate from the generator. Max absolute error 7.529e-5 at
  x ≈ 1.5585 rad — i.e. the approximation sits exactly at the theoretical
  linear-interpolation limit; no single interval is worse than another.
* **Squared-distance comparisons:** strictly monotone transform of the
  compared quantity (both sides non-negative). No behavior change except
  1-ulp boundary flips, immaterial for AI radius/hearing checks
  (`CAN_HEAR_RANGE = 2000`, `DEFAULT_END_RADIUS = 70`, …).
* **Hoists:** hoisted expressions are function-invariant (`rot(0,0,0)` is a
  constant rotator; `VSize(ProjEnd - ProjStart)` recomputed identically in
  both selection branches) — same value, evaluated once.
* **ACos clamp:** `maps any |v|>1 to ±1` (NaN → clamped before ACos); a zero
  length now yields `angle = 0` instead of NaN. No consumer of a NaN angle
  could have depended on it (canvas rotation with NaN is undefined).

## 3. Host-side microbenchmark (NOT a UE2 figure)

```
math.sin (libm)                        56.3 ns/call   (17.8 Mops/s)
LUT FastSin (CPython reference)       287.0 ns/call   ( 3.5 Mops/s)
```

Reported deliberately: in CPython, a single C call into libm beats the
multi-op table lookup. This does **not** transfer to the UE2 VM, where the
`sin()` call additionally pays VM-op dispatch and a native boundary crossing
and the LUT is expressed in the same VM ops it must cost anyway. Either
outcome is possible in-engine; the difference is ~µs per frame at worst, and
it affects only actors mid-interpolation (ease/arc paths).

## 4. How to measure in the game (exact steps)

Prerequisites: a POSTAL 2 installation whose source packages are rebuilt from
this tree (PostED or `UCC make -config=…` against your toolchain), plus the
development console.

1. **Rebuild the edited packages** (`Postal2Extras` at minimum, plus
   `Postal2Game`, `Postal2Holidays`, `AIPack`, `AWPawns`). Confirm no
   compile errors/warnings mentioning the edited files.
2. **LUT self-check:** in the console of a development build, cause
   `class'P2EMathLUT'.static.SelfTestMaxAbsError()` to be evaluated (e.g.
   temporary `log(class'P2EMathLUT'.static.SelfTestMaxAbsError());` in
   `Postal2Extras` `PostBeginPlay`, or an exec command). Expect ≈ 7.6e-5.
3. **Interpolation micro-timing:** wrap one interpolation tick with
   `StopWatchStart('Interp')` / `StopWatchStop('Interp')` — these are the
   engine helpers already used across the codebase (`Core.Object`, lines
   ~483–494) and they log `!TimeBeg!`/`!TimeEnd!` markers — and compare the
   deltas between `sin(...)` and `FastSin(...)` builds over the same scene.
4. **AI think-path timing:** same StopWatch technique around
   `DetectAttacker` (or `DodgeThinWall` for animal NPCs) in a crowd
   scenario (e.g. a street with many spectators/enemies).
5. **Frame time:** `stat unit` (and `stat game`) in the console; compare
   min/avg/max frame times over a fixed, repeatable scenario (same save,
   same NPC counts) before/after. Keep `bAllowDynamicLight` off as the
   default requires, and prefer a scenario with fire (gasoline + match) to
   exercise the fire/NPC systems alongside the AI changes.
6. **Correctness soak:** play (or bot-match) the scenario; watch for changed
   AI behavior near `CAN_HEAR_RANGE` (2000 u) and near `endrad`/`TIGHT_END_RADIUS`
   boundaries; verify a mortar/skeleton arc still lands where it did
   (skeleton/grenade throws); open the in-game map screen and confirm marker
   rotation for zero-length lines no longer reports NaN in logs.
7. **Record**: package sizes (`.u` file sizes before/after for
   `Postal2Extras` — the LUT adds ~3–5 KB compiled bytecode + 1 KiB data),
   any compiler warnings, and scenario numbers in this file.

## 5. LUT footprint

| Item | Size |
| --- | --- |
| `SinTable` data | 256 × 4 B = 1 KiB (in the `Postal2Extras` class defaults) |
| Source added | ~13 KB (`P2EMathLUT.uc`, mostly table lines) |
| Compiled bytecode | not measurable here; dominated by the 256-constant array |
