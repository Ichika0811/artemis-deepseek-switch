#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test double: holds a QLocalServer pipe without ever answering.

Simulates an orphaned onefile payload child (pipe alive, event loop dead).
Usage:  python tests/zombie.py <pipe-name>
"""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6 import QtNetwork  # noqa: E402


def main() -> None:
    name = sys.argv[1]
    server = QtNetwork.QLocalServer()
    QtNetwork.QLocalServer.removeServer(name)
    assert server.listen(name), f"cannot listen on {name}"
    print("zombie listening", flush=True)
    time.sleep(300)  # hold the pipe; never process newConnection


if __name__ == "__main__":
    main()
