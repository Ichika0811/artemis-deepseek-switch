#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offscreen regression tests for switch_gui.

Covers: single-instance guard (in-process), two-process exclusivity (real
double launch), window geometry persistence. Run from the project root:

    python tests/test_gui.py
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6 import QtCore, QtNetwork, QtWidgets  # noqa: E402

import switch_gui  # noqa: E402

_PIPE = switch_gui.SINGLE_INSTANCE_NAME + "-test"
_SETTINGS_DIR = Path(tempfile.gettempdir()) / "artemis-switch-test-qsettings"
_GUI = Path(__file__).resolve().parent.parent / "switch_gui.py"
_ZOMBIE = Path(__file__).with_name("zombie.py")


def _isolated_settings() -> None:
    # Keep test runs away from the real GUI settings. Seed a neutral state:
    # no target (badge stays "未适配") and migration marked as done so the
    # real registry is never read.
    _SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(
        QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(_SETTINGS_DIR)
    )
    seed = QtCore.QSettings(
        QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, "artemis-switch", "gui"
    )
    seed.setValue("_migrated", "1")
    seed.setValue("target_path", "")
    seed.remove("geometry")
    seed.sync()


def _pipe_live(name: str) -> bool:
    probe = QtNetwork.QLocalSocket()
    probe.connectToServer(name)
    return probe.waitForConnected(200)


def test_single_instance_in_process(app: QtWidgets.QApplication) -> None:
    g1 = switch_gui.SingleInstanceGuard(_PIPE)
    assert g1.try_acquire(), "first guard should acquire the pipe"
    g2 = switch_gui.SingleInstanceGuard(_PIPE)
    assert not g2.try_acquire(), "second guard must be rejected"
    hits: list[int] = []
    g1.activate.connect(lambda: hits.append(1))
    # notify_existing pumps events internally, so the in-process rendezvous
    # completes without a second thread.
    assert g2.notify_existing(timeout=3000), "notify must be acked by the live instance"
    assert hits, "activate signal never fired after notify"
    print("PASS single-instance in-process (acquire / reject / rendezvous-ack / activate)")


def test_zombie_no_ack(app: QtWidgets.QApplication) -> None:
    # A pipe holder that never answers (orphaned onefile child) must not be
    # mistaken for a live window.
    server = QtNetwork.QLocalServer()
    QtNetwork.QLocalServer.removeServer(_PIPE)
    assert server.listen(_PIPE)
    guard = switch_gui.SingleInstanceGuard(_PIPE)
    assert not guard.try_acquire(), "zombie holder should block acquisition"
    t0 = time.time()
    acked = guard.notify_existing(timeout=400)
    assert not acked, "no-ack holder must not be reported as alive"
    assert time.time() - t0 < 2, "notify should time out, not hang"
    print("PASS zombie holder detected (no ack within timeout)")


def test_force_kill_holder() -> None:
    if sys.platform != "win32":
        print("SKIP force-kill (non-Windows)")
        return
    # Refuses to kill a PID that is not (or no longer) one of our processes.
    assert not switch_gui._kill_holder(999999), "foreign/stale PID must be refused"
    zombie = subprocess.Popen(
        [sys.executable, str(_ZOMBIE), _PIPE],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.time() + 10
        while time.time() < deadline and not _pipe_live(_PIPE):
            time.sleep(0.1)
        assert _pipe_live(_PIPE), "zombie never started listening"
        guard = switch_gui.SingleInstanceGuard(_PIPE)
        assert not guard.try_acquire(), "zombie should block acquisition"
        assert switch_gui._kill_holder(zombie.pid), "kill of zombie python failed"
        zombie.wait(timeout=10)
        assert zombie.returncode is not None, "zombie survived the kill"
        assert guard.try_acquire(), "pipe must be free after killing the holder"
    finally:
        if zombie.poll() is None:
            zombie.kill()
            zombie.wait(timeout=10)
    print("PASS force-kill holder (stale PID refused, zombie killed, pipe freed)")


def test_geometry_persistence(app: QtWidgets.QApplication) -> None:
    # Offscreen screen is 800x600 and the window minimum is 720x660, so an
    # exact round-trip is impossible: width clamps to the screen and height
    # clamps to the minimum. That still lets us detect persistence: width
    # 780 == saved value (default would be 840), height 660 == min clamp
    # (default would be 780) — both prove the saved bytes were applied.
    s = QtCore.QSettings(
        QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, "artemis-switch", "gui"
    )
    w1 = switch_gui.MainWindow()
    assert s.value("instance_pid", 0, type=int) == os.getpid(), "pid not registered"
    w1.resize(780, 580)
    w1.show()
    app.processEvents()
    w1.close()  # closeEvent saves geometry to (isolated) settings
    assert s.value("instance_pid", 0, type=int) == 0, "pid not unregistered on close"
    w2 = switch_gui.MainWindow()
    geo = w2.geometry()
    assert geo.width() == 780, f"saved width not restored: {geo}"
    assert geo.height() == 660, f"min-height clamp not applied: {geo}"
    print("PASS geometry persistence + instance_pid registration (saved width applied, min height clamped)")


def test_two_process_exclusivity() -> None:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", ARTEMIS_SWITCH_TESTING="1")
    first = subprocess.Popen(
        [sys.executable, str(_GUI)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.time() + 20
        ready = False
        while time.time() < deadline:
            if _pipe_live(switch_gui.SINGLE_INSTANCE_NAME):
                ready = True
                break
            time.sleep(0.2)
        assert ready, "first instance never started listening"
        t0 = time.time()
        second = subprocess.run(
            [sys.executable, str(_GUI)],
            env=env,
            capture_output=True,
            timeout=30,
        )
        elapsed = time.time() - t0
        assert second.returncode == 0, (second.returncode, second.stderr)
        assert elapsed < 10, f"second instance took {elapsed:.1f}s, should exit fast"
        assert b"already-running" in second.stderr, second.stderr
    finally:
        first.terminate()
        first.wait(timeout=10)
    print(f"PASS two-process exclusivity (second exited in {elapsed:.1f}s)")


def main() -> None:
    _isolated_settings()
    app = QtWidgets.QApplication(sys.argv)
    switch_gui.apply_theme(app)
    test_single_instance_in_process(app)
    test_zombie_no_ack(app)
    test_force_kill_holder()
    test_geometry_persistence(app)
    test_two_process_exclusivity()
    print("ALL PASS")


if __name__ == "__main__":
    main()
