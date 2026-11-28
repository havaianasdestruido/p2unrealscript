# Compatibility Report — UnrealScript / Unreal Engine 2 toolchain

**Date:** 2026-11-28 · **Environment:** source tree only; no engine binary,
no compiler, no cooked build.

## 1. What the toolchain actually is here

* The repository contains **UnrealScript sources only** (2,325 `.uc` files,
  44 package folders) plus text package descriptors (`*.upkg`, INI-style,
  not compiled binaries) and assets (models/textures for the content
  packages).
* There are **no native (C/C++) sources, no build scripts, no module
  definitions, no test harness, and no .u compiled outputs** in the tree.
* UnrealScript in this engine generation: everything is an `Object`/`Actor`
  subclass; no static variables, no generics, fixed-size arrays
  (`var float x[256]`) indexed in square brackets (`x[i]`), initialized in
  `defaultproperties` via `x(i)=value`; `float % float` is native(173);
  identifiers are case-insensitive; local variables must be declared at the
  top of the function; `const` class variables are settable from
  `defaultproperties`.
* Cross-class constant access used: `class'Name'.static.Func(...)` for static
  calls (proven in-tree, e.g. `class'P2EMath'.static.SineEaseIn(...)`) and
  `default.FixedArray[i]` / `Default.Name[i]` for fixed-array reads inside
  static functions (proven in-tree: `TeamVoicePack.uc`).

## 2. Supported UnrealScript features used by the changes

| Feature | Used for | In-tree precedent |
| --- | --- | --- |
| `var float x[256]` + `defaultproperties` `x(i)=v` | embedded sine table | `KarmaParamsRBFull.uc` (`KInertiaTensor`) |
| `static final function` | `FastSin`/`FastCos`/`SampleSine`/`SelfTestMaxAbsError` | `P2EMath.uc`, `Core.Object` |
| `class'P2EMathLUT'.static.F(...)` | call sites | `P2EAIController.uc` |
| `default.SinTable[i]` in static fn | table read | `TeamVoicePack.uc` (`Default.AckAbbrev[i]`) |
| `int % …`, `int & int`, `int(f)`, `float(i)` | wraparound/indexing | `Core.Object` native(173), native(156) |
| `dot` (native(219)), `Square` (native(194)) | squared comparisons | `v2 dot v1`, `Square(x)` all over |
| `FClamp` (native(246)) | ACos domain clamp | `PlayerController.uc:3301`, `Pawn.uc` |
| `rot(0,0,0)`, `GetAxes` | hoisted invariant | ubiquitous |

> Numbering note: `Square` is declared `native(194)` in `Core/Classes/Object.uc`.
> `Dot` is `native(219)`. `%` is `native(173)`. `&` is `native(156)`.
> `FClamp` is `native(246)`. `Sin` is `native(187)`. Verified by reading
> `Core/Classes/Object.uc` in this tree.

## 3. What could not be changed, and why

* **Engine-internal math** (`vector↔rotator` conversion tables, `VSize`,
  `Normal`, `GetAxes`, `vector(r)`, tracing, Karma, emitter simulation):
  the native engine implementation is not in this repository; only script
  call sites exist. Replacing a native call with a script implementation
  would *increase* VM overhead, never reduce it.
* **`HurtRadiusEX` internals** (fire/explosion falloff, the suspected source
  of fire-lag CPU spikes per repo TODO.md): native; only call-site frequency
  is script-controllable. Not changed — changing damage gating would alter
  gameplay.
* **Native LUT or native FastSin:** rejected — there is no native source to
  extend, no build path, and adding one is unjustifiable without measurements
  (and would couple to a private toolchain).
* **`Engine/Classes/PlayerController.uc` per-frame `VSize(NewAccel) < 1.0`**
  (6 sites, per frame, single local player): not changed — base-package risk
  outweighs ~µs of sqrt for one instance; listed in REMAINING_WORK.md W8.
* **Compile-level verification:** not possible here. All edits were made by
  hand against in-tree syntax precedents, then structurally checked
  (balanced delimiters, declared-locals audit, unique edit contexts). A full
  `UCC` compile of `Postal2Extras`, `Postal2Game`, `Postal2Holidays`,
  `AIPack`, `AWPawns`, `GameTypes`, `MapScreen` owners is required before
  release (BENCHMARK.md §4).

## 4. Behavior-compatibility analysis

| Change | Gameplay behavior | Networking | Replication | Save state |
| --- | --- | --- | --- | --- |
| LUT ease/arc | movement smoothing differs by ≤7.6e-5 (invisible) | no replication impact (client-side interpolation) | none | none |
| dot-squared compares | identical predicate (non-negative bounds; 1-ulp boundary flips possible) | none | none | none |
| Hoists | none (same value) | none | none | none |
| ACos clamp | map screen marker angle defined for zero-length lines (was NaN) | none | none | none |

* No class, state, replication block, `defaultproperties` semantic, or
  replication condition was altered.
* `P2EMathLUT` is new; nothing references it except `P2EMath`,
  `P2EAIController` — no new dependency direction between packages.
* No `.int` localization files needed (no new localized text).

## 5. Environment and artifacts

* Python tooling requires only the standard library (tested on 3.11.2);
  no third-party packages, no network access.
* Generated/verifiable artifact: the 256-entry table inside
  `Postal2Extras/Classes/P2EMathLUT.uc` (byte-compared with the generator
  by `verify`).
* `.git` history untouched; changes live in the working tree on the
  designated branch.
* No WebAssembly, no JavaScript, no transpilation, no alternative runtime —
  plain UnrealScript and Python.
