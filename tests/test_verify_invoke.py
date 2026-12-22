#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for how `switch.py verify` launches verify.py.

The frozen exe unpacks verify.py into the PyInstaller _MEI directory, which
also holds the exe's Python-version-specific extension modules. The target
venv may be a different Python version (e.g. 3.12 vs the exe's 3.13), so the
child interpreter must run with -P (safe path) to avoid importing _MEI's
mismatched .pyd files.

    python tests/test_verify_invoke.py
"""
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import switch  # noqa: E402


def test_safe_path_flag_present() -> None:
    captured: dict = {}

    class FakeProc:
        def __init__(self, cmd, **kwargs):
            captured["cmd"] = list(cmd)
            captured["kwargs"] = kwargs
            self.stdout = io.StringIO("fake verify output\n")
            self.returncode = 0

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            pass

    old_popen = switch.subprocess.Popen
    switch.subprocess.Popen = FakeProc
    try:
        with tempfile.TemporaryDirectory(prefix="artemis-verify-invoke-") as td:
            root = Path(td)
            (root / "artemis").mkdir()
            (root / "artemis" / "__init__.py").write_bytes(b"")
            (root / "third_party" / "mobile_use").mkdir(parents=True)
            args = type(
                "A", (), {"target": str(root), "python": sys.executable, "no_live": True}
            )()
            code = None
            try:
                switch.cmd_verify(args)
            except SystemExit as exc:
                code = exc.code
            assert code == 0, code
    finally:
        switch.subprocess.Popen = old_popen

    cmd = captured["cmd"]
    assert cmd[0] == sys.executable, cmd
    assert cmd[1] == "-P", f"verify must run the target python with -P: {cmd}"
    assert cmd[2].endswith("verify.py"), cmd
    assert cmd[3:] == ["--target", cmd[3 + 1], "--no-live"], cmd
    print("PASS verify launches target python with -P (safe path) before verify.py")


def test_python_dash_p_ignores_script_dir() -> None:
    # Demonstrate the exact failure mode: a script running from a directory
    # that contains a same-named module shadows the stdlib without -P, while
    # -P keeps the stdlib import working.
    with tempfile.TemporaryDirectory(prefix="artemis-safe-path-") as td:
        d = Path(td)
        (d / "socket.py").write_text("raise RuntimeError('shadowed socket')\n", encoding="utf-8")
        (d / "probe.py").write_text("import socket\nprint('ok')\n", encoding="utf-8")
        bad = subprocess.run(
            [sys.executable, str(d / "probe.py")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        assert bad.returncode != 0 and "shadowed socket" in (bad.stdout + bad.stderr), (bad.stdout, bad.stderr)
        good = subprocess.run(
            [sys.executable, "-P", str(d / "probe.py")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        assert good.returncode == 0 and "ok" in good.stdout, (good.stdout, good.stderr)
    print("PASS -P prevents script-directory module shadowing (stdlib import works)")


def main() -> None:
    test_safe_path_flag_present()
    test_python_dash_p_ignores_script_dir()
    print("ALL PASS")


if __name__ == "__main__":
    main()
