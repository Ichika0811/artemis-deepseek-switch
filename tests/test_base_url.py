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
    for bad in (
        "ftp://gateway.example.com",
        "not-a-url",
        "https://exa mple.com",
        "https:/gateway.example.com/v1",
        "https://gateway.example.com:bad/v1",
        "https://gateway.example.com:99999/v1",
        "https://user:pass@gateway.example.com/v1",
        "https://gateway.example.com/v1?x=1",
        "https://gateway.example.com/v1#frag",
    ):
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


def test_bare_host_kept_as_entered(base: Path) -> None:
    # Relays differ on whether the API lives under /v1, at the root, or under
    # a custom prefix; set-base-url must not guess or rewrite the path.
    root = make_target(base)
    r = set_url(root, "--url", "https://relay.example.com")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://relay.example.com"], base_lines(root)
    assert "bare host saved as entered" in r.stdout, r.stdout
    # Official root stays exactly the official root.
    root2 = make_target(base / "official")
    r = set_url(root2, "--url", "https://api.deepseek.com")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root2) == ["DEEPSEEK_BASE_URL=https://api.deepseek.com"], base_lines(root2)
    # Explicit /v1 and custom prefixes are kept untouched too.
    for name, url in (
        ("v1", "https://gw.example.com/v1"),
        ("openai", "https://gw.example.com/openai"),
        ("api_v1", "https://gw.example.com/api/v1"),
    ):
        root_n = make_target(base / name)
        r = set_url(root_n, "--url", url)
        assert r.returncode == 0, r.stdout + r.stderr
        assert base_lines(root_n) == [f"DEEPSEEK_BASE_URL={url}"], base_lines(root_n)
    print("PASS base URL path kept as entered (bare host, /v1, custom prefix)")


def test_lenient_input_normalization(base: Path) -> None:
    # Missing scheme is filled in (https; http for loopback) and a pasted full
    # endpoint (/chat/completions or /models) is reduced to its API root.
    root = make_target(base)
    r = set_url(root, "--url", "relay.example.com/v1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://relay.example.com/v1"], base_lines(root)
    assert "added https://" in r.stdout, r.stdout
    r = set_url(root, "--url", "127.0.0.1:8000/v1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=http://127.0.0.1:8000/v1"], base_lines(root)
    r = set_url(root, "--url", "https://relay.example.com/v1/models")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://relay.example.com/v1"], base_lines(root)
    assert "stripped trailing /models" in r.stdout, r.stdout
    r = set_url(root, "--url", "https://relay.example.com/models")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://relay.example.com"], base_lines(root)
    # Pasted endpoints from other protocols are reduced to the same API root
    # (DSH's baseURL is the API root; the protocol adapter appends the path).
    r = set_url(root, "--url", "https://relay.example.com/v1/messages")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://relay.example.com/v1"], base_lines(root)
    assert "Anthropic Messages endpoint" in r.stdout, r.stdout
    r = set_url(root, "--url", "https://relay.example.com/v1/responses")
    assert r.returncode == 0, r.stdout + r.stderr
    assert base_lines(root) == ["DEEPSEEK_BASE_URL=https://relay.example.com/v1"], base_lines(root)
    assert "Responses endpoint" in r.stdout, r.stdout
    print("PASS lenient input (scheme-less, full /models endpoint) normalized without path guessing")


def test_anthropic_root_rejected_with_hint(base: Path) -> None:
    # An Anthropic Messages root (e.g. DSH / Claude Code style) is not an
    # OpenAI Chat Completions base: reject it with a helpful hint, don't save.
    root = make_target(base)
    before = (root / ".env").read_text(encoding="utf-8")
    for bad in (
        "https://api.deepseek.com/anthropic",
        "https://api.deepseek.com/anthropic/v1",
        "https://api.anthropic.com",
    ):
        r = set_url(root, "--url", bad)
        assert r.returncode != 0, f"{bad!r} should be rejected"
        out = r.stdout + r.stderr
        assert "Anthropic Messages" in out, out
        assert "OpenAI Chat Completions" in out, out
        assert (root / ".env").read_text(encoding="utf-8") == before
    print("PASS Anthropic Messages roots rejected with an OpenAI-protocol hint")


def main() -> None:
    tests = [
        test_write_custom_url,
        test_replace_and_reset,
        test_chat_completions_stripped,
        test_invalid_urls_rejected,
        test_creates_missing_env,
        test_mode_preserves_custom_url,
        test_bare_host_kept_as_entered,
        test_lenient_input_normalization,
        test_anthropic_root_rejected_with_hint,
    ]
    for test in tests:
        with tempfile.TemporaryDirectory(prefix="artemis-base-url-test-") as td:
            test(Path(td))
    print("ALL PASS")


if __name__ == "__main__":
    main()
