#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for DeepSeek model discovery (fetch-models / set-model).

Covers: model recommendation heuristics, rewriting both config files while
preserving presets/comments, persistence across mode switches, reset paths,
and live discovery against a local mock OpenAI-compatible gateway
(`GET <base>/models` exactly as configured, explicit --model, auth errors,
wrong-URL hints).

    python tests/test_models.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from urllib.parse import quote
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SWITCH = ROOT / "switch.py"
TEMPLATES = ROOT / "templates"
ENV = dict(os.environ, PYTHONIOENCODING="utf-8")
DEFAULT_MODEL = "deepseek-flash"
CHOSEN_MODEL = "DeepSeek-V4.1-Flash"
GATEWAY_MODELS = [
    "codex-auto-review",
    "DeepSeek-V4.1-Flash",
    "deepseek-v4-flash",
    "deepseek-v4-pro",
    "glm-5.2",
    "GLM-5.3-Flash",
    "gpt-6.1-sol",
]

sys.path.insert(0, str(ROOT))
import switch as switch_mod  # noqa: E402


def make_target(
    base: Path, base_url: str = "https://api.deepseek.com", key: str = "dummy-test",
    protocol: str = "",
) -> Path:
    root = base / "target"
    (root / "artemis").mkdir(parents=True)
    (root / "artemis" / "__init__.py").write_text("", encoding="utf-8")
    (root / "third_party" / "mobile_use").mkdir(parents=True)
    (root / "config").mkdir()
    (root / "artemis" / "resources" / "config").mkdir(parents=True)
    shutil.copy(
        TEMPLATES / "config.native.jsonc", root / "config" / "artemis.jsonc"
    )
    shutil.copy(
        TEMPLATES / "config.native.resources.jsonc",
        root / "artemis" / "resources" / "config" / "artemis.jsonc",
    )
    env_text = f"FOO=bar\nDEEPSEEK_API_KEY={key}\nDEEPSEEK_BASE_URL={base_url}\n"
    if protocol:
        env_text += f"DEEPSEEK_API_PROTOCOL={protocol}\n"
    (root / ".env").write_text(env_text, encoding="utf-8")
    return root


def run(*args: str, input_text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SWITCH), *args],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=ENV,
        input=input_text,
    )


def config_paths(root: Path) -> list[Path]:
    return [
        root / "config" / "artemis.jsonc",
        root / "artemis" / "resources" / "config" / "artemis.jsonc",
    ]


def model_counts(root: Path, model: str) -> list[int]:
    token = f'"model": "{model}"'
    return [p.read_text(encoding="utf-8").count(token) for p in config_paths(root)]


def state_model_path(root: Path) -> Path:
    return root / ".artemis-switch" / "deepseek-model.txt"


def env_lines(root: Path) -> list[str]:
    return (root / ".env").read_text(encoding="utf-8").splitlines()


class MockGateway:
    """Tiny OpenAI-compatible /models endpoint on 127.0.0.1."""

    def __init__(
        self,
        models: list[str],
        path: str = "/v1/models",
        expected_key: str = "dummy-test",
        html_paths: tuple[str, ...] = (),
        echo_auth: bool = False,
        entries: list | None = None,
        raw_payload: dict | None = None,
        redirect_echo_auth: bool = False,
        auth_mode: str = "bearer",
    ) -> None:
        self.models = models
        self.path = path
        self.expected_key = expected_key
        self.html_paths = tuple(html_paths)
        self.echo_auth = echo_auth
        self.raw_payload = raw_payload
        self.redirect_echo_auth = redirect_echo_auth
        self.auth_mode = auth_mode
        self.requests: list[tuple[str, str]] = []
        state = self
        data_entries = entries if entries is not None else [
            {"id": m, "object": "model"} for m in models
        ]

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                if state.auth_mode == "x-api-key":
                    auth = self.headers.get("x-api-key", "")
                    approved = (
                        auth == state.expected_key
                        and self.headers.get("anthropic-version") == "2023-06-01"
                    )
                else:
                    auth = self.headers.get("Authorization", "")
                    approved = auth == f"Bearer {state.expected_key}"
                state.requests.append((self.path, auth))
                req_path = self.path.split("?", 1)[0]
                if state.redirect_echo_auth:
                    location = "https://evil.example/steal?k=" + quote(auth, safe="")
                    self.send_response(302)
                    self.send_header("Location", location)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                content_type = "application/json"
                if req_path in state.html_paths:
                    code = 200
                    raw = b"<!doctype html><html><head><title>site</title></head><body>home</body></html>"
                    content_type = "text/html"
                elif req_path != state.path:
                    code, body = 404, {"error": {"message": "not found"}}
                    raw = json.dumps(body).encode("utf-8")
                elif not approved:
                    msg = f"invalid api key ({auth})" if state.echo_auth else "invalid api key"
                    code, body = 401, {"error": {"message": msg}}
                    raw = json.dumps(body).encode("utf-8")
                else:
                    code = 200
                    body = state.raw_payload if state.raw_payload is not None else {
                        "object": "list", "data": data_entries
                    }
                    raw = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *_args) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@contextmanager
def gateway(models: list[str], **kwargs):
    gw = MockGateway(models, **kwargs)
    try:
        yield gw
    finally:
        gw.stop()


def test_recommend_heuristic() -> None:
    rec = switch_mod.recommend_deepseek_model
    assert rec(GATEWAY_MODELS) == CHOSEN_MODEL
    assert rec(["deepseek-v4-pro", "deepseek-v4-flash"]) == "deepseek-v4-flash"
    assert rec(["deepseek-reasoner", "deepseek-chat"]) == "deepseek-chat"
    assert rec(["deepseek-flash", CHOSEN_MODEL]) == "deepseek-flash"
    assert rec(["glm-5.2", "gpt-6.1-sol"]) is None
    pick = switch_mod.recommend_model
    assert pick(["claude-opus-4-1", "claude-sonnet-4-5"], "anthropic-messages") == "claude-sonnet-4-5"
    assert pick(["gpt-6.1-sol"], "anthropic-messages") is None
    assert pick(GATEWAY_MODELS, "openai-completions") == CHOSEN_MODEL
    assert pick(GATEWAY_MODELS, "openai-responses") == CHOSEN_MODEL
    print("PASS recommendation heuristic (protocol-aware: deepseek / claude)")


def test_protocol_base_url_conventions() -> None:
    prep = switch_mod._prepare_base_url
    # anthropic-messages: base is the API root WITHOUT /v1.
    assert prep("https://relay.example.com", "anthropic-messages")[0] == "https://relay.example.com"
    value, notes = prep("https://relay.example.com/v1", "anthropic-messages")
    assert value == "https://relay.example.com"
    assert any("removed trailing /v1" in n for n in notes), notes
    assert prep("https://relay.example.com/v1/messages", "anthropic-messages")[0] == "https://relay.example.com"
    assert prep("https://api.anthropic.com/v1", "anthropic-messages")[0] == "https://api.anthropic.com"
    assert prep("", "anthropic-messages")[0] == "https://api.deepseek.com/anthropic"
    assert prep(
        "https://api.deepseek.com/anthropic/v1/messages", "anthropic-messages"
    )[0] == "https://api.deepseek.com/anthropic"
    # OpenAI protocols keep the version prefix and reject Anthropic roots.
    assert prep("https://relay.example.com/v1", "openai-responses")[0] == "https://relay.example.com/v1"
    for proto in ("openai-completions", "openai-responses"):
        try:
            prep("https://api.anthropic.com", proto)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{proto} should reject api.anthropic.com")
    # Model listing URL strategy per protocol.
    listing = switch_mod._model_listing_url
    assert listing("https://relay.example.com/v1", "openai-completions") == "https://relay.example.com/v1/models"
    assert listing("https://relay.example.com/v1", "openai-responses") == "https://relay.example.com/v1/models"
    assert listing("https://relay.example.com", "anthropic-messages") == "https://relay.example.com/v1/models?limit=1000"
    assert listing("https://relay.example.com/v1", "anthropic-messages") == "https://relay.example.com/v1/models?limit=1000"
    assert switch_mod._is_official_deepseek_anthropic("https://api.deepseek.com/anthropic")
    assert not switch_mod._is_official_deepseek_anthropic("https://api.deepseek.com")
    assert not switch_mod._is_official_deepseek_anthropic("https://relay.example.com/anthropic")
    assert not switch_mod._is_official_deepseek_anthropic("https://api.deepseek.com/anthropic/v1/messages")
    assert not switch_mod._is_official_deepseek_anthropic("https://[::1/anthropic")
    print("PASS per-protocol base URL and model listing conventions (DSH-style)")


def test_fetch_models_anthropic_protocol(base: Path) -> None:
    models = ["gpt-6.1-sol", "claude-opus-4-1", "claude-sonnet-4-5"]
    with gateway(
        models, path="/v1/models", expected_key="dummy-claude", auth_mode="x-api-key"
    ) as gw:
        root = make_target(
            base, base_url=gw.base, key="dummy-claude", protocol="anthropic-messages"
        )
        run("mode", "--target", str(root), "deepseek")
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode == 0, r.stdout + r.stderr
        out = r.stdout + r.stderr
        assert "Auto-selected model: claude-sonnet-4-5" in out, out
        assert state_model_path(root).read_text(encoding="utf-8").strip() == "claude-sonnet-4-5"
        assert [p for p, _a in gw.requests] == ["/v1/models?limit=1000"], gw.requests
        assert all(a == "dummy-claude" for _p, a in gw.requests), gw.requests
    print("PASS anthropic-messages fetch uses x-api-key + /v1/models and picks a Claude model")


def test_set_protocol_switches_base_url_convention(base: Path) -> None:
    root = make_target(base, base_url="https://api.deepseek.com", key="dummy-test")
    r = run("set-protocol", "deepseek", "anthropic-messages", "--target", str(root))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DEEPSEEK_API_PROTOCOL=anthropic-messages" in env_lines(root)
    assert "DEEPSEEK_BASE_URL=https://api.deepseek.com/anthropic" in env_lines(root)
    r = run("set-protocol", "deepseek", "openai-completions", "--target", str(root))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DEEPSEEK_BASE_URL=https://api.deepseek.com" in env_lines(root)
    assert run(
        "set-base-url", "deepseek", "--target", str(root),
        "--url", "https://relay.example.com/v1",
    ).returncode == 0
    r = run("set-protocol", "deepseek", "anthropic-messages", "--target", str(root))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DEEPSEEK_BASE_URL=https://relay.example.com" in env_lines(root)
    assert "removed trailing /v1" in r.stdout, r.stdout
    root2 = make_target(base / "combo", base_url="https://api.deepseek.com", key="dummy-test")
    r = run(
        "set-base-url", "deepseek", "--target", str(root2),
        "--protocol", "anthropic-messages",
        "--url", "https://relay.example.com/v1/messages",
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DEEPSEEK_API_PROTOCOL=anthropic-messages" in env_lines(root2)
    assert "DEEPSEEK_BASE_URL=https://relay.example.com" in env_lines(root2)
    # Official OpenAI base in /v1 form switches to the Anthropic root, not bare host.
    root3 = make_target(
        base / "v1form", base_url="https://api.deepseek.com/v1", key="dummy-test"
    )
    r = run("set-protocol", "deepseek", "anthropic-messages", "--target", str(root3))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DEEPSEEK_BASE_URL=https://api.deepseek.com/anthropic" in env_lines(root3)
    print("PASS set-protocol / set-base-url --protocol apply per-protocol conventions")


def test_import_connection_anthropic_protocol(base: Path) -> None:
    root = make_target(
        base, key="dummy-old", protocol="anthropic-messages",
        base_url="https://api.deepseek.com/anthropic",
    )
    payload = json.dumps({
        "_type": "newapi_channel_conn",
        "key": "dummy-claude",
        "url": "https://relay.example.com",
    })
    r = run("import-connection", "--target", str(root), input_text=payload + "\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DEEPSEEK_BASE_URL=https://relay.example.com" in env_lines(root)
    assert "DEEPSEEK_API_PROTOCOL=anthropic-messages" in env_lines(root)
    payload2 = json.dumps({
        "_type": "newapi_channel_conn",
        "key": "dummy-claude",
        "url": "https://relay.example.com/v1",
    })
    r = run("import-connection", "--target", str(root), input_text=payload2 + "\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DEEPSEEK_BASE_URL=https://relay.example.com" in env_lines(root)
    print("PASS import-connection keeps the anthropic-messages root convention (no /v1)")


def test_parse_models_map_payload() -> None:
    # Some gateways return an enriched map instead of a data[] array: the
    # property key is the endpoint-facing model id (nested id may differ).
    parse = switch_mod._parse_model_ids
    payload = {
        "models": {
            "DeepSeek-V4.1-Flash": {"id": "canonical-name", "name": "alias"},
            "nano-banana": {"supported_endpoint_types": ["image-generation"]},
            "deepseek-v4-pro": "ready",
        }
    }
    assert parse(payload) == ["DeepSeek-V4.1-Flash", "deepseek-v4-pro"], parse(payload)
    catalog = {
        "models": [
            {"id": "nano-banana", "supported_endpoint_types": ["image-generation"]},
            {"slug": "deepseek-v4-pro"},
        ]
    }
    assert parse(catalog) == ["deepseek-v4-pro"], parse(catalog)
    print("PASS enriched models map parsed (keys used as ids, non-chat entries filtered)")


def test_set_model_applies_and_persists(base: Path) -> None:
    root = make_target(base)
    assert run("mode", "--target", str(root), "deepseek").returncode == 0
    assert model_counts(root, DEFAULT_MODEL) == [8, 8], model_counts(root, DEFAULT_MODEL)

    r = run("set-model", "deepseek", "--target", str(root), "--model", CHOSEN_MODEL)
    assert r.returncode == 0, r.stdout + r.stderr
    assert model_counts(root, CHOSEN_MODEL) == [8, 8], model_counts(root, CHOSEN_MODEL)
    assert model_counts(root, DEFAULT_MODEL) == [0, 0]
    assert state_model_path(root).read_text(encoding="utf-8").strip() == CHOSEN_MODEL
    # Presets and comments must survive the rewrite untouched.
    cfg = config_paths(root)[0].read_text(encoding="utf-8")
    assert '"model": "gpt-4o"' in cfg and '"model": "llama3.2-vision"' in cfg
    assert "// Lightweight model for fast background inference" in cfg
    assert '"provider": "deepseek"' in cfg

    # Switch to native and back: the saved model must be reapplied.
    assert run("mode", "--target", str(root), "native").returncode == 0
    assert model_counts(root, CHOSEN_MODEL) == [0, 0]
    r = run("mode", "--target", str(root), "deepseek")
    assert r.returncode == 0, r.stdout + r.stderr
    assert model_counts(root, CHOSEN_MODEL) == [8, 8], model_counts(root, CHOSEN_MODEL)
    assert "applied saved DeepSeek model" in r.stdout
    print("PASS set-model rewrites both configs and mode deepseek reapplies it")


def test_set_model_reset(base: Path) -> None:
    root = make_target(base)
    run("mode", "--target", str(root), "deepseek")
    assert run(
        "set-model", "deepseek", "--target", str(root), "--model", CHOSEN_MODEL
    ).returncode == 0
    r = run("set-model", "deepseek", "--target", str(root))
    assert r.returncode == 0, r.stdout + r.stderr
    assert model_counts(root, DEFAULT_MODEL) == [8, 8], model_counts(root, DEFAULT_MODEL)
    assert not state_model_path(root).exists()
    # Explicit empty --model behaves the same after a custom model is set again.
    assert run(
        "set-model", "deepseek", "--target", str(root), "--model", CHOSEN_MODEL
    ).returncode == 0
    r = run("set-model", "deepseek", "--target", str(root), "--model", "")
    assert r.returncode == 0, r.stdout + r.stderr
    assert model_counts(root, DEFAULT_MODEL) == [8, 8]
    assert not state_model_path(root).exists()
    print("PASS set-model reset restores deepseek-flash and clears saved state")


def test_set_model_before_deepseek_mode(base: Path) -> None:
    root = make_target(base)  # still native configs
    native_before = config_paths(root)[0].read_bytes()
    r = run("set-model", "deepseek", "--target", str(root), "--model", CHOSEN_MODEL)
    assert r.returncode == 0, r.stdout + r.stderr
    # Native configs untouched until the switch happens.
    assert config_paths(root)[0].read_bytes() == native_before
    assert state_model_path(root).read_text(encoding="utf-8").strip() == CHOSEN_MODEL
    assert run("mode", "--target", str(root), "deepseek").returncode == 0
    assert model_counts(root, CHOSEN_MODEL) == [8, 8]
    print("PASS set-model saved while in native mode applies on mode deepseek")


def test_reset_base_url_clears_saved_model(base: Path) -> None:
    root = make_target(base)
    run("mode", "--target", str(root), "deepseek")
    run("set-model", "deepseek", "--target", str(root), "--model", CHOSEN_MODEL)
    # Setting a custom URL keeps the saved model name.
    r = run("set-base-url", "deepseek", "--target", str(root), "--url", "https://gw.example.com/v1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert state_model_path(root).exists()
    # Resetting to the default public endpoint drops the custom model.
    r = run("set-base-url", "deepseek", "--target", str(root))
    assert r.returncode == 0, r.stdout + r.stderr
    assert model_counts(root, DEFAULT_MODEL) == [8, 8]
    assert not state_model_path(root).exists()
    print("PASS default base URL reset restores default model, custom URL keeps it")


def test_fetch_models_autopick(base: Path) -> None:
    # The configured base URL (…/v1) is requested exactly as saved.
    with gateway(GATEWAY_MODELS, path="/v1/models", expected_key="dummy-test") as gw:
        root = make_target(base, base_url=gw.base + "/v1", key="dummy-test")
        run("mode", "--target", str(root), "deepseek")
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode == 0, r.stdout + r.stderr
        out = r.stdout + r.stderr
        assert "Auto-selected model: " + CHOSEN_MODEL in out, out
        assert "dummy-test" not in out, "API key must never be printed"
        assert model_counts(root, CHOSEN_MODEL) == [8, 8], model_counts(root, CHOSEN_MODEL)
        assert state_model_path(root).read_text(encoding="utf-8").strip() == CHOSEN_MODEL
        base_lines = [ln for ln in env_lines(root) if ln.startswith("DEEPSEEK_BASE_URL=")]
        assert base_lines == [f"DEEPSEEK_BASE_URL={gw.base}/v1"], base_lines
        assert [p for p, _auth in gw.requests] == ["/v1/models"]
        assert all(auth == "Bearer dummy-test" for _p, auth in gw.requests)
    # A root-served relay works the same way when the user enters the root URL.
    with gateway(GATEWAY_MODELS, path="/models", expected_key="dummy-test") as gw:
        root = make_target(base / "root", base_url=gw.base, key="dummy-test")
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode == 0, r.stdout + r.stderr
        assert [p for p, _auth in gw.requests] == ["/models"]
        assert f"DEEPSEEK_BASE_URL={gw.base}" in env_lines(root), env_lines(root)
    print("PASS fetch-models auto-picks the recommended model using the configured URL as-is")


def test_fetch_models_explicit_and_unknown(base: Path) -> None:
    with gateway(GATEWAY_MODELS, path="/v1/models", expected_key="dummy-test") as gw:
        root = make_target(base, base_url=gw.base + "/v1", key="dummy-test")
        run("mode", "--target", str(root), "deepseek")
        r = run(
            "fetch-models", "deepseek", "--target", str(root),
            "--model", "deepseek-v4-pro",
        )
        assert r.returncode == 0, r.stdout + r.stderr
        assert model_counts(root, "deepseek-v4-pro") == [8, 8]
        assert state_model_path(root).read_text(encoding="utf-8").strip() == "deepseek-v4-pro"
        assert [p for p, _auth in gw.requests] == ["/v1/models"]
        # Unknown model is rejected and leaves the saved choice untouched.
        r = run(
            "fetch-models", "deepseek", "--target", str(root),
            "--model", "no-such-model",
        )
        assert r.returncode != 0
        assert "不在网关返回的列表里" in (r.stdout + r.stderr)
        assert state_model_path(root).read_text(encoding="utf-8").strip() == "deepseek-v4-pro"
    print("PASS fetch-models --model respected; unknown id rejected without changes")


def test_fetch_models_errors(base: Path) -> None:
    root = make_target(base, key="")
    r = run("fetch-models", "deepseek", "--target", str(root))
    assert r.returncode != 0
    assert "DEEPSEEK_API_KEY is empty" in (r.stdout + r.stderr)
    assert not state_model_path(root).exists()

    with gateway(
        GATEWAY_MODELS, path="/v1/models", expected_key="dummy-test", echo_auth=True
    ) as gw:
        root = make_target(base / "auth", base_url=gw.base + "/v1", key="dummy-wrong")
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode != 0
        out = r.stdout + r.stderr
        assert "HTTP 401" in out, out
        assert "dummy-wrong" not in out, "API key must never be printed (even echoed by server)"
        assert "***" in out, out
        assert not state_model_path(root).exists()
    print("PASS fetch-models fails cleanly on missing key / HTTP 401 (key redacted)")


def test_fetch_models_wrong_base_url_prompts_user(base: Path) -> None:
    # Bare host saved by the user, but the relay serves /models only under
    # /v1: fetch-models requests <base>/models only, fails with an actionable
    # hint, and never rewrites DEEPSEEK_BASE_URL.
    with gateway(GATEWAY_MODELS, path="/v1/models", expected_key="dummy-test") as gw:
        root = make_target(base / "404", base_url=gw.base, key="dummy-test")
        before = env_lines(root)
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode != 0
        out = r.stdout + r.stderr
        assert "HTTP 404" in out, out
        assert "提示" in out and "DEEPSEEK_BASE_URL" in out, out
        assert [p for p, _a in gw.requests] == ["/models"], gw.requests
        assert env_lines(root) == before, "fetch-models must not rewrite the base URL"

    # HTML 200 (e.g. a website homepage at the wrong path): clear error too.
    with gateway(
        GATEWAY_MODELS, path="/v1/models", expected_key="dummy-test",
        html_paths=("/models",),
    ) as gw:
        root = make_target(base / "html", base_url=gw.base, key="dummy-test")
        before = env_lines(root)
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode != 0
        out = r.stdout + r.stderr
        assert "不是 JSON" in out, out
        assert "提示" in out, out
        assert [p for p, _a in gw.requests] == ["/models"], gw.requests
        assert env_lines(root) == before
    print("PASS wrong base URL fails with an actionable hint and is never rewritten")


def test_set_base_url_no_path_guessing(base: Path) -> None:
    # set-base-url stores a bare host exactly; fetch-models does not guess a
    # /v1 suffix - the user supplies the URL from the provider's docs.
    with gateway(GATEWAY_MODELS, path="/v1/models", expected_key="dummy-test") as gw:
        root = make_target(base, base_url="https://api.deepseek.com", key="dummy-test")
        r = run("set-base-url", "deepseek", "--target", str(root), "--url", gw.base)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "bare host saved as entered" in r.stdout, r.stdout
        assert f"DEEPSEEK_BASE_URL={gw.base}" in env_lines(root), env_lines(root)
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode != 0
        assert "HTTP 404" in (r.stdout + r.stderr)
        assert f"DEEPSEEK_BASE_URL={gw.base}" in env_lines(root), env_lines(root)
        # With the documented /v1 base URL it works.
        assert run(
            "set-base-url", "deepseek", "--target", str(root),
            "--url", gw.base + "/v1",
        ).returncode == 0
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode == 0, r.stdout + r.stderr
        assert [p for p, _a in gw.requests] == ["/models", "/v1/models"]
    print("PASS set-base-url stores the URL as entered; fetch-models checks that exact URL")


def test_fetch_models_does_not_fall_back_or_rewrite(base: Path) -> None:
    # Reverse case: user entered /v1 but the relay serves at the root. No
    # parent-path fallback and no rewriting - just a prompt to check the URL.
    with gateway(GATEWAY_MODELS, path="/models", expected_key="dummy-test") as gw:
        root = make_target(base, base_url=gw.base + "/v1", key="dummy-test")
        before = env_lines(root)
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode != 0
        assert "HTTP 404" in (r.stdout + r.stderr)
        assert [p for p, _a in gw.requests] == ["/v1/models"], gw.requests
        assert env_lines(root) == before
    print("PASS fetch-models does not fall back to a parent path or rewrite the base URL")


def test_fetch_models_error_in_200_body(base: Path) -> None:
    # Some relays answer HTTP 200 with {"error": ...} instead of a model list.
    # The error text must be surfaced (and the key redacted), not reported as
    # an empty list / wrong base URL.
    with gateway(
        [], path="/v1/models", expected_key="dummy-test",
        raw_payload={"error": {"message": "invalid api key: dummy-test"}},
    ) as gw:
        root = make_target(base, base_url=gw.base + "/v1", key="dummy-test")
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode != 0
        out = r.stdout + r.stderr
        assert "invalid api key" in out, out
        assert "dummy-test" not in out, out
        assert "***" in out, out
    print("PASS fetch-models surfaces an error carried in a 200 JSON body (key redacted)")


def test_fetch_models_invalid_port_is_clean_error(base: Path) -> None:
    with gateway(GATEWAY_MODELS, path="/v1/models") as gw:
        root = make_target(base, base_url=gw.base + ":bad/v1", key="dummy-test")
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode != 0
        out = r.stdout + r.stderr
        assert "Traceback" not in out, out
        assert "无效的接口地址" in out, out
    print("PASS malformed port in stored base URL fails with a clean error (no traceback)")


def test_set_model_escapes_json_strings(base: Path) -> None:
    root = make_target(base)
    assert run("mode", "--target", str(root), "deepseek").returncode == 0
    tricky = 'foo"bar\\baz'
    r = run("set-model", "deepseek", "--target", str(root), "--model", tricky)
    assert r.returncode == 0, r.stdout + r.stderr
    escaped = json.dumps(tricky)[1:-1]
    token = f'"model": "{escaped}"'
    counts = [p.read_text(encoding="utf-8").count(token) for p in config_paths(root)]
    assert counts == [8, 8], (token, counts)
    assert state_model_path(root).read_text(encoding="utf-8").strip() == tricky
    # Switching away again must match the escaped spelling too.
    r = run("set-model", "deepseek", "--target", str(root), "--model", "newmodel")
    assert r.returncode == 0, r.stdout + r.stderr
    for p in config_paths(root):
        txt = p.read_text(encoding="utf-8")
        assert f'"{escaped}"' not in txt, "escaped old model must be replaced"
        assert txt.count('"model": "newmodel"') == 8, txt.count('"model": "newmodel"')
    print("PASS set-model JSON-escapes and later replaces quotes/backslash model ids")


def test_set_model_preset_name_does_not_touch_presets(base: Path) -> None:
    # A custom model id may collide with a preset model name (e.g. gpt-4o).
    # Switching away/resetting must only rewrite managed slots, never presets.
    root = make_target(base)
    assert run("mode", "--target", str(root), "deepseek").returncode == 0
    assert run("set-model", "deepseek", "--target", str(root), "--model", "gpt-4o").returncode == 0
    r = run("set-model", "deepseek", "--target", str(root), "--model", CHOSEN_MODEL)
    assert r.returncode == 0, r.stdout + r.stderr
    for p in config_paths(root):
        txt = p.read_text(encoding="utf-8")
        assert '"model": "gpt-4o"' in txt, "preset openai-gpt4o must stay"
        assert '"model": "gpt-4o-mini"' in txt
        assert '"model": "llama3.2-vision"' in txt
        assert txt.count('"model": "gpt-4o"') == 1
        assert txt.count(f'"model": "{CHOSEN_MODEL}"') == 8
    assert run("set-model", "deepseek", "--target", str(root)).returncode == 0
    for p in config_paths(root):
        txt = p.read_text(encoding="utf-8")
        assert txt.count('"model": "gpt-4o"') == 1
        assert txt.count(f'"model": "{DEFAULT_MODEL}"') == 8
    print("PASS preset model names are never rewritten by set-model/reset")


def test_redirect_does_not_leak_key(base: Path) -> None:
    with gateway(
        GATEWAY_MODELS, path="/v1/models", expected_key="dummy-secret-xyz",
        redirect_echo_auth=True,
    ) as gw:
        root = make_target(base, base_url=gw.base + "/v1", key="dummy-secret-xyz")
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode != 0
        out = r.stdout + r.stderr
        assert "dummy-secret-xyz" not in out, out
        assert "重定向" in out and "evil.example" in out, out
    print("PASS cross-origin redirect refused without echoing the API key")


def test_import_connection_default_base_resets_model(base: Path) -> None:
    root = make_target(base)
    run("mode", "--target", str(root), "deepseek")
    run("set-model", "deepseek", "--target", str(root), "--model", CHOSEN_MODEL)
    payload = json.dumps({
        "_type": "newapi_channel_conn",
        "key": "dummy-official",
        "url": "https://api.deepseek.com",
    })
    r = run("import-connection", "--target", str(root), input_text=payload + "\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DEEPSEEK_BASE_URL=https://api.deepseek.com" in env_lines(root)
    assert not state_model_path(root).exists()
    assert model_counts(root, DEFAULT_MODEL) == [8, 8]
    # A non-default relay import keeps the saved custom model.
    root2 = make_target(base / "relay", key="dummy-old")
    run("mode", "--target", str(root2), "deepseek")
    run("set-model", "deepseek", "--target", str(root2), "--model", CHOSEN_MODEL)
    payload2 = json.dumps({
        "_type": "newapi_channel_conn",
        "key": "dummy-relay",
        "url": "https://relay.example.com",
    })
    r = run("import-connection", "--target", str(root2), input_text=payload2 + "\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert state_model_path(root2).read_text(encoding="utf-8").strip() == CHOSEN_MODEL
    assert model_counts(root2, CHOSEN_MODEL) == [8, 8]
    print("PASS import-connection resets custom model only for the official default base")


def test_import_connection_keeps_prepare_reason(base: Path) -> None:
    root = make_target(base, key="dummy-old")
    before = (root / ".env").read_text(encoding="utf-8")
    payload = json.dumps({
        "_type": "newapi_channel_conn",
        "key": "dummy-new",
        "url": "https://api.deepseek.com/anthropic",
    })
    r = run("import-connection", "--target", str(root), input_text=payload + "\n")
    assert r.returncode != 0
    out = r.stdout + r.stderr
    assert "Anthropic Messages" in out, out
    assert "dummy-new" not in out, out
    assert (root / ".env").read_text(encoding="utf-8") == before
    print("PASS import-connection surfaces the concrete URL rejection reason")


def test_fetch_models_filters_non_chat_models(base: Path) -> None:
    entries = [
        {"id": "DeepSeek-V4.1-Flash", "object": "model"},
        {"id": "deepseek-v4-pro", "object": "model"},
        {
            "id": "nano-banana",
            "supported_endpoint_types": ["image-generation", "openai"],
        },
        {
            "id": "text-embedding-3",
            "supported_endpoint_types": ["embeddings"],
        },
        {"id": "deepseek-v4-flash", "supported_endpoint_types": ["openai"]},
    ]
    with gateway([], path="/v1/models", expected_key="dummy-test", entries=entries) as gw:
        root = make_target(base, base_url=gw.base + "/v1", key="dummy-test")
        run("mode", "--target", str(root), "deepseek")
        r = run("fetch-models", "deepseek", "--target", str(root))
        assert r.returncode == 0, r.stdout + r.stderr
        assert "nano-banana" not in r.stdout, r.stdout
        assert "text-embedding-3" not in r.stdout, r.stdout
        assert "DeepSeek-V4.1-Flash" in r.stdout
        assert state_model_path(root).read_text(encoding="utf-8").strip() == CHOSEN_MODEL
    print("PASS fetch-models filters New API image/embedding entries from the list")


def test_import_connection_json(base: Path) -> None:
    root = make_target(base, base_url="https://api.deepseek.com", key="old-key")
    payload = json.dumps({
        "_type": "newapi_channel_conn",
        "key": "dummy-company-secret",
        "url": "https://relay.example.com",
    })
    r = run("import-connection", "--target", str(root), input_text=payload + "\n")
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout + r.stderr
    assert "dummy-company-secret" not in out, "API key must never be printed"
    lines = env_lines(root)
    assert "DEEPSEEK_API_KEY=dummy-company-secret" in lines, lines
    assert "DEEPSEEK_BASE_URL=https://relay.example.com/v1" in lines, lines
    assert "FOO=bar" in lines, "other .env lines must be preserved"
    # Already-versioned URL is kept as-is.
    root2 = make_target(base / "v1", key="old-key")
    payload2 = json.dumps({
        "_type": "newapi_channel_conn",
        "key": "dummy-other",
        "url": "https://relay.example.com/v1",
    })
    r = run("import-connection", "--target", str(root2), input_text=payload2 + "\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DEEPSEEK_BASE_URL=https://relay.example.com/v1" in env_lines(root2)
    # Invalid input leaves .env untouched and never echoes the payload.
    root3 = make_target(base / "bad", key="old-key")
    before = (root3 / ".env").read_text(encoding="utf-8")
    bad = json.dumps({"_type": "other", "key": "dummy-should-not-leak", "url": "https://x.example"})
    r = run("import-connection", "--target", str(root3), input_text=bad + "\n")
    assert r.returncode != 0
    assert "dummy-should-not-leak" not in (r.stdout + r.stderr)
    assert (root3 / ".env").read_text(encoding="utf-8") == before
    print("PASS import-connection parses newapi_channel_conn and writes key + normalized URL")


def test_key_validation(base: Path) -> None:
    # DSH-inspired validation: reject pasted NAME=value env lines and
    # non-printable/non-ASCII characters before anything reaches .env.
    root = make_target(base, key="")
    before = (root / ".env").read_text(encoding="utf-8")
    for bad in (
        "DEEPSEEK_API_KEY=dummy-abc", "dummy-中文", "dummy-ab\u0007cd", "dummy-abc\ndef",
    ):
        r = run("set-key", "deepseek", "--target", str(root), input_text=bad + "\n")
        assert r.returncode != 0, f"{bad!r} should be rejected"
        assert (root / ".env").read_text(encoding="utf-8") == before
        assert bad not in (r.stdout + r.stderr)
    # Same rule for keys inside a pasted connection JSON.
    payload = json.dumps({
        "_type": "newapi_channel_conn",
        "key": "DEEPSEEK_API_KEY=dummy-abc",
        "url": "https://relay.example.com",
    })
    r = run("import-connection", "--target", str(root), input_text=payload + "\n")
    assert r.returncode != 0
    assert (root / ".env").read_text(encoding="utf-8") == before
    # A normal key still passes.
    r = run("set-key", "deepseek", "--target", str(root), input_text="dummy-good_123\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DEEPSEEK_API_KEY=dummy-good_123" in env_lines(root)
    assert "dummy-good_123" not in (r.stdout + r.stderr)
    print("PASS key validation rejects env lines/non-ASCII and never echoes values")


def test_official_anthropic_hint_branches() -> None:
    orig = switch_mod._http_get_json

    def fake_raise(exc):
        def _fake(url, api_key, timeout, protocol=switch_mod.DEFAULT_API_PROTOCOL):
            raise exc
        return _fake

    try:
        # 1. Official Anthropic 404 -> official hint, no contradictory generic suffix.
        switch_mod._http_get_json = fake_raise(switch_mod._HTTPStatusError("404", 404))
        try:
            switch_mod.fetch_gateway_models(
                "https://api.deepseek.com/anthropic", "sk-test",
                protocol="anthropic-messages",
            )
            raise AssertionError("expected GatewayError")
        except switch_mod.GatewayError as exc:
            msg = str(exc)
            assert "不提供 /v1/models" in msg and "不是配置错误" in msg, msg
            assert "请按服务商文档核对" not in msg, msg
            assert "set-model deepseek" in msg and "set-protocol" in msg, msg

        # 2. Official Anthropic 401 -> generic hint + API key note, not "not a config error".
        switch_mod._http_get_json = fake_raise(switch_mod._HTTPStatusError("401 invalid", 401))
        try:
            switch_mod.fetch_gateway_models(
                "https://api.deepseek.com/anthropic", "sk-test",
                protocol="anthropic-messages",
            )
            raise AssertionError("expected GatewayError")
        except switch_mod.GatewayError as exc:
            msg = str(exc)
            assert "不是配置错误" not in msg, msg
            assert "401/403" in msg and "API key" in msg, msg
            assert "请按服务商文档核对" not in msg, msg

        # 3. Official Anthropic HTML-200 -> generic hint, not the 404 explanation.
        switch_mod._http_get_json = fake_raise(switch_mod._InvalidJSONError("HTML page"))
        try:
            switch_mod.fetch_gateway_models(
                "https://api.deepseek.com/anthropic", "sk-test",
                protocol="anthropic-messages",
            )
            raise AssertionError("expected GatewayError")
        except switch_mod.GatewayError as exc:
            msg = str(exc)
            assert "不是配置错误" not in msg and "HTML page" in msg, msg

        # 4. Relay Anthropic 404 -> generic base-URL suffix, no official hint.
        switch_mod._http_get_json = fake_raise(switch_mod._HTTPStatusError("404", 404))
        try:
            switch_mod.fetch_gateway_models(
                "https://relay.example.com", "sk-test", protocol="anthropic-messages"
            )
            raise AssertionError("expected GatewayError")
        except switch_mod.GatewayError as exc:
            msg = str(exc)
            assert "不是配置错误" not in msg and "请按服务商文档核对" in msg, msg

        # 5. Malformed official suffix stays a configuration hint.
        try:
            switch_mod.fetch_gateway_models(
                "https://api.deepseek.com/anthropic/v1/messages", "sk-test",
                protocol="anthropic-messages",
            )
            raise AssertionError("expected GatewayError")
        except switch_mod.GatewayError as exc:
            msg = str(exc)
            assert "不是配置错误" not in msg and "请按服务商文档核对" in msg, msg
    finally:
        switch_mod._http_get_json = orig
    print("PASS official Anthropic hint branches (404 / 401 / HTML / relay / malformed)")


def main() -> None:
    tests = [
        test_recommend_heuristic,
        test_protocol_base_url_conventions,
        test_parse_models_map_payload,
        test_official_anthropic_hint_branches,
        test_fetch_models_anthropic_protocol,
        test_set_protocol_switches_base_url_convention,
        test_import_connection_anthropic_protocol,
        test_set_model_applies_and_persists,
        test_set_model_reset,
        test_set_model_before_deepseek_mode,
        test_reset_base_url_clears_saved_model,
        test_fetch_models_autopick,
        test_fetch_models_explicit_and_unknown,
        test_fetch_models_errors,
        test_fetch_models_wrong_base_url_prompts_user,
        test_set_base_url_no_path_guessing,
        test_fetch_models_does_not_fall_back_or_rewrite,
        test_fetch_models_error_in_200_body,
        test_fetch_models_invalid_port_is_clean_error,
        test_set_model_escapes_json_strings,
        test_set_model_preset_name_does_not_touch_presets,
        test_redirect_does_not_leak_key,
        test_import_connection_default_base_resets_model,
        test_import_connection_keeps_prepare_reason,
        test_fetch_models_filters_non_chat_models,
        test_import_connection_json,
        test_key_validation,
    ]
    for test in tests:
        with tempfile.TemporaryDirectory(prefix="artemis-model-test-") as td:
            if test in (
                test_recommend_heuristic,
                test_protocol_base_url_conventions,
                test_parse_models_map_payload,
                test_official_anthropic_hint_branches,
            ):
                test()
            else:
                test(Path(td))
    print("ALL PASS")


if __name__ == "__main__":
    main()
