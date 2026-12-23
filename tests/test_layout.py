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

    # --- Windows taskbar identity (AppUserModelID) ---
    if sys.platform == "win32":
        switch_gui._set_windows_app_user_model_id()
        import ctypes
        app_id = ctypes.c_wchar_p()
        ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(
            ctypes.byref(app_id)
        )
        assert app_id.value == switch_gui.APP_USER_MODEL_ID, app_id.value
        print("PASS Windows AppUserModelID set (taskbar identity)")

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

    # --- DEEPSEEK_MODEL row: visible current model + manual entry/save ---
    assert win.model_edit.text() == switch_gui.switch.DEFAULT_DEEPSEEK_MODEL, \
        win.model_edit.text()
    assert win.model_save.isEnabled()
    win._set_busy(True)
    assert not win.model_save.isEnabled(), "model save must be disabled while busy"
    win._set_busy(False)
    with tempfile.TemporaryDirectory(prefix="artemis-model-row-") as td:
        win.target_edit.setText(td)
        calls: list[list[str]] = []
        orig_spawn = win._spawn
        win._spawn = lambda argv, **kw: calls.append(list(argv))
        try:
            win.model_edit.setText("deepseek-v4-pro")
            win._save_model()
            assert calls[-1][:3] == ["set-model", "deepseek", "--target"], calls[-1]
            assert calls[-1][-2:] == ["--model", "deepseek-v4-pro"], calls[-1]
            win.model_edit.setText(switch_gui.switch.DEFAULT_DEEPSEEK_MODEL)
            win._save_model()
            assert "--model" not in calls[-1], calls[-1]  # default -> reset mode
        finally:
            win._spawn = orig_spawn
        win.target_edit.setText("")
    print("PASS DEEPSEEK_MODEL row: default shown, manual value saved, default resets")

    # --- base URL save: shared normalization, default reset omits --url ---
    with tempfile.TemporaryDirectory(prefix="artemis-base-row-") as td:
        win.target_edit.setText(td)
        calls: list[list[str]] = []
        orig_spawn = win._spawn
        win._spawn = lambda argv, **kw: calls.append(list(argv))
        try:
            win.base_edit.setText("relay.example.com/v1/models")
            win._save_base_url()
            assert calls[-1][:3] == ["set-base-url", "deepseek", "--target"], calls[-1]
            assert calls[-1][-2:] == ["--url", "https://relay.example.com/v1"], calls[-1]
            assert "stripped trailing /models" in win.log.toPlainText()
            calls.clear()
            win.base_edit.setText(switch_gui.switch.DEFAULT_DEEPSEEK_BASE_URL)
            win._save_base_url()
            assert "--url" not in calls[-1], calls[-1]
        finally:
            win._spawn = orig_spawn
            win.base_edit.setText(switch_gui.switch.DEFAULT_DEEPSEEK_BASE_URL)
            win.target_edit.setText("")
    print("PASS base URL save: normalization, notes in log, default omits --url")

    # --- protocol selector: default sync + set-protocol wiring ---
    assert win.protocol_combo.currentData() == switch_gui.switch.DEFAULT_API_PROTOCOL
    with tempfile.TemporaryDirectory(prefix="artemis-proto-row-") as td:
        win.target_edit.setText(td)
        calls: list[list[str]] = []
        orig_spawn = win._spawn
        win._spawn = lambda argv, **kw: calls.append(list(argv))
        try:
            win.protocol_combo.setCurrentIndex(
                win.protocol_combo.findData("anthropic-messages")
            )
            assert win.base_edit.text() == "https://api.deepseek.com/anthropic", \
                win.base_edit.text()
            win._save_protocol()
            assert calls[-1][:4] == [
                "set-protocol", "deepseek", "anthropic-messages", "--target"
            ], calls[-1]
        finally:
            win._spawn = orig_spawn
            win.protocol_combo.setCurrentIndex(
                win.protocol_combo.findData(switch_gui.switch.DEFAULT_API_PROTOCOL)
            )
            win.target_edit.setText("")
    print("PASS protocol selector: official default sync + set-protocol wiring")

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
    assert near(c, rgb(P["accent"]), 20), f"checkbox indicator not accent: {c}"
    # log pane (darkest surface)
    lg = win.log
    assert near(color_at(*pt(lg, lg.width() // 2, int(lg.height() * 0.85))),
                rgb(P["log_bg"]), 10), \
        color_at(*pt(lg, lg.width() // 2, int(lg.height() * 0.85)))
    print("PASS pixel samples (dark page / header gradient / badge / primary / checkbox / log pane)")

    # --- gateway model discovery: button + busy + dialog → set-model ---
    assert win.fetch_models_btn.text() == "获取模型", win.fetch_models_btn.text()
    assert win.fetch_models_btn.isEnabled()
    win._set_busy(True)
    assert not win.fetch_models_btn.isEnabled(), "fetch button must be disabled while busy"
    win._set_busy(False)
    assert win.fetch_models_btn.isEnabled()
    with tempfile.TemporaryDirectory(prefix="artemis-model-gui-") as td:
        win.target_edit.setText(td)
        spawned: list[list[str]] = []
        orig_spawn, orig_choose = win._spawn, win._choose_model
        win._spawn = lambda argv, **kw: spawned.append(list(argv))
        win._choose_model = lambda models, rec: rec
        try:
            win._models_fetched(["DeepSeek-V4.1-Flash", "deepseek-v4-pro"], "")
        finally:
            win._spawn, win._choose_model = orig_spawn, orig_choose
        assert spawned and spawned[0][:2] == ["set-model", "deepseek"], spawned
        assert "DeepSeek-V4.1-Flash" in spawned[0], spawned
        assert "--model" in spawned[0], spawned
        assert "推荐模型（已默认选中）：DeepSeek-V4.1-Flash" in win.log.toPlainText()
        win.target_edit.setText("")
    print("PASS model fetch button + busy state + dropdown → set-model wiring")

    # --- New API connection JSON pasted into the key box → import-connection ---
    with tempfile.TemporaryDirectory(prefix="artemis-conn-gui-") as td:
        win.target_edit.setText(td)
        calls: list[tuple[list[str], dict]] = []
        orig_spawn = win._spawn
        win._spawn = lambda argv, **kw: calls.append((list(argv), kw))
        edit = win.key_edit_deepseek
        payload = (
            '{"_type":"newapi_channel_conn","key":"dummy-secret-123",'
            '"url":"https://relay.example.com"}'
        )
        edit.setText(payload)
        try:
            win._save_key("deepseek", edit)
        finally:
            win._spawn = orig_spawn
        assert calls and calls[0][0][0] == "import-connection", calls
        assert calls[0][1].get("stdin_text") == payload, calls
        assert edit.text() == "", "key input must be cleared after save"
        assert "dummy-secret-123" not in win.log.toPlainText()
        win.target_edit.setText("")
    print("PASS New API connection JSON paste → import-connection wiring")

    # --- plain key still routes to set-key (not import-connection) ---
    with tempfile.TemporaryDirectory(prefix="artemis-key-gui-") as td:
        win.target_edit.setText(td)
        calls: list[tuple[list[str], dict]] = []
        orig_spawn = win._spawn
        win._spawn = lambda argv, **kw: calls.append((list(argv), kw))
        edit = win.key_edit_deepseek
        edit.setText("dummy-normal-123")
        try:
            win._save_key("deepseek", edit)
        finally:
            win._spawn = orig_spawn
        assert calls and calls[0][0][0] == "set-key", calls
        assert calls[0][0][2:] == ["--target", td], calls
        assert calls[0][1].get("stdin_text") == "dummy-normal-123", calls
        assert edit.text() == ""
        win.target_edit.setText("")
    print("PASS plain key routes to set-key with the right target")


if __name__ == "__main__":
    main()
