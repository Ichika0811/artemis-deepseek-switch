#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for `switch.py apply` refreshing already-patched files.

A target that was adapted with an older patch set must pick up updated
patches when `apply` runs again: the existing patched file is kept under
`.artemis-switch/refresh-backup/`, the pristine backup is restored and the
new patch is applied. If the new patch fails, the file is rolled back.

    python tests/test_apply_refresh.py
"""
import contextlib
import difflib
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import switch  # noqa: E402

BASE_TEXT = "hello\nbase\n"
V1_TEXT = "hello\npatched-v1\n"
V2_TEXT = "hello\npatched-v2\n"


def make_patch(old: str, new: str, rel: str = "hello.txt") -> str:
    return "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
        )
    )


def make_target(base: Path) -> Path:
    root = base / "target"
    (root / "artemis").mkdir(parents=True)
    (root / "artemis" / "__init__.py").write_bytes(b"")
    (root / "third_party" / "mobile_use").mkdir(parents=True)
    (root / "hello.txt").write_bytes(BASE_TEXT.encode())
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=True)
    return root


def run_apply(root: Path, patch_dir: Path) -> tuple[int, str]:
    old_patch_dir = switch.PATCH_DIR
    switch.PATCH_DIR = patch_dir
    buf = io.StringIO()
    code = 0
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            switch.cmd_apply(type("A", (), {"target": str(root)})())
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    finally:
        switch.PATCH_DIR = old_patch_dir
    return code, buf.getvalue()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="artemis-apply-refresh-") as td:
        base = Path(td)
        root = make_target(base)
        patch_dir = base / "patches"
        patch_dir.mkdir()
        patch_file = patch_dir / "hello.txt.patch"

        # 1. First apply: pristine file backed up, v1 applied.
        patch_file.write_bytes(make_patch(BASE_TEXT, V1_TEXT).encode())
        code, out = run_apply(root, patch_dir)
        assert code == 0, out
        assert (root / "hello.txt").read_text(encoding="utf-8") == V1_TEXT, out
        bak = root / ".artemis-switch" / "backup" / "hello.txt"
        assert bak.read_text(encoding="utf-8") == BASE_TEXT
        assert "1 applied, 0 refreshed, 0 skipped" in out, out
        print("PASS first apply backs up pristine file and patches it")

        # 2. Same patch again: skipped as already patched.
        code, out = run_apply(root, patch_dir)
        assert code == 0, out
        assert "0 applied, 0 refreshed, 1 skipped" in out, out
        assert (root / "hello.txt").read_text(encoding="utf-8") == V1_TEXT
        print("PASS unchanged patch is skipped (reverse-apply check)")

        # 3. Patch updated: old patched file saved, pristine restored, v2 applied.
        patch_file.write_bytes(make_patch(BASE_TEXT, V2_TEXT).encode())
        code, out = run_apply(root, patch_dir)
        assert code == 0, out
        assert (root / "hello.txt").read_text(encoding="utf-8") == V2_TEXT, out
        saved = root / ".artemis-switch" / "refresh-backup" / "hello.txt"
        assert saved.read_text(encoding="utf-8") == V1_TEXT, saved.read_text(encoding="utf-8")
        assert bak.read_text(encoding="utf-8") == BASE_TEXT, "pristine backup must stay pristine"
        assert "0 applied, 1 refreshed, 0 skipped" in out, out
        print("PASS updated patch refreshes already-patched file + keeps old copy")

        # 4. Broken update: fails without corrupting the current file.
        broken = make_patch("totally\ndifferent\n", "nothing\n")
        patch_file.write_bytes(broken.encode())
        code, out = run_apply(root, patch_dir)
        assert code == 1, out
        assert (root / "hello.txt").read_text(encoding="utf-8") == V2_TEXT, out
        assert "refresh:" in out and "FAILED" in out, out
        print("PASS failed refresh rolls back to the previous patched file")

    print("ALL PASS")


if __name__ == "__main__":
    main()
