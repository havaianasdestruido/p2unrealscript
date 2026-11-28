# Texture Compression Report — mild lossy (DXT) recompression

**Date:** 2026-11-28 · **Branch:** `arena/79473917-p2unrealscript` ·
**Scope:** every texture asset in the tree (298 files: 115 BMP, 103 PCX,
41 TGA, 39 DDS) and the 197 `#exec TEXTURE IMPORT` directives that reference
them. **Environment:** Linux sandbox, Python 3.11 + numpy + Pillow; no
UnrealScript compiler, no UE2 runtime (same limits as BENCHMARK.md).

## 1. Result

| Metric | Before | After |
| --- | --- | --- |
| Total texture bytes | 13,379,737 (12.76 MB) | 7,230,406 (6.90 MB) |
| Reduction | — | **−6,149,331 bytes (−46.0 %)** |
| DDS (engine-native DXT) files | 39 | 115 |
| Texture file count | 298 | 298 (76 sources replaced 1:1 by .dds) |

* **76 files converted** to DXT-compressed DDS: 51 × DXT1 (opaque or
  1-bit-masked), 24 × DXT5 (smooth alpha), 1 × DXT3 (`blobshadow`, matching
  its existing `DXT=3` import flag). 8,408,875 → 2,652,800 bytes (−68 %).
* **3 files shrunk bit-exactly**: `checker256.dds`, `checker512.dds`,
  `checker512_gray.dds` were DXT5 with a constant-255 alpha channel; the
  alpha blocks were stripped (DXT5 → DXT1 keeps the colour blocks
  byte-identical — verified by decode comparison against `git HEAD`).
  −393,256 bytes, zero quality change.
* **47 `#exec` lines rewritten** in 37 `.uc` files — only the `FILE=`
  extension changed; every `NAME=`, `GROUP=`, `MASKED=`, `ALPHA=`, `MIPS=`,
  `FLAGS=`, `UCLAMPMODE/VCLAMPMODE` and trailing comment was preserved.
  The now-redundant `DXT=3` flag was removed from
  `Engine/Classes/ShadowBitmapMaterial.uc` (the source is already DXT3).

## 2. Why DXT, and why this is "lossy but not too much"

DXT/S3TC is the lossy format this engine generation already uses at runtime:
35 `.dds` imports pre-exist in the tree, `MouseCursor.dds` & siblings are
DXT1 imported with `ALPHA=1 MASKED=1`, and `ShadowBitmapMaterial.uc` asked
the importer to DXT3-compress `blobshadow.tga` at build time. Converting the
*uncompressed* sources (32-bit TGA, 8-bit-palette BMP, 24-bit PCX) to the
same family therefore does not introduce a new class of artifact — it moves
the (mild) compression from build time to the source asset, at 4:1–8:1.

Per-file quality gates enforced by the tool (a file that fails any gate is
left **untouched**):

* RGB PSNR ≥ 32 dB over visible pixels — achieved: **min 32.22 dB,
  median 36.19 dB, max 54.05 dB**; 5 conversions are RGB-lossless
  (flat-colour art, e.g. `WireframeTexture`, `blobshadow`);
* 1-bit masks reproduced **exactly** (DXT1 punch-through alpha, index 3);
  achieved for every converted masked texture;
* smooth alpha PSNR ≥ 38 dB (DXT5 refined endpoints / DXT3 4-bit);
  achieved: 43.3–54 dB where present.

Encoder: PCA-initialised 565 endpoints with iterative least-squares
refinement plus an exhaustive endpoint-pair search for low-colour-count
blocks, vectorised numpy (`tools/textures/compress_textures.py`). On a
worst-case detailed icon it measures **+2.6 dB over ImageMagick 6.9's**
DXT1 writer (32.3 vs 29.7 dB, same input). ImageMagick was rejected as the
encoder because its DXT1 writer silently drops the alpha channel.

**40 attempts were refused by the quality gate** (22.9–31.9 dB would have
been visible degradation): small UI glyphs whose 4×4 blocks contain
non-evenly-spaced grey levels or >3 colours plus a mask — checkboxes, radio
buttons, `UDebugMenu` bar buttons, `UBrowser` button labels, the
`MouseMove` cursor, the legacy `SmallFont` atlas, and a few detailed
editor icons (`decorationlist`, `projector`, `ladder`, `WarpZonePortal`,
`Projector.tga`, `UseTrigger_64.tga`, several `MatIcon_*`). Notably RWS
themselves import `MouseMove.bmp` as BMP while its sibling cursors are
DXT1 — the gate independently reproduces that decision. These files keep
their original (already palette-quantised) format; originals are always in
git history for the converted ones.

## 3. What was deliberately NOT touched (219 files)

| Category | Count | Reason |
| --- | --- | --- |
| Already-DXT `.dds` | 36 | DXT1/3/5 already; re-encoding DXT cannot shrink it and only adds generation loss (incl. the 6 legacy-header files Pillow cannot parse) |
| 8-bit palettised PCX icons | 100 | already colour-quantised (lossy) + RLE; DXT would usually be *larger* and blur 16×16 icons |
| Sub-4px BMP slivers (`1x16`, `2x2`, `128x1`, …) | 26 | DXT blocks are 4×4; encoding would change dimensions that UWindow/UDebugMenu layout code depends on |
| Tiny icons where DXT ≥ source size | 6 | 128-byte DDS header outweighs RLE savings (e.g. `MenuTick.bmp` 132 B) |
| Legacy BMP duplicates of referenced `.dds` | 9 | `MouseCursor.bmp` & siblings: the `.dds` twin is what the engine imports; both kept as-is |
| `BlendedMaterialIcon.pcx`, `TexCoordGenIcon.pcx` | 2 | ≤ 2.4 KB, ≤ 107 colours; DXT saves ~200 B at real quality cost |
| Gate-refused originals (§2) | 40 | listed in `tools/textures/last_report.json` with their measured dB |

76 converted + 3 stripped + 219 untouched = 298.

(`.upkg` files are INI package descriptors, not textures; `.wav`, `.3d`,
`.ASE` assets are out of scope.)

## 4. Engine-compatibility evidence (static)

* **Mask convention:** for palettised sources imported with `MASKED=1`,
  palette index 0 is transparent. Verified empirically: index-0 pixels of
  `UWindow/Textures/MouseMove.bmp` match the alpha-0 mask of the shipped
  `MouseMove.dds` **100 %** (801/801 pixels). The tool bakes index 0 into
  DXT1 punch-through alpha for every masked BMP.
* **Mip chains:** `MIPS=Off` → no chain (matches `MouseCursor.dds`,
  mips=0); `MIPS=On` or flag absent → full chain to 1×1 (matches
  `whitecircle.dds` mips=7, `checker256.dds` mips=9 — the engine default is
  mips-on). Mask-aware box filtering: binary masks re-thresholded per level
  for DXT1, premultiplied-alpha filtering for DXT3/5.
* **Headers:** canonical `DDS ` + 124-byte header, `DDPF_FOURCC`,
  `DDSD_LINEARSIZE`, `DDSCAPS_TEXTURE` (+`MIPMAP|COMPLEX` when chained) —
  the same layout family as the shipped, working `.dds` assets.
* **Windows checkout safety:** 15 legacy unreferenced TGA variants
  (`Door.tga`, `Emitter.tga`, …) would collide case-insensitively with the
  converted referenced icons (`door.bmp → door.dds`). They were converted
  to suffixed names `Door_tga.dds`, `Emitter_tga.dds`, … (15 files, all
  unreferenced, no directive changes). `verify` rejects any
  case-insensitive filename clash.
* **Reference resolution:** `#exec FILE=` paths resolve against the package
  root (parent of `Classes/`), case-insensitively — the tool mirrors ucc's
  rule and re-checks every reference after rewriting.

## 5. Honesty labels

* **Measured here:** byte counts; per-file RGB/alpha PSNR against the
  originals via an *independent* decoder (Pillow), min/median/max above;
  exact mask reproduction; bit-identity of the three checker strips;
  DDS header/size/mip-chain validation of all 115 DDS; resolution of all
  192 live `#exec` texture references (197 directive lines); absence of
  case-insensitive filename collisions; encoder superiority vs ImageMagick
  on a worst-case icon.
* **Not verifiable here:** `ucc` package compile and in-game rendering —
  no UE2 toolchain exists in this environment (see COMPATIBILITY.md).
  The format/flag/header choices are grounded in the shipped assets (§4),
  not in a compile test.
* **To verify in the real toolchain:** rebuild `Engine`, `UWindow`,
  `UBrowser`, `UDebugMenu`, `MoreGame`, `PostalArcade` packages; open
  UnrealEd's actor browser (icons), the server browser (buttons), a CTF
  map (flag skin), and look at a pawn's blob shadow; `stat render` for
  texture memory. Any regression is revertible per-file from git history.

## 6. Pre-existing issues left untouched

* `FX2/Classes/MyHeartEmitter.uc` imports `Textures\Heart.dds` — file
  absent from the repo (broken before this pass).
* `Shell/Classes/ShellTrigger.uc` imports `Textures\MaterialTrigger.pcx` —
  absent from `Shell/Textures/` (the file lives in `Engine/Textures/`).
* `AWEffects/Textures/plywoodparts_AW.dds` is 32 bytes shorter than its
  declared 9-level mip chain; the engine ships it that way. `verify`
  reports it as a legacy note, not an error.

## 7. Tooling

```sh
python3 tools/textures/inventory_textures.py        # JSON inventory of all textures
python3 tools/textures/compress_textures.py plan    # dry run: per-file decision + sizes
python3 tools/textures/compress_textures.py apply   # convert, gate, rewrite refs (idempotent)
python3 tools/textures/compress_textures.py verify  # refs resolve, DDS valid, no case clashes
```

Dependencies: numpy + Pillow (Pillow acts as the independent verification
decoder). `tools/textures/last_report.json` records every attempt with its
measured PSNR, mask exactness, and byte counts, including the gate-refused
files. Re-running `apply` changes no texture or source file: already-DXT
assets are skipped and the gate-refused files fail their gates again and
stay kept (only the JSON attempt log is refreshed).
