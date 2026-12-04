#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the double-clickable Artemis-Switch.exe (PyInstaller onefile).

Also generates the Windows file-version resource (exe Properties → Details)
from ``switch.VERSION``, so the visible version can never drift from the
packaged one.
"""

import subprocess
import sys
from pathlib import Path

import switch  # same directory; VERSION is the single source of truth

TOOL = Path(__file__).resolve().parent

DATA = [
    f"{TOOL / 'patches'}{__import__('os').pathsep}patches",
    f"{TOOL / 'templates'}{__import__('os').pathsep}templates",
    f"{TOOL / 'verify.py'}{__import__('os').pathsep}.",
    # Window/title-bar icon, loaded at runtime via sys._MEIPASS.
    f"{TOOL / 'app.ico'}{__import__('os').pathsep}.",
]


def _write_version_file() -> Path:
    """Emit the PyInstaller VSVersionInfo resource for exe file properties."""
    nums = tuple(int(x) for x in switch.VERSION.split(".")) + (0, 0, 0, 0)
    nums = nums[:4]
    path = TOOL / "build" / "version_info.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(\n"
        f"    filevers={nums},\n"
        f"    prodvers={nums},\n"
        "    mask=0x3f,\n"
        "    flags=0x0,\n"
        "    OS=0x40004,\n"
        "    fileType=0x1,\n"
        "    subtype=0x0,\n"
        "    date=(0, 0)\n"
        "  ),\n"
        "  kids=[\n"
        "    StringFileInfo([\n"
        "      StringTable(\n"
        "        u'080404B0',\n"
        "        [StringStruct(u'CompanyName', u'artemis-switch'),\n"
        "         StringStruct(u'FileDescription', u'ARTEMIS DeepSeek 切换工具'),\n"
        f"         StringStruct(u'FileVersion', u'{switch.VERSION}'),\n"
        "         StringStruct(u'InternalName', u'Artemis-Switch'),\n"
        "         StringStruct(u'OriginalFilename', u'Artemis-Switch.exe'),\n"
        "         StringStruct(u'ProductName', u'ARTEMIS DeepSeek Switch'),\n"
        f"         StringStruct(u'ProductVersion', u'{switch.VERSION}')]\n"
        "      )\n"
        "    ]),\n"
        "    VarFileInfo([VarStruct(u'Translation', [2052, 1200])])\n"
        "  ]\n"
        ")\n",
        encoding="utf-8",
    )
    return path


def main() -> None:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        "Artemis-Switch",
        "--icon",
        str(TOOL / "app.ico"),
        "--version-file",
        str(_write_version_file()),
        # One Qt binding only: PySide6 wins, the fallbacks are excluded so
        # PyInstaller does not try to bundle several Qt packages at once.
        "--exclude-module",
        "PyQt6",
        "--exclude-module",
        "PyQt5",
        *(arg for pair in (("--add-data", d) for d in DATA) for arg in pair),
        str(TOOL / "switch_gui.py"),
    ]
    print("$", " ".join(cmd))
    result = subprocess.run(cmd, cwd=TOOL)
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
