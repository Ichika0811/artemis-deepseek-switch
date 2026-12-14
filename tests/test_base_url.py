#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for `switch.py set-base-url` (custom OpenAI-compatible gateway).

Covers: writing/replacing DEEPSEEK_BASE_URL, preserving other .env lines,
URL validation, reset to default, /chat/completions normalization, and that
`mode deepseek` never overwrites an existing custom base URL.

    python tests/test_base_url.py
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SWITCH = ROOT / "switch.py"
DEFAULT = "https://api.deepseek.com"
ENV = dict(os.environ, PYTHONIOENCODING="utf-8")


def make_target(base: Path, with_env: bool = True) -> Path:
    root = base / "target"
    (root / "artemis").mkdir(parents=True)
    (root / "artemis" / "__init__.py").write_text("", encoding="utf-8")
    (root / "third_party" / "mobile_use").mkdir(parents=True)
    if with_env:
        (root / ".env").write_text("FOO=bar\nDEEPSEEK_API_KEY=\n", encoding="utf-8")
    return root


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SWITCH), *args],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=ENV,
    )


def env_lines(root: Path) -> list[str]:
    return (root / ".env").read_text(encoding="utf-8").splitlines()


def base_lines(root: Path) -> list[str]:
    return [ln for ln in env_lines(root) if ln.startswith("DEEPSEEK_BASE_URL=")]


def set_url(root: Path, *extra: str) -> subprocess.CompletedProcess:
    return run("set-base-url", "deepseek", "--target", str(root), *extra)


def test_write_custom_url(base: Path) -> None:
    root = make_target(base)
    r = set_url(root, "--url", "https://gateway.example.com/v1/")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://gateway.example.com/v1"], base_lines(root)
    assert "FOO=bar" in env_lines(root), "other .env lines must be preserved"
    print("PASS custom base URL written (trailing slash normalized)")


def test_replace_and_reset(base: Path) -> None:
    root = make_target(base)
    assert set_url(root, "--url", "https://gw-one.example.com/v1").returncode == 0
    assert set_url(root, "--url", "https://gw-two.example.com/v1").returncode == 0
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://gw-two.example.com/v1"], base_lines(root)
    assert len(base_lines(root)) == 1, "must replace, not duplicate"
    assert set_url(root).returncode == 0, "omitting --url resets to default"
    assert base_lines(root) == [f"DEEPSEEK_BASE_URL={DEFAULT}"], base_lines(root)
    print("PASS replace in place + reset to default")


def test_chat_completions_stripped(base: Path) -> None:
    root = make_target(base)
    r = set_url(root, "--url", "https://gw.example.com/v1/chat/completions")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://gw.example.com/v1"], base_lines(root)
    assert "stripped trailing /chat/completions" in r.stdout, r.stdout
    print("PASS trailing /chat/completions stripped")


def test_invalid_urls_rejected(base: Path) -> None:
    root = make_target(base)
    before = (root / ".env").read_text(encoding="utf-8")
    for bad in ("ftp://gateway.example.com", "not-a-url", "https://exa mple.com"):
        r = set_url(root, "--url", bad)
        assert r.returncode != 0, f"{bad!r} should be rejected"
        assert (root / ".env").read_text(encoding="utf-8") == before, (
            f".env changed for invalid URL {bad!r}"
        )
    print("PASS invalid URLs rejected without touching .env")


def test_creates_missing_env(base: Path) -> None:
    root = make_target(base, with_env=False)
    r = set_url(root, "--url", "https://gw.example.com/v1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://gw.example.com/v1"], base_lines(root)
    assert any(ln.startswith("DEEPSEEK_API_KEY=") for ln in env_lines(root))
    print("PASS .env created with the custom base URL")


def test_mode_preserves_custom_url(base: Path) -> None:
    root = make_target(base)
    assert set_url(root, "--url", "https://gw.example.com/v1").returncode == 0
    r = run("mode", "--target", str(root), "deepseek")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://gw.example.com/v1"], base_lines(root)
    print("PASS mode deepseek preserves the custom base URL")


def main() -> None:
    tests = [
        test_write_custom_url,
        test_replace_and_reset,
        test_chat_completions_stripped,
        test_invalid_urls_rejected,
        test_creates_missing_env,
        test_mode_preserves_custom_url,
    ]
    for test in tests:
        with tempfile.TemporaryDirectory(prefix="artemis-base-url-test-") as td:
            test(Path(td))
    print("ALL PASS")


if __name__ == "__main__":
    main()
