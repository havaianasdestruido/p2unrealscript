#!/usr/bin/env python3
"""Inventory every texture asset in the tree.

Reports format, dimensions, alpha usage (none / binary / full), current
on-disk size, and the DXT format that a mild lossy recompression would use.
Used by tools/textures/compress_textures.py; safe to re-run at any time.
"""
import json
import os
import struct
import sys

from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
EXTS = {".bmp", ".pcx", ".tga", ".dds"}


def dds_info(path):
    """Return (fourcc, width, height, mips) for a DDS file."""
    with open(path, "rb") as f:
        data = f.read(128)
    if data[:4] != b"DDS ":
        return None
    height, width = struct.unpack_from("<II", data, 12)
    fourcc = data[84:88]
    mips = struct.unpack_from("<I", data, 28)[0]
    return fourcc.decode("ascii", "replace").strip("\x00"), width, height, mips


def alpha_kind(im):
    """Classify alpha: 'none', 'binary' (only 0/255) or 'full'."""
    if im.mode in ("RGBA", "LA", "PA") or (
        im.mode == "P" and "transparency" in im.info
    ):
        rgba = im.convert("RGBA")
        a = rgba.getchannel("A")
        lo, hi = a.getextrema()
        if lo == 255:
            return "none"
        hist = a.histogram()
        if sum(hist[1:255]) == 0:
            return "binary"
        return "full"
    return "none"


def main():
    rows = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for name in sorted(filenames):
            ext = os.path.splitext(name)[1].lower()
            if ext not in EXTS:
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, ROOT)
            size = os.path.getsize(path)
            try:
                with Image.open(path) as im:
                    im.load()
                    w, h = im.size
                    mode = im.mode
                    ak = alpha_kind(im)
                    ncolors = len(im.getcolors(1 << 24) or []) if w * h <= 1 << 22 else -1
            except Exception as e:  # noqa: BLE001
                rows.append({"file": rel, "error": str(e), "bytes": size})
                continue
            row = {
                "file": rel,
                "ext": ext,
                "w": w,
                "h": h,
                "mode": mode,
                "alpha": ak,
                "colors": ncolors,
                "bytes": size,
            }
            if ext == ".dds":
                info = dds_info(path)
                if info:
                    row["dds_fourcc"], row["dds_mips"] = info[0], info[3]
            rows.append(row)
    json.dump(rows, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
