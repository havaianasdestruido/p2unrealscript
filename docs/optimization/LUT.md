# LUT Documentation — `P2EMathLUT` sine table

**File:** `Postal2Extras/Classes/P2EMathLUT.uc` (new)
**Generator/verifier:** `tools/lut/generate_luts.py` (deterministic, stdlib-only)
**Status:** implemented, host-verified, runtime impact **unverified** (see
BENCHMARK.md).

## 1. The expensive operation it replaces and the evidence

`SineEaseIn` / `SineEaseOut` (`Postal2Extras/Classes/P2EMath.uc`) and the
parabolic arc term in `P2EAIController.UpdateLocationInterpolation` call the
native `sin` (Core.Object native(187)) **every frame** for every actor whose
speed or scripted movement is interpolating — see `P2EAIController.Tick` →
`UpdateSpeedInterpolation` / `UpdateLocationInterpolation`. This is the only
per-frame script-level transcendental work found anywhere in the codebase
(all other script trig is per-shot, per-timer, menu-only, or commented out —
see HOTSPOT_REPORT.md §2 H2).

The native boundary crossing and VM dispatch of `sin()` are the documented UE2
cost model; the table replaces them with native operator calls (`%`, `int`,
`&`, `float`) plus one indexed float read and one multiply-add.

> **Honesty note:** whether this is a *net* win inside the UE2 script VM
> cannot be established in this environment (no compiler, no runtime). In
> CPython the same algorithm is measurably slower than libm's `sin` (287 vs
> 56 ns), which is exactly why in-game measurement steps are provided in
> BENCHMARK.md and why the LUT is confined to the per-frame ease/arc paths —
> expected impact is µs/frame at worst, and any regression is one revert away.

## 2. Input domain, range, step size, quantization, index mapping

| Property | Value |
| --- | --- |
| Mathematical function | sin(x) (cos via quarter-period phase shift) |
| Domain | radians, any finite float; wrapped to `[0, 2π)` by native(173) `%` |
| Table domain | `[0, 2π)` |
| Entries | 256 — `SinTable[i] = sin(i · 2π/256)`, i ∈ [0, 255] |
| Step h | 2π/256 ≈ 0.0245437 rad (1.40625°) |
| Index mapping | `Phase = wrapped · (256/2π)` (`TABLE_PHASE_PER_RADIAN = 40.7436654315252`); `i0 = int(Phase)`; mask `& 255` (power of two) |
| Interpolation | linear: `T[i0] + frac · (T[i1] − T[i0])`, `i1 = (i0+1) & 255` |
| Output representation | 32-bit float (UE2 `float`), constants printed `%.10f` |
| Table memory | 256 × 4 B = **1 KiB** of constant data (plus object overhead) |

## 3. Generated constants are embedded and reviewable

The constants live in `defaultproperties` of `P2EMathLUT.uc` as
`SinTable(i)=0.0000000000` … plain decimal, 256 lines — the same
`Name(index)=value` fixed-array pattern already used for plain-float arrays
elsewhere in this tree (`Engine/Classes/KarmaParamsRBFull.uc: KInertiaTensor`).
`var float SinTable[256]` is deliberately **not** `const`: script-`const`
fixed arrays set from `defaultproperties` are not exercised anywhere in this
codebase and the toolchain is unavailable to validate the combination here.

## 4. Error bounds (measured, not just theoretical)

Linear interpolation of sin over uniform period h has the classic bound
**max abs error ≤ h²/8 ≈ 7.53e-5**. Measured with the committed table
(`python3 tools/lut/generate_luts.py verify`):

```
OK: committed table matches generator output (256 entries)
dense domain scan (full [0, 2*pi), 2M samples):
  h^2/8 theoretical bound : 7.530e-05
  max abs error           : 7.529e-05 (at x ~= 1.558525)
  max rel error (|sin|>=1e-3): 1.002e-04
OK: error bounds satisfied
```

* **Absolute error** ≤ 7.53e-5 everywhere — the only figure that matters here,
  because callers (ease percentages, arc height) consume sin() as an
  amplitude, not as a direction to compare.
* **Relative error** is unbounded near multiples of π (sin→0); reported
  1.002e-4 only where |sin| ≥ 1e-3. Callers are unaffected (ease curves are
  evaluated away from meaningful sign comparisons).
* **Edge cases:** ±0, ±2π multiples, negative inputs (wrap offset by +256
  phases after `%`), and inputs > 2π all verified. Huge magnitudes
  (|x| ≳ 1e7) lose range-reduction precision, exactly like native `sin` —
  no call site approaches this (arguments are ratios of game times). NaN
  input propagates NaN, matching native behavior. `int(Phase)` at the very
  top of the table (`Phase` rounding to exactly 256.0f) is wrapped by the
  `& 255` masks on both indices.

## 5. Indexing / interpolation overhead vs. the original

Original: one native call `sin()` (VM dispatch + native boundary + libm/HW sin).
LUT: one native `%`, one float multiply, one `int()` conversion, one float
subtract, two `&` ops, two indexed float reads, one multiply, two adds,
plus the `if (Phase < 0)` fixup — i.e. ~12–14 VM ops replacing one native
call. Whether that wins inside UE2's VM depends on the engine's native-call
boundary cost, which is not measurable here (BENCHMARK.md §4). The LUT was
therefore applied **only** to call sites whose argument is bounded and whose
consumers tolerate 7.5e-5 (interpolation *percentages* and arc heights);
nothing else was routed through it.

## 6. Why a LUT here — and why not elsewhere

* **Here:** the LUT is the standard embedded-constant approach the task asks
  for; the table is small (1 KiB), reviewable, reproducible, and its error is
  provably invisible in the consuming code.
* **Not for ballistics/aim** (`GetTrajectoryPitch`, `GetMaxProjectileHeight`,
  `P2Weapon` aim-assist): there, sin/cos feed rotator pitch used directly by
  projectiles; 7.5e-5 rad ≈ 0.005° — small, but there is no measurement
  showing it is harmless for hit outcomes, and "do not change gameplay
  behavior" outranks it.
* **Not for `Wind`, `FluidPuddle`, `P2WeaponSelector`, `MapScreen`:** either
  timer-driven (not hot) or menu-only (benefit trivial); kept exact.
* **Not for `VSize`/`Normal`:** already native; a script "LUT" for a square
  root is strictly worse (unbounded domain, no periodicity to exploit).
* **Not for rotator↔vector:** engine natives already use internal fast-trig
  tables (H8 in HOTSPOT_REPORT.md).

## 7. Reproducing / updating the table

```sh
python3 tools/lut/generate_luts.py generate   # print 256 lines to stdout
python3 tools/lut/generate_luts.py verify     # byte-compare file ↔ generator,
                                              # then re-measure error bounds
```

Update procedure: change `TABLE_SIZE`/`FMT` in `tools/lut/generate_luts.py`,
run `generate`, paste the block over the `SinTable(0..255)=…` lines in
`Postal2Extras/Classes/P2EMathLUT.uc` (between the `var float SinTable[256];`
declaration comments and `defaultproperties` close), run `verify` (it parses
the committed file and will fail on any mismatch or error regression), and
update the `SelfTestMaxAbsError()` expectation comment if TABLE_SIZE changes.

The generator prints plain decimal (`%.10f`) — more than float precision needs
(machine epsilon 1.19e-7), no scientific notation, no `-0.0`. It is byte-for-
byte reproducible on any platform (no locale dependence, fixed iteration order).

## 8. In-engine self-check

`P2EMathLUT.SelfTestMaxAbsError()` compares `FastSin`/`FastCos` against the
native `Sin`/`Cos` over 721 points of `[0, 2π)` and returns the worst absolute
error (~7.6e-5 expected). It is a development aid (never called at runtime);
it exists so a maintainer inside the editor can confirm table integrity
without the Python tooling.
