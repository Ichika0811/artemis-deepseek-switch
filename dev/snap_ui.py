#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render the GUI offscreen and save a PNG (visual baseline / regression check).

Usage:  python dev/snap_ui.py <out.png>
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtWidgets  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import switch_gui  # noqa: E402

_SETTINGS_DIR = Path(tempfile.gettempdir()) / "artemis-switch-snap-qsettings"


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else "snap_ui.png"
    # Keep test runs away from the real GUI settings (registry).
    _SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(
        QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(_SETTINGS_DIR)
    )
    app = QtWidgets.QApplication(sys.argv)
    switch_gui.apply_theme(app)
    win = switch_gui.MainWindow()
    win.show()
    app.processEvents()
    ok = win.grab().save(out)
    print("saved" if ok else "FAILED", out, "size:", win.size().width(), "x", win.size().height())


if __name__ == "__main__":
    main()
