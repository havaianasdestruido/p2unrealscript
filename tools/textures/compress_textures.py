#!/usr/bin/env python3
"""Mild lossy recompression of the texture assets in this source tree.

POSTAL 2 / Unreal Engine 2 imports textures through ``#exec TEXTURE IMPORT``
directives in the .uc sources.  The engine's native lossy texture format is
DXT (S3TC): DXT1 for opaque / 1-bit-masked textures, DXT3/DXT5 for smooth
alpha.  This tool converts the *uncompressed* source assets (32-bit TGA,
8-bit-palette BMP, 24-bit PCX) into DXT-compressed .dds files and rewrites
the matching ``FILE=`` tokens in the .uc directives.  DXT is the same
compression the shipped game already uses at runtime (see the pre-existing
.dds assets and the ``DXT=3`` import flag in ShadowBitmapMaterial.uc), so
this is "lossy, but not too much": 4:1..8:1 versus the raw sources, with
the 1-bit masks preserved *exactly*.

What it deliberately does NOT touch:

  * assets already DXT-compressed (.dds) -- except opaque DXT5 checkers,
    whose constant-255 alpha blocks are stripped bit-exactly (DXT5 -> DXT1
    keeps the colour blocks byte-identical);
  * 8-bit palettised PCX icons -- already colour-quantised (lossy) + RLE;
    DXT would usually make them *larger* and blur 16x16 editor icons;
  * BMP slivers smaller than 4 px on a side (1x16 menu bars, 2x2 corners):
    DXT blocks are 4x4, so these cannot be DXT-encoded without changing
    their dimensions, which UWindow layout code depends on.

Usage:
    python3 tools/textures/compress_textures.py plan     # dry run
    python3 tools/textures/compress_textures.py apply    # convert + rewrite refs
    python3 tools/textures/compress_textures.py verify   # re-check the tree

Dependencies: Python 3.8+, numpy, Pillow (Pillow is used as an *independent*
DXT decoder to quality-check every file this tool writes).

Quality gates enforced per converted file (else the original is kept):
  * RGB PSNR >= 32 dB over visible pixels (DXT1/DXT5 colour endpoints are
    PCA-initialised and least-squares refined, typically 35-45 dB);
  * binary masks reproduced exactly (DXT1 punch-through alpha, index 3);
  * smooth alpha PSNR >= 38 dB (DXT5 endpoint refinement; DXT3 is 4-bit).

Mask convention (verified against UWindow/Textures/MouseMove.bmp vs the
shipped MouseMove.dds): for palettised sources imported with MASKED=1,
palette index 0 is the transparent colour.
"""

import argparse
import collections
import json
import os
import re
import struct
import sys

import numpy as np
from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TEX_EXTS = (".bmp", ".pcx", ".tga", ".dds")
KNOWN_MISSING = {"FX2/Textures/Heart.dds", "Shell/Textures/MaterialTrigger.pcx"}

# --------------------------------------------------------------------------
# #exec reference discovery
# --------------------------------------------------------------------------

EXEC_PAT = re.compile(r"#exec\s+texture\s+import\b[^\r\n]*", re.I)
FILE_PAT = re.compile(r'(file\s*=\s*)("[^"]+"|[^\s]+)', re.I)


def disk_files():
    out = []
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d != ".git"]
        for name in fn:
            if os.path.splitext(name)[1].lower() in TEX_EXTS:
                rel = os.path.relpath(os.path.join(dp, name), ROOT)
                out.append(rel.replace(os.sep, "/"))
    return sorted(out)


def disk_index():
    idx = {}
    for rel in disk_files():
        idx[rel.lower()] = rel
    return idx


def find_refs():
    """Return {texture_relpath: [(uc_relpath, exec_line, file_token), ...]}.

    #exec FILE= paths resolve against the *package root* (the directory
    containing Classes/), case-insensitively, as ucc does on Windows.
    """
    idx = disk_index()
    refs = collections.defaultdict(list)
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d != ".git"]
        for name in fn:
            if not name.lower().endswith(".uc"):
                continue
            p = os.path.join(dp, name)
            rel_uc = os.path.relpath(p, ROOT).replace(os.sep, "/")
            with open(p, "r", encoding="latin-1", newline="") as f:
                text = f.read()
            pkgroot = (
                os.path.dirname(dp)
                if os.path.basename(dp).lower() == "classes"
                else dp
            )
            for m in EXEC_PAT.finditer(text):
                line = m.group(0)
                fm = FILE_PAT.search(line)
                if not fm:
                    continue
                token = fm.group(2).strip('"')
                resolved = os.path.normpath(
                    os.path.join(pkgroot, token.replace("\\", "/"))
                )
                key = os.path.relpath(resolved, ROOT).replace(os.sep, "/").lower()
                actual = idx.get(
                    key,
                    "MISSING:" + os.path.relpath(resolved, ROOT).replace(os.sep, "/"),
                )
                refs[actual].append((rel_uc, line, token))
    return refs


def import_flags(refs_for_file):
    """Merge the import flags of every directive referencing one file."""
    masked = set()
    mips = set()
    dxt = set()
    for _, line, _ in refs_for_file:
        masked.add(bool(re.search(r"\bMASKED\s*=\s*1", line, re.I)))
        m = re.search(r"\bMIPS\s*=\s*(\w+)", line, re.I)
        mips.add(m.group(1).lower() if m else "default")
        d = re.search(r"\bDXT\s*=\s*(\d+)", line, re.I)
        if d:
            dxt.add(int(d.group(1)))
    if len(masked) > 1 or len(dxt) > 1:
        raise ValueError("conflicting import flags for one texture")
    want_mips = any(v in ("on", "default") for v in mips)
    return masked.pop(), want_mips, (max(dxt) if dxt else None)


# --------------------------------------------------------------------------
# DXT encoding (vectorised over 4x4 blocks)
# --------------------------------------------------------------------------

def to_blocks(arr):
    """(H, W, C) uint8, H/W multiples of 4 -> (N, 16, C) float64, row-major."""
    h, w, c = arr.shape
    blocks = arr.reshape(h // 4, 4, w // 4, 4, c).transpose(0, 2, 1, 3, 4)
    return blocks.reshape(-1, 16, c).astype(np.float64)


def pad4(arr):
    h, w = arr.shape[:2]
    ph, pw = (4 - h % 4) % 4, (4 - w % 4) % 4
    if ph or pw:
        arr = np.pad(arr, ((0, ph), (0, pw), (0, 0)), mode="edge")
    return arr


def rgb_to_565(rgb):
    rgb = np.clip(np.rint(rgb), 0, 255)
    r = np.rint(rgb[..., 0] * 31 / 255).astype(np.uint16)
    g = np.rint(rgb[..., 1] * 63 / 255).astype(np.uint16)
    b = np.rint(rgb[..., 2] * 31 / 255).astype(np.uint16)
    return (r << 11) | (g << 5) | b


def rgb_from_565(c):
    c = c.astype(np.uint16)
    r5, g6, b5 = (c >> 11) & 31, (c >> 5) & 63, c & 31
    return np.stack(
        [(r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2)],
        axis=-1,
    ).astype(np.float64)


def _fit_endpoints(px, weights, t_by_index, n_palette):
    """PCA init + iterative least-squares endpoint refinement.

    px: (N,16,3) colours; weights: (N,16) 0/1; t_by_index: palette position
    of each index (length n_palette).  Returns (c0, c1, indices, sse).
    """
    n = px.shape[0]
    wsum = np.maximum(weights.sum(axis=1, keepdims=True), 1)
    mean = (px * weights[..., None]).sum(axis=1) / wsum
    centered = (px - mean[:, None, :]) * weights[..., None]
    cov = np.einsum("npi,npj->nij", centered, centered) / wsum[:, :, None]
    _, vec = np.linalg.eigh(cov)
    axis = vec[:, :, -1]  # principal direction
    axis /= np.maximum(np.linalg.norm(axis, axis=1, keepdims=True), 1e-12)
    t = np.einsum("npi,ni->np", px - mean[:, None, :], axis)
    tmin = np.where(weights > 0, t, np.inf).min(axis=1)
    tmax = np.where(weights > 0, t, -np.inf).max(axis=1)
    tmin = np.where(np.isfinite(tmin), tmin, 0)
    tmax = np.where(np.isfinite(tmax), tmax, 0)
    e0 = mean + axis * tmin[:, None]
    e1 = mean + axis * tmax[:, None]

    ts = np.asarray(t_by_index, dtype=np.float64)
    best = None
    for _ in range(4):
        c0, c1 = rgb_to_565(e0), rgb_to_565(e1)
        pal = np.stack(
            [rgb_from_565(c0) * (1 - tt) + rgb_from_565(c1) * tt for tt in ts],
            axis=1,
        )  # (N, n_palette, 3)
        dist = ((px[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(axis=3)
        idx = dist.argmin(axis=2)
        sse = (dist.min(axis=2) * weights).sum(axis=1)
        if best is None or sse.mean() < best[3].mean():
            best = (c0.copy(), c1.copy(), idx.copy(), sse.copy())
        # least-squares refit of the two endpoints given the assignment
        tt = ts[idx] * weights
        ww = weights
        s00 = ((1 - tt) ** 2 * ww).sum(axis=1)
        s01 = ((1 - tt) * tt * ww).sum(axis=1)
        s11 = (tt ** 2 * ww).sum(axis=1)
        y0 = ((1 - tt)[..., None] * px * ww[..., None]).sum(axis=1)
        y1 = (tt[..., None] * px * ww[..., None]).sum(axis=1)
        det = s00 * s11 - s01 * s01
        ok = np.abs(det) > 1e-9
        det = np.where(ok, det, 1)
        e0n = (s11[:, None] * y0 - s01[:, None] * y1) / det[:, None]
        e1n = (s00[:, None] * y1 - s01[:, None] * y0) / det[:, None]
        e0 = np.where(ok[:, None], e0n, e0)
        e1 = np.where(ok[:, None], e1n, e1)
    return best


def _pair_search(p, w, four_color, a, b, ix, sse):
    """Improve endpoint choices for low-colour-count blocks, in place.

    PCA + least squares gets stuck in local minima on UI glyphs (e.g. a
    grey ramp {0,128,192,255} in one block).  When a block has <= 8 unique
    visible colours, exhaustively try endpoint pairs drawn from those
    colours and keep whichever palette minimises SSE.  With 1-2 visible
    colours this is exact.
    """
    packed = rgb_to_565(p)
    for bi in range(p.shape[0]):
        vis = w[bi] > 0
        uniq = np.unique(packed[bi][vis])
        if len(uniq) > 8:
            continue
        best = (sse[bi], a[bi], b[bi], ix[bi])
        for i in range(len(uniq)):
            for j in range(i, len(uniq)):
                ca, cb = int(uniq[i]), int(uniq[j])
                if four_color:
                    ca, cb = max(ca, cb), min(ca, cb)
                    if ca == cb:
                        if ca < 65535:
                            ca += 1
                        else:
                            cb -= 1
                    pa = _palette4(np.array([ca]), np.array([cb]))[0]
                else:
                    pa = np.stack([rgb_from_565(np.array(ca)),
                                   rgb_from_565(np.array(cb)),
                                   (rgb_from_565(np.array(ca))
                                    + rgb_from_565(np.array(cb))) / 2])
                d = ((p[bi][:, None, :] - pa[None, :, :]) ** 2).sum(axis=2)
                ii = d.argmin(axis=1).astype(np.uint8)
                s = (d.min(axis=1) * w[bi]).sum()
                if s < best[0]:
                    best = (s, ca, cb, ii)
        sse[bi], a[bi], b[bi], ix[bi] = best


def encode_color_blocks(px, visible, allow_punchthrough):
    """Return (c0, c1, idx) uint arrays for DXT colour blocks.

    visible: (N,16) bool.  With allow_punchthrough (DXT1), mixed blocks use
    the 3-colour mode and index 3 = transparent, so the mask is exact.
    """
    n = px.shape[0]
    allvis = visible.all(axis=1)
    nonevis = ~visible.any(axis=1)
    c0 = np.zeros(n, np.uint16)
    c1 = np.zeros(n, np.uint16)
    idx = np.zeros((n, 16), np.uint8)

    # --- fully opaque blocks: 4-colour mode ---
    if allvis.any():
        p = px[allvis]
        w = np.ones(p.shape[:2])
        a, b, ix, _ = _fit_endpoints(p, w, [0, 1 / 3, 2 / 3, 1], 4)
        # enforce c0 > c1 (4-colour mode) with a minimal nudge
        swap = a < b
        a[swap], b[swap] = b[swap].copy(), a[swap].copy()
        eq = a == b
        a32 = a.astype(np.int32)
        b32 = b.astype(np.int32)
        a = np.where(eq & (a32 < 65535), a32 + 1, a32).astype(np.uint16)
        b = np.where((a == b) & (b32 > 0), b32 - 1, b32).astype(np.uint16)
        # reassign indices against the final quantised palette
        pal = _palette4(a, b)
        dist = ((p[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(axis=3)
        ix = dist.argmin(axis=2).astype(np.uint8)
        sse = dist.min(axis=2).sum(axis=1)
        _pair_search(p, w, True, a, b, ix, sse)
        c0[allvis], c1[allvis], idx[allvis] = a, b, ix

    if allow_punchthrough:
        mixed = ~allvis & ~nonevis
        if mixed.any():
            p = px[mixed]
            vis = visible[mixed]
            w = vis.astype(np.float64)
            a, b, ix, _ = _fit_endpoints(p, w, [0, 1, 0.5], 3)
            # 3-colour mode needs c0 <= c1; index 2 is the midpoint
            swap = a > b
            a[swap], b[swap] = b[swap].copy(), a[swap].copy()
            pal = np.stack(
                [rgb_from_565(a), rgb_from_565(b),
                 (rgb_from_565(a) + rgb_from_565(b)) / 2], axis=1)
            dist = ((p[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(axis=3)
            ix = dist.argmin(axis=2).astype(np.uint8)
            sse = (dist.min(axis=2) * w).sum(axis=1)
            _pair_search(p, w, False, a, b, ix, sse)
            ix[~vis] = 3
            c0[mixed], c1[mixed], idx[mixed] = a, b, ix
        if nonevis.any():
            idx[nonevis] = 3  # c0 == c1 == 0 -> 3-colour mode, all transparent
    return c0, c1, idx


def _palette4(c0, c1):
    a, b = rgb_from_565(c0), rgb_from_565(c1)
    return np.stack([a, b, (2 * a + b) / 3, (a + 2 * b) / 3], axis=1)


def pack_color(c0, c1, idx):
    n = c0.shape[0]
    words = (idx.astype(np.uint32) << (2 * np.arange(16, dtype=np.uint32))).sum(
        axis=1
    )
    out = np.empty((n, 8), np.uint8)
    out[:, 0:2] = np.stack([c0 & 255, c0 >> 8], axis=1)
    out[:, 2:4] = np.stack([c1 & 255, c1 >> 8], axis=1)
    out[:, 4:8] = np.stack([(words >> s) & 255 for s in (0, 8, 16, 24)], axis=1)
    return out.tobytes()


def encode_dxt1(rgba):
    blk = to_blocks(pad4(rgba))
    px, a = blk[..., :3], blk[..., 3]
    visible = a > 127
    c0, c1, idx = encode_color_blocks(px, visible, allow_punchthrough=True)
    return pack_color(c0, c1, idx)


def _alpha8_palette(a0, a1):
    a0 = a0.astype(np.float64)
    a1 = a1.astype(np.float64)
    cols = [a0, a1] + [(a0 * (7 - k) + a1 * k) / 7 for k in range(1, 7)]
    return np.stack(cols, axis=1)


def encode_dxt5_alpha(a):
    """a: (N,16) float64 -> 8 bytes/block.  8-value mode with LS refinement."""
    n = a.shape[0]
    a0 = a.max(axis=1)
    a1 = a.min(axis=1)
    best = None
    for _ in range(4):
        pal = _alpha8_palette(a0, a1)
        dist = (a[:, :, None] - pal[:, None, :]) ** 2
        idx = dist.argmin(axis=2)
        sse = dist.min(axis=2).sum(axis=1)
        if best is None or sse.mean() < best[3].mean():
            best = (a0.copy(), a1.copy(), idx.copy(), sse.copy())
        t = idx.astype(np.float64) / 7
        s00 = ((1 - t) ** 2).sum(axis=1)
        s01 = ((1 - t) * t).sum(axis=1)
        s11 = (t ** 2).sum(axis=1)
        y0 = ((1 - t) * a).sum(axis=1)
        y1 = (t * a).sum(axis=1)
        det = s00 * s11 - s01 * s01
        ok = np.abs(det) > 1e-9
        det = np.where(ok, det, 1)
        a0n = (s11 * y0 - s01 * y1) / det
        a1n = (s00 * y1 - s01 * y0) / det
        a0 = np.clip(np.rint(np.where(ok, a0n, a0)), 0, 255)
        a1 = np.clip(np.rint(np.where(ok, a1n, a1)), 0, 255)
    a0, a1, idx, _ = best
    # keep the 8-value ordering except for constant blocks (a0 == a1 is fine:
    # index 0 then decodes to a0 in either mode)
    swap = a0 < a1
    a0[swap], a1[swap] = a1[swap].copy(), a0[swap].copy()
    pal = _alpha8_palette(a0, a1)
    idx = ((a[:, :, None] - pal[:, None, :]) ** 2).argmin(axis=2)
    words = (idx.astype(np.uint64) << (3 * np.arange(16, dtype=np.uint64))).sum(
        axis=1
    )
    out = np.empty((n, 8), np.uint8)
    out[:, 0] = a0.astype(np.uint8)
    out[:, 1] = a1.astype(np.uint8)
    out[:, 2:8] = np.stack([(words >> s) & 255 for s in range(0, 48, 8)], axis=1)
    return out.tobytes()


def encode_dxt5(rgba):
    blk = to_blocks(pad4(rgba))
    px, a = blk[..., :3], blk[..., 3]
    vis = np.ones(a.shape, bool)
    c0, c1, idx = encode_color_blocks(px, vis, allow_punchthrough=False)
    return _interleave(encode_dxt5_alpha(a), pack_color(c0, c1, idx))


def encode_dxt3(rgba):
    blk = to_blocks(pad4(rgba))
    px, a = blk[..., :3], blk[..., 3]
    vis = np.ones(a.shape, bool)
    c0, c1, idx = encode_color_blocks(px, vis, allow_punchthrough=False)
    q = np.rint(a * 15 / 255).astype(np.uint64)
    words = (q << (4 * np.arange(16, dtype=np.uint64))).sum(axis=1)
    alpha = np.stack([(words >> s) & 255 for s in range(0, 64, 8)], axis=1)
    return _interleave(alpha.astype(np.uint8).tobytes(), pack_color(c0, c1, idx))


def _interleave(alpha_bytes, color_bytes):
    n = len(color_bytes) // 8
    a = np.frombuffer(alpha_bytes, np.uint8).reshape(n, 8)
    c = np.frombuffer(color_bytes, np.uint8).reshape(n, 8)
    return np.concatenate([a, c], axis=1).tobytes()


ENCODERS = {"DXT1": encode_dxt1, "DXT3": encode_dxt3, "DXT5": encode_dxt5}
BLOCK_BYTES = {"DXT1": 8, "DXT3": 16, "DXT5": 16}


# --------------------------------------------------------------------------
# mip chain generation (mask-aware box filter)
# --------------------------------------------------------------------------

def downsample(rgba, alpha_kind):
    h, w = rgba.shape[:2]
    if h % 2 or w % 2:  # non-square chains reach 1xN / Nx1 levels
        rgba = np.pad(rgba, ((0, h % 2), (0, w % 2), (0, 0)), mode="edge")
        h, w = rgba.shape[:2]
    img = rgba.astype(np.float64)
    if alpha_kind == "binary":
        q = img.reshape(h // 2, 2, w // 2, 2, 4)
        vis = q[..., 3] > 127
        cnt = vis.sum(axis=(1, 3))
        rgbsum = (q[..., :3] * vis[..., None]).sum(axis=(1, 3))
        rgb = rgbsum / np.maximum(cnt, 1)[..., None]
        # fully-masked 2x2 quads: colour is irrelevant, keep the average
        allmask = cnt == 0
        if allmask.any():
            rgb[allmask] = q[..., :3].mean(axis=(1, 3))[allmask]
        a = np.where(cnt >= 2, 255.0, 0.0)
        out = np.concatenate([rgb, a[..., None]], axis=-1)
    elif alpha_kind == "full":
        pre = img.copy()
        pre[..., :3] *= img[..., 3:4] / 255
        q = pre.reshape(h // 2, 2, w // 2, 2, 4).mean(axis=(1, 3))
        a = q[..., 3:4]
        q[..., :3] = np.where(a > 0, q[..., :3] * 255 / np.maximum(a, 1e-9), 0)
        out = q
    else:
        out = img.reshape(h // 2, 2, w // 2, 2, 4).mean(axis=(1, 3))
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def mip_levels(rgba, alpha_kind, want_mips, fourcc="DXT1"):
    levels = [rgba]
    if want_mips:
        # DXT3/DXT5 store smooth alpha, so let mip edges stay soft even when
        # the base level is binary (matches engine-side mip filtering);
        # DXT1 masks are 1-bit and must be re-thresholded per level.
        ds_kind = "full" if (alpha_kind == "binary" and fourcc != "DXT1") else alpha_kind
        cur = rgba
        while cur.shape[0] > 1 or cur.shape[1] > 1:
            cur = downsample(cur, ds_kind)
            levels.append(cur)
    return levels


# --------------------------------------------------------------------------
# DDS container
# --------------------------------------------------------------------------

def write_dds(path, levels, fourcc):
    h, w = levels[0].shape[:2]
    enc = ENCODERS[fourcc]
    payload = b"".join(enc(lv) for lv in levels)
    nmips = len(levels)
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000  # caps|h|w|pf|linearsize
    caps = 0x1000
    if nmips > 1:
        flags |= 0x20000
        caps |= 0x8 | 0x400000
    base_bytes = ((w + 3) // 4) * ((h + 3) // 4) * BLOCK_BYTES[fourcc]
    hdr = bytearray(128)
    hdr[0:4] = b"DDS "
    struct.pack_into("<I", hdr, 4, 124)
    struct.pack_into("<I", hdr, 8, flags)
    struct.pack_into("<I", hdr, 12, h)
    struct.pack_into("<I", hdr, 16, w)
    struct.pack_into("<I", hdr, 20, base_bytes)
    struct.pack_into("<I", hdr, 28, nmips if nmips > 1 else 0)
    struct.pack_into("<I", hdr, 76, 32)
    struct.pack_into("<I", hdr, 80, 0x4)  # DDPF_FOURCC
    hdr[84:88] = fourcc.encode("ascii")
    struct.pack_into("<I", hdr, 108, caps)
    with open(path, "wb") as f:
        f.write(hdr)
        f.write(payload)


def read_dds_header(path):
    with open(path, "rb") as f:
        d = f.read(128)
    if len(d) < 128 or d[:4] != b"DDS ":
        return None
    h, w = struct.unpack_from("<II", d, 12)
    mips = struct.unpack_from("<I", d, 28)[0]
    fourcc = d[84:88].decode("ascii", "replace")
    return fourcc, w, h, mips


# --------------------------------------------------------------------------
# source loading + quality measurement
# --------------------------------------------------------------------------

def load_source(path, masked):
    im = Image.open(path)
    im.load()
    if im.mode == "P" and masked:
        idx = np.array(im)
        rgba = np.array(im.convert("RGB"))
        a = np.where(idx == 0, 0, 255).astype(np.uint8)
        return np.concatenate([rgba, a[..., None]], axis=-1)
    return np.array(im.convert("RGBA"))


def alpha_kind_of(a):
    if (a == 255).all():
        return "none"
    u = np.unique(a)
    if np.isin(u, [0, 255]).all():
        return "binary"
    return "full"


def psnr(x, y):
    mse = np.mean((x.astype(np.float64) - y.astype(np.float64)) ** 2)
    return float("inf") if mse == 0 else float(10 * np.log10(255 * 255 / mse))


def quality_check(src, dds_path, kind):
    dec = np.array(Image.open(dds_path).convert("RGBA"))
    vis = src[..., 3] > 0
    rgb_psnr = psnr(src[..., :3][vis], dec[..., :3][vis]) if vis.any() else float("inf")
    if kind == "binary":
        mask_exact = bool(((src[..., 3] == 0) == (dec[..., 3] == 0)).all())
        a_psnr = float("inf") if mask_exact else psnr(src[..., 3], dec[..., 3])
    else:
        mask_exact = True
        a_psnr = psnr(src[..., 3], dec[..., 3])
    ok = rgb_psnr >= 32.0 and mask_exact and a_psnr >= 38.0
    return ok, rgb_psnr, a_psnr, mask_exact


# --------------------------------------------------------------------------
# DXT5 -> DXT1 alpha strip (bit-exact colour preservation)
# --------------------------------------------------------------------------

def strip_dxt5_alpha(path):
    with open(path, "rb") as f:
        data = f.read()
    hdr, payload = bytearray(data[:128]), data[128:]
    if hdr[84:88] != b"DXT5" or len(payload) % 16:
        return False, "not DXT5"
    blocks = np.frombuffer(payload, np.uint8).reshape(-1, 16)
    # verify every alpha block decodes to constant 255 (a0=255, indices 0)
    if not (blocks[:, 0] == 255).all():
        return False, "alpha not constant-255"
    words = np.zeros(len(blocks), np.uint64)
    for i in range(6):
        words |= blocks[:, 2 + i].astype(np.uint64) << (8 * i)
    if (words != 0).any():
        return False, "alpha indices not all zero"
    color = blocks[:, 8:16].tobytes()
    hdr[84:88] = b"DXT1"
    h, w = struct.unpack_from("<II", hdr, 12)
    struct.pack_into("<I", hdr, 20, ((w + 3) // 4) * ((h + 3) // 4) * 8)
    with open(path, "wb") as f:
        f.write(hdr)
        f.write(color)
    return True, "stripped constant alpha"


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------

def classify_files(refs):
    """Return (convert, strip, keep) lists with per-file decisions."""
    idx = disk_index()
    # Target names already spoken for (existing files + planned outputs),
    # case-insensitively: the game tree must stay checkout-safe on Windows.
    taken = set(idx.keys())
    convert, strip, keep = [], [], []
    # Referenced sources reserve their plain target names first, so legacy
    # unreferenced variants are the ones that get suffixed on a clash.
    for rel in sorted(disk_files(), key=lambda r: (not refs.get(r), r)):
        ext = os.path.splitext(rel)[1].lower()
        path = os.path.join(ROOT, rel)
        rrs = refs.get(rel, [])
        if ext == ".dds":
            info = read_dds_header(path)
            if info and info[0] == "DXT5":
                try:
                    dec = np.array(Image.open(path).convert("RGBA"))
                    if (dec[..., 3] == 255).all():
                        strip.append(rel)
                        continue
                except Exception:  # noqa: BLE001
                    pass  # legacy header Pillow cannot parse; leave untouched
            keep.append((rel, "already DXT-compressed"))
            continue
        with Image.open(path) as im:
            w, h = im.size
        if w % 4 or h % 4 or w < 4 or h < 4:
            keep.append((rel, "sub-4px sliver; DXT needs 4x4 blocks"))
            continue
        if ext == ".pcx":
            with Image.open(path) as im:
                if im.mode == "P":
                    keep.append((rel, "8-bit palettised + RLE already"))
                    continue
                if os.path.getsize(path) <= 4096:
                    keep.append((rel, "tiny palettised-era icon"))
                    continue
        masked, want_mips, dxt_flag = import_flags(rrs) if rrs else (False, False, None)
        target = os.path.splitext(rel)[0] + ".dds"
        existing = idx.get(target.lower())
        overwrite_legacy = False
        if existing and existing != rel:
            if refs.get(existing):
                keep.append((rel, "legacy duplicate of a referenced .dds"))
                continue
            if rrs:
                # e.g. MouseMove.bmp (referenced) over legacy MouseMove.dds
                overwrite_legacy = True
                target = existing
            else:
                keep.append((rel, "legacy duplicate of a referenced .dds"))
                continue
        if not overwrite_legacy and target.lower() in taken and target != rel:
            # Case-insensitive clash with another planned output, e.g. the
            # legacy Door.tga vs the referenced door.bmp -> door.dds.  The
            # unreferenced variant gets a suffixed name; referenced clashes
            # would need a manual decision and abort.
            if rrs:
                raise RuntimeError(f"case-collision for referenced texture: {rel}")
            stem, ext = os.path.splitext(rel)
            target = f"{stem}_{ext[1:].lower()}.dds"
            if target.lower() in taken:
                raise RuntimeError(f"cannot find collision-free name for {rel}")
        taken.add(target.lower())
        rgba = load_source(path, masked)
        kind = alpha_kind_of(rgba[..., 3])
        fourcc = (
            f"DXT{dxt_flag}"
            if dxt_flag in (1, 3, 5)
            else ("DXT5" if kind == "full" else "DXT1")
        )
        levels = mip_levels(rgba, kind, want_mips, fourcc)
        dst_size = 128 + sum(
            ((lv.shape[1] + 3) // 4) * ((lv.shape[0] + 3) // 4) * BLOCK_BYTES[fourcc]
            for lv in levels
        )
        if dst_size >= os.path.getsize(path):
            keep.append((rel, "DXT would be larger; palette+RLE already compact"))
            continue
        convert.append(
            {
                "src": rel,
                "dst": target,
                "masked": masked,
                "mips": want_mips,
                "dxt_flag": dxt_flag,
                "referenced": bool(rrs),
                "overwrite_legacy": overwrite_legacy,
                "fourcc": fourcc,
                "kind": kind,
                "levels": levels,
                "dst_size": dst_size,
            }
        )
    return convert, strip, keep


def rewrite_refs(refs, converted, remove_dxt_flag):
    """Rewrite FILE= tokens in .uc sources; returns number of lines changed."""
    by_uc = collections.defaultdict(list)
    for item in converted:
        for uc, line, token in refs.get(item["src"], []):
            by_uc[uc].append((line, token, item))
    changed = 0
    for uc, entries in by_uc.items():
        path = os.path.join(ROOT, uc)
        with open(path, "r", encoding="latin-1", newline="") as f:
            text = f.read()
        for line, token, item in entries:
            new_token = os.path.splitext(token)[0] + ".dds"
            new_line = line.replace(token, new_token)
            if item["src"] in remove_dxt_flag:
                new_line = re.sub(r"\s+DXT\s*=\s*\d+", "", new_line, flags=re.I)
            if line in text:
                text = text.replace(line, new_line)
                changed += 1
            else:
                raise RuntimeError(f"exec line vanished in {uc}: {line!r}")
        with open(path, "w", encoding="latin-1", newline="") as f:
            f.write(text)
    return changed


def cmd_plan(args):
    refs = find_refs()
    convert, strip, keep = classify_files(refs)
    total_src = total_dst = 0
    print(f"{'action':8} {'file':52} {'fmt':5} {'mips':4} {'mask':5} bytes")
    for item in convert:
        src = os.path.join(ROOT, item["src"])
        total_src += os.path.getsize(src)
        total_dst += item["dst_size"]
        note = " (over legacy .dds)" if item["overwrite_legacy"] else ""
        print(
            f"convert  {item['src']:52} {item['fourcc']:5} {str(item['mips']):5} "
            f"{item['kind']:6} {os.path.getsize(src)} -> {item['dst_size']}{note}"
        )
    for rel in strip:
        old = os.path.getsize(os.path.join(ROOT, rel))
        new = 128 + (old - 128) // 2
        total_src += old
        total_dst += new
        print(f"strip    {rel:52} DXT5->DXT1 bit-exact {old} -> {new}")
    for rel, why in keep:
        print(f"keep     {rel:52} ({why})")
    print(f"\n{len(convert)} converted, {len(strip)} stripped, {len(keep)} kept")
    print(f"bytes: {total_src} -> {total_dst} ({100*total_dst/total_src:.1f}%)")


def cmd_apply(args):
    refs = find_refs()
    convert, strip, keep = classify_files(refs)
    report = []
    converted = []
    remove_dxt = set()
    for item in convert:
        src = os.path.join(ROOT, item["src"])
        dst = os.path.join(ROOT, item["dst"])
        rgba = item["levels"][0]
        kind = item["kind"]
        fourcc = item["fourcc"]
        levels = item["levels"]
        # Encode to a temp file and only replace the destination once the
        # quality gate passes, so a failed conversion can never clobber a
        # pre-existing legacy .dds (e.g. MouseMove.dds).
        tmp = dst + ".tmp"
        write_dds(tmp, levels, fourcc)
        ok, rgb_psnr, a_psnr, mask_exact = quality_check(rgba, tmp, kind)
        entry = {
            "file": item["src"],
            "dst": item["dst"],
            "fourcc": fourcc,
            "mips": len(levels),
            "alpha": kind,
            "rgb_psnr_db": round(rgb_psnr, 2) if rgb_psnr != float("inf") else "inf",
            "alpha_psnr_db": round(a_psnr, 2) if a_psnr != float("inf") else "inf",
            "mask_exact": mask_exact,
            "src_bytes": os.path.getsize(src),
            "dst_bytes": os.path.getsize(tmp),
            "ok": ok,
        }
        report.append(entry)
        if not ok:
            os.remove(tmp)
            print(f"QUALITY GATE FAILED, kept original: {item['src']} "
                  f"(rgb {rgb_psnr:.1f} dB, alpha {a_psnr:.1f} dB)")
            continue
        os.replace(tmp, dst)
        if item["dxt_flag"] is not None:
            remove_dxt.add(item["src"])
        converted.append(item)
    changed = rewrite_refs(refs, converted, remove_dxt)
    for item in converted:
        os.remove(os.path.join(ROOT, item["src"]))
    for rel in strip:
        path = os.path.join(ROOT, rel)
        before = os.path.getsize(path)
        ok, why = strip_dxt5_alpha(path)
        if ok:
            dec = np.array(Image.open(path).convert("RGBA"))
            assert (dec[..., 3] == 255).all(), rel
            report.append(
                {"file": rel, "action": "DXT5->DXT1 alpha strip",
                 "src_bytes": before, "dst_bytes": os.path.getsize(path), "ok": True}
            )
        else:
            print(f"strip skipped {rel}: {why}")
    with open(os.path.join(ROOT, "tools", "textures", "last_report.json"), "w") as f:
        json.dump(report, f, indent=1)
    print(f"converted {len(converted)} files, rewrote {changed} #exec lines, "
          f"stripped {len(strip)} DXT5 alphas")
    worst = sorted(
        (r for r in report if "rgb_psnr_db" in r and r["rgb_psnr_db"] != "inf"),
        key=lambda r: r["rgb_psnr_db"],
    )[:5]
    for r in worst:
        print(f"  worst RGB PSNR: {r['file']} {r['rgb_psnr_db']} dB")
    saved = sum(r["src_bytes"] - r["dst_bytes"] for r in report if r["ok"])
    print(f"total saved: {saved} bytes ({saved/1048576:.2f} MB)")


def cmd_verify(args):
    refs = find_refs()
    problems = []
    for key, entries in refs.items():
        if key.startswith("MISSING:"):
            rel = key[len("MISSING:"):]
            if rel.replace(os.sep, "/") not in KNOWN_MISSING:
                problems.append(f"referenced texture missing: {rel}")
    files = disk_files()
    seen = {}
    for rel in files:
        if rel.lower() in seen:
            problems.append(
                f"case-insensitive filename clash (breaks Windows checkout): "
                f"{seen[rel.lower()]} vs {rel}"
            )
        seen[rel.lower()] = rel
    n_dds = 0
    total = 0
    legacy_notes = []
    for rel in files:
        path = os.path.join(ROOT, rel)
        total += os.path.getsize(path)
        if rel.lower().endswith(".dds"):
            n_dds += 1
            info = read_dds_header(path)
            if not info or info[0] not in ("DXT1", "DXT3", "DXT5"):
                problems.append(f"bad DDS header: {rel}")
                continue
            fourcc, w, h, mips = info
            with open(path, "rb") as f:
                pf_flags = struct.unpack_from("<I", f.read(84), 80)[0]
            nm = max(mips, 1)
            expect = 128
            ww, hh = w, h
            for _ in range(nm):
                expect += ((ww + 3) // 4) * ((hh + 3) // 4) * BLOCK_BYTES[fourcc]
                ww, hh = max(ww // 2, 1), max(hh // 2, 1)
            if os.path.getsize(path) != expect:
                if pf_flags == 0:
                    # shipped legacy asset (e.g. plywoodparts_AW.dds) whose
                    # truncated tail mip the engine tolerates; untouched here
                    legacy_notes.append(
                        f"legacy DDS size quirk: {rel} "
                        f"{os.path.getsize(path)} != {expect}"
                    )
                else:
                    problems.append(
                        f"DDS size mismatch: {rel} {os.path.getsize(path)} != {expect}"
                    )
            try:
                with Image.open(path) as im:
                    im.load()
                    if im.size != (w, h):
                        problems.append(f"DDS decode dims differ: {rel}")
            except Exception as e:  # noqa: BLE001
                # A few shipped DDS (CigGlow, whitecircle, ...) have
                # pf.flags == 0; the engine accepts them but Pillow does
                # not.  Header + size checks above still apply.
                with open(path, "rb") as f:
                    pf_flags = struct.unpack_from("<I", f.read(84), 80)[0]
                if pf_flags != 0:
                    problems.append(f"DDS decode failed: {rel}: {e}")
    print(f"{len(files)} texture files, {n_dds} DDS, {total} bytes "
          f"({total/1048576:.2f} MB)")
    for note in legacy_notes:
        print("note:", note)
    for rel in sorted(KNOWN_MISSING):
        if "MISSING:" + rel in refs:
            print("note: pre-existing broken import (untouched):", rel)
    if problems:
        print("PROBLEMS:")
        for p in problems:
            print("  -", p)
        sys.exit(1)
    print("all #exec texture references resolve; all DDS headers/sizes/decodes OK")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["plan", "apply", "verify"])
    args = ap.parse_args()
    {"plan": cmd_plan, "apply": cmd_apply, "verify": cmd_verify}[args.command](args)


if __name__ == "__main__":
    main()
