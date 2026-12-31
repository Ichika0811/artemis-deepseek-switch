#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Repository-level consistency checks for the patch set and docs.

Covers: GEN_FILES matches patches/*.patch one-to-one, the DB-index patch maps
to the right upstream file and contains the expected idempotent DDL, README
patch counts/coverage stay in sync, and the GUI skips unsupported PyQt6.

    python tests/test_patches.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import switch  # noqa: E402


def main() -> None:
    patch_files = sorted((ROOT / "patches").glob("*.patch"))
    patch_rels = sorted(p.name[: -len(".patch")].replace("__", "/") for p in patch_files)
    assert patch_rels == sorted(switch.GEN_FILES), (
        sorted(set(patch_rels) ^ set(switch.GEN_FILES))
    )
    assert len(patch_files) == 14, len(patch_files)
    print(f"PASS GEN_FILES matches {len(patch_files)} patch files one-to-one")

    storage_patch = ROOT / "patches" / "artemis__data_engine__storage.py.patch"
    assert storage_patch.exists(), storage_patch
    assert switch.patch_relpath(storage_patch) == "artemis/data_engine/storage.py"
    text = storage_patch.read_text(encoding="utf-8", errors="replace")
    for stmt in (
        "CREATE INDEX IF NOT EXISTS idx_traces_step_id ON traces(step_id)",
        "idx_traces_session_id",
        "ON traces(session_id)",
        "CREATE INDEX IF NOT EXISTS idx_steps_session_id ON steps(session_id)",
    ):
        assert stmt in text, stmt
    print("PASS DB index patch maps to storage.py and has the 3 idempotent indexes")

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in ("14 个补丁", "14 个文件", "data_engine/storage.py",
                   "idx_traces_step_id", "idx_steps_session_id"):
        assert needle in readme, needle
    assert "13 个补丁" not in readme and "13 个文件" not in readme
    print("PASS README patch count/coverage matches the 14-patch set")

    gui_src = (ROOT / "switch_gui.py").read_text(encoding="utf-8", errors="replace")
    assert "from PyQt6 import" not in gui_src, "PyQt6 must not be selected by the fallback"
    print("PASS switch_gui.py skips unsupported PyQt6 in its Qt binding fallback")

    print("ALL PASS")


if __name__ == "__main__":
    main()
