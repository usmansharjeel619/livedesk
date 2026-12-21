"""Timeout-bounded, read-only foreground controls via AT-SPI2 or UI Automation."""
from __future__ import annotations

import ctypes
import json
import queue
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class A11yNode:
    role: str
    name: str
    x: int
    y: int
    w: int
    h: int
    checked: bool | None = None
    value: str = ""

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2


def active_window_pid_x11(expected_wid: int = 0) -> int:
    """Read `_NET_WM_PID` of the currently active X11 window (~0.2 ms)."""
    if sys.platform == "win32":
        return 0
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        x11.XFree.argtypes = [ctypes.c_void_p]

        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return 0
        try:
            root = x11.XDefaultRootWindow(dpy)
            a_act = x11.XInternAtom(dpy, b"_NET_ACTIVE_WINDOW", 0)
            a_pid = x11.XInternAtom(dpy, b"_NET_WM_PID", 0)

            def _get_ulong(wid: int, atom: int) -> int:
                t, f, n, a = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
                p = ctypes.c_void_p()
                rc = x11.XGetWindowProperty(dpy, wid, atom, 0, 1, 0, 0, ctypes.byref(t), ctypes.byref(f), ctypes.byref(n), ctypes.byref(a), ctypes.byref(p))
                if rc != 0 or not p.value or n.value == 0:
                    if p.value:
                        x11.XFree(p)
                    return 0
                val = int(ctypes.c_ulong.from_address(p.value).value)
                x11.XFree(p)
                return val

            wid = _get_ulong(root, a_act)
            return _get_ulong(wid, a_pid) if wid else 0
        finally:
            x11.XCloseDisplay(dpy)
    except Exception:
        return 0


class ControlReader:
    """Reuse library imports and the D-Bus connection. Kill stalled scans on timeout."""
    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._closed = False

    def _start(self):
        win = sys.platform == "win32"
        proc = subprocess.Popen(
            [sys.executable if win else "/usr/bin/python3", "-u", str(Path(__file__).with_name("a11y_worker.py"))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if win else 0,
        )
        replies = queue.Queue()

        def read():
            try:
                for line in proc.stdout:
                    replies.put(line)
            finally:
                replies.put(b"")

        threading.Thread(target=read, daemon=True, name="control-reader").start()
        self._proc, self._replies = proc, replies

    def _stop(self):
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()

    def close(self):
        with self._lock:
            self._closed = True
            self._stop()

    def scan(self, wid: int, max_nodes: int = 64, timeout_s: float = 0.45) -> list[A11yNode]:
        if not self._lock.acquire(blocking=False):
            return []
        try:
            if self._closed:
                return []
            target = wid if sys.platform == "win32" else active_window_pid_x11(wid)
            if not target:
                return []
            if self._proc is None:
                self._start()
            self._proc.stdin.write((json.dumps([target, max_nodes]) + "\n").encode())
            self._proc.stdin.flush()
            rows = json.loads(self._replies.get(timeout=timeout_s))
            return [A11yNode(**row) for row in rows
                    if row["name"].strip() and len(row["name"]) <= 96 and min(row["w"], row["h"]) >= 5]
        except (OSError, queue.Empty, ValueError, TypeError, KeyError):
            self._stop()
            return []
        finally:
            self._lock.release()


def query_active_a11y_nodes(max_nodes: int = 40, timeout_s: float = 0.45) -> list[A11yNode]:
    reader = ControlReader()
    try:
        wid = 0
        if sys.platform == "win32":
            user = ctypes.windll.user32
            user.GetForegroundWindow.restype = ctypes.c_void_p
            wid = user.GetForegroundWindow()
        return reader.scan(wid, max_nodes, timeout_s)
    finally:
        reader.close()
