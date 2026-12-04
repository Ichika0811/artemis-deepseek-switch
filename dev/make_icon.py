#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate the app icon (PIL, supersampled flat design).

Rounded square with the app's header gradient (#16337d -> #2f63d8) and two
white swap arrows — the tool's core job: switching backends. Drawn at 1024
and downscaled for anti-aliasing; outputs ``app.ico`` (multi-size) plus
``dev/icon_preview.png`` (256, open it to review).

    python dev/make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

TOOL = Path(__file__).resolve().parent.parent
MASTER = 1024
CORNER = 0.23  # corner radius as fraction of size
TOP = (0x16, 0x33, 0x7D)      # header gradient stops (match the app QSS)
BOTTOM = (0x2F, 0x63, 0xD8)


def _lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _arrow(d: ImageDraw.ImageDraw, cx: float, cy: float, left: bool, size: int) -> None:
    """One horizontal arrow with a triangular head, in master coordinates."""
    length = size * 0.36
    thick = size * 0.088
    x0, x1 = (cx + length / 2, cx - length / 2) if left else (cx - length / 2, cx + length / 2)
    d.line([(x0, cy), (x1, cy)], fill="white", width=int(thick))
    head_len = size * 0.145
    head_w = thick * 1.25
    sign = -1 if left else 1
    d.polygon(
        [
            (x1 + sign * size * 0.005, cy),
            (x1 - sign * head_len, cy - head_w),
            (x1 - sign * head_len, cy + head_w),
        ],
        fill="white",
    )


def make(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    # Vertical-gradient rounded square.
    grad = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(size):
        gd.line([(0, y), (size, y)], fill=_lerp(TOP, BOTTOM, y / size) + (255,))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=int(size * CORNER), fill=255
    )
    img.paste(grad, (0, 0), mask)
    # Swap arrows: top points left, bottom points right.
    d = ImageDraw.Draw(img)
    _arrow(d, size * 0.50, size * 0.435, left=True, size=size)
    _arrow(d, size * 0.50, size * 0.585, left=False, size=size)
    return img


def main() -> None:
    icon = make(256).resize((256, 256), Image.LANCZOS)
    sizes = (128, 64, 48, 32, 24, 16)
    icon.save(TOOL / "app.ico", format="ICO", append_images=[make(MASTER).resize((s, s), Image.LANCZOS) for s in sizes])
    icon.save(TOOL / "dev" / "icon_preview.png")
    print("wrote", TOOL / "app.ico", "and dev/icon_preview.png")


if __name__ == "__main__":
    main()
