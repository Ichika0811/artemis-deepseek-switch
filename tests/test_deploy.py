#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for `switch.py deploy` (clone + uv sync) using local git fixtures.

Covers: clone into a new/empty directory, refusal of non-empty and already
ARTEMIS directories (without touching user files), the "cannot connect"
preflight error, and a real `uv sync` on a dependency-free fixture.

    python tests/test_deploy.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SWITCH = ROOT / "switch.py"
ENV = dict(os.environ, PYTHONIOENCODING="utf-8")


def sh(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    r = subprocess.run(
        cmd, cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=ENV,
    )
    assert r.returncode == 0, (cmd, r.stdout, r.stderr)
    return r


def make_fixture(base: Path) -> Path:
    """A minimal repo that looks like an ARTEMIS source tree."""
    repo = base / "upstream"
    (repo / "artemis").mkdir(parents=True)
    (repo / "artemis" / "__init__.py").write_text(
        "__version__ = 'fixture'\n", encoding="utf-8"
    )
    (repo / "third_party" / "mobile_use").mkdir(parents=True)
    (repo / "third_party" / "mobile_use" / "__init__.py").write_text(
        "", encoding="utf-8"
    )
    (repo / "README.md").write_text("# fixture\n", encoding="utf-8")
    # No dependencies: uv sync completes offline, so the test stays hermetic.
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "fixture-artemis"\nversion = "0.1.0"\n'
        'requires-python = ">=3.12"\ndependencies = []\n',
        encoding="utf-8",
    )
    sh(["git", "init", "-q", "-b", "main"], repo)
    sh(["git", "add", "."], repo)
    sh(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.com",
         "commit", "-qm", "fixture"],
        repo,
    )
    return repo


def deploy(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SWITCH), "deploy", *args],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=ENV,
    )


def output(r: subprocess.CompletedProcess) -> str:
    return r.stdout + r.stderr


def test_clone_into_new_dir(base: Path) -> None:
    repo = make_fixture(base)
    # Nested path whose parent does not exist yet: deploy must create it.
    dest = base / "nested" / "deployed"
    r = deploy("--target", str(dest), "--repo", str(repo), "--no-sync")
    assert r.returncode == 0, output(r)
    assert (dest / "artemis" / "__init__.py").exists(), "clone missing artemis package"
    assert (dest / ".git").exists(), "clone is not a git repository"
    assert "已检出" in r.stdout, r.stdout
    print("PASS deploy clones into a new directory")


def test_clone_into_empty_existing_dir(base: Path) -> None:
    repo = make_fixture(base)
    dest = base / "empty-dest"
    dest.mkdir()
    r = deploy("--target", str(dest), "--repo", str(repo), "--no-sync")
    assert r.returncode == 0, output(r)
    assert (dest / "artemis" / "__init__.py").exists()
    print("PASS deploy clones into an existing empty directory")


def test_refuse_non_empty_dir(base: Path) -> None:
    repo = make_fixture(base)
    dest = base / "occupied"
    dest.mkdir()
    keep = dest / "keep.txt"
    keep.write_text("do not touch", encoding="utf-8")
    r = deploy("--target", str(dest), "--repo", str(repo), "--no-sync")
    assert r.returncode == 1, output(r)
    assert "不是空目录" in output(r), output(r)
    assert keep.read_text(encoding="utf-8") == "do not touch", "user file was touched"
    print("PASS deploy refuses a non-empty directory and leaves it untouched")


def test_refuse_existing_artemis(base: Path) -> None:
    repo = make_fixture(base)
    dest = base / "existing"
    (dest / "artemis").mkdir(parents=True)
    (dest / "artemis" / "__init__.py").write_text("", encoding="utf-8")
    (dest / "third_party" / "mobile_use").mkdir(parents=True)
    r = deploy("--target", str(dest), "--repo", str(repo), "--no-sync")
    assert r.returncode == 1, output(r)
    assert "已经是一份 ARTEMIS 部署" in output(r), output(r)
    print("PASS deploy refuses an already-ARTEMIS directory")


def test_cannot_connect(base: Path) -> None:
    dest = base / "unreachable"
    # Port 9 (discard) on localhost: connection refused immediately, no network.
    r = deploy("--target", str(dest), "--repo", "http://127.0.0.1:9/artemis.git",
               "--no-sync")
    assert r.returncode == 1, output(r)
    assert "无法连接" in output(r), output(r)
    assert not dest.exists(), "nothing should be created when the preflight fails"
    print("PASS unreachable upstream reported as 无法连接 (no target created)")


def test_real_uv_sync(base: Path) -> None:
    if not shutil.which("uv"):
        print("SKIP uv sync (uv not installed)")
        return
    repo = make_fixture(base)
    dest = base / "deployed-sync"
    r = deploy("--target", str(dest), "--repo", str(repo))
    assert r.returncode == 0, output(r)
    assert (dest / ".venv").exists(), "uv sync did not create .venv"
    assert "部署完成" in r.stdout, r.stdout
    print("PASS deploy runs uv sync (dependency-free fixture, offline)")


def main() -> None:
    tests = [
        test_clone_into_new_dir,
        test_clone_into_empty_existing_dir,
        test_refuse_non_empty_dir,
        test_refuse_existing_artemis,
        test_cannot_connect,
        test_real_uv_sync,
    ]
    for test in tests:
        with tempfile.TemporaryDirectory(prefix="artemis-deploy-test-") as td:
            test(Path(td))
    print("ALL PASS")


if __name__ == "__main__":
    main()
