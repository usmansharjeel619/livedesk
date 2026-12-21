"""Poltermouse: a Skydive-style live computer-control agent for Linux (X11)."""

import os
import sys

if sys.platform == "win32":
    # PyQt5 ships an older msvcp140.dll. Whichever copy loads first is used by the whole
    # process, and onnxruntime (on-screen text reading) crashes on the old one, so load the
    # system copy before anything imports Qt.
    import ctypes

    try:
        ctypes.WinDLL(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "msvcp140.dll"))
    except OSError:
        pass  # Visual C++ runtime not installed system-wide
