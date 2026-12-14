#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Layout + pixel regression checks for the redesigned GUI (offscreen).

Asserts the ③-card right alignment, the stretch gap between the checkbox and
the right-aligned buttons, and samples key colors from the rendered window.

    python tests/test_layout.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

import switch_gui  # noqa: E402

_SETTINGS_DIR = Path(tempfile.gettempdir()) / "artemis-switch-test-layout-qsettings"
_ARTIFACTS = Path(tempfile.gettempdir()) / "artemis-switch-test-artifacts"


def main() -> None:
    # Neutral isolated settings: no target (badge "未适配"), migration done.
    _SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    _ARTIFACTS.mkdir(parents=True, exist_ok=True)
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(
        QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(_SETTINGS_DIR)
    )
    seed = QtCore.QSettings(
        QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, "artemis-switch", "gui"
    )
    seed.setValue("_migrated", "1")
    seed.setValue("target_path", "")
    seed.remove("geometry")
    seed.sync()
    app = QtWidgets.QApplication(sys.argv)
    switch_gui.apply_theme(app)
    win = switch_gui.MainWindow()
    win.show()
    app.processEvents()
    win.grab().save(str(_ARTIFACTS / "ui_after.png"))

    # --- window icon + version ---
    assert not win.windowIcon().isNull(), "window icon must be set (title bar top-left)"
    assert switch_gui.switch.VERSION in win.windowTitle(), win.windowTitle()
    print(f"PASS window icon + version in title ({win.windowTitle()})")

    # --- deployment is a separate, always-available action ---
    assert win.deploy_btn.text().startswith("部署"), win.deploy_btn.text()
    assert win.deploy_btn.isEnabled()
    win._set_busy(True)
    assert not win.deploy_btn.isEnabled(), "deploy must be disabled while busy"
    win._set_busy(False)
    assert win.deploy_btn.isEnabled()
    # A successful deploy adopts the new directory as the target (so the
    # separate 「一键适配」 button acts on it immediately).
    deployed = str((Path("scratch") / "qsettings").resolve())
    win._done(0, None, then_set_target=deployed)
    assert win.target_edit.text() == deployed, win.target_edit.text()
    print("PASS deploy button present + busy wiring + target adoption")

    # --- custom DeepSeek base URL field ---
    assert win.base_edit.text() == switch_gui.switch.DEFAULT_DEEPSEEK_BASE_URL, \
        win.base_edit.text()
    assert win.base_save.isEnabled()
    win._set_busy(True)
    assert not win.base_save.isEnabled(), "base URL save must be disabled while busy"
    win._set_busy(False)
    assert win.base_save.isEnabled()
    print("PASS base URL field + busy-state wiring")

    # --- ③-card alignment: checkbox left, status/revert right-aligned ---
    gap = win.status_btn.x() - (win.live_check.x() + win.live_check.width())
    assert gap > 40, f"stretch gap too small: {gap}px"
    assert win.status_btn.x() < win.revert_btn.x(), "status must sit left of revert"
    # revert right edge vs card inner right edge (same coordinate space:
    # both relative to card2, the parent of the buttons).
    card2 = win.status_btn.parentWidget()
    inner_right = card2.width() - 1  # inside the 1px border
    off = inner_right - win.revert_btn.geometry().right()
    assert off <= 18, f"revert not right-aligned: off by {off}px"
    print(f"PASS ③-card layout (gap {gap}px, revert right offset {off}px)")

    # --- pixel samples (window-local coordinates, interior points) ---
    # Targets come from switch_gui.PALETTE, the single source of truth for
    # the stylesheet, so the tests cannot drift from the real theme.
    img = win.grab().toImage()
    P = switch_gui.PALETTE

    def rgb(hex_color: str) -> tuple[int, int, int]:
        h = hex_color.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

    def color_at(x: int, y: int):
        return img.pixelColor(x, y).getRgb()[:3]

    def near(c, target, tol=14):
        return all(abs(a - b) <= tol for a, b in zip(c, target))

    def mix(c1, c2, t: float) -> tuple[int, int, int]:
        return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))

    def pt(w: QtWidgets.QWidget, dx: int, dy: int) -> tuple[int, int]:
        """Child-relative point mapped into window coordinates."""
        p = w.mapTo(win, QtCore.QPoint(dx, dy))
        return p.x(), p.y()

    # Dark theme sanity: the page must be genuinely dark, not a tinted light.
    page = rgb(P["page_bg"])
    assert max(page) < 60, f"palette page_bg not dark: {page}"
    assert sum(page) / 3 < 40, f"palette page_bg too luminous: {page}"

    # page background — sample the left margin strip, which stays clear of
    # the card drop shadows (shadows reach ~x=3, margin is 14px).
    assert near(color_at(1, win.height() // 2), page, 10), color_at(1, win.height() // 2)
    # header gradient: left and right stops
    header = win.findChild(QtWidgets.QFrame, "header")
    assert near(color_at(*pt(header, 12, header.height() // 2)), rgb(P["header_left"]), 18), \
        color_at(*pt(header, 12, header.height() // 2))
    assert near(color_at(*pt(header, header.width() - 12, header.height() // 2)),
                rgb(P["header_right"]), 18), \
        color_at(*pt(header, header.width() - 12, header.height() // 2))
    # badge (未适配) — sample its left padding zone
    b = win.badge
    assert near(color_at(*pt(b, 6, b.height() // 2)), rgb(P["badge_none"])), \
        color_at(*pt(b, 6, b.height() // 2))
    # primary button — vertical gradient, sample its left padding zone at
    # mid-height (the gradient's midpoint).
    pb = win.adapt_btn
    mid = mix(rgb(P["primary_top"]), rgb(P["accent_strong"]), 0.5)
    assert near(color_at(*pt(pb, 6, pb.height() // 2)), mid, 25), \
        (color_at(*pt(pb, 6, pb.height() // 2)), mid)
    # checked checkbox indicator (accent) — indicator is the 16px square at left
    lc = win.live_check
    c = color_at(*pt(lc, 8, lc.height() // 2))
    assert c[2] > 180 and c[0] < 110, f"checkbox indicator not blue: {c}"
    # log pane (darkest surface)
    lg = win.log
    assert near(color_at(*pt(lg, lg.width() // 2, int(lg.height() * 0.85))),
                rgb(P["log_bg"]), 10), \
        color_at(*pt(lg, lg.width() // 2, int(lg.height() * 0.85)))
    print("PASS pixel samples (dark page / header gradient / badge / primary / checkbox / log pane)")


if __name__ == "__main__":
    main()
