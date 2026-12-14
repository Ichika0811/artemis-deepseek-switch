#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ARTEMIS DeepSeek provider switcher (ccswitch-style).

Turns a fresh upstream ARTEMIS git clone into a DeepSeek-adapted install,
then provides a switch to toggle the active LLM backend between DeepSeek and
the native Google Gemini configuration.

Design:
  * ``apply``   - one-time step. Applies the provider-agnostic code patches
                  (DeepSeek first-class provider, universal LLM factories for
                  auxiliary nodes, DeepSeek message sanitizer, config-following
                  judge). Every patched file is backed up first. The patches
                  are harmless in native mode, so this is done once.
  * ``mode``    - the daily switch. Rewrites ONLY the config files
                  (config/artemis.jsonc + artemis/resources/config/artemis.jsonc)
                  between the DeepSeek and the native (Gemini) templates, and
                  makes sure .env carries the DeepSeek lines. Instant and
                  reversible; source files are never touched.
  * ``status``  - shows the active mode, patch state and env key presence.
  * ``verify``  - runs live, non-device checks against the active backend
                  (config parse, credential resolution, client construction,
                  one real completion).
  * ``revert``  - restores the backed-up source files and the native config.
  * ``set-key`` - writes DEEPSEEK_API_KEY / GOOGLE_API_KEY into
                  <target>/.env. The value arrives on stdin -- interactively
                  via a no-echo console read, from the GUI as a StringIO
                  feed -- and is never printed, logged or placed in argv.

Requirements: Python 3.10+ (stdlib only for this script), git on PATH.
The target must be a git clone of upstream ARTEMIS.

Secrets: key values are only written into <target>/.env; they are never
printed, logged, placed in argv, or sent anywhere else.
"""

import argparse
import getpass
import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

# Frozen (PyInstaller onefile) builds extract bundled data to _MEIPASS;
# source runs resolve the tool directory from this file's location.
TOOL_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
PATCH_DIR = TOOL_DIR / "patches"
TEMPLATE_DIR = TOOL_DIR / "templates"
STATE_DIRNAME = ".artemis-switch"
MODE_FILE = "mode.txt"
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

DEEPSEEK_ENV_LINES = [
    "DEEPSEEK_API_KEY=",
    f"DEEPSEEK_BASE_URL={DEFAULT_DEEPSEEK_BASE_URL}",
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
    """patches/artemis_config_constants.py.patch -> artemis/config/constants.py"""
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

    applied, skipped, failed = [], [], []
    for pf in patch_files:
        rel = patch_relpath(pf)
        dest = root / rel
        bak = backup_dest(root, rel)

        if bak.exists():
            if sha256(dest) != sha256(bak):
                skipped.append((rel, "already patched"))
                continue
            # File matches its pristine backup: it was reverted (or never
            # patched). Re-apply below.
        if not dest.exists():
            failed.append((rel, "target file missing - wrong ARTEMIS version?"))
            continue

        bak.parent.mkdir(parents=True, exist_ok=True)
        bak.write_bytes(dest.read_bytes())

        check = run(["git", "apply", "--check", str(pf)], root)
        if check.returncode != 0:
            failed.append((rel, check.stderr.strip().splitlines()[-1][:300]))
            continue
        result = run(["git", "apply", str(pf)], root)
        if result.returncode != 0:
            failed.append((rel, result.stderr.strip().splitlines()[-1][:300]))
            continue
        applied.append(rel)

    for rel in applied:
        log(f"  applied  {rel}")
    for rel, why in skipped:
        log(f"  skipped  {rel} ({why})")
    for rel, why in failed:
        log(f"  FAILED   {rel}: {why}")

    log(f"Done: {len(applied)} applied, {len(skipped)} skipped, {len(failed)} failed.")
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
        env.write_text("\n".join(lines) + "\n", encoding="utf-8")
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


def _set_env_key(root: Path, key_name: str, value: str) -> None:
    """Write KEY_NAME=<value> into <root>/.env, preserving every other line.

    Contract:
      * an existing "KEY_NAME=" line is replaced in place -- no duplicates;
      * a missing line is appended at the end (blank line first if needed);
      * the value itself must NEVER be logged or printed;
      * output is utf-8 and ends with a single trailing newline.
    """
    env = root / ".env"
    lines = env.read_text(encoding="utf-8", errors="replace").splitlines() if env.exists() else []
    replaced = False
    for i, ln in enumerate(lines):
        if ln.startswith(key_name + "="):
            lines[i] = f"{key_name}={value}"  # replace in place: no duplicate definitions
            replaced = True
            break
    if not replaced:
        if lines and lines[-1] != "":
            lines.append("")
        lines.append(f"{key_name}={value}")
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"  {key_name} written to {env.name} (len={len(value)}, value not shown)")


def _read_key_from_stdin() -> str:
    """Read the key without ever echoing it.

    Interactive console -> getpass (input is hidden at the console level);
    pipe or GUI StringIO -> plain readline (no echo channel exists there);
    no stdin at all (windowed exe --cli) -> clear error instead of a hang.
    """
    if sys.stdin is not None and getattr(sys.stdin, "isatty", None) and sys.stdin.isatty():
        return getpass.getpass("Paste the API key (input hidden): ").strip()
    if sys.stdin is None:
        fail("no stdin available - use the GUI key card, or 'python switch.py set-key'")
    return sys.stdin.readline().strip()


def cmd_set_key(args) -> None:
    root = resolve_target(args)
    # The value arrives on stdin (first line only) so it never shows up in
    # argv / process listings and never reaches the GUI log pane.
    value = _read_key_from_stdin()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1]  # user pasted a quoted value -> strip the quotes
    if not value:
        fail("empty key value (paste it and press Enter, or fill it in the GUI)")
    if any(ch.isspace() for ch in value):
        fail("key contains spaces or newlines - looks like a copy-paste error (nothing written)")
    key_name = "DEEPSEEK_API_KEY" if args.key_name == "deepseek" else "GOOGLE_API_KEY"
    if args.key_name == "deepseek":
        _ensure_env_lines(root, warn_empty=False)  # DeepSeek block first, key lands below
    try:
        _set_env_key(root, key_name, value)
    except Exception as exc:  # noqa: BLE001 - error text may embed the value, never show it
        fail(f"failed to write {key_name} into .env ({type(exc).__name__})")
    log("")
    log(f"Verify with:  python switch.py verify --target {root}")


def _normalize_base_url(raw: str | None) -> str:
    """Validate and normalize an OpenAI-compatible API base URL.

    Empty/None resets to the public DeepSeek endpoint. A trailing
    ``/chat/completions`` is stripped because ChatOpenAI appends it itself.
    """
    value = (raw or "").strip().strip("'\"").strip()
    if not value:
        return DEFAULT_DEEPSEEK_BASE_URL
    if any(ch.isspace() for ch in value):
        fail("base URL contains whitespace - looks like a copy-paste error")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        fail(
            f"invalid base URL {value!r}: expected an absolute http(s) URL, "
            "e.g. https://gateway.example.com/v1"
        )
    value = value.rstrip("/")
    if value.endswith("/chat/completions"):
        log("  NOTE: used the API base root (stripped trailing /chat/completions)")
        value = value[: -len("/chat/completions")].rstrip("/")
    return value


def cmd_set_base_url(args) -> None:
    """Point the DeepSeek provider at a custom OpenAI-compatible gateway.

    The company/self-hosted gateway must speak the OpenAI chat-completions
    protocol: ARTEMIS calls ``<base>/chat/completions`` with the DeepSeek
    model names from the config.
    """
    root = resolve_target(args)
    url = _normalize_base_url(args.url)
    _ensure_env_lines(root, warn_empty=False)
    _set_env_key(root, "DEEPSEEK_BASE_URL", url)
    log("")
    log(f"DeepSeek API base URL: {url}")
    log("The gateway must be OpenAI-compatible (ARTEMIS calls <base>/chat/completions).")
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
    log(f"Target : {root}")
    log(f"Mode   : {mode or 'not set (pristine upstream)'}")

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
    cmd = [py, str(script), "--target", str(root)]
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

VERSION = "1.1.0"  # single source of truth: GUI title, `version` command and exe file info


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
        help="set a custom DeepSeek API base URL (OpenAI-compatible gateway)",
    )
    p_base.add_argument("--target", required=True, help="path to the ARTEMIS clone root")
    p_base.add_argument(
        "provider", choices=["deepseek"],
        help="which provider (currently only 'deepseek')",
    )
    p_base.add_argument(
        "--url", default=None,
        help="API base root, e.g. https://gateway.example.com/v1; "
             "omit or pass '' to reset to the default https://api.deepseek.com",
    )
    p_base.set_defaults(func=cmd_set_base_url)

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

    p_revert = sub.add_parser("revert", help="restore backed-up files and native config")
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
