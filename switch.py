#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ARTEMIS DeepSeek provider switcher (ccswitch-style).

Turns a fresh upstream ARTEMIS git clone into a DeepSeek-adapted install,
then provides a switch to toggle the active LLM backend between DeepSeek and
the native Google Gemini configuration.

Design:
  * ``apply``   - one-time step (re-runnable to refresh updated patches).
                  Applies the provider-agnostic code patches (DeepSeek
                  first-class provider, universal LLM factories for auxiliary
                  nodes, DeepSeek message sanitizer, config-following judge).
                  Every patched file is backed up first; an already-patched
                  file whose patch changed is refreshed from the pristine
                  backup (old copy kept under .artemis-switch/refresh-backup/).
                  The patches are harmless in native mode, so this is done once.
  * ``mode``    - the daily switch. Rewrites ONLY the config files
                  (config/artemis.jsonc + artemis/resources/config/artemis.jsonc)
                  between the DeepSeek and the native (Gemini) templates, and
                  makes sure .env carries the DeepSeek lines. Instant and
                  reversible; source files are never touched.
  * ``status``  - shows the active mode, patch state and env key presence.
  * ``verify``  - runs live, non-device checks against the active backend
                  (config parse, credential resolution, client construction,
                  one real completion).
  * ``revert``  - restores the backed-up source files and the pre-switch config backup (does not clear .env).
  * ``set-key`` - writes DEEPSEEK_API_KEY / GOOGLE_API_KEY into
                  <target>/.env. The value arrives on stdin -- interactively
                  via a no-echo console read, from the GUI as a StringIO
                  feed -- and is never printed, logged or placed in argv.
  * ``fetch-models`` / ``set-model`` - discover the gateway's model ids via
                  ``GET <base>/models`` (OpenAI protocols) or ``<root>/v1/models``
                  (Anthropic Messages); auto-recommend the model or accept
                  --model and store the choice so ``mode deepseek`` rewrites
                  the config templates with it.
  * ``import-connection`` - paste a New API ``newapi_channel_conn`` JSON
                  (from stdin, never echoed) and write both the key and the
                  normalized base URL into .env.

Requirements: Python 3.10+ (stdlib only for this script); git on PATH
for deploy/apply/revert/gen-patches. The target must be an upstream ARTEMIS
source tree; only gen-patches requires it to be a git repository.

Secrets: key values are only written into <target>/.env; they are never
printed, logged, placed in argv, or sent anywhere else.
"""

import argparse
import getpass
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

# Frozen (PyInstaller onefile) builds extract bundled data to _MEIPASS;
# source runs resolve the tool directory from this file's location.
TOOL_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
PATCH_DIR = TOOL_DIR / "patches"
TEMPLATE_DIR = TOOL_DIR / "templates"
STATE_DIRNAME = ".artemis-switch"
MODE_FILE = "mode.txt"
MODEL_FILE = "deepseek-model.txt"
ENV_EXAMPLE = ".env.example"

# (repo-relative path, native template, deepseek template)
CONFIG_PAIRS = [
    (
        "config/artemis.jsonc",
        "config.native.jsonc",
        "config.deepseek.jsonc",
    ),
    (
        "artemis/resources/config/artemis.jsonc",
        "config.native.resources.jsonc",
        "config.deepseek.resources.jsonc",
    ),
]

DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
# DeepSeek's Anthropic-compatible endpoint (same value DSH uses for its
# Anthropic Messages adapter). Anthropic-protocol base URLs are API roots
# WITHOUT /v1: the Anthropic SDK appends /v1/messages itself.
DEFAULT_ANTHROPIC_BASE_URL = "https://api.deepseek.com/anthropic"
DEFAULT_API_PROTOCOL = "openai-completions"
API_PROTOCOLS = ("openai-completions", "anthropic-messages", "openai-responses")
PROTOCOL_LABELS = {
    "openai-completions": "OpenAI Chat Completions",
    "anthropic-messages": "Anthropic Messages (Claude API)",
    "openai-responses": "OpenAI Responses",
}
ANTHROPIC_VERSION = "2023-06-01"
# Model name baked into the DeepSeek config templates (public DeepSeek API).
# A gateway with different model ids overrides it via fetch-models/set-model;
# the choice is stored in .artemis-switch/deepseek-model.txt and reapplied
# every time `mode deepseek` rebuilds the config files from the templates.
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"
MODEL_FETCH_TIMEOUT = 15  # seconds: GET <base>/models

DEEPSEEK_ENV_LINES = [
    "DEEPSEEK_API_KEY=",
    f"DEEPSEEK_BASE_URL={DEFAULT_DEEPSEEK_BASE_URL}",
    f"DEEPSEEK_API_PROTOCOL={DEFAULT_API_PROTOCOL}",
]

# deploy: clone the upstream repo and install its dependencies. Patches and
# the DeepSeek switch stay separate, explicit steps (the GUI has buttons for
# each) — deployment only guarantees a fresh, runnable ARTEMIS checkout.
DEPLOY_DEFAULT_REPO = "https://github.com/google/artemis.git"
DEPLOY_DEFAULT_REF = "main"
PROBE_TIMEOUT = 30      # seconds: upstream reachability check
CLONE_TIMEOUT = 600     # seconds: git clone (slow links / big repos)
SYNC_TIMEOUT = 900      # seconds: uv sync (dependency downloads)
# Never let git open a credential prompt (or GCM dialog) from the windowed
# GUI: a public repo needs no auth, so fail fast instead of hanging.
GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def log(msg: str) -> None:
    print(msg)


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require_git() -> None:
    try:
        subprocess.run(
            ["git", "--version"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            timeout=10,
        )
    except Exception as exc:  # noqa: BLE001
        fail(f"git is required but not available: {exc}")


def is_artemis_root(root: Path) -> bool:
    return (root / "artemis" / "__init__.py").exists() and (
        root / "third_party" / "mobile_use"
    ).exists()


def state_dir(root: Path) -> Path:
    return root / STATE_DIRNAME


def patch_relpath(patch_file: Path) -> str:
    """patches/artemis__config__constants.py.patch -> artemis/config/constants.py"""
    stem = patch_file.name[: -len(".patch")]
    return stem.replace("__", "/")


# Console-subsystem children (git.exe, venv python.exe) spawned from the
# --windowed GUI would otherwise get a brand-new console window flashed on
# screen. CREATE_NO_WINDOW runs them headless; pipes still capture output.
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def run(
    cmd: list[str],
    cwd: Path,
    timeout: float | None = None,
    env: dict | None = None,
) -> subprocess.CompletedProcess:
    # UTF-8 explicitly: git output is UTF-8 but the locale default (e.g.
    # GBK on Chinese Windows) would crash the reader thread mid-decode.
    return subprocess.run(
        cmd, cwd=str(cwd), capture_output=True, encoding="utf-8", errors="replace",
        creationflags=CREATE_NO_WINDOW, timeout=timeout, env=env,
    )


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill a child and its descendants (uv/git may spawn helpers)."""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True, creationflags=CREATE_NO_WINDOW,
        )
    else:
        proc.kill()


def _stream_run(
    cmd: list[str],
    cwd: Path,
    timeout: float,
    label: str,
    env: dict | None = None,
) -> int:
    """Run a long child process, streaming its output live, with a hard limit.

    Used by deploy: git clone and uv sync can take minutes and print progress
    as they go, so the GUI log pane must receive lines immediately. On timeout
    the whole process tree is killed and the command fails explicitly — a hung
    network call can never leave the GUI stuck in its busy state.
    """
    proc = subprocess.Popen(
        cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1,
        creationflags=CREATE_NO_WINDOW, env=env,
    )

    def _pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()

    pump = threading.Thread(target=_pump, daemon=True)
    pump.start()
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        proc.wait()
        pump.join(timeout=5)
        fail(f"{label} 超时（超过 {int(timeout)} 秒），已终止。请检查网络后重试")
    pump.join(timeout=5)
    return code


def resolve_target(args) -> Path:
    target = Path(args.target).resolve()
    if not target.exists():
        fail(f"target does not exist: {target}")
    if not is_artemis_root(target):
        fail(
            f"{target} does not look like an ARTEMIS source tree "
            "(missing artemis/__init__.py or third_party/mobile_use)"
        )
    return target


def backup_dest(root: Path, rel: str) -> Path:
    return state_dir(root) / "backup" / rel


def read_mode(root: Path) -> str | None:
    f = state_dir(root) / MODE_FILE
    if f.exists():
        return f.read_text(encoding="utf-8").strip() or None
    return None


# --------------------------------------------------------------------------- #
# DeepSeek model name (gateway discovery + config rewriting)
# --------------------------------------------------------------------------- #

def read_saved_model(root: Path) -> str | None:
    f = state_dir(root) / MODEL_FILE
    if f.exists():
        return f.read_text(encoding="utf-8").strip() or None
    return None


def _store_saved_model(root: Path, model: str) -> None:
    st = state_dir(root)
    st.mkdir(parents=True, exist_ok=True)
    (st / MODEL_FILE).write_text(model + "\n", encoding="utf-8")


def _clear_saved_model(root: Path) -> None:
    (state_dir(root) / MODEL_FILE).unlink(missing_ok=True)


def _presets_span(text: str) -> tuple[int, int] | None:
    """Locate the top-level ``"presets"`` object in a JSONC document.

    Returns its ``[start, end)`` character span (brace to brace), or None.
    Comments and strings are skipped so braces inside them do not count.
    """
    match = re.search(r'"presets"\s*:\s*\{', text)
    if not match:
        return None
    start = match.end() - 1
    depth = 0
    in_string = False
    escape = False
    i = start
    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "/" and nxt == "/":
            end = text.find("\n", i)
            if end == -1:
                break
            i = end
        elif ch == "/" and nxt == "*":
            end = text.find("*/", i + 2)
            if end == -1:
                break
            i = end + 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return start, i + 1
        i += 1
    return None


def _apply_model_to_configs(
    root: Path, new_model: str, previous_model: str | None
) -> int:
    """Rewrite the DeepSeek model name in both managed config files.

    Only the value of JSON ``"model"`` keys outside the ``"presets"`` object
    is touched (preset entries and comments keep their text). Both the
    template default and the previously saved model are replaced -- matching
    their JSON-escaped spelling too -- so switching between custom models
    works without a full template rewrite. Returns the number of files changed.
    """
    old_names = {DEFAULT_DEEPSEEK_MODEL}
    if previous_model:
        old_names.add(previous_model)
    old_names.discard(new_model)
    if not old_names:
        return 0
    escaped_new = json.dumps(new_model)[1:-1]
    patterns: list[re.Pattern[str]] = []
    for old in sorted(old_names):
        for variant in dict.fromkeys((old, json.dumps(old)[1:-1])):
            patterns.append(
                re.compile(r'("model"\s*:\s*)"' + re.escape(variant) + r'"')
            )

    def _replace(segment: str) -> str:
        for pattern in patterns:
            segment = pattern.sub(
                lambda m, new=escaped_new: f'{m.group(1)}"{new}"', segment
            )
        return segment

    changed = 0
    for rel, _native_tpl, _ds_tpl in CONFIG_PAIRS:
        dest = root / rel
        if not dest.exists():
            continue
        text = dest.read_text(encoding="utf-8", errors="replace")
        span = _presets_span(text)
        if span is None:
            new_text = _replace(text)
        else:
            new_text = (
                _replace(text[: span[0]])
                + text[span[0] : span[1]]
                + _replace(text[span[1] :])
            )
        if new_text != text:
            _write_text_atomic(dest, new_text)
            changed += 1
    return changed


def _read_env_value(root: Path, key_name: str) -> str:
    env = root / ".env"
    if not env.exists():
        return ""
    for ln in env.read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.startswith(key_name + "="):
            return ln.split("=", 1)[1].strip().strip("'\"")
    return ""


def default_base_url(protocol: str = DEFAULT_API_PROTOCOL) -> str:
    """Default public base URL for a protocol (DSH-style, per protocol)."""
    if protocol == "anthropic-messages":
        return DEFAULT_ANTHROPIC_BASE_URL
    return DEFAULT_DEEPSEEK_BASE_URL


def _normalize_protocol(value: str | None) -> str:
    protocol = (value or "").strip().lower()
    if protocol in API_PROTOCOLS:
        return protocol
    raise ValueError(
        f"unsupported API protocol {value!r} (expected {'|'.join(API_PROTOCOLS)})"
    )


def load_protocol(root: Path) -> str:
    """Read DEEPSEEK_API_PROTOCOL from <target>/.env (default openai-completions)."""
    value = _read_env_value(root, "DEEPSEEK_API_PROTOCOL").strip().lower()
    return value if value in API_PROTOCOLS else DEFAULT_API_PROTOCOL


def load_deepseek_env(root: Path) -> tuple[str, str]:
    """Return (DEEPSEEK_BASE_URL, DEEPSEEK_API_KEY) from <target>/.env."""
    base = _read_env_value(root, "DEEPSEEK_BASE_URL") or default_base_url(
        load_protocol(root)
    )
    return base.rstrip("/"), _read_env_value(root, "DEEPSEEK_API_KEY")


class GatewayError(RuntimeError):
    """Readable model-discovery failure (never embeds the API key)."""


class _HTTPStatusError(GatewayError):
    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


class _InvalidJSONError(GatewayError):
    """The endpoint answered 200 but the body is not JSON (e.g. HTML page)."""


def _redact(text: str, secret: str) -> str:
    return text.replace(secret, "***") if secret else text


def _extract_gateway_error(body: bytes, secret: str = "") -> str:
    text = body.decode("utf-8", "replace").strip()
    fallback = _redact(text, secret)[:512]
    try:
        data = json.loads(text)
    except ValueError:
        return fallback
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("msg")
            if msg:
                return _redact(str(msg), secret)[:512]
        elif err:
            return _redact(str(err), secret)[:512]
        else:
            for key in ("message", "msg", "detail"):
                if data.get(key):
                    return _redact(str(data[key]), secret)[:512]
    return fallback


def _payload_error_message(payload: object, secret: str = "") -> str:
    """Extract an error message from a 200-response JSON body (redacted)."""
    if not isinstance(payload, dict):
        return ""
    err = payload.get("error")
    msg: object = None
    if isinstance(err, dict):
        msg = err.get("message") or err.get("msg")
    elif err:
        msg = err
    else:
        for key in ("message", "msg", "detail"):
            if payload.get(key):
                msg = payload[key]
                break
    if not msg:
        return ""
    return _redact(str(msg), secret)[:512]


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow redirects only within the same origin (scheme/host/port).

    urllib copies the Authorization header onto redirect targets; refusing
    cross-origin redirects keeps the API key from being sent to a host the
    user did not configure.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
        old = urlparse(req.full_url)
        new = urlparse(newurl)

        def origin(parsed):
            port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
            return (parsed.scheme.lower(), (parsed.hostname or "").lower(), port)

        if origin(old) != origin(new):
            host = new.hostname or ""
            if new.port:
                host = f"{host}:{new.port}"
            raise GatewayError(
                f"{req.full_url} 返回 HTTP {code} 并重定向到其他站点 "
                f"({new.scheme}://{host})；已拒绝跟随，避免把 API key 发给"
                "未配置的站点"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_HTTP_OPENER = urllib.request.build_opener(_SameOriginRedirectHandler())


def _validate_api_key_for_request(api_key: str) -> None:
    """Reject keys that cannot travel as an HTTP header (value never echoed)."""
    if not api_key:
        raise GatewayError("API key is empty")
    if any(ch.isspace() or not (0x21 <= ord(ch) <= 0x7E) for ch in api_key):
        raise GatewayError(
            "API key contains spaces/newlines/non-ASCII or control characters; "
            "re-enter the key without line breaks (value not shown)"
        )


def _http_get_json(
    url: str,
    api_key: str,
    timeout: float,
    protocol: str = DEFAULT_API_PROTOCOL,
) -> object:
    try:
        if protocol == "anthropic-messages":
            headers = {
                "x-api-key": api_key,
                "anthropic-version": ANTHROPIC_VERSION,
                "Accept": "application/json",
                "User-Agent": f"artemis-switch/{VERSION}",
            }
        else:
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
                "User-Agent": f"artemis-switch/{VERSION}",
            }
        req = urllib.request.Request(url, headers=headers, method="GET")
        with _HTTP_OPENER.open(req, timeout=timeout) as resp:
            content_type = resp.headers.get("Content-Type", "")
            body = resp.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = _extract_gateway_error(exc.read(4000), api_key)
        except Exception:  # noqa: BLE001 - best-effort error text
            detail = ""
        raise _HTTPStatusError(
            f"{url} 返回 HTTP {exc.code}" + (f": {detail}" if detail else ""),
            exc.code,
        ) from None
    except urllib.error.URLError as exc:
        raise GatewayError(
            f"无法连接 {url}: {exc.reason}（检查网络或代理，"
            "或该地址是否只能在特定网络/VPN 下访问）"
        ) from None
    except GatewayError as exc:
        raise GatewayError(_redact(str(exc), api_key)) from None
    except TimeoutError:
        raise GatewayError(f"请求 {url} 超时（{int(timeout)} 秒）") from None
    except http.client.InvalidURL as exc:
        detail = _redact(str(exc), api_key)
        raise GatewayError(f"无效的接口地址 {url}: {detail}") from None
    except ValueError as exc:
        detail = _redact(str(exc), api_key)
        raise GatewayError(f"无效的接口地址 {url}: {detail}") from None
    except http.client.HTTPException as exc:
        raise GatewayError(
            f"读取 {url} 的响应失败（{type(exc).__name__}）"
        ) from None
    except OSError as exc:
        raise GatewayError(
            f"请求 {url} 失败（{type(exc).__name__}: {_redact(str(exc), api_key)}）"
        ) from None
    text = body.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except ValueError:
        snippet = _redact(" ".join(text.strip().split()), api_key)[:120]
        hint = ""
        if "html" in content_type.lower() or "<" in snippet[:30]:
            hint = (
                "（返回的是 HTML 页面而不是 JSON，通常说明地址填成了网站首页"
                "而不是 API 根地址，或地址缺少服务商文档里的前缀，如 /v1）"
            )
        detail = f": {snippet!r}" if snippet else ""
        raise _InvalidJSONError(f"{url} 返回的不是 JSON{hint}{detail}") from None


# New API relays tag each model with supported_endpoint_types; the primary
# type first. Image / video / embedding / rerank models can never drive a
# chat agent, so drop them while listing (cc-switch #10026) — untagged or
# unknown entries are kept unchanged.
_NON_CHAT_ENDPOINT_TYPES = {
    "image-generation",
    "openai-video",
    "embeddings",
    "jina-rerank",
}


def _is_non_chat_entry(entry: dict) -> bool:
    types = entry.get("supported_endpoint_types")
    if isinstance(types, list) and types and isinstance(types[0], str):
        return types[0].strip().lower() in _NON_CHAT_ENDPOINT_TYPES
    return False


def _parse_model_ids(payload: object) -> list[str]:
    """Extract model ids from OpenAI / New API / Codex catalog responses."""
    items: object = None
    catalog = False
    if isinstance(payload, dict):
        data = payload.get("data")
        models = payload.get("models")
        if isinstance(data, list):
            items = data
        elif isinstance(models, list):
            items = models
            catalog = True
        elif isinstance(models, dict):
            # Enriched model map used by some gateways: the property key is
            # the endpoint-facing id (nested "id" may be a canonical name).
            items = []
            for key, raw in models.items():
                if not isinstance(key, str) or not key.strip():
                    continue
                if isinstance(raw, dict):
                    entry = dict(raw)
                    entry["id"] = key.strip()
                    items.append(entry)
                else:
                    items.append(key.strip())
        elif isinstance(payload.get("result"), list):
            items = payload["result"]
    elif isinstance(payload, list):
        items = payload
    ids: list[str] = []
    if isinstance(items, list):
        for item in items:
            if isinstance(item, str):
                mid = item
            elif isinstance(item, dict):
                if _is_non_chat_entry(item):
                    continue
                keys = ("slug", "id", "name") if catalog else ("id", "name", "model")
                mid = None
                for key in keys:
                    value = item.get(key)
                    if isinstance(value, str) and value.strip():
                        mid = value.strip()
                        break
                if catalog and isinstance(mid, str) and mid.startswith("models/"):
                    mid = mid[len("models/"):]
            else:
                mid = None
            if isinstance(mid, str) and mid.strip():
                ids.append(mid.strip())
    seen: set[str] = set()
    unique: list[str] = []
    for mid in ids:
        if mid not in seen:
            seen.add(mid)
            unique.append(mid)
    return unique


def _model_listing_url(base_url: str, protocol: str = DEFAULT_API_PROTOCOL) -> str:
    """Model-list URL for the selected protocol (DSH-style ``listingUrl``).

    * openai-completions / openai-responses: the API root includes the
      provider's version prefix (commonly ``/v1``); append ``/models`` as-is.
    * anthropic-messages: the base URL is the API root WITHOUT ``/v1`` (the
      Anthropic SDK appends ``/v1/messages`` itself), so the listing lives at
      ``{root}/v1/models`` (a trailing ``/v1`` in the input is normalized away).
    """
    base = base_url.rstrip("/")
    if protocol == "anthropic-messages":
        if base.lower().endswith("/v1"):
            base = base[:-3].rstrip("/")
        return f"{base}/v1/models?limit=1000"
    return f"{base}/models"


def _is_official_deepseek_anthropic(base_url: str) -> bool:
    """True for DeepSeek's official Anthropic-compatible root.

    DeepSeek exposes Messages at ``https://api.deepseek.com/anthropic`` but
    does not serve a model-list endpoint there (``/anthropic/v1/models``
    returns 404), so model discovery cannot work under this protocol.
    Only the canonical root counts; malformed suffixes (e.g.
    ``/anthropic/v1/messages``) keep the generic configuration hint.
    """
    try:
        parsed = urlparse(base_url)
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").rstrip("/").lower()
    except ValueError:
        return False
    return host == "api.deepseek.com" and path == "/anthropic"


def fetch_gateway_models(
    base_url: str,
    api_key: str,
    timeout: float = MODEL_FETCH_TIMEOUT,
    protocol: str = DEFAULT_API_PROTOCOL,
) -> list[str]:
    """Fetch the model list for the given API protocol.

    The configured base URL is used exactly as saved (protocol-specific path
    roots only: Anthropic listing adds /v1/models, OpenAI protocols append
    /models). On failure raises GatewayError with a readable, protocol-aware
    hint. The API key never appears in any error text.
    """
    _validate_api_key_for_request(api_key)
    url = _model_listing_url(base_url, protocol)
    try:
        payload = _http_get_json(url, api_key, timeout, protocol=protocol)
    except (_HTTPStatusError, _InvalidJSONError) as exc:
        detail = str(exc)
        missing_listing = (
            isinstance(exc, _HTTPStatusError) and exc.code in (404, 405)
        )
        official_anthropic = (
            protocol == "anthropic-messages"
            and _is_official_deepseek_anthropic(base_url)
        )
        if missing_listing:
            if protocol == "anthropic-messages":
                if not official_anthropic:
                    detail += (
                        "（Anthropic Messages 协议的 base URL 应为 API 根地址"
                        "（通常不带 /v1），工具会请求 <root>/v1/models；"
                        "请按服务商文档核对）"
                    )
            else:
                detail += (
                    "（地址或路径可能不对：ARTEMIS 用 OpenAI 协议，base URL 需包含"
                    "服务商文档里的 OpenAI 兼容根路径，常见是 /v1）"
                )
        key_note = ""
        if isinstance(exc, _HTTPStatusError) and exc.code in (401, 403):
            key_note = " HTTP 401/403 通常表示 API key 无效或未授权，请先核对 key。"
        if protocol == "anthropic-messages":
            if official_anthropic and missing_listing:
                hint = (
                    "提示：DeepSeek 官方的 Anthropic 接口"
                    "（https://api.deepseek.com/anthropic）不提供 /v1/models "
                    "模型列表（实测返回 404），所以这个协议下无法自动获取模型，"
                    "不是配置错误。可选做法：① 手动设置模型名（GUI 在 "
                    "DEEPSEEK_MODEL 输入框填写 deepseek-flash 并点「保存」；CLI 运行 "
                    "set-model deepseek --model deepseek-flash --target <目录>）；"
                    "② 或改用 OpenAI Chat Completions 协议获取模型（GUI 把 "
                    "DEEPSEEK_API_PROTOCOL 切到 OpenAI Chat Completions 并先点"
                    "协议行「保存」，再点「获取模型」；CLI 运行 set-protocol "
                    "deepseek openai-completions --target <目录> 后运行 "
                    "fetch-models deepseek --target <目录>）。"
                )
            else:
                hint = (
                    "提示：这里按你填写的 DEEPSEEK_BASE_URL 原样请求（Anthropic 协议的 "
                    "base 不含 /v1，SDK 自己拼 /v1/messages）；请对照服务商文档核对地址"
                    "（DeepSeek 官方 Anthropic 接口为 https://api.deepseek.com/anthropic）"
                    "以及 API key。" + key_note
                )
        else:
            hint = (
                "提示：这里按你填写的 DEEPSEEK_BASE_URL 原样请求，"
                "不会自动补全或改写路径；请对照服务商文档核对地址"
                "（例如 OpenAI 协议是否要带 /v1）。注意别照搬 Claude Code / "
                "DeepSeek Harness 中 anthropic-messages 协议的 base URL：那是给 "
                "/v1/messages 用的，本来就不带 /v1。以及核对 API key。" + key_note
            )
        raise GatewayError(f"{detail}\n{hint}") from None
    model_ids = _parse_model_ids(payload)
    if not model_ids:
        error_text = _payload_error_message(payload, api_key)
        if error_text:
            raise GatewayError(
                f"{url} 返回错误: {error_text}\n提示：请核对 API key 和 "
                "DEEPSEEK_BASE_URL 是否与服务商文档一致。"
            )
        raise GatewayError(
            f"{url} 返回了空的模型列表 - 请核对 DEEPSEEK_BASE_URL 是否指向 "
            "服务商文档里的 API 根地址"
        )
    return model_ids


def recommend_deepseek_model(model_ids: list[str]) -> str | None:
    """Pick the most likely ARTEMIS vision/chat model from a gateway list.

    Only ids containing "deepseek" are considered. Preference order:
    the template default name, then "flash" models, then higher vN.N version
    numbers; "pro"/"reasoner"/"thinking"/"lite" variants are down-ranked.
    Ties keep the gateway's own listing order.
    """
    scored: list[tuple[float, int, str]] = []
    for index, mid in enumerate(model_ids):
        low = mid.lower()
        if "deepseek" not in low:
            continue
        score = 0.0
        if low == DEFAULT_DEEPSEEK_MODEL:
            score += 1000.0
        if "flash" in low:
            score += 100.0
        if "pro" in low:
            score -= 50.0
        if "reasoner" in low or "thinking" in low:
            score -= 40.0
        if "lite" in low:
            score -= 30.0
        if "chat" in low:
            score += 10.0
        version = 0.0
        for match in re.finditer(r"(?:^|[^a-z0-9])v(\d+(?:\.\d+)?)", low):
            try:
                version = max(version, float(match.group(1)))
            except ValueError:
                pass
        score += version
        scored.append((score, -index, mid))
    if not scored:
        return None
    scored.sort(reverse=True)
    return scored[0][2]


def _recommend_claude_model(model_ids: list[str]) -> str | None:
    """Pick a Claude model when the Anthropic Messages protocol is active."""
    scored: list[tuple[float, int, str]] = []
    for index, mid in enumerate(model_ids):
        low = mid.lower()
        if "claude" not in low:
            continue
        score = 0.0
        if "sonnet" in low:
            score += 100.0
        elif "opus" in low:
            score += 60.0
        elif "haiku" in low:
            score += 20.0
        scored.append((score, -index, mid))
    if not scored:
        return None
    scored.sort(reverse=True)
    return scored[0][2]


def recommend_model(
    model_ids: list[str], protocol: str = DEFAULT_API_PROTOCOL
) -> str | None:
    """Auto-pick a model appropriate for the active API protocol."""
    if protocol == "anthropic-messages":
        return _recommend_claude_model(model_ids)
    return recommend_deepseek_model(model_ids)


def resolve_model_id(requested: str, model_ids: list[str]) -> str:
    """Return the gateway-canonical id for ``requested`` (case-insensitive)."""
    if requested in model_ids:
        return requested
    by_lower = {mid.lower(): mid for mid in model_ids}
    if requested.lower() in by_lower:
        return by_lower[requested.lower()]
    raise ValueError(
        f"model {requested!r} 不在网关返回的列表里；可用模型: {', '.join(model_ids)}"
    )


# --------------------------------------------------------------------------- #
# apply
# --------------------------------------------------------------------------- #

def cmd_apply(args) -> None:
    require_git()
    root = resolve_target(args)
    st = state_dir(root)
    st.mkdir(parents=True, exist_ok=True)

    patch_files = sorted(PATCH_DIR.glob("*.patch"))
    if not patch_files:
        fail(f"no patches found in {PATCH_DIR}")
    log(f"Applying {len(patch_files)} patch(es) to {root}")

    applied, refreshed, skipped, failed = [], [], [], []

    def _err_line(text: str) -> str:
        lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
        return (lines[-1] if lines else "git apply failed")[:300]

    for pf in patch_files:
        rel = patch_relpath(pf)
        dest = root / rel
        bak = backup_dest(root, rel)

        if not dest.exists():
            failed.append((rel, "target file missing - wrong ARTEMIS version?"))
            continue

        if bak.exists():
            if sha256(dest) != sha256(bak):
                # Already patched. If the current patch reverses cleanly, the
                # file is up to date. Otherwise this patch changed since the
                # file was patched (or the file was edited): refresh it from
                # the pristine backup, keeping a copy of the old file first.
                reverse = run(
                    ["git", "apply", "--reverse", "--check", str(pf)], root
                )
                if reverse.returncode == 0:
                    skipped.append((rel, "already patched"))
                    continue
                saved = st / "refresh-backup" / rel
                saved.parent.mkdir(parents=True, exist_ok=True)
                saved.write_bytes(dest.read_bytes())
                dest.write_bytes(bak.read_bytes())
                check = run(["git", "apply", "--check", str(pf)], root)
                if check.returncode != 0:
                    dest.write_bytes(saved.read_bytes())
                    failed.append((rel, "refresh: " + _err_line(check.stderr)))
                    continue
                result = run(["git", "apply", str(pf)], root)
                if result.returncode != 0:
                    dest.write_bytes(saved.read_bytes())
                    failed.append((rel, "refresh: " + _err_line(result.stderr)))
                    continue
                refreshed.append(rel)
                continue
            # File matches its pristine backup: it was reverted (or never
            # patched). Re-apply below.
        else:
            bak.parent.mkdir(parents=True, exist_ok=True)
            bak.write_bytes(dest.read_bytes())

        check = run(["git", "apply", "--check", str(pf)], root)
        if check.returncode != 0:
            failed.append((rel, _err_line(check.stderr)))
            continue
        result = run(["git", "apply", str(pf)], root)
        if result.returncode != 0:
            failed.append((rel, _err_line(result.stderr)))
            continue
        applied.append(rel)

    for rel in applied:
        log(f"  applied  {rel}")
    for rel in refreshed:
        log(f"  refreshed {rel} (patch updated; old file kept under "
            f"{STATE_DIRNAME}/refresh-backup/)")
    for rel, why in skipped:
        log(f"  skipped  {rel} ({why})")
    for rel, why in failed:
        log(f"  FAILED   {rel}: {why}")

    log(
        f"Done: {len(applied)} applied, {len(refreshed)} refreshed, "
        f"{len(skipped)} skipped, {len(failed)} failed."
    )
    if failed:
        log("Patches did not apply cleanly - the target is probably a different")
        log("ARTEMIS version than the patches were generated against. Nothing was")
        log("changed for the failed files; backups were written to .artemis-switch/backup/.")
        sys.exit(1)

    log("")
    log("Code patches are in place. Next: set the backend with")
    log("  python switch.py mode --target <path> deepseek")
    log("and fill DEEPSEEK_API_KEY=... into <path>/.env yourself.")


# --------------------------------------------------------------------------- #
# deploy (clone upstream + install dependencies; adaptation is separate)
# --------------------------------------------------------------------------- #

def _last_line(text: str, default: str) -> str:
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return lines[-1] if lines else default


def _cannot_reach(repo: str) -> str:
    where = "GitHub" if "github.com" in repo.lower() else "上游仓库"
    return f"无法连接{where}（请确认 VPN / 网络后重试）"


def cmd_deploy(args) -> None:
    """Clone a fresh upstream checkout into an empty/new directory, then
    install its dependencies with ``uv sync``.

    Deliberately does NOT patch the code or switch the backend: deployment
    and "adapt to DeepSeek" are two separate actions (separate GUI buttons),
    so a deployed tree stays a pristine upstream clone until the user asks
    for adaptation.
    """
    require_git()
    repo = args.repo or DEPLOY_DEFAULT_REPO
    ref = args.ref or DEPLOY_DEFAULT_REF
    target = Path(args.target).expanduser().resolve()

    # Only an empty (or not yet existing) directory may be deployed into:
    # never touch an existing checkout or unrelated user files.
    if target.exists():
        if not target.is_dir():
            fail(f"目标已存在且不是目录: {target}")
        if any(target.iterdir()):
            if is_artemis_root(target):
                fail(
                    f"{target} 已经是一份 ARTEMIS 部署。\n"
                    "部署只接受空目录/新路径；切换 DeepSeek 请用现有的"
                    "「一键适配」/ apply + mode，不要重复部署。"
                )
            fail(f"{target} 不是空目录。请选择一个空文件夹或新路径，避免覆盖已有文件")

    # Reachability first: a clear "cannot connect" beats a long clone timeout.
    log(f"检查上游连通性: {repo} (分支 {ref})")
    try:
        probe = run(["git", "ls-remote", repo], Path.cwd(),
                    timeout=PROBE_TIMEOUT, env=GIT_ENV)
    except subprocess.TimeoutExpired:
        fail(f"{_cannot_reach(repo)}: 连接超时（{PROBE_TIMEOUT} 秒）")
    if probe.returncode != 0:
        fail(f"{_cannot_reach(repo)}: {_last_line(probe.stderr, 'git ls-remote failed')}")
    has_ref = any(
        line.endswith(f"refs/heads/{ref}") or line.endswith(f"refs/tags/{ref}")
        for line in probe.stdout.splitlines()
    )
    if not has_ref:
        fail(f"上游没有分支/标签 {ref!r}: {repo}")
    log("上游连接正常")

    target.parent.mkdir(parents=True, exist_ok=True)
    log(f"克隆最新代码到 {target} ...")
    code = _stream_run(
        ["git", "clone", "--depth", "1", "--branch", ref, repo, str(target)],
        cwd=target.parent, timeout=CLONE_TIMEOUT, label="git clone", env=GIT_ENV,
    )
    if code != 0:
        fail(
            f"git clone 失败（退出码 {code}）。"
            "请检查网络/VPN 后重试；未完成初始化的目录可删除后重来"
        )
    if not is_artemis_root(target):
        fail(
            f"克隆完成，但 {target} 不像 ARTEMIS 源码树"
            "（缺少 artemis/__init__.py 或 third_party/mobile_use）。"
            f"请确认 --repo 指向正确的仓库: {repo}"
        )
    head = run(["git", "log", "-1", "--format=%h %ad %s", "--date=short"], target)
    log(f"已检出: {head.stdout.strip() or 'unknown commit'}")

    if args.no_sync:
        log("已跳过依赖安装（--no-sync）")
    else:
        uv = shutil.which("uv")
        if not uv:
            fail(
                "找不到 uv，无法安装依赖。请先安装 uv（https://docs.astral.sh/uv/），"
                "或加 --no-sync 只克隆代码"
            )
        log("安装依赖: uv sync（可能需要几分钟）...")
        code = _stream_run([uv, "sync"], cwd=target,
                           timeout=SYNC_TIMEOUT, label="uv sync")
        if code != 0:
            fail(
                f"uv sync 失败（退出码 {code}）。代码已克隆到 {target}；"
                "修复网络后可在该目录手动重跑 uv sync"
            )

    log("")
    log(f"部署完成: {target}")
    log("下一步是独立的两步（GUI 对应「一键适配」+「② 密钥」）:")
    log(f"  python switch.py apply --target {target}")
    log(f"  python switch.py mode --target {target} deepseek")


# --------------------------------------------------------------------------- #
# mode (the daily switch)
# --------------------------------------------------------------------------- #

def _write_text_atomic(path: Path, text: str) -> None:
    """Write ``text`` via a sibling temp file + os.replace.

    A failed write leaves the previous file intact instead of truncating it
    halfway. Raises the original error after removing the temp file.
    """
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _ensure_env_lines(root: Path, warn_empty: bool = True) -> None:
    env = root / ".env"
    lines: list[str] = []
    if env.exists():
        lines = env.read_text(encoding="utf-8", errors="replace").splitlines()
    existing = {ln.split("=", 1)[0].strip() for ln in lines if "=" in ln}
    added = [ln for ln in DEEPSEEK_ENV_LINES if ln.split("=", 1)[0] not in existing]
    if added:
        if not lines or (lines and lines[-1] != ""):
            lines.append("")
        lines.append("# DeepSeek (managed by artemis-switch)")
        lines.extend(added)
        _write_text_atomic(env, "\n".join(lines) + "\n")
        log(f"  appended {len(added)} line(s) to {env.name}")
    else:
        log(f"  {env.name} already carries the DeepSeek lines")

    key_line = next((ln for ln in lines if ln.startswith("DEEPSEEK_API_KEY=")), "")
    val = key_line.split("=", 1)[1].strip() if "=" in key_line else ""
    if warn_empty and not val:
        log("  WARNING: DEEPSEEK_API_KEY is empty - fill it in .env before running tasks")


def _ensure_env_example_block(root: Path) -> None:
    ex = root / ENV_EXAMPLE
    if not ex.exists():
        return
    text = ex.read_text(encoding="utf-8", errors="replace")
    if "DEEPSEEK_API_KEY" in text:
        return
    block = "\n# DeepSeek (first-class provider; OpenAI-compatible API)\n" + "\n".join(
        DEEPSEEK_ENV_LINES
    )
    ex.write_text(text.rstrip("\n") + "\n" + block + "\n", encoding="utf-8")


def _set_env_keys(
    root: Path, updates: list[tuple[str, str]], quiet: bool = False
) -> None:
    """Apply several KEY=value updates to ``.env`` in one atomic write.

    Existing ``KEY=`` lines are replaced in place (no duplicates); missing
    ones are appended. Values are never logged or printed.
    """
    env = root / ".env"
    lines = env.read_text(encoding="utf-8", errors="replace").splitlines() if env.exists() else []
    appended_any = False
    for key_name, value in updates:
        replaced = False
        for i, ln in enumerate(lines):
            if ln.startswith(key_name + "="):
                lines[i] = f"{key_name}={value}"  # replace in place: no duplicate definitions
                replaced = True
                break
        if not replaced:
            if lines and lines[-1] != "" and not appended_any:
                lines.append("")
            lines.append(f"{key_name}={value}")
            appended_any = True
    _write_text_atomic(env, "\n".join(lines) + "\n")
    if not quiet:
        for key_name, value in updates:
            log(f"  {key_name} written to {env.name} (len={len(value)}, value not shown)")


def _set_env_key(root: Path, key_name: str, value: str, quiet: bool = False) -> None:
    """Write KEY_NAME=<value> into <root>/.env, preserving every other line."""
    _set_env_keys(root, [(key_name, value)], quiet=quiet)


def _read_key_from_stdin(prompt: str = "Paste the API key (input hidden): ") -> str:
    """Read the key without ever echoing it.

    Interactive console -> getpass (input is hidden at the console level);
    pipe or GUI StringIO -> read everything on stdin (no echo channel exists);
    a multi-line paste stays multi-line and then fails validation instead of
    being silently truncated to its first line;
    no stdin at all (windowed exe --cli) -> clear error instead of a hang.
    """
    if sys.stdin is not None and getattr(sys.stdin, "isatty", None) and sys.stdin.isatty():
        return getpass.getpass(prompt).strip()
    if sys.stdin is None:
        fail("no stdin available - use the GUI key card, or 'switch.py set-key'")
    return sys.stdin.read().strip()


def parse_connection_json(
    raw: str, protocol: str = DEFAULT_API_PROTOCOL
) -> tuple[str, str]:
    """Parse a New API ``newapi_channel_conn`` clipboard JSON -> (base, key).

    The common "copy connection info" format from New API is
    ``{"_type":"newapi_channel_conn","key":"sk-...","url":"https://host"}``.
    For OpenAI protocols New API exposes the API under ``/v1``, so a bare
    host from this format gets ``/v1`` appended (the one intentional /v1
    auto-append). For anthropic-messages the base is the API root without
    /v1, matching that protocol's convention.
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("empty connection JSON")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"not valid JSON ({exc.msg if hasattr(exc, 'msg') else exc})") from None
    if not isinstance(data, dict):
        raise ValueError("connection JSON must be an object")
    conn_type = data.get("_type")
    if conn_type is not None and conn_type != "newapi_channel_conn":
        raise ValueError(f"unsupported _type {conn_type!r} (expected 'newapi_channel_conn')")
    key = data.get("key")
    url = data.get("url")
    if not isinstance(key, str) or not key.strip():
        raise ValueError("connection JSON has no 'key'")
    if not isinstance(url, str) or not url.strip():
        raise ValueError("connection JSON has no 'url'")
    key = key.strip()
    if any(ch.isspace() for ch in key):
        raise ValueError("connection key contains whitespace")
    if any(not (0x21 <= ord(ch) <= 0x7E) for ch in key):
        raise ValueError("connection key contains non-ASCII or control characters")
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", key):
        raise ValueError("connection key looks like a full NAME=value environment line")
    cleaned_url = url.strip().strip("'\"").strip()
    if not cleaned_url:
        raise ValueError("connection JSON has an invalid 'url'")
    try:
        base, _notes = _prepare_base_url(url.strip(), protocol)
    except ValueError as exc:
        raise ValueError(f"connection JSON has an invalid 'url': {exc}") from None
    if (
        protocol != "anthropic-messages"
        and base != default_base_url(protocol)
        and urlparse(base).path in ("", "/")
    ):
        base = base.rstrip("/") + "/v1"
    return base, key


def _reset_model_for_default_base(root: Path) -> None:
    """Drop a saved custom model when the base goes back to the public default."""
    old_model = read_saved_model(root)
    if not old_model:
        return
    _clear_saved_model(root)
    if old_model != DEFAULT_DEEPSEEK_MODEL:
        if read_mode(root) == "deepseek":
            changed = _apply_model_to_configs(root, DEFAULT_DEEPSEEK_MODEL, old_model)
            log(f"  reset model name in {changed} config file(s)")
        log(f"DeepSeek model reset to template default: {DEFAULT_DEEPSEEK_MODEL}")


def cmd_import_connection(args) -> None:
    """Import New API connection JSON from stdin (key never echoed/printed)."""
    root = resolve_target(args)
    protocol = load_protocol(root)
    raw = _read_key_from_stdin("Paste the New API connection JSON (input hidden): ")
    try:
        base, key = parse_connection_json(raw, protocol)
    except ValueError as exc:
        fail(f"invalid connection JSON: {exc}")
    _ensure_env_lines(root, warn_empty=False)
    try:
        _set_env_keys(root, [("DEEPSEEK_BASE_URL", base), ("DEEPSEEK_API_KEY", key)])
    except Exception as exc:  # noqa: BLE001 - error text may embed the value
        fail(f"failed to write DeepSeek settings into .env ({type(exc).__name__})")
    if base == default_base_url(protocol):
        _reset_model_for_default_base(root)
    log("")
    log(f"DeepSeek API base URL: {base} (protocol: {protocol})")
    log("Next: fetch the gateway models (GUI 「获取模型」 or "
        f"'switch.py fetch-models deepseek --target {root}').")
    log(f"Verify with:  python switch.py verify --target {root}")


def _key_chars_error(value: str) -> str | None:
    """Return a readable reason when ``value`` cannot be stored as a key."""
    if any(ch.isspace() for ch in value):
        return "key contains spaces or newlines - looks like a copy-paste error (nothing written)"
    if any(not (0x21 <= ord(ch) <= 0x7E) for ch in value):
        return "key contains non-ASCII or control characters - check the paste (nothing written)"
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", value):
        return "looks like a full NAME=value environment line - paste only the key value (nothing written)"
    return None


def _validate_key_chars(value: str, error) -> None:
    """Reject unprintable / full-env-line values before they reach .env.

    Mirrors DeepSeek Harness: a typed key must be printable ASCII
    (``[\\x21-\\x7E]`` — what an HTTP header can carry); a pasted
    ``NAME=value`` environment line is flagged instead of stored verbatim.
    """
    message = _key_chars_error(value)
    if message:
        error(message)


def cmd_set_key(args) -> None:
    root = resolve_target(args)
    # The value arrives on stdin (never echoed/placed in argv) so it never
    # shows up in argv / process listings and never reaches the GUI log pane.
    value = _read_key_from_stdin()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1]  # user pasted a quoted value -> strip the quotes
    if not value:
        fail("empty key value (paste it and press Enter, or fill it in the GUI)")
    _validate_key_chars(value, fail)
    key_name = "DEEPSEEK_API_KEY" if args.key_name == "deepseek" else "GOOGLE_API_KEY"
    if args.key_name == "deepseek":
        _ensure_env_lines(root, warn_empty=False)  # DeepSeek block first, key lands below
    try:
        _set_env_key(root, key_name, value)
    except Exception as exc:  # noqa: BLE001 - error text may embed the value, never show it
        fail(f"failed to write {key_name} into .env ({type(exc).__name__})")
    log("")
    log(f"Verify with:  python switch.py verify --target {root}")


def _prepare_base_url(
    raw: str | None, protocol: str = DEFAULT_API_PROTOCOL
) -> tuple[str, list[str]]:
    """Validate and normalize an API base URL for ``protocol``.

    Returns ``(url, notes)`` and raises ValueError on bad input. This is
    purely mechanical input cleanup - never path guessing. The per-protocol
    base URL conventions mirror DSH:

    * openai-completions / openai-responses: the base URL is the API root
      INCLUDING the provider's version prefix (commonly /v1), because the
      OpenAI SDK appends /chat/completions or /responses itself;
    * anthropic-messages: the base URL is the API root WITHOUT /v1 (the
      Anthropic SDK appends /v1/messages); a trailing /v1 from a pasted
      Messages-style address is normalized away, matching DSH's
      ``messagesApiRoot`` normalization.

    Surrounding quotes/whitespace are stripped; a missing scheme gets
    ``https://`` (``http://`` for loopback hosts); a pasted full endpoint
    (``/chat/completions``, ``/responses``, ``/messages``, ``/models``) is
    reduced to its API root. For OpenAI protocols an Anthropic Messages root
    (``.../anthropic`` or api.anthropic.com) is rejected with a hint.
    """
    notes: list[str] = []
    value = (raw or "").strip().strip("'\"").strip()
    if not value:
        return default_base_url(protocol), notes
    if any(ch.isspace() for ch in value):
        raise ValueError("base URL contains whitespace - looks like a copy-paste error")
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:/", value) and not re.match(
        r"^[a-zA-Z][a-zA-Z0-9+.-]*://", value
    ):
        raise ValueError(
            f"invalid base URL {value!r}: expected http(s)://host/path"
        )
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", value):
        head = value.split("/", 1)[0].rsplit("@", 1)[-1]
        if head.startswith("["):
            hostname = head[1 : head.find("]")] if "]" in head else ""
            looks_like_host = bool(hostname)
        else:
            hostname = head.split(":", 1)[0]
            looks_like_host = "." in hostname or ":" in head or hostname.lower() == "localhost"
        hostname = hostname.lower()
        if not looks_like_host:
            raise ValueError(
                f"invalid base URL {value!r}: expected an absolute http(s) URL, "
                "e.g. https://relay.example.com/v1"
            )
        loopback = hostname in ("localhost", "0.0.0.0", "::1") or hostname.startswith("127.")
        scheme = "http" if loopback else "https"
        value = f"{scheme}://{value}"
        notes.append(f"no scheme given -> added {scheme}://")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(
            f"invalid base URL {value!r}: expected an absolute http(s) URL, "
            "e.g. https://relay.example.com/v1"
        )
    if not parsed.hostname:
        raise ValueError(f"invalid base URL {value!r}: missing host")
    try:
        parsed.port
    except ValueError:
        raise ValueError(f"invalid base URL {value!r}: invalid port") from None
    if parsed.username or parsed.password:
        raise ValueError("base URL must not embed user:pass@ credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("base URL must be the API root without query or fragment")
    value = value.rstrip("/")
    if protocol == "anthropic-messages":
        suffix_notes = {
            "/messages": "stripped trailing /messages (Anthropic Messages endpoint)",
            "/models": "stripped trailing /models",
            "/chat/completions": "stripped trailing /chat/completions",
            "/responses": "stripped trailing /responses",
        }
    else:
        suffix_notes = {
            "/chat/completions": "used the API base root (stripped trailing /chat/completions)",
            "/responses": "stripped trailing /responses (OpenAI Responses endpoint); "
                          "the OpenAI protocol uses the same API root",
            "/messages": "stripped trailing /messages (Anthropic Messages endpoint); "
                         "the OpenAI protocol uses the same API root",
            "/models": "used the API base root (stripped trailing /models)",
        }
    for suffix, note in suffix_notes.items():
        if value.lower().endswith(suffix):
            value = value[: -len(suffix)].rstrip("/")
            notes.append(note)
            break
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    path_clean = parsed.path.rstrip("/")
    if protocol == "anthropic-messages":
        if re.search(r"/v1$", path_clean, re.I):
            value = value[: -3].rstrip("/")
            notes.append(
                "removed trailing /v1 for anthropic-messages (base URL is the API "
                "root; the Anthropic SDK appends /v1/messages itself)"
            )
            parsed = urlparse(value)
            path_clean = parsed.path.rstrip("/")
        if host == "api.deepseek.com" and path_clean in ("", "/"):
            notes.append(
                "DeepSeek official Anthropic Messages endpoint is "
                "https://api.deepseek.com/anthropic (the SDK appends /v1/messages)"
            )
    else:
        if host == "api.anthropic.com" or re.search(
            r"(?:^|/)anthropic(?:/v\d+)?$", path_clean, re.I
        ):
            raise ValueError(
                "这是 Anthropic Messages 协议的地址（DSH / Claude Code 的 "
                "anthropic-messages 用这种，base URL 不带 /v1）；当前选择的协议是 "
                f"{protocol}，OpenAI Chat Completions / Responses 协议请改填服务商"
                "文档里的 API 根地址（DeepSeek 官方为 https://api.deepseek.com 或 "
                "https://api.deepseek.com/v1），或把协议切换到 anthropic-messages"
            )
        if value != default_base_url(protocol) and parsed.path in ("", "/"):
            notes.append(
                "bare host saved as entered (no /v1 added); check your provider's "
                "docs for the full API base URL (OpenAI protocol expects the "
                "version prefix such as /v1 inside the base URL) - fetch-models/verify "
                "test it exactly as configured"
            )
    return value, notes


def _normalize_base_url(
    raw: str | None, protocol: str = DEFAULT_API_PROTOCOL
) -> str:
    """CLI wrapper around ``_prepare_base_url``: logs notes, exits on error."""
    try:
        value, notes = _prepare_base_url(raw, protocol)
    except ValueError as exc:
        fail(str(exc))
    for note in notes:
        log(f"  NOTE: {note}")
    return value


def cmd_set_base_url(args) -> None:
    """Point the DeepSeek provider slot at a custom endpoint.

    The URL convention depends on the active API protocol (DSH-style):
    OpenAI protocols keep the version prefix (commonly /v1) inside the base
    URL; Anthropic Messages uses the API root without /v1. Passing
    ``--protocol`` selects and saves the protocol in the same step.
    Resetting to the protocol's default public endpoint also drops any saved
    custom model name.
    """
    root = resolve_target(args)
    try:
        protocol = (
            _normalize_protocol(args.protocol)
            if getattr(args, "protocol", None)
            else load_protocol(root)
        )
    except ValueError as exc:
        fail(str(exc))
    url = _normalize_base_url(args.url, protocol)
    _ensure_env_lines(root, warn_empty=False)
    updates = [("DEEPSEEK_BASE_URL", url)]
    if getattr(args, "protocol", None):
        updates.append(("DEEPSEEK_API_PROTOCOL", protocol))
    _set_env_keys(root, updates)
    if url == default_base_url(protocol):
        _reset_model_for_default_base(root)
    log("")
    log(f"DeepSeek API base URL: {url} (protocol: {protocol})")
    if protocol == "anthropic-messages":
        log("Anthropic Messages: ARTEMIS calls <base>/v1/messages via the Anthropic SDK.")
    elif protocol == "openai-responses":
        log("OpenAI Responses: ARTEMIS calls <base>/responses via the OpenAI SDK.")
    else:
        log("OpenAI Chat Completions: ARTEMIS calls <base>/chat/completions.")
    log(f"Verify with:  python switch.py verify --target {root}")


def cmd_set_protocol(args) -> None:
    """Select the wire protocol for the DeepSeek provider slot (DSH-style)."""
    root = resolve_target(args)
    try:
        protocol = _normalize_protocol(args.protocol)
    except ValueError as exc:
        fail(str(exc))
    old_protocol = load_protocol(root)
    current_base, _key = load_deepseek_env(root)
    notes: list[str] = []
    current_clean = current_base.rstrip("/")
    if current_clean in {default_base_url(p) for p in API_PROTOCOLS}:
        new_base = default_base_url(protocol)
    elif (
        protocol == "anthropic-messages"
        and current_clean.lower() == "https://api.deepseek.com/v1"
    ):
        # The /v1 form is a valid official OpenAI base; switching to Anthropic
        # must land on the Anthropic root, not the bare host.
        new_base = default_base_url("anthropic-messages")
    else:
        try:
            new_base, notes = _prepare_base_url(current_base, protocol)
        except ValueError as exc:
            fail(
                f"当前 DEEPSEEK_BASE_URL 不适用于 {protocol}: {exc}\n"
                f"请改用 set-base-url deepseek --protocol {protocol} --url <完整地址>"
            )
    _ensure_env_lines(root, warn_empty=False)
    _set_env_keys(
        root,
        [("DEEPSEEK_API_PROTOCOL", protocol), ("DEEPSEEK_BASE_URL", new_base)],
    )
    for note in notes:
        log(f"  NOTE: {note}")
    log(f"API protocol: {old_protocol} -> {protocol} ({PROTOCOL_LABELS.get(protocol, protocol)})")
    log(f"DeepSeek API base URL: {new_base}")
    saved = read_saved_model(root)
    if saved:
        log(
            f"  NOTE: saved model {saved!r} was kept; make sure it exists on this "
            "protocol (use fetch-models / set-model to pick another)"
        )
    log(f"Verify with:  python switch.py verify --target {root}")


def _write_model_choice(root: Path, model: str) -> None:
    """Persist the chosen model and apply it when deepseek mode is active."""
    old = read_saved_model(root)
    _store_saved_model(root, model)
    if read_mode(root) == "deepseek":
        changed = _apply_model_to_configs(root, model, old)
        if changed:
            log(f"  applied model name to {changed} config file(s)")
        else:
            log(f"  config files already use model {model}")
    else:
        log(
            "  current mode is not deepseek; the model is saved and will "
            "apply after 'mode deepseek'"
        )


def cmd_set_model(args) -> None:
    """Set (or reset) the DeepSeek model name used by the config templates."""
    root = resolve_target(args)
    raw = (args.model or "").strip().strip("'\"")
    if any(ch.isspace() for ch in raw):
        fail("model name contains whitespace - looks like a copy-paste error")
    old = read_saved_model(root)
    if not raw:
        _clear_saved_model(root)
        if old:
            if read_mode(root) == "deepseek":
                changed = _apply_model_to_configs(
                    root, DEFAULT_DEEPSEEK_MODEL, old
                )
                log(f"  reset model name in {changed} config file(s)")
            log(f"DeepSeek model reset to template default: {DEFAULT_DEEPSEEK_MODEL}")
        else:
            log(f"DeepSeek model is already the template default: {DEFAULT_DEEPSEEK_MODEL}")
        log("")
        log(f"Verify with:  python switch.py verify --target {root}")
        return
    log(f"DeepSeek model -> {raw}")
    _write_model_choice(root, raw)
    log("")
    log(f"Verify with:  python switch.py verify --target {root}")


def cmd_fetch_models(args) -> None:
    """Fetch the gateway's model list and select the DeepSeek model id.

    Reads DEEPSEEK_BASE_URL + DEEPSEEK_API_KEY from .env, requests
    ``<DEEPSEEK_BASE_URL>/models`` exactly as configured (no path guessing),
    lists the models and applies the requested ``--model`` or the
    auto-recommended DeepSeek flash model.
    """
    root = resolve_target(args)
    protocol = load_protocol(root)
    base, key = load_deepseek_env(root)
    if not key:
        fail(
            "DEEPSEEK_API_KEY is empty in .env - save the key first "
            "(GUI ② or 'switch.py set-key deepseek')"
        )
    log(f"Fetching model list from gateway: {base} (protocol: {protocol})")
    try:
        models = fetch_gateway_models(base, key, protocol=protocol)
    except GatewayError as exc:
        fail(str(exc))
    log(f"Found {len(models)} model(s):")
    for mid in models:
        log(f"  - {mid}")
    if args.model:
        requested = args.model.strip().strip("'\"")
        if any(ch.isspace() for ch in requested):
            fail("model name contains whitespace - looks like a copy-paste error")
        try:
            chosen = resolve_model_id(requested, models)
        except ValueError as exc:
            fail(str(exc))
        log(f"Using requested model: {chosen}")
    else:
        chosen = recommend_model(models, protocol)
        if not chosen:
            keyword = "claude" if protocol == "anthropic-messages" else "deepseek"
            fail(
                f"no model id containing '{keyword}' in the gateway list; "
                "pass --model <id> explicitly (see list above)"
            )
        log(f"Auto-selected model: {chosen}")
    _write_model_choice(root, chosen)
    log("")
    log(f"DeepSeek model set to: {chosen}")
    log(f"Verify with:  python switch.py verify --target {root}")


def cmd_mode(args) -> None:
    if args.mode not in ("deepseek", "native"):
        fail(f"unknown mode {args.mode!r} (expected deepseek|native)")
    root = resolve_target(args)
    st = state_dir(root)
    st.mkdir(parents=True, exist_ok=True)

    log(f"Switching {root} to mode: {args.mode}")
    for rel, native_tpl, ds_tpl in CONFIG_PAIRS:
        tpl = TEMPLATE_DIR / (ds_tpl if args.mode == "deepseek" else native_tpl)
        if not tpl.exists():
            fail(f"template missing: {tpl}")
        dest = root / rel
        if not dest.exists():
            log(f"  skipped {rel} (not present in this tree)")
            continue
        # Keep the original config once so mode switches stay reversible.
        first_seen = st / "config-backup" / rel
        if not first_seen.exists():
            first_seen.parent.mkdir(parents=True, exist_ok=True)
            first_seen.write_bytes(dest.read_bytes())
        dest.write_bytes(tpl.read_bytes())
        log(f"  wrote   {rel} <- {tpl.name}")

    if args.mode == "deepseek":
        saved_model = read_saved_model(root)
        if saved_model and saved_model != DEFAULT_DEEPSEEK_MODEL:
            changed = _apply_model_to_configs(
                root, saved_model, DEFAULT_DEEPSEEK_MODEL
            )
            log(f"  applied saved DeepSeek model: {saved_model} ({changed} config file(s))")
        _ensure_env_lines(root)
        _ensure_env_example_block(root)
    else:
        log("  .env left untouched (both keys can coexist; fill GOOGLE_API_KEY for native)")

    (st / MODE_FILE).write_text(args.mode + "\n", encoding="utf-8")
    log("")
    log("Switch complete. Verify with:")
    log(f"  python switch.py verify --target {root}")


# --------------------------------------------------------------------------- #
# version
# --------------------------------------------------------------------------- #

def cmd_version(_args) -> None:
    log(f"artemis-switch {VERSION}")


# --------------------------------------------------------------------------- #
# status
# --------------------------------------------------------------------------- #

def cmd_status(args) -> None:
    root = resolve_target(args)
    st = state_dir(root)
    mode = read_mode(root)
    saved_model = read_saved_model(root)
    log(f"Target : {root}")
    log(f"Mode   : {mode or 'not set (pristine upstream)'}")
    protocol = load_protocol(root)
    log(f"Protocol: {protocol} ({PROTOCOL_LABELS.get(protocol, protocol)})")
    log(f"Model  : {saved_model or DEFAULT_DEEPSEEK_MODEL + ' (template default)'}")

    log("Patches:")
    if not (st / "backup").exists():
        log("  (none applied - run 'apply' first)")
    for pf in sorted(PATCH_DIR.glob("*.patch")):
        rel = patch_relpath(pf)
        bak = backup_dest(root, rel)
        if not bak.exists():
            log(f"  [ ] {rel}")
            continue
        dest = root / rel
        if not dest.exists():
            log(f"  [missing] {rel}")
            continue
        state = "patched" if sha256(dest) != sha256(bak) else "reverted"
        log(f"  [{'x' if state == 'patched' else ' '}] {rel} ({state})")

    env = root / ".env"
    log(f".env   : {'present' if env.exists() else 'missing'}")
    if env.exists():
        for key in ("DEEPSEEK_API_KEY", "GOOGLE_API_KEY"):
            line = next(
                (ln for ln in env.read_text(encoding="utf-8", errors="replace").splitlines()
                 if ln.startswith(f"{key}=")),
                "",
            )
            val = line.split("=", 1)[1].strip() if "=" in line else ""
            log(f"         {key}: {'set (len=%d)' % len(val) if val else 'EMPTY'}")


# --------------------------------------------------------------------------- #
# verify
# --------------------------------------------------------------------------- #

def cmd_verify(args) -> None:
    root = resolve_target(args)
    mode = read_mode(root)
    py = args.python
    if not py:
        for candidate in (
            root / ".venv" / "Scripts" / "python.exe",
            root / ".venv" / "bin" / "python",
        ):
            if candidate.exists():
                py = str(candidate)
                break
        py = py or "python"
    log(f"Running verification against mode={mode or 'pristine'} with python={py}")
    script = TOOL_DIR / "verify.py"
    # -P (safe path, Python 3.11+): the frozen exe unpacks verify.py into the
    # PyInstaller _MEI directory, which also contains the exe's own
    # version-specific extension modules (e.g. python313.dll / _socket.pyd).
    # Without -P, Python prepends the script directory (_MEI) to sys.path, so
    # the target venv's interpreter (possibly 3.12) imports those mismatched
    # 3.13 .pyd files and dies with
    # "Module use of python313.dll conflicts with this version of Python".
    # ARTEMIS itself requires Python >=3.12, so -P is always supported here.
    cmd = [py, "-P", str(script), "--target", str(root)]
    if args.no_live:
        cmd.append("--no-live")
    # Stream the child's output live (the GUI log pane shows OK 1..5 as they
    # happen) and hard-bound the wait so a hung live call can never leave the
    # GUI stuck in its busy state.
    proc = subprocess.Popen(
        cmd, cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )

    def _pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)

    t = threading.Thread(target=_pump, daemon=True)
    t.start()
    try:
        proc.wait(timeout=180)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        t.join(timeout=5)
        fail("verification timed out after 180s (network? retry or use --no-live)")
    t.join(timeout=5)
    sys.exit(proc.returncode)


# --------------------------------------------------------------------------- #
# revert
# --------------------------------------------------------------------------- #

def cmd_revert(args) -> None:
    require_git()
    root = resolve_target(args)
    st = state_dir(root)
    backups = st / "backup"
    if not backups.exists():
        log("Nothing to revert (no backups found).")
        return
    log(f"Restoring backed-up files in {root}")
    restored = 0
    for bak in sorted(backups.rglob("*")):
        if not bak.is_file():
            continue
        rel = bak.relative_to(backups).as_posix()
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(bak.read_bytes())
        log(f"  restored {rel}")
        restored += 1
    log(f"Restored {restored} file(s).")

    cfg_backup = st / "config-backup"
    if cfg_backup.exists():
        for bak in sorted(cfg_backup.rglob("*")):
            if not bak.is_file():
                continue
            rel = bak.relative_to(cfg_backup).as_posix()
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(bak.read_bytes())
            log(f"  restored config {rel}")
    (st / MODE_FILE).unlink(missing_ok=True)
    (st / MODEL_FILE).unlink(missing_ok=True)
    log("Backups kept under .artemis-switch/ - delete that folder to fully clean up.")


# --------------------------------------------------------------------------- #
# gen-patches (dev convenience: regenerate patches + templates from an
# adapted repo like the one this tool was extracted from)
# --------------------------------------------------------------------------- #

GEN_FILES = [
    "artemis/config/constants.py",
    "artemis/config/llm.py",
    "artemis/config/settings.py",
    "artemis/llm/router.py",
    "artemis/services/llm.py",
    "artemis/agents/flash/summarizer.py",
    "artemis/memory/chunking.py",
    "artemis/utils/credentials_validator.py",
    "artemis/core/diagnostics/probes/credentials_probe.py",
    "apps/admin_console/routers/system.py",
    "artemis/interfaces/cli/commands/init.py",
    "third_party/mobile_use/config/llm.py",
    "artemis/clients/accessibility_client.py",
    "artemis/data_engine/storage.py",
]


def cmd_gen_patches(args) -> None:
    require_git()
    repo = Path(args.repo).resolve()
    if not is_artemis_root(repo):
        fail(f"{repo} does not look like an ARTEMIS source tree")
    if not (repo / ".git").exists():
        fail(f"{repo} is not a git repository")

    PATCH_DIR.mkdir(parents=True, exist_ok=True)
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    log(f"Regenerating patches from {repo} (diff vs HEAD)")
    for rel in GEN_FILES:
        diff = run(["git", "diff", "HEAD", "--", rel], repo)
        if not diff.stdout.strip():
            log(f"  no diff for {rel}")
            continue
        out = PATCH_DIR / (rel.replace("/", "__") + ".patch")
        out.write_text(diff.stdout, encoding="utf-8")
        log(f"  wrote {out.name}")

    # Native templates from git HEAD, deepseek templates from the working tree
    # with provider "openai" upgraded to the first-class "deepseek".
    for rel, native_name, ds_name in CONFIG_PAIRS:
        native = run(["git", "show", f"HEAD:{rel}"], repo)
        if native.returncode == 0:
            (TEMPLATE_DIR / native_name).write_text(native.stdout, encoding="utf-8")
        src = repo / rel
        if src.exists():
            text = src.read_text(encoding="utf-8")
            (TEMPLATE_DIR / ds_name).write_text(
                text.replace('"provider": "openai"', '"provider": "deepseek"'),
                encoding="utf-8",
            )
        log(f"  templates for {rel}")

    env_example = repo / ENV_EXAMPLE
    if env_example.exists():
        (TEMPLATE_DIR / "env.example.deepseek").write_text(
            env_example.read_text(encoding="utf-8"), encoding="utf-8"
        )
    log("Done.")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

VERSION = "1.1.3"  # single source of truth: GUI title, `version` command and exe file info


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="switch.py",
        description="ARTEMIS DeepSeek provider switcher (ccswitch-style).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_version = sub.add_parser("version", help="show the tool version")
    p_version.set_defaults(func=cmd_version)

    p_deploy = sub.add_parser(
        "deploy",
        help="clone the latest ARTEMIS into an empty/new directory and install dependencies",
    )
    p_deploy.add_argument("--target", required=True, help="empty or not-yet-existing directory")
    p_deploy.add_argument(
        "--repo", default=None,
        help=f"upstream git URL (default: {DEPLOY_DEFAULT_REPO})",
    )
    p_deploy.add_argument(
        "--ref", default=None,
        help=f"branch or tag to clone (default: {DEPLOY_DEFAULT_REF} = latest)",
    )
    p_deploy.add_argument(
        "--no-sync", action="store_true",
        help="skip 'uv sync' (clone only; install dependencies yourself)",
    )
    p_deploy.set_defaults(func=cmd_deploy)

    p_base = sub.add_parser(
        "set-base-url",
        help="set a custom DeepSeek API base URL (OpenAI-compatible relay/gateway)",
    )
    p_base.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_base.add_argument(
        "provider", choices=["deepseek"],
        help="which provider (currently only 'deepseek')",
    )
    p_base.add_argument(
        "--url", default=None,
        help="API base root from your provider's docs "
             "(OpenAI protocols: e.g. https://relay.example.com/v1; "
             "anthropic-messages: the API root without /v1, "
             "e.g. https://api.deepseek.com/anthropic); "
             "omit or pass '' to reset to the protocol default",
    )
    p_base.add_argument(
        "--protocol", default=None, choices=list(API_PROTOCOLS),
        help="also select/save the API protocol (DSH-style base URL convention "
             "is applied for that protocol)",
    )
    p_base.set_defaults(func=cmd_set_base_url)

    p_proto = sub.add_parser(
        "set-protocol",
        help="select the API protocol for the DeepSeek provider slot "
             "(openai-completions | anthropic-messages | openai-responses)",
    )
    p_proto.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_proto.add_argument(
        "provider", choices=["deepseek"],
        help="which provider (currently only 'deepseek')",
    )
    p_proto.add_argument("protocol", choices=list(API_PROTOCOLS))
    p_proto.set_defaults(func=cmd_set_protocol)

    p_fetch = sub.add_parser(
        "fetch-models",
        help="fetch the gateway's model list and select the DeepSeek model id",
    )
    p_fetch.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_fetch.add_argument(
        "provider", choices=["deepseek"],
        help="which provider (currently only 'deepseek')",
    )
    p_fetch.add_argument(
        "--model", default=None,
        help="model id to use; omit to auto-pick the recommended DeepSeek flash model",
    )
    p_fetch.set_defaults(func=cmd_fetch_models)

    p_model = sub.add_parser(
        "set-model",
        help="set the DeepSeek model name offline (no network; persists across mode switches)",
    )
    p_model.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_model.add_argument(
        "provider", choices=["deepseek"],
        help="which provider (currently only 'deepseek')",
    )
    p_model.add_argument(
        "--model", default=None,
        help="model id; omit or pass '' to reset to the template default "
             f"({DEFAULT_DEEPSEEK_MODEL})",
    )
    p_model.set_defaults(func=cmd_set_model)

    p_apply = sub.add_parser("apply", help="apply code patches to a fresh clone (one-time)")
    p_apply.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_apply.set_defaults(func=cmd_apply)

    p_mode = sub.add_parser("mode", help="toggle the active backend (config-level switch)")
    p_mode.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_mode.add_argument("mode", choices=["deepseek", "native"])
    p_mode.set_defaults(func=cmd_mode)

    p_key = sub.add_parser(
        "set-key", help="write an API key into <target>/.env (value on stdin, never echoed)"
    )
    p_key.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_key.add_argument("key_name", choices=["deepseek", "google"], help="which key to write")
    p_key.set_defaults(func=cmd_set_key)

    p_conn = sub.add_parser(
        "import-connection",
        help="import New API newapi_channel_conn JSON from stdin "
             "(writes DEEPSEEK_API_KEY and DEEPSEEK_BASE_URL)",
    )
    p_conn.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_conn.set_defaults(func=cmd_import_connection)

    p_status = sub.add_parser("status", help="show mode, patch state and env key presence")
    p_status.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_status.set_defaults(func=cmd_status)

    p_verify = sub.add_parser("verify", help="run live non-device checks for the active mode")
    p_verify.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_verify.add_argument(
        "--python",
        default=None,
        help="python interpreter of the target venv (default: <target>/.venv)",
    )
    p_verify.add_argument("--no-live", action="store_true", help="skip the live completion call")
    p_verify.set_defaults(func=cmd_verify)

    p_revert = sub.add_parser("revert", help="restore backed-up source files and pre-switch config")
    p_revert.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_revert.set_defaults(func=cmd_revert)

    p_gen = sub.add_parser(
        "gen-patches",
        help="dev: regenerate patches/templates from an adapted ARTEMIS repo",
    )
    p_gen.add_argument("--repo", required=True, help="path to the adapted ARTEMIS repo")
    p_gen.set_defaults(func=cmd_gen_patches)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
