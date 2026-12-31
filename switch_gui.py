#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Desktop app for artemis-switch (ccswitch-style), Qt edition.

Packaged with PyInstaller as a double-clickable ``Artemis-Switch.exe``;
also runs as a plain script. Every action executes the tested ``switch.py``
logic in-process (worker thread + redirected stdout), so the app and the CLI
can never drift apart. Keys typed in the GUI travel to switch.py on stdin
(in-process StringIO) and are written straight into <target>/.env; they are
never displayed, logged or sent anywhere else, the input field is cleared on
save and a matching clipboard copy is wiped.

Qt binding: PySide6 if present, else PyQt5 (PyQt6 is not supported).
Run:  python switch_gui.py

Only one GUI instance may run per user: the first one listens on a local
named pipe and a second launch simply raises the existing window instead of
opening a duplicate (repeated double-clicks on the exe are safe). ``--cli``
calls never take the lock, so the CLI keeps working while the GUI is open.
"""

import getpass
import io
import os
import subprocess
import sys
import time
from pathlib import Path
from string import Template

try:
    from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets
    Signal = QtCore.Signal
except ImportError:
    # PyQt6 is intentionally skipped: this UI uses PyQt5-style unscoped
    # enums (QtGui.QPalette.Window, QMessageBox.Yes, ...), which PyQt6 removed.
    from PyQt5 import QtCore, QtGui, QtNetwork, QtWidgets
    Signal = QtCore.pyqtSignal

import switch  # noqa: E402  (bundled as a module by PyInstaller)

APP_NAME = "ARTEMIS DeepSeek 切换工具"
ORG_NAME = "artemis-switch"
# Explicit Windows AppUserModelID: without one the taskbar can treat the
# window as a generic python/PyInstaller process and show no/blank app icon.
APP_USER_MODEL_ID = "Ichika0811.ArtemisSwitch"
# Single-instance pipe name, scoped per user so different Windows accounts
# don't block each other. The pipe dies with its process: a crash or a kill
# can never leave a stale lock behind (unlike a lock file).
SINGLE_INSTANCE_NAME = f"artemis-switch-gui-{getpass.getuser()}"

# --------------------------------------------------------------------------- #
# theme (dark, developer-tool style)
# --------------------------------------------------------------------------- #
# Every color lives here exactly once: the stylesheet is rendered from this
# dict and tests/test_layout.py reads the same values for its pixel
# assertions, so a theme edit can never drift between UI and tests.
PALETTE = {
    # surfaces: matte graphite chassis (bench-instrument palette)
    "page_bg": "#0e1013",
    "card_bg": "#16191e",
    "card_border": "#2a3038",
    "card_title": "#f1f3f6",
    "text": "#e7eaee",             # default foreground
    "muted": "#8e97a4",            # hints / secondary text
    "placeholder": "#6d7582",
    # header plate (quiet two-tone graphite, not a gradient banner)
    "header_left": "#1a1d22",
    "header_right": "#22262c",
    "header_border": "#30363f",
    "header_subtitle": "#98a1ad",
    # inputs
    "input_bg": "#0b0d10",
    "input_border": "#2e343e",
    "input_hover": "#414955",
    # signal accent (glacier teal): primary action, focus and checked state only
    "accent": "#4fb3c4",
    "accent_strong": "#3596a8",
    "primary_top": "#67cddd",
    "primary_hover": "#7ad6e4",
    "primary_pressed": "#2a7f8f",
    "primary_text": "#081315",
    "primary_disabled_bg": "#1c2a2e",
    "primary_disabled_text": "#5f747a",
    # secondary / default buttons
    "secondary_bg": "#1b1f25",
    "secondary_hover": "#232831",
    "secondary_pressed": "#2a3039",
    "secondary_border": "#343b45",
    "button_disabled_bg": "#15181c",
    "button_disabled_text": "#616a76",
    "button_disabled_border": "#252a31",
    # danger
    "danger_bg": "#1d1414",
    "danger_text": "#e06c6c",
    "danger_border": "#4d2a2a",
    "danger_hover_bg": "#27191a",
    "danger_pressed_bg": "#322022",
    # checkbox
    "check_border": "#525c69",
    # log pane (darkest surface — recedes behind the panels)
    "log_bg": "#090b0d",
    "log_border": "#262b32",
    "log_text": "#c7ced8",
    # misc
    "scroll_handle": "#343b45",
    "scroll_handle_hover": "#4a5360",
    "tooltip_bg": "#1c2026",
    "tooltip_border": "#3b434e",
    # status lamp plates: background / text / border per state
    "badge_deepseek": "#17261f",
    "badge_deepseek_text": "#74d3a1",
    "badge_deepseek_border": "#2e5a46",
    "badge_native": "#172330",
    "badge_native_text": "#82b8e8",
    "badge_native_border": "#2f4d6b",
    "badge_none": "#1c2026",
    "badge_none_text": "#9aa3af",
    "badge_none_border": "#3a424d",
    "status_ok": "#74d3a1",
}

_QSS_TEMPLATE = """
* { font-family: "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif; font-size: 13px; }
QWidget { background: $page_bg; color: $text; }
QToolTip { background: $tooltip_bg; color: $text; border: 1px solid $tooltip_border;
           padding: 4px 8px; }
#header { background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
          stop:0 $header_left, stop:1 $header_right);
          border: 1px solid $header_border; border-left: 3px solid $accent;
          border-radius: 6px; }
#header QLabel { background: transparent; }
#title { color: $card_title; font-size: 20px; font-weight: 600; }
#subtitle { color: $header_subtitle; font-size: 12px; }
#modeBadge { border-radius: 4px; padding: 5px 12px; font-weight: 600; font-size: 12px;
             border: 1px solid $badge_none_border; }
#modeBadge[state="deepseek"] { background: $badge_deepseek; color: $badge_deepseek_text;
                               border-color: $badge_deepseek_border; }
#modeBadge[state="native"]   { background: $badge_native; color: $badge_native_text;
                               border-color: $badge_native_border; }
#modeBadge[state="none"]     { background: $badge_none; color: $badge_none_text;
                               border-color: $badge_none_border; }
QFrame#card { background: $card_bg; border: 1px solid $card_border; border-radius: 6px; }
QFrame#card QLabel { background: transparent; }
QFrame#cardSep { background: $card_border; border: none; }
QScrollArea#mainScroll { background: $page_bg; border: none; }
QScrollArea#mainScroll > QWidget > QWidget { background: $page_bg; }
#cardTitle { color: $card_title; font-weight: 600; font-size: 14px; }
#fieldLabel { color: $muted; font-family: "Cascadia Mono", Consolas, monospace;
              font-size: 12px; }
#hint { color: $muted; font-size: 12px; }
QLineEdit { background: $input_bg; border: 1px solid $input_border; border-radius: 5px;
            padding: 7px 10px; selection-background-color: $accent_strong;
            selection-color: $primary_text; }
QLineEdit:hover { border-color: $input_hover; }
QLineEdit:focus { border: 1px solid $accent; }
QComboBox { background: $input_bg; border: 1px solid $input_border; border-radius: 5px;
            padding: 7px 10px; color: $text; selection-background-color: $accent_strong;
            selection-color: $primary_text; }
QComboBox:hover { border-color: $input_hover; }
QComboBox:focus { border-color: $accent; }
QComboBox QAbstractItemView { background: $input_bg; color: $text;
            border: 1px solid $input_border;
            selection-background-color: $accent_strong; selection-color: $primary_text; }
QComboBox QAbstractItemView::item { padding: 6px 10px; }
QListWidget { background: $input_bg; border: 1px solid $input_border; border-radius: 5px;
              padding: 4px; outline: none; }
QListWidget::item { padding: 6px 8px; border-radius: 3px; }
QListWidget::item:hover { background: $secondary_hover; }
QListWidget::item:selected { background: $accent_strong; color: $primary_text; }
QPushButton { background: $secondary_bg; color: $text; border: 1px solid $secondary_border;
              border-radius: 5px; padding: 8px 16px; font-weight: 500; }
QPushButton:hover { background: $secondary_hover; border-color: $input_hover; }
QPushButton:focus { border-color: $accent; }
QPushButton:pressed { background: $secondary_pressed; }
QPushButton:disabled { background: $button_disabled_bg; color: $button_disabled_text;
                       border-color: $button_disabled_border; }
QPushButton#primary { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                      stop:0 $primary_top, stop:1 $accent_strong); color: $primary_text;
                      border: none; font-weight: 600; }
QPushButton#primary:hover { background: $primary_hover; }
QPushButton#primary:pressed { background: $primary_pressed; }
QPushButton#primary:disabled { background: $primary_disabled_bg;
                               color: $primary_disabled_text; }
QPushButton#secondary { background: $secondary_bg; color: $text;
                        border: 1px solid $secondary_border; }
QPushButton#secondary:hover { background: $secondary_hover; border-color: $input_hover; }
QPushButton#secondary:pressed { background: $secondary_pressed; }
QPushButton#secondary:disabled { background: $button_disabled_bg;
                                 color: $button_disabled_text;
                                 border-color: $button_disabled_border; }
QPushButton#danger { background: $danger_bg; color: $danger_text;
                     border: 1px solid $danger_border; }
QPushButton#danger:hover { background: $danger_hover_bg; border-color: $danger_text; }
QPushButton#danger:pressed { background: $danger_pressed_bg; }
QCheckBox { background: transparent; spacing: 6px; color: $text; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid $check_border;
                       border-radius: 3px; background: $input_bg; }
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent; }
QPlainTextEdit#log { background: $log_bg; color: $log_text; border: 1px solid $log_border;
                     border-radius: 6px;
                     font-family: "Cascadia Mono", Consolas, monospace; font-size: 12px;
                     padding: 10px; selection-background-color: $accent_strong;
                     selection-color: $primary_text; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: $scroll_handle; border-radius: 3px;
                              min-height: 24px; }
QScrollBar::handle:vertical:hover { background: $scroll_handle_hover; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""

QSS = Template(_QSS_TEMPLATE).substitute(PALETTE)


def _resource(name: str) -> str:
    """Path to a bundled data file (works frozen via _MEIPASS and from source)."""
    base = getattr(sys, "_MEIPASS", str(Path(__file__).resolve().parent))
    return str(Path(base) / name)


def _dark_palette() -> QtGui.QPalette:
    """Qt palette for native bits QSS cannot reach (e.g. placeholder text)."""
    pal = QtGui.QPalette()
    pal.setColor(QtGui.QPalette.Window, QtGui.QColor(PALETTE["page_bg"]))
    pal.setColor(QtGui.QPalette.WindowText, QtGui.QColor(PALETTE["text"]))
    pal.setColor(QtGui.QPalette.Base, QtGui.QColor(PALETTE["input_bg"]))
    pal.setColor(QtGui.QPalette.AlternateBase, QtGui.QColor(PALETTE["card_bg"]))
    pal.setColor(QtGui.QPalette.Text, QtGui.QColor(PALETTE["text"]))
    pal.setColor(QtGui.QPalette.Button, QtGui.QColor(PALETTE["secondary_bg"]))
    pal.setColor(QtGui.QPalette.ButtonText, QtGui.QColor(PALETTE["text"]))
    pal.setColor(QtGui.QPalette.PlaceholderText, QtGui.QColor(PALETTE["placeholder"]))
    pal.setColor(QtGui.QPalette.Highlight, QtGui.QColor(PALETTE["accent_strong"]))
    pal.setColor(QtGui.QPalette.HighlightedText, QtGui.QColor(PALETTE["primary_text"]))
    pal.setColor(QtGui.QPalette.ToolTipBase, QtGui.QColor(PALETTE["tooltip_bg"]))
    pal.setColor(QtGui.QPalette.ToolTipText, QtGui.QColor(PALETTE["text"]))
    return pal


def apply_theme(app: QtWidgets.QApplication) -> None:
    """Apply the one and only theme: stylesheet, palette and window icon.

    The GUI entry point and every offscreen test go through here, so the
    render under test is byte-identical to the render users see.
    """
    app.setPalette(_dark_palette())
    app.setStyleSheet(QSS)
    app.setWindowIcon(QtGui.QIcon(_resource("app.ico")))


def _set_windows_app_user_model_id() -> None:
    """Give the process an explicit Windows AppUserModelID.

    Qt sets the window icon (title bar), but the taskbar can still group the
    process under a generic python/PyInstaller identity and show a blank or
    default icon. An explicit AppUserModelID makes Windows use this app's
    identity/icon consistently (including when pinned). Must run before the
    first window is created; no-op on non-Windows platforms.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            APP_USER_MODEL_ID
        )
    except Exception:  # noqa: BLE001 - best effort; window icon still applies
        pass


class _Stream:
    """File-like that forwards each line to a Qt signal."""

    def __init__(self, emit) -> None:
        self._emit = emit
        self._buf = ""

    def write(self, text: str) -> int:
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._emit(line)
        return len(text)

    def flush(self) -> None:
        if self._buf:
            self._emit(self._buf)
            self._buf = ""


class Worker(QtCore.QThread):
    """Runs one switch.py command in a thread, emitting output lines."""

    line = Signal(str)
    finished_code = Signal(int)

    def __init__(self, argv: list[str], stdin_text: str | None = None) -> None:
        super().__init__()
        self._argv = argv
        self._stdin_text = stdin_text

    def run(self) -> None:  # noqa: D401 - Qt entry point
        # Belt-and-suspenders: even if some code path accidentally prints the
        # key value, redact it before it can reach the log pane.
        emit = self.line.emit
        if self._stdin_text:
            secret = self._stdin_text
            emit = lambda s: self.line.emit(s.replace(secret, "***"))  # noqa: E731
        stream = _Stream(emit)
        old_out, old_err, old_argv, old_stdin = sys.stdout, sys.stderr, sys.argv, sys.stdin
        sys.stdout = sys.stderr = stream
        if self._stdin_text is not None:
            sys.stdin = io.StringIO(self._stdin_text + "\n")
        code = 0
        try:
            sys.argv = ["switch.py", *self._argv]
            switch.main()
        except SystemExit as exc:  # switch.fail / verify result
            code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        except Exception as exc:  # noqa: BLE001
            self.line.emit(f"ERROR: {exc}")
            code = 1
        finally:
            sys.stdout, sys.stderr, sys.argv, sys.stdin = old_out, old_err, old_argv, old_stdin
            stream.flush()
        self.finished_code.emit(code)


class ModelFetchWorker(QtCore.QThread):
    """Fetch the gateway model list off the UI thread (key never logged).

    DSH-style discovery uses the form's CURRENT endpoint (and a key draft when
    the user has typed one but not saved it yet); the saved .env values are
    the fallback. The address is requested exactly as typed - no path
    guessing or rewriting. Nothing is persisted by this worker.
    """

    done = Signal(list, str)  # (model_ids, error)

    def __init__(
        self,
        target: str,
        base_override: str = "",
        key_override: str = "",
        protocol_override: str = "",
    ) -> None:
        super().__init__()
        self._target = target
        self._base_override = base_override.strip()
        self._key_override = key_override.strip()
        self._protocol_override = protocol_override.strip()

    def run(self) -> None:  # noqa: D401 - Qt entry point
        try:
            saved_base, saved_key = switch.load_deepseek_env(Path(self._target))
            protocol = (
                self._protocol_override
                or switch.load_protocol(Path(self._target))
            )
            base = self._base_override or saved_base
            try:
                base, _notes = switch._prepare_base_url(base, protocol)
            except ValueError as exc:
                raise RuntimeError(str(exc)) from None
            key = self._key_override or saved_key
            if not key:
                raise RuntimeError(
                    "DEEPSEEK_API_KEY 为空：请先在②粘贴密钥并点「保存」"
                )
            models = switch.fetch_gateway_models(base, key, protocol=protocol)
            self.done.emit(models, "")
        except Exception as exc:  # noqa: BLE001
            message = str(exc) or type(exc).__name__
            self.done.emit([], message)


class SingleInstanceGuard(QtCore.QObject):
    """One-GUI-per-user lock built on a local named pipe.

    The first instance listens on ``SINGLE_INSTANCE_NAME``; every later
    instance finds the pipe, notifies the first one via ``activate`` and
    exits instead of opening a duplicate window. The pipe is owned by the
    process, so a crash or taskkill can never leave a stale lock behind
    (unlike a lock-file approach), and the per-user name keeps different
    Windows accounts from blocking each other.
    """

    activate = Signal()

    def __init__(self, name: str) -> None:
        super().__init__()
        self._name = name
        self._server = QtNetwork.QLocalServer(self)
        self._server.newConnection.connect(self._on_connection)

    def try_acquire(self) -> bool:
        """Become the running instance; False means someone else already is."""
        probe = QtNetwork.QLocalSocket()
        probe.connectToServer(self._name)
        if probe.waitForConnected(300):
            return False  # a live instance owns the pipe
        # No live server: drop a possibly stale pipe, then listen. If the
        # listen still fails we lost a startup race and must back off.
        QtNetwork.QLocalServer.removeServer(self._name)
        return self._server.listen(self._name)

    def notify_existing(self, timeout: int = 1500) -> bool:
        """Ask the running instance to raise its window; True if it answered.

        Rendezvous protocol: this process listens on a throwaway ack pipe,
        sends its name to the holder and waits for the holder to connect
        back — the connect itself is the ack. A live instance with a working
        event loop answers within milliseconds, while a zombie (e.g. a
        onefile child orphaned by a killed bootloader) never does. No data
        travels back, so we never depend on QLocalSocket's unreliable
        server-side write path.
        """
        ack_name = f"{self._name}-ack-{os.getpid()}"
        ack_server = QtNetwork.QLocalServer()
        QtNetwork.QLocalServer.removeServer(ack_name)
        if not ack_server.listen(ack_name):
            return False
        acked: list[bool] = []
        ack_server.newConnection.connect(lambda: acked.append(True))
        sock = QtNetwork.QLocalSocket()
        sock.connectToServer(self._name)
        if not sock.waitForConnected(1000):
            return False
        sock.write(b"activate " + ack_name.encode("utf-8"))
        sock.waitForBytesWritten(500)
        sock.disconnectFromServer()
        deadline = time.time() + timeout / 1000.0
        while not acked and time.time() < deadline:
            QtCore.QCoreApplication.processEvents()
            time.sleep(0.01)
        return bool(acked)

    def _on_connection(self) -> None:
        sock = self._server.nextPendingConnection()
        if sock is None:
            return
        ack_name = ""
        if sock.waitForReadyRead(200):
            payload = bytes(sock.readAll()).decode("utf-8", "replace")
            if payload.startswith("activate "):
                ack_name = payload.split(" ", 1)[1].strip()
        sock.disconnectFromServer()
        if ack_name:
            reply = QtNetwork.QLocalSocket()
            reply.connectToServer(ack_name)
            if reply.waitForConnected(1000):
                reply.disconnectFromServer()
        self.activate.emit()


def _make_settings() -> QtCore.QSettings:
    # INI file under %APPDATA% rather than the registry: transparent, easy
    # to back up, and redirectable in tests via QSettings.setPath.
    # (Note: the QSettings(org, app) form would always use the registry on
    # Windows and ignore setPath — use the explicit format/scope.)
    return QtCore.QSettings(
        QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, ORG_NAME, "gui"
    )


def _kill_holder(pid: int) -> bool:
    """Kill a pipe-holder by PID — after proving it is really one of ours.

    The PID comes from the shared settings and may be stale, so confirm the
    image name first (a recycled PID must never be killed blindly).
    """
    if sys.platform != "win32":
        return False
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=switch.CREATE_NO_WINDOW,
    ).stdout
    if "Artemis-Switch.exe" not in out and "python.exe" not in out:
        return False  # PID was recycled by an unrelated process — don't touch
    result = subprocess.run(
        ["taskkill", "/F", "/T", "/PID", str(pid)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=switch.CREATE_NO_WINDOW,
    )
    return result.returncode == 0


class MainWindow(QtWidgets.QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} v{switch.VERSION}")
        # Set explicitly as well as on QApplication so the taskbar/alt-tab
        # icon is populated for this window on every Windows shell version.
        self.setWindowIcon(QtGui.QIcon(_resource("app.ico")))
        self.resize(880, 800)
        self.setMinimumSize(720, 660)
        self._worker: Worker | None = None
        self._model_worker: ModelFetchWorker | None = None
        self._model_fetch_target: str | None = None
        self._model_fetch_protocol: str | None = None

        self._settings = _make_settings()
        # One-time migration from the pre-INI build, which stored settings in
        # the Windows registry.
        if not self._settings.contains("_migrated"):
            old = QtCore.QSettings(ORG_NAME, "gui")
            for key in ("target_path", "geometry"):
                if old.contains(key):
                    self._settings.setValue(key, old.value(key))
            self._settings.setValue("_migrated", "1")
            self._settings.sync()
        # Let a later launch find us — and offer to kill us if we ever hang.
        self._settings.setValue("instance_pid", os.getpid())
        self._settings.sync()

        # Restore the size/position (and maximized state) the user left last
        # time; the resize() default above only applies on first launch.
        saved_geometry = self._settings.value("geometry")
        if saved_geometry:
            self.restoreGeometry(saved_geometry)

        # Scroll rather than squeeze: below the content's natural height Qt
        # would otherwise compress rows until text and button labels clip.
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._scroll = QtWidgets.QScrollArea()
        self._scroll.setObjectName("mainScroll")
        self._scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        content = QtWidgets.QWidget()
        content.setObjectName("mainContent")
        root = QtWidgets.QVBoxLayout(content)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)
        self._scroll.setWidget(content)
        outer.addWidget(self._scroll)

        # --- header + mode badge ---
        header = QtWidgets.QHBoxLayout()
        header.setContentsMargins(16, 10, 14, 10)
        header_frame = QtWidgets.QFrame()
        header_frame.setObjectName("header")
        header_frame.setLayout(header)
        head_text = QtWidgets.QVBoxLayout()
        title = QtWidgets.QLabel("ARTEMIS DeepSeek 切换工具")
        title.setObjectName("title")
        subtitle = QtWidgets.QLabel(
            "在 DeepSeek 与原生 Gemini 之间切换"
            f"（v{switch.VERSION}）"
        )
        subtitle.setObjectName("subtitle")
        head_text.addWidget(title)
        head_text.addWidget(subtitle)
        header.addLayout(head_text, 1)
        self.badge = QtWidgets.QLabel("未适配")
        self.badge.setObjectName("modeBadge")
        self.badge.setProperty("state", "none")
        header.addWidget(self.badge, 0, QtCore.Qt.AlignVCenter)
        root.addWidget(header_frame)

        # --- card 1: target ---
        card1 = QtWidgets.QFrame()
        card1.setObjectName("card")
        c1 = QtWidgets.QVBoxLayout(card1)
        c1.setContentsMargins(16, 12, 16, 12)
        c1.setSpacing(8)
        t1 = QtWidgets.QLabel("① 选择 ARTEMIS 目录")
        t1.setObjectName("cardTitle")
        c1.addWidget(t1)
        path_row = QtWidgets.QHBoxLayout()
        self.target_edit = QtWidgets.QLineEdit()
        self.target_edit.setPlaceholderText("上游 git clone 根目录（含 artemis/ 与 config/）…")
        self.target_edit.textChanged.connect(self._target_changed)
        path_row.addWidget(self.target_edit, 1)
        browse = QtWidgets.QPushButton("浏览…")
        browse.setObjectName("secondary")
        browse.clicked.connect(self._browse)
        path_row.addWidget(browse)
        c1.addLayout(path_row)
        # Deployment is its own action: clone latest + uv sync only. Adapting
        # to DeepSeek is the separate 「一键适配」 button in card ③.
        self.deploy_btn = QtWidgets.QPushButton("部署 ARTEMIS…")
        self.deploy_btn.setObjectName("secondary")
        self.deploy_btn.setToolTip(
            "从 GitHub 克隆最新 ARTEMIS 到空文件夹并安装依赖（uv sync）\n"
            "部署完成后，再用「一键适配」切到 DeepSeek"
        )
        self.deploy_btn.clicked.connect(self._deploy)
        hint_row = QtWidgets.QHBoxLayout()
        self.key_hint = QtWidgets.QLabel("尚未检测目录")
        self.key_hint.setObjectName("hint")
        hint_row.addWidget(self.key_hint, 1)
        hint_row.addWidget(self.deploy_btn)
        c1.addLayout(hint_row)
        root.addWidget(card1)

        # --- card 2: api keys ---
        card_keys = QtWidgets.QFrame()
        card_keys.setObjectName("card")
        ck = QtWidgets.QVBoxLayout(card_keys)
        ck.setContentsMargins(16, 12, 16, 12)
        ck.setSpacing(8)
        tk = QtWidgets.QLabel("② 密钥与接口地址（写入 <目录>\\.env，只存本机）")
        tk.setObjectName("cardTitle")
        ck.addWidget(tk)
        for var, key_name in (("DEEPSEEK_API_KEY", "deepseek"), ("GOOGLE_API_KEY", "google")):
            row = QtWidgets.QHBoxLayout()
            lab = QtWidgets.QLabel(var)
            lab.setObjectName("fieldLabel")
            lab.setMinimumWidth(172)
            row.addWidget(lab)
            edit = QtWidgets.QLineEdit()
            edit.setEchoMode(QtWidgets.QLineEdit.Password)
            if key_name == "deepseek":
                edit.setPlaceholderText(
                    "粘贴密钥后点「保存」；也可粘贴 New API 连接 JSON 自动填入地址+密钥"
                )
                edit.setToolTip(
                    "支持直接粘贴 {\"_type\":\"newapi_channel_conn\",\"key\":\"sk-…\",\"url\":\"https://…\"}\n"
                    "保存时自动拆出密钥与接口地址写入 .env（密钥永不打印）"
                )
            else:
                edit.setPlaceholderText("粘贴密钥后点「保存」；保存完立即清空并清理剪贴板")
            row.addWidget(edit, 1)
            show = QtWidgets.QCheckBox("显示")
            show.toggled.connect(
                lambda on, e=edit: e.setEchoMode(
                    QtWidgets.QLineEdit.Normal if on else QtWidgets.QLineEdit.Password
                )
            )
            row.addWidget(show)
            save = QtWidgets.QPushButton("保存")
            save.clicked.connect(lambda _, n=key_name, e=edit: self._save_key(n, e))
            row.addWidget(save)
            ck.addLayout(row)
            setattr(self, f"key_edit_{key_name}", edit)
            setattr(self, f"key_save_{key_name}", save)
        # Visual separation between credentials and the endpoint setting:
        # three input rows plus a hint read as one dense block otherwise.
        sep = QtWidgets.QFrame()
        sep.setObjectName("cardSep")
        sep.setFixedHeight(1)
        ck.addWidget(sep)
        # API protocol row (DSH-style "api" field): the base URL convention
        # depends on the selected protocol.
        proto_row = QtWidgets.QHBoxLayout()
        proto_lab = QtWidgets.QLabel("DEEPSEEK_API_PROTOCOL")
        proto_lab.setObjectName("fieldLabel")
        proto_lab.setMinimumWidth(172)
        proto_row.addWidget(proto_lab)
        self.protocol_combo = QtWidgets.QComboBox()
        for proto_value in switch.API_PROTOCOLS:
            self.protocol_combo.addItem(
                switch.PROTOCOL_LABELS.get(proto_value, proto_value), proto_value
            )
        self.protocol_combo.setToolTip(
            "请求协议（写入 .env 的 DEEPSEEK_API_PROTOCOL）：\n"
            "• OpenAI Chat Completions：base URL 含版本前缀（常见 /v1），SDK 拼 /chat/completions\n"
            "• Anthropic Messages（Claude API）：base URL 为 API 根、不带 /v1，SDK 拼 /v1/messages\n"
            "• OpenAI Responses：base URL 含 /v1，SDK 拼 /responses\n"
            "保存协议时会按新协议规范化 DEEPSEEK_BASE_URL（官方默认地址自动切换）"
        )
        self.protocol_combo.currentIndexChanged.connect(self._protocol_changed)
        proto_row.addWidget(self.protocol_combo, 1)
        self.protocol_save = QtWidgets.QPushButton("保存")
        self.protocol_save.clicked.connect(self._save_protocol)
        proto_row.addWidget(self.protocol_save)
        ck.addLayout(proto_row)
        # Custom API endpoint for the DeepSeek provider slot. Written to
        # <target>/.env as DEEPSEEK_BASE_URL; its path convention depends on
        # the selected protocol. Leaving it empty and saving resets to the
        # protocol's default endpoint.
        base_row = QtWidgets.QHBoxLayout()
        base_lab = QtWidgets.QLabel("DEEPSEEK_BASE_URL")
        base_lab.setObjectName("fieldLabel")
        base_lab.setMinimumWidth(172)
        base_row.addWidget(base_lab)
        self.base_edit = QtWidgets.QLineEdit()
        self.base_edit.setText(switch.DEFAULT_DEEPSEEK_BASE_URL)
        self.base_edit.setPlaceholderText(
            "默认 https://api.deepseek.com；中转站/自建网关按服务商文档填 OpenAI 兼容根地址"
        )
        self.base_edit.setToolTip(
            "写入 <目录>\\.env 的 DEEPSEEK_BASE_URL；接口须兼容所选协议：\n"
            "• OpenAI Chat Completions / Responses：SDK 拼 /chat/completions 或 "
            "/responses，base URL 通常含 /v1 等版本前缀\n"
            "• Anthropic Messages（Claude API）：SDK 拼 /v1/messages，base URL 是 API 根、"
            "不带 /v1（DeepSeek 官方为 https://api.deepseek.com/anthropic）\n"
            "地址按原样保存（会去掉结尾 / 以及粘贴的 /chat/completions、/responses、"
            "/messages、/models 端点后缀；Anthropic 协议还会去掉结尾 /v1）；"
            "留空保存=恢复所选协议的默认地址。\n"
            "「获取模型」使用表单里的协议/地址/密钥草稿；「校验配置」使用已保存的 .env；"
            "两者失败都会提示，不会自动改写。"
        )
        base_row.addWidget(self.base_edit, 1)
        self.base_save = QtWidgets.QPushButton("保存")
        self.base_save.clicked.connect(self._save_base_url)
        base_row.addWidget(self.base_save)
        ck.addLayout(base_row)
        # DEEPSEEK_MODEL row (DSH-style): current model id is visible and can
        # be typed manually; 「获取模型」 probes the gateway (current form
        # endpoint/key draft) and opens a searchable picker. Probe failure is
        # not fatal — a manual id can still be saved below.
        model_row = QtWidgets.QHBoxLayout()
        model_lab = QtWidgets.QLabel("DEEPSEEK_MODEL")
        model_lab.setObjectName("fieldLabel")
        model_lab.setMinimumWidth(172)
        model_row.addWidget(model_lab)
        self.model_edit = QtWidgets.QLineEdit()
        self.model_edit.setText(switch.DEFAULT_DEEPSEEK_MODEL)
        self.model_edit.setPlaceholderText(
            f"默认 {switch.DEFAULT_DEEPSEEK_MODEL}；可手动输入，或点「获取模型」探测"
        )
        self.model_edit.setToolTip(
            "写入两份 artemis.jsonc 的模型名；留空或模板默认 = "
            f"{switch.DEFAULT_DEEPSEEK_MODEL}。\n"
            "「获取模型」用当前表单的接口地址/密钥草稿拉取网关模型列表，\n"
            "探测失败时也可以直接在这里手动填写模型 ID 再点「保存」。"
        )
        model_row.addWidget(self.model_edit, 1)
        self.model_save = QtWidgets.QPushButton("保存")
        self.model_save.clicked.connect(self._save_model)
        model_row.addWidget(self.model_save)
        self.fetch_models_btn = QtWidgets.QPushButton("获取模型")
        self.fetch_models_btn.setObjectName("secondary")
        self.fetch_models_btn.setToolTip(
            "用当前表单的协议、接口地址与密钥获取模型列表（可搜索选择；推荐项默认选中）\n"
            "OpenAI 协议请求 <地址>/models；Anthropic 协议请求 <root>/v1/models；"
            "失败时按提示核对地址/密钥，也可在左侧手动填写模型 ID"
        )
        self.fetch_models_btn.clicked.connect(self._fetch_models)
        model_row.addWidget(self.fetch_models_btn)
        ck.addLayout(model_row)
        root.addWidget(card_keys)

        # --- card 3: actions ---
        card2 = QtWidgets.QFrame()
        card2.setObjectName("card")
        c2 = QtWidgets.QVBoxLayout(card2)
        c2.setContentsMargins(16, 12, 16, 12)
        c2.setSpacing(8)
        t2 = QtWidgets.QLabel("③ 适配与切换")
        t2.setObjectName("cardTitle")
        c2.addWidget(t2)
        row1 = QtWidgets.QHBoxLayout()
        self.adapt_btn = QtWidgets.QPushButton("一键适配（补丁 + 切 DeepSeek）")
        self.adapt_btn.setObjectName("primary")
        self.adapt_btn.clicked.connect(lambda: self._run(["apply"], then=["mode", "deepseek"]))
        row1.addWidget(self.adapt_btn, 1)
        self.ds_btn = QtWidgets.QPushButton("切换 DeepSeek")
        self.ds_btn.setObjectName("secondary")
        self.ds_btn.clicked.connect(lambda: self._run(["mode", "deepseek"]))
        row1.addWidget(self.ds_btn)
        self.native_btn = QtWidgets.QPushButton("切换原生 Gemini")
        self.native_btn.setObjectName("secondary")
        self.native_btn.clicked.connect(lambda: self._run(["mode", "native"]))
        row1.addWidget(self.native_btn)
        c2.addLayout(row1)
        row2 = QtWidgets.QHBoxLayout()
        self.verify_btn = QtWidgets.QPushButton("校验配置")
        self.verify_btn.setObjectName("secondary")
        self.verify_btn.clicked.connect(self._verify)
        row2.addWidget(self.verify_btn)
        self.live_check = QtWidgets.QCheckBox("含真实调用（约 12 秒）")
        self.live_check.setChecked(True)
        # 即时反馈:每次状态变化都在日志面板打印一行,点击是否生效一目了然
        self.live_check.toggled.connect(
            lambda on: self._append(
                "含真实调用：" + ("已启用（校验时会发真实请求）" if on else "已禁用（跳过真实调用，仅本地检查）")
            )
        )
        self.live_check.toggled.connect(self._repaint_check)
        row2.addWidget(self.live_check)
        row2.addStretch(1)
        self.status_btn = QtWidgets.QPushButton("查看状态")
        self.status_btn.setObjectName("secondary")
        self.status_btn.clicked.connect(lambda: self._run(["status"]))
        row2.addWidget(self.status_btn)
        self.revert_btn = QtWidgets.QPushButton("还原（撤销全部改动）")
        self.revert_btn.setObjectName("danger")
        self.revert_btn.clicked.connect(self._revert)
        row2.addWidget(self.revert_btn)
        c2.addLayout(row2)
        root.addWidget(card2)

        # --- card 4: log ---
        card3 = QtWidgets.QFrame()
        card3.setObjectName("card")
        c3 = QtWidgets.QVBoxLayout(card3)
        c3.setContentsMargins(16, 12, 16, 12)
        c3.setSpacing(8)
        t3 = QtWidgets.QLabel("④ 输出")
        t3.setObjectName("cardTitle")
        c3.addWidget(t3)
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        c3.addWidget(self.log, 1)
        root.addWidget(card3, 1)

        hint = QtWidgets.QLabel(
            "提示：密钥在 ② 中保存后只写入本机 <目录>\\.env，不打印、不进日志。"
            "适配后点「校验配置」确认。"
        )
        hint.setObjectName("hint")
        root.addWidget(hint)

        # Fixed panels keep their natural heights so a short window scrolls
        # instead of compressing input rows; the log card stays flexible.
        for frame in (header_frame, card1, card_keys, card2):
            frame.setMinimumHeight(frame.sizeHint().height())
        card3.setMinimumHeight(84)

        # --- restore last target ---
        saved = self._settings.value("target_path", "")
        if saved:
            self.target_edit.setText(str(saved))

    # ------------------------------------------------------------------ #

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802 - Qt override
        # Remember size/position (and maximized state) for the next launch.
        self._settings.setValue("geometry", self.saveGeometry())
        self._settings.remove("instance_pid")
        self._settings.sync()
        super().closeEvent(event)

    def _activate(self) -> None:
        """Raise this window when a second launch asks for attention."""
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _target(self) -> str:
        return self.target_edit.text().strip()

    def _browse(self) -> None:
        path = QtWidgets.QFileDialog.getExistingDirectory(self, "选择 ARTEMIS clone 根目录")
        if path:
            self.target_edit.setText(path)

    def _deploy(self) -> None:
        """Deploy a fresh ARTEMIS: clone latest + uv sync, into an empty dir.

        Kept separate from adaptation: after it succeeds the user presses
        「一键适配」 (and fills the key in card ②) as the next explicit step.
        """
        dest = QtWidgets.QFileDialog.getExistingDirectory(
            self, "选择部署目录（必须是空文件夹；可在此新建）"
        )
        if not dest:
            return
        path = Path(dest)
        if path.exists() and any(path.iterdir()):
            if switch.is_artemis_root(path):
                QtWidgets.QMessageBox.warning(
                    self,
                    "目录已有 ARTEMIS",
                    "该目录已经是一份 ARTEMIS 部署。\n"
                    "部署只接受空文件夹。如需切换 DeepSeek，请直接使用"
                    "「一键适配」或「切换 DeepSeek」，不要重复部署。",
                )
            else:
                QtWidgets.QMessageBox.warning(
                    self,
                    "目录非空",
                    "部署要求目标目录为空（或尚不存在）。\n"
                    "请新建一个空文件夹后再选择，避免覆盖已有文件。",
                )
            return
        answer = QtWidgets.QMessageBox.question(
            self,
            "部署 ARTEMIS",
            f"将从 GitHub 克隆最新 ARTEMIS 到：\n{dest}\n\n"
            "并安装依赖（uv sync）。需要联网，可能耗时数分钟。\n"
            "部署完成后，请再点「一键适配」切到 DeepSeek。\n\n继续？",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.Yes,
        )
        if answer != QtWidgets.QMessageBox.Yes:
            return
        self._append("\n开始部署 ARTEMIS（克隆 + 安装依赖）…")
        self._spawn(["deploy", "--target", dest], then_set_target=dest)

    def _target_changed(self, _text: str) -> None:
        target = self._target()
        if target:
            self._settings.setValue("target_path", target)
        self._refresh_badge()

    # --- badge / hints (direct file reads, values never shown) ------------ #

    def _refresh_badge(self) -> None:
        target = Path(self._target()) if self._target() else None
        mode_file = target / ".artemis-switch" / "mode.txt" if target else None
        mode = mode_file.read_text(encoding="utf-8").strip() if mode_file and mode_file.exists() else ""
        if mode == "deepseek":
            self.badge.setText("● DeepSeek")
            self.badge.setProperty("state", "deepseek")
        elif mode == "native":
            self.badge.setText("● 原生 Gemini")
            self.badge.setProperty("state", "native")
        else:
            self.badge.setText("● 未适配")
            self.badge.setProperty("state", "none")
        # re-polish after property change
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)

        if not target:
            self.key_hint.setText("尚未检测目录")
            self.protocol_combo.blockSignals(True)
            self.protocol_combo.setCurrentIndex(
                max(0, self.protocol_combo.findData(switch.DEFAULT_API_PROTOCOL))
            )
            self.protocol_combo.blockSignals(False)
            self.protocol_combo.setEnabled(True)
            self.base_edit.setText(switch.DEFAULT_DEEPSEEK_BASE_URL)
            self.model_edit.setText(switch.DEFAULT_DEEPSEEK_MODEL)
            self._protocol_changed()
            self.fetch_models_btn.setToolTip(
                "用当前表单的协议、接口地址与密钥获取模型列表（可搜索选择；推荐项默认选中）\n"
                "OpenAI 协议请求 <地址>/models；Anthropic 协议请求 <root>/v1/models；"
                "失败时按提示核对地址/密钥，也可在左侧手动填写模型 ID"
            )
            return
        env = target / ".env"
        ds_set = g_set = False
        base_url = ""
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("DEEPSEEK_API_KEY="):
                    ds_set = bool(line.split("=", 1)[1].strip())
                elif line.startswith("GOOGLE_API_KEY="):
                    g_set = bool(line.split("=", 1)[1].strip())
                elif line.startswith("DEEPSEEK_BASE_URL="):
                    base_url = line.split("=", 1)[1].strip()
        protocol = switch.load_protocol(target)
        self.protocol_combo.blockSignals(True)
        self.protocol_combo.setCurrentIndex(
            max(0, self.protocol_combo.findData(protocol))
        )
        self.protocol_combo.blockSignals(False)
        self.protocol_combo.setEnabled(True)
        self.base_edit.setText(base_url or switch.default_base_url(protocol))
        self._protocol_changed()
        saved_model = switch.read_saved_model(target)
        self.model_edit.setText(saved_model or switch.DEFAULT_DEEPSEEK_MODEL)
        self.fetch_models_btn.setToolTip(
            f"用当前表单的协议、接口地址与密钥获取模型列表（当前模型：{saved_model or switch.DEFAULT_DEEPSEEK_MODEL}）\n"
            "OpenAI 协议请求 <地址>/models；Anthropic 协议请求 <root>/v1/models；"
            "失败时按提示核对地址/密钥，也可手动填写模型 ID"
        )
        def _key_state(ok: bool) -> str:
            if ok:
                return (
                    f'<span style="color:{PALETTE["status_ok"]}; font-weight:600;">'
                    "● 已填写</span>"
                )
            return f'<span style="color:{PALETTE["muted"]};">○ 未填写</span>'

        self.key_hint.setText(
            "DEEPSEEK_API_KEY：" + _key_state(ds_set)
            + "　　GOOGLE_API_KEY：" + _key_state(g_set)
            + f'　<span style="color:{PALETTE["muted"]};">（可在 ② 中填写保存）</span>'
        )

    # --- worker orchestration --------------------------------------------- #

    def _run(self, argv: list[str], then: list[str] | None = None) -> None:
        target = self._target()
        if not target:
            QtWidgets.QMessageBox.warning(self, "缺少目录", "请先选择 ARTEMIS 目录")
            return
        self._spawn([*argv, "--target", target], chain=then and [*then, "--target", target])

    def _spawn(self, argv: list[str], chain: list[str] | None = None,
               stdin_text: str | None = None,
               then_set_target: str | None = None) -> None:
        if self._worker is not None:
            return
        self._append(f"\n$ switch.py {' '.join(argv)}\n")
        self._set_busy(True)
        self._worker = Worker(argv, stdin_text)
        self._worker.line.connect(self._append)
        self._worker.finished_code.connect(
            lambda code: self._done(code, chain, then_set_target)
        )
        self._worker.start()

    def _done(self, code: int, chain: list[str] | None,
              then_set_target: str | None = None) -> None:
        self._worker = None
        self._append(f"[exit {code}]")
        if chain is not None and code == 0:
            self._spawn(chain)
            return
        self._set_busy(False)
        if code == 0 and then_set_target:
            # Deployment succeeded: adopt the new directory as the target;
            # adaptation stays a separate, explicit action.
            self.target_edit.setText(then_set_target)
            self._append(
                "部署完成，已切换到新目录。下一步：点「一键适配（补丁 + 切 DeepSeek）」，"
                "再到②填写密钥并校验。"
            )
        self._refresh_badge()
        if code == 0 and chain is None and not then_set_target:
            self._append("完成。")

    def _set_busy(self, busy: bool) -> None:
        for btn in (
            self.adapt_btn, self.ds_btn, self.native_btn,
            self.verify_btn, self.status_btn, self.revert_btn,
            self.deploy_btn, self.key_save_deepseek, self.key_save_google,
            self.protocol_save, self.base_save, self.model_save,
            self.fetch_models_btn,
        ):
            btn.setEnabled(not busy)

    def _verify(self) -> None:
        argv = ["verify"]
        if not self.live_check.isChecked():
            argv.append("--no-live")
        self._run(argv)

    def _revert(self) -> None:
        answer = QtWidgets.QMessageBox.question(
            self,
            "确认",
            "确定还原全部改动吗？将恢复备份的源码文件与切换前的配置备份（不会清除 .env）。",
        )
        if answer == QtWidgets.QMessageBox.Yes:
            self._run(["revert"])

    def _save_key(self, key_name: str, edit: QtWidgets.QLineEdit) -> None:
        target = self._target()
        if not target:
            QtWidgets.QMessageBox.warning(self, "缺少目录", "请先选择 ARTEMIS 目录")
            return
        value = edit.text().strip()
        if not value:
            QtWidgets.QMessageBox.warning(self, "密钥为空", "请先粘贴密钥再保存")
            return
        if not (key_name == "deepseek" and value.lstrip().startswith("{")):
            problem = switch._key_chars_error(value)
            if problem:
                QtWidgets.QMessageBox.warning(self, "密钥无效", problem)
                return
        # The value is copied into the worker's stdin right now; the UI field
        # forgets it immediately and it never appears in the log pane.
        if key_name == "deepseek" and value.lstrip().startswith("{"):
            # New API connection JSON (newapi_channel_conn): import both the
            # key and the base URL in one step (values go via stdin).
            self._append("检测到连接 JSON：导入接口地址与密钥…")
            self._spawn(["import-connection", "--target", target], stdin_text=value)
        else:
            self._spawn(["set-key", key_name, "--target", target], stdin_text=value)
        edit.clear()
        # The Windows clipboard is readable by any app: if the user just pasted
        # the key, drop that copy once it is safely in the worker.
        cb = QtWidgets.QApplication.clipboard()
        if cb.text().strip() == value:
            cb.clear()
            self._append("已清除剪贴板中的密钥副本。")

    def _protocol_changed(self, _index: int = 0) -> None:
        """Update protocol-dependent hints; keep official defaults in sync."""
        protocol = self.protocol_combo.currentData() or switch.DEFAULT_API_PROTOCOL
        if protocol == "anthropic-messages":
            self.base_edit.setPlaceholderText(
                "Anthropic Messages：填 API 根地址（不带 /v1，如 https://域名 或 "
                "https://api.deepseek.com/anthropic；SDK 会拼 /v1/messages）"
            )
        elif protocol == "openai-responses":
            self.base_edit.setPlaceholderText(
                "OpenAI Responses：按服务商文档填 API 根地址（通常带 /v1，SDK 会拼 /responses）"
            )
        else:
            self.base_edit.setPlaceholderText(
                "默认 https://api.deepseek.com；中转站/自建网关按服务商文档填 OpenAI 兼容根地址"
            )
        current = self.base_edit.text().strip().rstrip("/")
        default_bases = {switch.default_base_url(p) for p in switch.API_PROTOCOLS}
        if current in default_bases:
            self.base_edit.setText(switch.default_base_url(protocol))

    def _save_protocol(self) -> None:
        target = self._target()
        if not target:
            QtWidgets.QMessageBox.warning(self, "缺少目录", "请先选择 ARTEMIS 目录")
            return
        protocol = self.protocol_combo.currentData() or switch.DEFAULT_API_PROTOCOL
        self._append(
            f"保存 API 协议：{protocol}（{switch.PROTOCOL_LABELS.get(protocol, protocol)}）"
        )
        self._spawn(["set-protocol", "deepseek", protocol, "--target", target])

    def _save_base_url(self) -> None:
        target = self._target()
        if not target:
            QtWidgets.QMessageBox.warning(self, "缺少目录", "请先选择 ARTEMIS 目录")
            return
        protocol = self.protocol_combo.currentData() or switch.DEFAULT_API_PROTOCOL
        value = self.base_edit.text().strip()
        if any(ch.isspace() for ch in value):
            QtWidgets.QMessageBox.warning(self, "地址无效", "接口地址不能包含空格或换行")
            return
        try:
            value, notes = switch._prepare_base_url(value, protocol)
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, "地址无效", str(exc))
            return
        for note in notes:
            self._append(f"提示：{note}")
        argv = [
            "set-base-url", "deepseek", "--target", target, "--protocol", protocol
        ]
        if value and value != switch.default_base_url(protocol):
            argv += ["--url", value]
        self._append(
            "保存 DeepSeek 接口地址：" + (value or switch.default_base_url(protocol))
        )
        self._spawn(argv)

    # --- gateway model discovery ----------------------------------------- #

    def _save_model(self) -> None:
        target = self._target()
        if not target:
            QtWidgets.QMessageBox.warning(self, "缺少目录", "请先选择 ARTEMIS 目录")
            return
        value = self.model_edit.text().strip().strip("'\"")
        if any(ch.isspace() for ch in value):
            QtWidgets.QMessageBox.warning(self, "模型名无效", "模型名不能包含空格或换行")
            return
        argv = ["set-model", "deepseek", "--target", target]
        if value and value != switch.DEFAULT_DEEPSEEK_MODEL:
            argv += ["--model", value]
        self._append("保存 DeepSeek 模型：" + (value or switch.DEFAULT_DEEPSEEK_MODEL))
        self._spawn(argv)

    def _fetch_models(self) -> None:
        target = self._target()
        if not target:
            QtWidgets.QMessageBox.warning(self, "缺少目录", "请先选择 ARTEMIS 目录")
            return
        if self._worker is not None or self._model_worker is not None:
            return
        protocol_now = self.protocol_combo.currentData() or switch.DEFAULT_API_PROTOCOL
        base_now = self.base_edit.text().strip()
        if any(ch.isspace() for ch in base_now):
            QtWidgets.QMessageBox.warning(self, "地址无效", "接口地址不能包含空格或换行")
            return
        if base_now:
            try:
                base_now, notes = switch._prepare_base_url(base_now, protocol_now)
            except ValueError as exc:
                QtWidgets.QMessageBox.warning(self, "地址无效", str(exc))
                self.base_edit.setFocus()
                return
            for note in notes:
                self._append(f"提示：{note}")
        # DSH-style discovery: probe with the CURRENT form values; an unsaved
        # endpoint or key draft works, and nothing is written until saved.
        key_draft = self.key_edit_deepseek.text().strip()
        if key_draft:
            problem = switch._key_chars_error(key_draft)
            if problem:
                QtWidgets.QMessageBox.warning(self, "密钥无效", problem)
                self.key_edit_deepseek.setFocus()
                return
        self._append(
            "\n从网关获取模型列表（协议："
            + f"{protocol_now}，使用当前表单的接口地址"
            + ("与密钥草稿" if key_draft else "与已保存的密钥")
            + "）…"
        )
        self._set_busy(True)
        self._model_fetch_target = target
        self._model_fetch_protocol = protocol_now
        self._model_worker = ModelFetchWorker(
            target, base_override=base_now, key_override=key_draft,
            protocol_override=protocol_now,
        )
        self._model_worker.done.connect(self._models_fetched)
        self._model_worker.start()

    def _choose_model(self, models: list[str], recommended: str | None) -> str | None:
        """Searchable DSH-style picker; recommended model preselected."""
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("选择 DeepSeek 模型")
        dlg.setMinimumWidth(480)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        hint = QtWidgets.QLabel(
            f"网关返回 {len(models)} 个模型；推荐项已默认选中。\n"
            "ARTEMIS 会发送截图，请选择支持图片输入的模型；"
            "也可以取消后在 DEEPSEEK_MODEL 输入框手动填写。"
        )
        hint.setWordWrap(True)
        lay.addWidget(hint)
        search = QtWidgets.QLineEdit()
        search.setPlaceholderText("搜索模型 ID…")
        lay.addWidget(search)
        lst = QtWidgets.QListWidget()
        lst.setMinimumHeight(220)
        for mid in models:
            lst.addItem(mid)
        if models:
            lst.setCurrentRow(
                models.index(recommended) if recommended in models else 0
            )
        lay.addWidget(lst, 1)
        btns = QtWidgets.QHBoxLayout()
        btns.addStretch(1)
        cancel = QtWidgets.QPushButton("取消")
        cancel.clicked.connect(dlg.reject)
        ok = QtWidgets.QPushButton("使用此模型")
        ok.setObjectName("primary")
        ok.setDefault(True)
        ok.clicked.connect(dlg.accept)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay.addLayout(btns)

        def _filter(text: str) -> None:
            query = text.strip().lower()
            first_visible = None
            for i in range(lst.count()):
                item = lst.item(i)
                visible = not query or query in item.text().lower()
                item.setHidden(not visible)
                if visible and first_visible is None:
                    first_visible = i
            current = lst.currentItem()
            if current is None or current.isHidden():
                if first_visible is None:
                    lst.clearSelection()
                    lst.setCurrentRow(-1)
                else:
                    lst.setCurrentRow(first_visible)
            ok.setEnabled(first_visible is not None)

        search.textChanged.connect(_filter)
        lst.itemDoubleClicked.connect(lambda _item: dlg.accept())
        ok.setEnabled(bool(models))
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return None
        item = lst.currentItem()
        if item is None or item.isHidden():
            return None
        return item.text()

    def _models_fetched(self, models: list[str], error: str) -> None:
        self._model_worker = None
        fetch_target = self._model_fetch_target
        self._model_fetch_target = None
        fetch_protocol = self._model_fetch_protocol
        self._model_fetch_protocol = None
        self._set_busy(False)
        if error:
            self._append(f"ERROR: {error}")
            QtWidgets.QMessageBox.warning(
                self,
                "获取模型失败",
                f"{error}\n\n也可以直接在 DEEPSEEK_MODEL 输入框手动填写"
                "模型 ID 再点「保存」。",
            )
            self.model_edit.setFocus()
            self.model_edit.selectAll()
            return
        if fetch_target is not None and self._target() != fetch_target:
            self._append("目标目录在获取模型期间已变更，本次模型列表已丢弃，请重新获取。")
            return
        target = fetch_target or self._target()
        root = Path(target) if target else None
        protocol = (
            fetch_protocol
            or (switch.load_protocol(root) if root else switch.DEFAULT_API_PROTOCOL)
        )
        self._append(f"获取到 {len(models)} 个模型（协议：{protocol}）")
        recommended = switch.recommend_model(models, protocol)
        if recommended:
            self._append(f"推荐模型（已默认选中）：{recommended}")
        else:
            keyword = "claude" if protocol == "anthropic-messages" else "deepseek"
            self._append(f"列表中未找到 {keyword} 模型，请在下拉列表里手动选择")
        chosen = self._choose_model(models, recommended)
        if not chosen:
            self._append("已取消模型选择。")
            return
        if root is None:
            self._append("目标目录为空，已取消保存模型选择。")
            return
        self._spawn(
            ["set-model", "deepseek", "--target", str(root), "--model", chosen]
        )

    def _repaint_check(self, _on: bool) -> None:
        # QSS 下 indicator 有时不随状态重绘(与徽章同款 quirk):
        # unpolish/polish 强制样式引擎重算,update() 触发重画。
        self.live_check.style().unpolish(self.live_check)
        self.live_check.style().polish(self.live_check)
        self.live_check.update()

    def _append(self, text: str) -> None:
        self.log.appendPlainText(text)
        self.log.verticalScrollBar().setValue(
            self.log.verticalScrollBar().maximum()
        )
        self.log.horizontalScrollBar().setValue(0)


def _attach_console() -> None:
    """Re-attach to the parent console so a windowed exe can print.

    PyInstaller --windowed builds start with no console and stdout swallows
    output; ``--cli`` mode re-attaches to the calling terminal. When there is
    no console to attach to (double-click launch), output is discarded but
    nothing crashes.
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    try:
        import ctypes

        ctypes.windll.kernel32.AttachConsole(-1)  # ATTACH_PARENT_PROCESS
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - no console to attach to
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")


def main() -> None:
    # Headless passthrough: `Artemis-Switch.exe --cli apply --target ...`
    # runs the exact same bundled switch.py the GUI buttons execute. CLI
    # calls never take the single-instance lock, so they keep working while
    # the GUI is open.
    if len(sys.argv) > 1 and sys.argv[1] == "--cli":
        _attach_console()
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        switch.main()
        return
    _set_windows_app_user_model_id()
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    # Dark palette + stylesheet + title-bar/taskbar icon, all in one place.
    apply_theme(app)
    guard = SingleInstanceGuard(SINGLE_INSTANCE_NAME)
    if not guard.try_acquire():
        testing = os.environ.get("ARTEMIS_SWITCH_TESTING")
        if guard.notify_existing(timeout=1500):
            # The running instance acked: its window is alive and raised.
            if testing:
                # Test hook: skip the modal box so headless runs can assert
                # on the exit code; the real exe shows the notice below.
                if sys.stderr is not None:
                    print("already-running", file=sys.stderr)
            else:
                box = QtWidgets.QMessageBox(
                    QtWidgets.QMessageBox.Information,
                    APP_NAME,
                    "工具已在运行，已唤起现有窗口。",
                )
                box.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint, True)
                box.exec()
            return
        # No ack: the pipe holder is a zombie (or hung). Offer a way out.
        if testing:
            if sys.stderr is not None:
                print("already-running-unresponsive", file=sys.stderr)
            return
        settings = _make_settings()
        pid = settings.value("instance_pid", 0, type=int)
        restart_ok = False
        if pid and QtWidgets.QMessageBox.question(
            None,
            APP_NAME,
            f"检测到已有实例没有响应（可能是残留进程，PID {pid}）。\n"
            "是否结束该进程并重新启动？\n"
            "注意：如果旧实例正在执行适配/校验，会被中断。",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        ) == QtWidgets.QMessageBox.Yes:
            _kill_holder(pid)
            restart_ok = guard.try_acquire()
        if not restart_ok:
            QtWidgets.QMessageBox.information(
                None,
                APP_NAME,
                "工具仍在运行，但现有实例没有响应。\n"
                "请稍后重试，或在任务管理器中结束 Artemis-Switch.exe 后再打开。",
            )
        return
    window = MainWindow()
    guard.activate.connect(window._activate)
    shot = os.environ.get("ARTEMIS_SWITCH_SHOT")
    testing_shot = bool(os.environ.get("ARTEMIS_SWITCH_TESTING") and shot)
    if testing_shot:
        # Deterministic canvas for pixel evidence: ignore the saved geometry
        # so verify_shot.py's points mean the same thing on every machine.
        window.resize(880, 800)
    window.show()
    if testing_shot:
        # Test hook: dump a screenshot of the real (frozen) UI and exit, so
        # headless runs can pixel-verify what a double-click actually shows.
        QtCore.QTimer.singleShot(
            1500,
            lambda: (
                window.grab().save(shot),
                open(shot + ".icon", "w", encoding="utf-8").write(
                    f"icon_null={app.windowIcon().isNull()}"
                ),
                app.quit(),
            ),
        )
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
