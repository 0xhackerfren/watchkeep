"""Crop a 1200x630 social card from a full-size scene capture.

Usage:
    python scripts/make_social_card.py CAPTURE.png [OUTPUT]

The capture is best taken canvas-only (page overlays hidden) so the
card is pure scene. OUTPUT defaults to og-image.png beside CAPTURE.
PNG is kept unless it exceeds 900 KB, then JPEG quality 85 is written
instead and its path printed.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

TARGET_W, TARGET_H = 1200, 630
MAX_BYTES = 900_000


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    src = Path(argv[1])
    out = Path(argv[2]) if len(argv) > 2 else src.with_name("og-image.png")
    # Optional focal point (fractions of width/height, default center):
    # the crop window is positioned so the focal point stays centered.
    fx = float(argv[3]) if len(argv) > 3 else 0.5
    fy = float(argv[4]) if len(argv) > 4 else 0.5
    img = Image.open(src).convert("RGB")
    w, h = img.size
    crop_h = min(h, int(w / (TARGET_W / TARGET_H)))
    crop_w = min(w, int(crop_h * (TARGET_W / TARGET_H)))
    x0 = max(0, min(w - crop_w, int(fx * w - crop_w / 2)))
    y0 = max(0, min(h - crop_h, int(fy * h - crop_h / 2)))
    card = img.crop((x0, y0, x0 + crop_w, y0 + crop_h)).resize(
        (TARGET_W, TARGET_H), Image.LANCZOS)
    card.save(out, optimize=True)
    if out.stat().st_size > MAX_BYTES:
        out = out.with_suffix(".jpg")
        card.save(out, quality=85, optimize=True, progressive=True)
    print(f"{out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
