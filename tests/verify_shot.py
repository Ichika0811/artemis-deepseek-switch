#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pixel-verify the screenshot produced by the frozen exe test hook.

Usage:  python tests/verify_shot.py <png>

The exe renders with ``ARTEMIS_SWITCH_TESTING=1 ARTEMIS_SWITCH_SHOT=<png>``.
This script proves the double-clicked app really paints the dark theme (not a
stale exe) by scanning the image on a grid and counting pixels that match the
palette surfaces: page, card, log pane, header gradient and primary button.

Scanning instead of fixed coordinates means small layout changes (new buttons,
different window geometry) cannot produce false failures — the check asserts
that the theme's colors are actually on screen.
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6 import QtGui  # noqa: E402

import switch_gui  # noqa: E402


def rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(c1, c2, t: float) -> tuple[int, int, int]:
    return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))


def main() -> None:
    png = sys.argv[1] if len(sys.argv) > 1 else "frozen_dark.png"
    img = QtGui.QImage(png)
    assert not img.isNull(), f"cannot read {png} (was the exe started with the SHOT hook?)"
    w, h = img.width(), img.height()
    P = switch_gui.PALETTE

    targets = {
        # (target color, tolerance, minimum matching grid samples)
        "page bg": (rgb(P["page_bg"]), 6, 400),
        "card surface": (rgb(P["card_bg"]), 6, 800),
        "log pane": (rgb(P["log_bg"]), 6, 300),
        "header gradient left": (rgb(P["header_left"]), 28, 60),
        "header gradient right": (rgb(P["header_right"]), 28, 60),
        "primary button gradient": (
            mix(rgb(P["primary_top"]), rgb(P["accent_strong"]), 0.5), 32, 20
        ),
    }
    counts = {name: 0 for name in targets}
    step = 3
    for y in range(0, h, step):
        for x in range(0, w, step):
            c = img.pixelColor(x, y).getRgb()[:3]
            for name, (target, tol, _) in targets.items():
                if all(abs(a - b) <= tol for a, b in zip(c, target)):
                    counts[name] += 1

    failures = []
    for name, (_target, _tol, minimum) in targets.items():
        ok = counts[name] >= minimum
        print(f"{'PASS' if ok else 'FAIL'} {name}: {counts[name]} samples (need {minimum})")
        if not ok:
            failures.append(name)

    # The whole point of this release: the page is dark, not light.
    bg = img.pixelColor(1, h // 2).getRgb()[:3]
    if max(bg) >= 60:
        failures.append(f"page background not dark: {bg}")
    print(f"PASS page corner is dark: {bg}" if max(bg) < 60 else f"FAIL page corner: {bg}")

    assert not failures, f"theme mismatches: {failures}"
    print(f"ALL PASS ({w}x{h})")


if __name__ == "__main__":
    main()
