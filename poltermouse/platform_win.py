"""Native Windows (Win32) desktop backend for Poltermouse — zero third-party C deps.

Uses native Win32 APIs via `ctypes` (`user32.dll`, `kernel32.dll`, `dwmapi.dll`):
  - Per-Monitor V2 DPI awareness so click coordinates stay exact on 125%/150%/200% displays
  - Explicit 64-bit-safe `argtypes`/`restype` on all Win32 calls
  - `WinExecutor`: `SendInput` mouse/wheel/keyboard + `KEYEVENTF_UNICODE` (UTF-16LE surrogate pairs),
    UIPI rejection detection, extended keys, guaranteed button/key release, and tagged synthetic events
  - `WinSafetyMonitor`: `WH_KEYBOARD_LL` + `WH_MOUSE_LL` low-level hooks (with polling fallback)
    detecting real physical user mouse AND keyboard takeover while ignoring agent-tagged input
  - `WinDesktopWM`: DWM extended frame bounds, per-monitor work area, minimized-only restore,
    browser tab/window reuse, and `foreground_ready()` responsiveness check
  - `WinClipboard`: null-checked native Win32 `CF_UNICODETEXT` clipboard (<1 ms get/set)

Safe to import on Linux as well (Win32 calls are only invoked on Windows).
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from typing import Callable

from .desktop import WindowInfo
from .executor import ActionRejected, AgentEscapeGuard, EscapeDoubleTap, UserAbort

# Tag embedded in dwExtraInfo on every synthetic SendInput event emitted by Poltermouse.
# ASCII "LDSK" -> 0x4C44534B.
AGENT_INPUT_SIGNATURE = 0x4C44534B

# Win32 constants
SPI_GETWORKAREA = 0x0030
SPI_SETCURSORS = 0x0057

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14

WM_CLOSE = 0x0010
WM_QUIT = 0x0012
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_MOUSEHWHEEL = 0x020E

LLMHF_INJECTED = 0x01

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

SW_RESTORE = 9
DWMWA_EXTENDED_FRAME_BOUNDS = 9
MONITOR_DEFAULTTONEAREST = 2

GMEM_MOVEABLE = 0x0002
CF_UNICODETEXT = 13

PM_NOREMOVE = 0x0000

WIN_APP_ALIASES: dict[str, list[str]] = {
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "gnome-calculator": ["calc.exe"],
    "notepad": ["notepad.exe"],
    "text editor": ["notepad.exe"],
    "editor": ["notepad.exe"],
    "notes": ["notepad.exe"],
    "gnome-text-editor": ["notepad.exe"],
    "files": ["explorer.exe"],
    "file manager": ["explorer.exe"],
    "explorer": ["explorer.exe"],
    "nautilus": ["explorer.exe"],
    "terminal": ["wt.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "gnome-terminal": ["cmd.exe"],
    "chrome": ["chrome.exe", "--new-window"],
    "google-chrome": ["chrome.exe", "--new-window"],
    "browser": ["msedge.exe", "--new-window"],
    "edge": ["msedge.exe", "--new-window"],
    "firefox": ["firefox.exe", "--new-window"],
    "code": ["code", "--new-window"],
    "vscode": ["code", "--new-window"],
}

VK_MAP: dict[str, int] = {
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B,
    "tab": 0x09, "space": 0x20, "spacebar": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "page_up": 0x21, "page_down": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "print_screen": 0x2C, "prtsc": 0x2C,
    "ctrl": 0x11, "control": 0x11, "lctrl": 0xA2, "rctrl": 0xA3, "rcontrol": 0xA3,
    "alt": 0x12, "option": 0x12, "lalt": 0xA4, "ralt": 0xA5,
    "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1,
    "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C, "super": 0x5B, "meta": 0x5B, "cmd": 0x5B,
    "capslock": 0x14, "caps_lock": 0x14,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "+": 0xBB, "plus": 0xBB, "=": 0xBB,
    "-": 0xBD, "minus": 0xBD,
    ",": 0xBC, ".": 0xBE, "/": 0xBF,
}

EXTENDED_VKS: frozenset[int] = frozenset({
    0x21, 0x22,  # PageUp, PageDown
    0x23, 0x24,  # End, Home
    0x25, 0x26, 0x27, 0x28,  # Arrows
    0x2D, 0x2E,  # Insert, Delete
    0x5B, 0x5C,  # LWin, RWin
    0xA3, 0xA5,  # RCtrl, RAlt
})

# Defensive modifier release list (vk, is_extended)
_MODIFIER_VKS: tuple[tuple[int, bool], ...] = (
    (0x11, False), (0xA2, False), (0xA3, True),  # Ctrl, LCtrl, RCtrl
    (0x12, False), (0xA4, False), (0xA5, True),  # Alt, LAlt, RAlt
    (0x10, False), (0xA0, False), (0xA1, False),  # Shift, LShift, RShift
    (0x5B, True), (0x5C, True),  # LWin, RWin
)

_MOUSE_BUTTON_FLAGS: dict[str, tuple[int, int]] = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}

# Win32 64-bit-safe scalar types
ULONG_PTR = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32), ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32), ("dwExtraInfo", ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_uint32), ("wParamL", ctypes.c_uint16), ("wParamH", ctypes.c_uint16)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUT_UNION)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_int32), ("top", ctypes.c_int32),
        ("right", ctypes.c_int32), ("bottom", ctypes.c_int32),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", _POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", wintypes.DWORD),
        ("pt", _POINT),
    ]


_WIN32_API_LOCK = threading.Lock()
_WIN32_API_READY = False
_ENUM_WINDOWS_CB = None
_HOOK_PROC_CB = None
_DWMAPI = None


def _ensure_win32_api() -> bool:
    """Configure explicit 64-bit-safe argtypes and restype for all Win32 functions used."""
    global _WIN32_API_READY, _ENUM_WINDOWS_CB, _HOOK_PROC_CB, _DWMAPI
    if sys.platform != "win32":
        return False
    if _WIN32_API_READY:
        return True
    with _WIN32_API_LOCK:
        if _WIN32_API_READY:
            return True
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        _ENUM_WINDOWS_CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, LPARAM)
        _HOOK_PROC_CB = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)

        # DPI & system settings
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        user32.SetProcessDPIAware.argtypes = []
        user32.SetProcessDPIAware.restype = wintypes.BOOL
        user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
        user32.SystemParametersInfoW.restype = wintypes.BOOL
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int

        # Input & pointer
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
        user32.GetLastInputInfo.restype = wintypes.BOOL
        user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
        user32.VkKeyScanW.restype = ctypes.c_short

        # Clipboard
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.argtypes = []
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HGLOBAL]
        user32.SetClipboardData.restype = wintypes.HGLOBAL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = wintypes.HGLOBAL
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL

        # Monitors & windows
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.IsWindowEnabled.argtypes = [wintypes.HWND]
        user32.IsWindowEnabled.restype = wintypes.BOOL
        if hasattr(user32, "IsHungAppWindow"):
            user32.IsHungAppWindow.argtypes = [wintypes.HWND]
            user32.IsHungAppWindow.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.MoveWindow.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL]
        user32.MoveWindow.restype = wintypes.BOOL
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.EnumWindows.argtypes = [_ENUM_WINDOWS_CB, LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL

        # Hooks & message loop
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOK_PROC_CB, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HANDLE
        user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, WPARAM, LPARAM]
        user32.CallNextHookEx.restype = LRESULT
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [ctypes.POINTER(_MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = ctypes.c_int
        user32.PeekMessageW.argtypes = [ctypes.POINTER(_MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        user32.PeekMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]
        user32.DispatchMessageW.restype = LRESULT
        user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, WPARAM, LPARAM]
        user32.PostThreadMessageW.restype = wintypes.BOOL

        # kernel32
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
        kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalFree.restype = wintypes.HGLOBAL
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        kernel32.GetTickCount.argtypes = []
        kernel32.GetTickCount.restype = wintypes.DWORD

        # dwmapi (optional)
        try:
            dwmapi = ctypes.windll.dwmapi
            dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
            _DWMAPI = dwmapi
        except Exception:
            _DWMAPI = None

        _WIN32_API_READY = True
        return True


def enable_windows_dpi_awareness() -> None:
    """Ensure physical pixel coordinates match screenshots on high-DPI Windows monitors."""
    if not _ensure_win32_api():
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def restore_system_cursors() -> bool:
    """Reload standard Windows system cursors (`SPI_SETCURSORS`)."""
    if not _ensure_win32_api():
        return True
    try:
        return bool(ctypes.windll.user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0))
    except Exception:
        return False


def _split_key_combo(keys: str | list[str] | tuple[str, ...]) -> list[str]:
    """Parse key combo strings cleanly, including literal '+' keys like 'ctrl++'."""
    if not isinstance(keys, str):
        return [str(k).strip() for k in keys if str(k).strip()]
    s = keys.strip()
    if not s:
        return []
    if s == "+":
        return ["+"]
    out: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            break
        if s[i] == "+":
            out.append("+")
            i += 1
            while i < n and s[i].isspace():
                i += 1
            if i < n and s[i] == "+":
                i += 1
            continue
        j = s.find("+", i)
        if j == -1:
            tok = s[i:].strip()
            if tok:
                out.append(tok)
            break
        tok = s[i:j].strip()
        if tok:
            out.append(tok)
        i = j + 1
    return out


# --------------------------------------------------------------------------
# Native Win32 Safety Monitor (low-level hooks + polling fallback)
# --------------------------------------------------------------------------
class WinSafetyMonitor:
    """Watches physical Windows mouse & keyboard input; ignores Poltermouse's tagged SendInput events."""

    def __init__(
        self,
        move_px: int = 110,
        watch_mouse: bool = True,
        watch_esc: bool = True,
        watch_keys: bool = True,
    ):
        self.move_px = move_px
        self.watch_mouse = watch_mouse
        self.watch_esc = watch_esc
        self.watch_keys = watch_keys
        self.aborted = threading.Event()
        self.reason = ""
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._hook_ready = threading.Event()
        self._hooks_installed = False
        self._hook_tid: int | None = None
        self._kbd_hook = None
        self._mouse_hook = None
        self._kbd_proc = None
        self._mouse_proc = None
        self._armed = False
        self._agent_busy = False
        self._grace_until = 0.0
        self._expected_xy: tuple[int, int] | None = None
        self._last_agent_input_t = 0.0
        self._last_input_tick: int | None = None
        self._agent_esc = AgentEscapeGuard()    # the app's own Escape presses, for the polling fallback
        self._esc_times: list[float] = []
        self._thread: threading.Thread | None = None

    def _trigger(self, reason: str) -> None:
        if not self.aborted.is_set():
            self.reason = reason
            self.aborted.set()

    def _note_agent_key(self, vk: int, down: bool) -> None:
        self._last_agent_input_t = time.perf_counter()
        if vk == 0x1B:
            self._agent_esc.note(bool(down))

    @staticmethod
    def _cursor() -> tuple[int, int]:
        if sys.platform != "win32":
            return (0, 0)
        pt = _POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    @staticmethod
    def _get_last_input_tick() -> int | None:
        if sys.platform != "win32":
            return None
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return int(lii.dwTime)
        return None

    def arm(self, active: bool) -> None:
        with self._lock:
            self._armed = bool(active)
            self._agent_busy = False
            self._esc_times = []
            if active:
                self.aborted.clear()
                self.reason = ""
                self._expected_xy = self._cursor() if sys.platform == "win32" else None
                self._last_input_tick = self._get_last_input_tick()
                self._grace_until = time.perf_counter() + (0.0 if self._hooks_installed else 0.05)
            else:
                self._expected_xy = None
                self._grace_until = 0.0

    def start(self) -> "WinSafetyMonitor":
        enable_windows_dpi_awareness()
        self._stop.clear()
        self._hook_ready.clear()
        self._thread = threading.Thread(target=self._run, name="win-safety", daemon=True)
        self._thread.start()
        if sys.platform == "win32":
            self._hook_ready.wait(timeout=0.35)
        return self

    def stop(self) -> None:
        self._stop.set()
        tid = self._hook_tid
        if sys.platform == "win32" and tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def begin_agent_motion(self) -> None:
        now = time.perf_counter()
        with self._lock:
            self._agent_busy = True
            self._last_agent_input_t = now

    def update_agent_motion(self, xy: tuple[int, int]) -> None:
        now = time.perf_counter()
        with self._lock:
            self._expected_xy = xy
            self._last_agent_input_t = now

    def end_agent_motion(self, xy: tuple[int, int]) -> None:
        now = time.perf_counter()
        with self._lock:
            self._expected_xy = xy
            self._agent_busy = False
            self._last_agent_input_t = now
            self._last_input_tick = self._get_last_input_tick()
            self._grace_until = now + (0.02 if self._hooks_installed else 0.10)

    def check(self) -> None:
        if self.aborted.is_set():
            raise UserAbort(self.reason or "Stopped by user")

    def _run(self) -> None:
        if not _ensure_win32_api():
            self._hook_ready.set()
            return
        if self._run_hooks():
            return
        if not self._stop.is_set():
            self._run_polling()

    def _run_hooks(self) -> bool:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        msg = _MSG()
        # Ensure this thread owns a Win32 message queue before PostThreadMessageW can target it.
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        self._hook_tid = int(kernel32.GetCurrentThreadId())
        hmod = kernel32.GetModuleHandleW(None)

        want_kbd = self.watch_esc or self.watch_keys
        want_mouse = self.watch_mouse

        def kbd_cb(n_code: int, w_param: int, l_param: int) -> int:
            if n_code >= 0 and l_param and not self.aborted.is_set():
                if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    kb = _KBDLLHOOKSTRUCT.from_address(l_param)
                    if int(kb.dwExtraInfo) != AGENT_INPUT_SIGNATURE:
                        vk = int(kb.vkCode)
                        if vk == 0x1B:
                            if self.watch_esc:
                                if self._armed:
                                    self._trigger("User pressed Escape")
                                else:
                                    now = time.perf_counter()
                                    esc = [t for t in self._esc_times if now - t <= 0.65]
                                    esc.append(now)
                                    self._esc_times = esc
                                    if len(esc) >= 2:
                                        self._trigger("Double Escape pressed")
                        elif self._armed and self.watch_keys:
                            self._trigger(f"User pressed key (vk=0x{vk:02X})")
            return user32.CallNextHookEx(self._kbd_hook, n_code, w_param, l_param)

        def mouse_cb(n_code: int, w_param: int, l_param: int) -> int:
            if n_code >= 0 and l_param and not self.aborted.is_set() and self._armed and self.watch_mouse:
                ms = _MSLLHOOKSTRUCT.from_address(l_param)
                if int(ms.dwExtraInfo) != AGENT_INPUT_SIGNATURE:
                    if w_param in (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN, WM_XBUTTONDOWN):
                        self._trigger("User clicked mouse")
                    elif w_param in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
                        self._trigger("User scrolled mouse")
                    elif w_param == WM_MOUSEMOVE:
                        pt = (int(ms.pt.x), int(ms.pt.y))
                        exp = self._expected_xy
                        if exp is None:
                            self._expected_xy = pt
                        else:
                            is_physical = (int(ms.flags) & LLMHF_INJECTED) == 0
                            if (not self._agent_busy or is_physical) and math.hypot(pt[0] - exp[0], pt[1] - exp[1]) > self.move_px:
                                self._trigger(f"User moved mouse ({pt[0]},{pt[1]} vs {exp})")
            return user32.CallNextHookEx(self._mouse_hook, n_code, w_param, l_param)

        installed_ok = True
        try:
            if want_kbd:
                self._kbd_proc = _HOOK_PROC_CB(kbd_cb)
                self._kbd_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kbd_proc, hmod, 0)
                if not self._kbd_hook:
                    installed_ok = False
            if installed_ok and want_mouse:
                self._mouse_proc = _HOOK_PROC_CB(mouse_cb)
                self._mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_proc, hmod, 0)
                if not self._mouse_hook:
                    installed_ok = False
            if not installed_ok:
                return False

            self._hooks_installed = True
            self._hook_ready.set()
            while not self._stop.is_set():
                rc = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if rc <= 0:  # WM_QUIT (0) or error (-1)
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            return True
        except Exception:
            return False
        finally:
            self._hooks_installed = False
            if self._kbd_hook:
                try:
                    user32.UnhookWindowsHookEx(self._kbd_hook)
                except Exception:
                    pass
                self._kbd_hook = None
            if self._mouse_hook:
                try:
                    user32.UnhookWindowsHookEx(self._mouse_hook)
                except Exception:
                    pass
                self._mouse_hook = None
            self._kbd_proc = None
            self._mouse_proc = None
            self._hook_tid = None
            self._hook_ready.set()

    def _run_polling(self) -> None:
        """Safe fallback when low-level Win32 hooks cannot be installed."""
        user32 = ctypes.windll.user32
        double_tap = EscapeDoubleTap()
        while not self._stop.is_set():
            if self.aborted.is_set():
                double_tap.reset()
                self._stop.wait(0.05)
                continue
            now = time.perf_counter()
            with self._lock:
                armed = self._armed
                busy = self._agent_busy
                exp = self._expected_xy
                grace = self._grace_until
                last_tick = self._last_input_tick
                last_agent_t = self._last_agent_input_t

            if self.watch_esc:
                before = self._agent_esc.snapshot()
                down = bool(user32.GetAsyncKeyState(0x1B) & 0x8000)
                after = self._agent_esc.snapshot()
                now = time.perf_counter()
                tainted = self._agent_esc.tainted(before, after, now)
                if armed:
                    if double_tap.pressed(down, tainted):    # one real press stops a running task
                        self._trigger("User pressed Escape")
                        continue
                elif double_tap.sample(now, down, tainted):
                    self._trigger("Double Escape pressed")
                    continue

            if armed and not busy and now >= grace:
                if self.watch_mouse and exp is not None:
                    px, py = self._cursor()
                    if math.hypot(px - exp[0], py - exp[1]) > self.move_px:
                        self._trigger(f"User moved mouse ({px},{py} vs {exp})")
                        continue
                if (self.watch_keys or self.watch_mouse) and (now - last_agent_t) > 0.12:
                    cur_tick = self._get_last_input_tick()
                    if last_tick is not None and cur_tick is not None and cur_tick != last_tick:
                        self._trigger("User input detected")
                        continue
            self._stop.wait(0.015)


# --------------------------------------------------------------------------
# Native Win32 SendInput Executor (<1 ms clicks & Unicode typing)
# --------------------------------------------------------------------------
@dataclass
class WinExecutor:
    scale: float
    fence: tuple[int, int, int, int] | None = None
    allow_keys: bool = True
    safety: WinSafetyMonitor | None = None
    on_action: Callable[[dict, tuple[int, int] | None], None] | None = None
    screen_origin: tuple[int, int] = (0, 0)
    log: list = field(default_factory=list)
    _state_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _held_buttons: set[str] = field(default_factory=set, init=False, repr=False)
    _held_vks: set[tuple[int, bool]] = field(default_factory=set, init=False, repr=False)

    def __post_init__(self):
        enable_windows_dpi_awareness()
        self._user32 = ctypes.windll.user32 if sys.platform == "win32" else None

    def release_all(self) -> None:
        """Guarantee release of any held mouse buttons, tracked VKs, and stuck modifier keys."""
        if self._user32 is None:
            return
        with self._state_lock:
            buttons = list(self._held_buttons)
            vks = list(self._held_vks)
            self._held_buttons.clear()
            self._held_vks.clear()

        for btn in buttons:
            flags = _MOUSE_BUTTON_FLAGS.get(btn)
            if not flags:
                continue
            try:
                inp = _INPUT(
                    type=0,
                    u=_INPUT_UNION(mi=_MOUSEINPUT(dwFlags=flags[1], dwExtraInfo=AGENT_INPUT_SIGNATURE)),
                )
                self._send(inp)
            except Exception:
                pass

        released: set[tuple[int, bool]] = set()
        for vk, ext in vks:
            released.add((vk, ext))
            try:
                fl = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if ext else 0)
                inp = _INPUT(
                    type=1,
                    u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk, dwFlags=fl, dwExtraInfo=AGENT_INPUT_SIGNATURE)),
                )
                self._send(inp)
            except Exception:
                pass
            if self.safety and vk == 0x1B:
                self.safety._note_agent_key(vk, False)

        for vk, ext in _MODIFIER_VKS:
            if (vk, ext) in released:
                continue
            try:
                if self._user32.GetAsyncKeyState(vk) & 0x8000:
                    fl = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if ext else 0)
                    inp = _INPUT(
                        type=1,
                        u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk, dwFlags=fl, dwExtraInfo=AGENT_INPUT_SIGNATURE)),
                    )
                    self._send(inp)
            except Exception:
                pass

    def close(self) -> None:
        self.release_all()

    def _xy(self, x, y) -> tuple[int, int]:
        ox, oy = self.screen_origin
        sx, sy = ox + round(float(x) * self.scale), oy + round(float(y) * self.scale)
        if self.fence:
            fx, fy, fw, fh = self.fence
            if not (fx <= sx < fx + fw and fy <= sy < fy + fh):
                raise ActionRejected(f"({x},{y}) is outside the allowed window")
        return sx, sy

    def cursor_screen(self) -> tuple[int, int]:
        pt = _POINT()
        self._user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    def cursor_model(self) -> tuple[int, int]:
        ox, oy = self.screen_origin
        x, y = self.cursor_screen()
        return round((x - ox) / self.scale), round((y - oy) / self.scale)

    def _send(self, *inputs: _INPUT) -> None:
        if not inputs:
            return
        arr = (_INPUT * len(inputs))(*inputs)
        sent = int(self._user32.SendInput(len(inputs), ctypes.byref(arr), ctypes.sizeof(_INPUT)))
        if sent != len(inputs):
            raise ActionRejected("Input blocked by Windows UIPI (elevated/protected window)")

    def _norm_abs(self, x: int, y: int) -> tuple[int, int]:
        vx = self._user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        vy = self._user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
        vw = max(1, self._user32.GetSystemMetrics(78) - 1)  # SM_CXVIRTUALSCREEN
        vh = max(1, self._user32.GetSystemMetrics(79) - 1)  # SM_CYVIRTUALSCREEN
        nx = round((x - vx) * 65535 / vw)
        ny = round((y - vy) * 65535 / vh)
        return max(0, min(65535, nx)), max(0, min(65535, ny))

    def _move(self, x: int, y: int) -> None:
        nx, ny = self._norm_abs(x, y)
        inp = _INPUT(
            type=0,
            u=_INPUT_UNION(
                mi=_MOUSEINPUT(
                    dx=nx, dy=ny,
                    dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                    dwExtraInfo=AGENT_INPUT_SIGNATURE,
                )
            ),
        )
        self._send(inp)

    def _mouse_flag(self, flag: int, data: int = 0) -> None:
        inp = _INPUT(
            type=0,
            u=_INPUT_UNION(
                mi=_MOUSEINPUT(
                    mouseData=data & 0xFFFFFFFF,
                    dwFlags=flag,
                    dwExtraInfo=AGENT_INPUT_SIGNATURE,
                )
            ),
        )
        self._send(inp)

    def _mouse_button(self, btn: str, down: bool) -> None:
        flags = _MOUSE_BUTTON_FLAGS[btn]
        if down:
            with self._state_lock:
                self._held_buttons.add(btn)
            self._mouse_flag(flags[0])
        else:
            try:
                self._mouse_flag(flags[1])
            finally:
                with self._state_lock:
                    self._held_buttons.discard(btn)

    def _vk_event(self, vk: int, up: bool = False, extended: bool | None = None) -> None:
        ext = (vk in EXTENDED_VKS) if extended is None else bool(extended)
        flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if ext else 0)
        if not up:
            with self._state_lock:
                self._held_vks.add((vk, ext))
            if self.safety and vk == 0x1B:
                self.safety._note_agent_key(vk, True)
        inp = _INPUT(
            type=1,
            u=_INPUT_UNION(
                ki=_KEYBDINPUT(wVk=vk, dwFlags=flags, dwExtraInfo=AGENT_INPUT_SIGNATURE)
            ),
        )
        try:
            self._send(inp)
        except BaseException:
            if not up and self.safety and vk == 0x1B:
                self.safety._note_agent_key(vk, False)    # Windows refused it: nothing is held
            raise
        finally:
            if up:
                with self._state_lock:
                    self._held_vks.discard((vk, ext))
                if self.safety and vk == 0x1B:
                    self.safety._note_agent_key(vk, False)

    def _resolve_vk(self, name: str) -> int:
        vk, _, _ = self._resolve_vk_with_mods(name)
        return vk

    def _resolve_vk_with_mods(self, name: str) -> tuple[int, bool, list[int]]:
        """Resolve key name -> (vk, is_extended, implied_modifier_vks)."""
        raw = name.strip()
        k = raw.lower()
        if k in VK_MAP:
            vk = VK_MAP[k]
            return vk, vk in EXTENDED_VKS, []
        if len(raw) == 1:
            c = raw.upper()
            if "A" <= c <= "Z" or "0" <= c <= "9":
                return ord(c), False, []
            res = int(self._user32.VkKeyScanW(raw))
            if res != -1:
                vk = res & 0xFF
                shift_state = (res >> 8) & 0xFF
                implied: list[int] = []
                if shift_state & 0x01:
                    implied.append(0x10)  # Shift
                if shift_state & 0x02:
                    implied.append(0x11)  # Ctrl
                if shift_state & 0x04:
                    implied.append(0x12)  # Alt
                return vk, vk in EXTENDED_VKS, implied
        return 0, False, []

    def _resolve_combo(self, keys: str | list[str] | tuple[str, ...]) -> list[tuple[int, bool]]:
        tokens = _split_key_combo(keys)
        explicit: list[tuple[int, bool]] = []
        implied: list[tuple[int, bool]] = []
        for tok in tokens:
            vk, ext, mods = self._resolve_vk_with_mods(tok)
            if not vk:
                continue
            for mvk in mods:
                pair = (mvk, mvk in EXTENDED_VKS)
                if pair not in implied and pair not in explicit:
                    implied.append(pair)
            explicit.append((vk, ext))
        out = [p for p in implied if p not in explicit]
        out.extend(explicit)
        return out

    def _type_unicode(self, text: str) -> None:
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        for ch in normalized:
            if self.safety:
                self.safety.check()
            if ch == "\n":
                try:
                    self._vk_event(0x0D, False, False)
                finally:
                    self._vk_event(0x0D, True, False)
            elif ch == "\t":
                try:
                    self._vk_event(0x09, False, False)
                finally:
                    self._vk_event(0x09, True, False)
            else:
                code = ord(ch)
                if code > 0xFFFF:
                    raw = ch.encode("utf-16-le")
                    hi = int.from_bytes(raw[0:2], "little")
                    lo = int.from_bytes(raw[2:4], "little")
                    inputs = (
                        _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0, wScan=hi, dwFlags=KEYEVENTF_UNICODE, dwExtraInfo=AGENT_INPUT_SIGNATURE))),
                        _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0, wScan=lo, dwFlags=KEYEVENTF_UNICODE, dwExtraInfo=AGENT_INPUT_SIGNATURE))),
                        _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0, wScan=hi, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, dwExtraInfo=AGENT_INPUT_SIGNATURE))),
                        _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0, wScan=lo, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, dwExtraInfo=AGENT_INPUT_SIGNATURE))),
                    )
                    self._send(*inputs)
                else:
                    dn = _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, dwExtraInfo=AGENT_INPUT_SIGNATURE)))
                    up = _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, dwExtraInfo=AGENT_INPUT_SIGNATURE)))
                    self._send(dn, up)
            time.sleep(0.001)

    @staticmethod
    def _scale_scroll(val: int) -> int:
        if abs(val) > 20:
            return (1 if val > 0 else -1) * max(1, min(10, round(abs(val) / 100)))
        return max(-10, min(10, val))

    def run(self, a: dict) -> str:
        if self.safety:
            self.safety.check()
        t0 = time.perf_counter()
        kind = a["type"]
        screen_xy: tuple[int, int] | None = None
        mod_pairs = self._resolve_combo(a.get("modifiers", []))

        def with_mods(fn):
            pressed: list[tuple[int, bool]] = []
            try:
                for vk, ext in mod_pairs:
                    self._vk_event(vk, False, ext)
                    pressed.append((vk, ext))
                fn()
            finally:
                for vk, ext in reversed(pressed):
                    try:
                        self._vk_event(vk, True, ext)
                    except Exception:
                        pass

        def with_motion(xy: tuple[int, int], fn):
            if self.safety:
                self.safety.begin_agent_motion()
            try:
                fn()
            finally:
                if self.safety:
                    self.safety.end_agent_motion(xy)

        if kind in ("click", "double_click", "triple_click", "right_click", "middle_click"):
            x, y = self._xy(a["x"], a["y"])
            screen_xy = (x, y)
            n = {"click": 1, "double_click": 2, "triple_click": 3,
                 "right_click": 1, "middle_click": 1}[kind]
            btn = "right" if kind == "right_click" else "middle" if kind == "middle_click" else str(a.get("button", "left") or "left").lower()
            if btn not in _MOUSE_BUTTON_FLAGS:
                btn = "left"

            def do_click():
                self._move(x, y)
                time.sleep(0.005)
                for i in range(n):
                    if self.safety:
                        self.safety.check()
                    self._mouse_button(btn, True)
                    try:
                        time.sleep(0.012)
                    finally:
                        try:
                            self._mouse_button(btn, False)
                        except Exception:
                            pass
                    if i + 1 < n:
                        time.sleep(0.025)

            with_motion((x, y), lambda: with_mods(do_click))
        elif kind == "move":
            x, y = self._xy(a["x"], a["y"])
            screen_xy = (x, y)
            with_motion((x, y), lambda: self._move(x, y))
        elif kind == "drag":
            pts = [self._xy(px, py) for px, py in a["path"]]
            if len(pts) < 2:
                raise ActionRejected("drag requires at least 2 points")
            screen_xy = pts[-1]
            btn = str(a.get("button", "left") or "left").lower()
            if btn not in _MOUSE_BUTTON_FLAGS:
                btn = "left"
            steps = 14

            def do_drag():
                self._move(*pts[0])
                if self.safety:
                    self.safety.update_agent_motion(pts[0])
                time.sleep(0.005)
                self._mouse_button(btn, True)
                try:
                    time.sleep(0.012)
                    for idx in range(len(pts) - 1):
                        x0, y0 = pts[idx]
                        x1, y1 = pts[idx + 1]
                        for s in range(1, steps + 1):
                            if self.safety:
                                self.safety.check()
                            frac = s / steps
                            ix = round(x0 + (x1 - x0) * frac)
                            iy = round(y0 + (y1 - y0) * frac)
                            self._move(ix, iy)
                            if self.safety:
                                self.safety.update_agent_motion((ix, iy))
                            time.sleep(0.005)
                    time.sleep(0.015)
                finally:
                    try:
                        self._mouse_button(btn, False)
                    except Exception:
                        pass

            with_motion(pts[-1], lambda: with_mods(do_drag))
        elif kind == "scroll":
            if a.get("x") is not None and a.get("y") is not None:
                x, y = self._xy(a["x"], a["y"])
                screen_xy = (x, y)
                with_motion((x, y), lambda: self._move(x, y))
            dy = self._scale_scroll(int(a.get("dy", 0) or 0))
            dx = self._scale_scroll(int(a.get("dx", 0) or 0))

            def do_scroll():
                if dy:
                    # Win32 WHEEL_DELTA=120; positive=up, negative=down (opposite of our +down convention)
                    self._mouse_flag(MOUSEEVENTF_WHEEL, -dy * 120)
                if dx:
                    self._mouse_flag(MOUSEEVENTF_HWHEEL, dx * 120)

            with_mods(do_scroll)
        elif kind == "type":
            if not self.allow_keys:
                raise ActionRejected("keyboard input disabled")
            self._type_unicode(a.get("text", ""))
        elif kind == "key":
            if not self.allow_keys:
                raise ActionRejected("keyboard input disabled")
            vk_pairs = self._resolve_combo(a.get("keys", a.get("text", [])))
            repeat = max(1, int(a.get("repeat", 1)))
            for _ in range(repeat):
                if self.safety:
                    self.safety.check()
                pressed: list[tuple[int, bool]] = []
                try:
                    for vk, ext in vk_pairs:
                        self._vk_event(vk, False, ext)
                        pressed.append((vk, ext))
                    time.sleep(0.005)
                finally:
                    for vk, ext in reversed(pressed):
                        try:
                            self._vk_event(vk, True, ext)
                        except Exception:
                            pass
                time.sleep(0.005)
        elif kind == "wait":
            remaining = max(0.0, min(float(a.get("seconds", 0.5)), 3.0))
            while remaining > 0.0:
                if self.safety:
                    self.safety.check()
                chunk = min(0.03, remaining)
                time.sleep(chunk)
                remaining -= chunk
            if self.safety:
                self.safety.check()
        elif kind in ("screenshot", "zoom", "cursor_position", "done"):
            pass
        else:
            raise ActionRejected(f"unsupported action {kind}")

        if self.on_action:
            try:
                self.on_action(a, screen_xy)
            except Exception:
                pass
        self.log.append((kind, (time.perf_counter() - t0) * 1000))
        return "ok"


# --------------------------------------------------------------------------
# Native Win32 Window Manager & App Launcher
# --------------------------------------------------------------------------
class WinDesktopWM:
    """Direct Win32 window enumeration, activation, tiling, and launching."""

    def __init__(self):
        enable_windows_dpi_awareness()
        self._user32 = ctypes.windll.user32 if sys.platform == "win32" else None
        self.screen_w = self._user32.GetSystemMetrics(0) if self._user32 else 1920
        self.screen_h = self._user32.GetSystemMetrics(1) if self._user32 else 1080
        self.spawned_wids: list[int] = []

    def close(self) -> None:
        pass

    def _work_area(self, wid: int | None = None) -> tuple[int, int, int, int]:
        if wid and self._user32 is not None:
            try:
                hmon = self._user32.MonitorFromWindow(wid, MONITOR_DEFAULTTONEAREST)
                if hmon:
                    mi = _MONITORINFO()
                    mi.cbSize = ctypes.sizeof(_MONITORINFO)
                    if self._user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                        w = mi.rcWork
                        return w.left, w.top, w.right - w.left, w.bottom - w.top
            except Exception:
                pass
        rc = _RECT()
        if self._user32 and self._user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rc), 0):
            return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top
        return 0, 0, self.screen_w, self.screen_h - 48

    def _window_rect(self, hwnd: int) -> tuple[int, int, int, int] | None:
        rc = _RECT()
        if _DWMAPI is not None:
            try:
                hr = _DWMAPI.DwmGetWindowAttribute(
                    hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rc), ctypes.sizeof(rc)
                )
                if hr == 0 and (rc.right - rc.left) > 0 and (rc.bottom - rc.top) > 0:
                    return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top
            except Exception:
                pass
        if not self._user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return None
        return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top

    def _window_info(self, hwnd: int, fg: int) -> WindowInfo | None:
        if not hwnd or not self._user32.IsWindowVisible(hwnd):
            return None
        if self._user32.IsIconic(hwnd):
            return None
        length = self._user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return None
        tbuf = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(hwnd, tbuf, length + 1)
        title = tbuf.value.strip()
        if not title or title in ("Program Manager", "Windows Input Experience"):
            return None
        rect = self._window_rect(hwnd)
        if rect is None:
            return None
        x, y, w, h = rect
        if w < 90 or h < 60:
            return None
        cbuf = ctypes.create_unicode_buffer(128)
        self._user32.GetClassNameW(hwnd, cbuf, 128)
        return WindowInfo(
            wid=int(hwnd), title=title, wm_class=cbuf.value,
            x=x, y=y, w=w, h=h, active=(int(hwnd) == int(fg)),
        )

    def active_wid(self) -> int:
        hwnd = self._user32.GetForegroundWindow()
        return int(hwnd) if hwnd else 0

    def active_window(self) -> WindowInfo | None:
        fg = self.active_wid()
        return self._window_info(fg, fg) if fg else None

    def foreground_ready(self, expected_wid: int | None = None) -> tuple[bool, WindowInfo | None]:
        """Check whether the foreground window matches expectations, is enabled, and is responsive."""
        if self._user32 is None:
            return False, None
        fg = self.active_wid()
        if not fg:
            return False, None
        wi = self._window_info(fg, fg)
        if expected_wid is not None and int(fg) != int(expected_wid):
            return False, wi
        if not self._user32.IsWindow(fg) or self._user32.IsIconic(fg):
            return False, wi
        if not self._user32.IsWindowEnabled(fg):
            return False, wi
        try:
            if hasattr(self._user32, "IsHungAppWindow") and self._user32.IsHungAppWindow(fg):
                return False, wi
        except Exception:
            pass
        return (wi is not None), wi

    def list_windows(self) -> list[WindowInfo]:
        fg = self.active_wid()
        wins: list[WindowInfo] = []

        def cb(hwnd, _lp):
            if hwnd:
                wi = self._window_info(int(hwnd), fg)
                if wi is not None:
                    wins.append(wi)
            return True

        self._user32.EnumWindows(_ENUM_WINDOWS_CB(cb), 0)
        return wins

    def activate_wid(self, wid: int, wait_s: float = 0.25) -> bool:
        if self._user32.IsIconic(wid):
            self._user32.ShowWindow(wid, SW_RESTORE)
        self._user32.BringWindowToTop(wid)
        self._user32.SetForegroundWindow(wid)
        deadline = time.perf_counter() + wait_s
        while time.perf_counter() < deadline:
            if self.active_wid() == int(wid):
                return True
            time.sleep(0.01)
        return self.active_wid() == int(wid)

    def focus_window(self, query: str) -> WindowInfo | None:
        q = query.strip().lower()
        if not q:
            return self.active_window()
        wins = self.list_windows()
        scored = []
        for idx, w in enumerate(wins):
            tl, cl = w.title.lower(), w.wm_class.lower()
            if q == tl or q == cl:
                scored.append((0, idx, w))
            elif tl.startswith(q) or cl.startswith(q):
                scored.append((1, idx, w))
            elif q in tl:
                scored.append((2, idx, w))
            elif q in cl:
                scored.append((3, idx, w))
        if not scored:
            return None
        scored.sort(key=lambda item: (item[0], item[1]))
        target = scored[0][2]
        if not self.activate_wid(target.wid):
            return None
        active = self.active_window()
        return active if active and active.wid == target.wid else None

    def tile_window(self, wid: int, side: str) -> bool:
        wx, wy, ww, wh = self._work_area(wid)
        self._user32.ShowWindow(wid, SW_RESTORE)
        if side == "left":
            x, y, w, h = wx, wy, ww // 2, wh
        elif side == "right":
            x, y, w, h = wx + ww // 2, wy, ww // 2, wh
        elif side == "center":
            w, h = min(1280, int(ww * 0.65)), min(900, int(wh * 0.8))
            x, y = wx + (ww - w) // 2, wy + (wh - h) // 2
        elif side == "full":
            x, y, w, h = wx, wy, ww, wh
        else:
            return False
        self._user32.MoveWindow(wid, x, y, w, h, True)
        time.sleep(0.035)
        return True

    def close_window(self, wid: int) -> None:
        self._user32.PostMessageW(wid, WM_CLOSE, 0, 0)

    def close_windows_by_query(self, title: str = "", all_matching: bool = False) -> tuple[bool, str]:
        q = (title or "").strip().lower()
        wins = [w for w in self.list_windows() if "poltermouse" not in w.title.lower() and "poltermouse" not in w.wm_class.lower()]
        if not wins:
            return False, "No open windows to close"
        if not q or q in ("active", "current", "this", "window", "this window"):
            aw = self.active_window()
            targets = [aw] if (aw and "poltermouse" not in aw.title.lower()) else [wins[0]]
        else:
            terms = ("chrome", "google chrome") if q in ("chrome", "google chrome") else (q,)
            matched = [w for w in wins if any(t in w.title.lower() or t in w.wm_class.lower() for t in terms)]
            if not matched:
                return False, f"No open window matching '{title}'"
            targets = matched if all_matching else [matched[0]]
        for w in targets:
            self.close_window(w.wid)
        time.sleep(0.25)
        names = ", ".join(f"'{w.title[:32]}'" for w in targets[:4])
        return True, f"closed {len(targets)} window(s): {names}"

    def close_spawned(self) -> None:
        for wid in list(self.spawned_wids):
            self.close_window(wid)
        self.spawned_wids.clear()

    def _find_browser(self) -> str | None:
        for exe in ("chrome.exe", "msedge.exe", "firefox.exe"):
            p = shutil.which(exe)
            if p:
                return p
        for candidate in (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Mozilla Firefox\firefox.exe",
        ):
            if os.path.exists(candidate):
                return candidate
        return None

    def _find_browser_windows(self, exe: str = "") -> list[WindowInfo]:
        e = os.path.basename(exe or "").lower()
        if "chrome" in e:
            class_keys = ("chrome_widgetwin",)
            title_keys = ("google chrome", "chrome")
        elif "edge" in e or "msedge" in e:
            class_keys = ("chrome_widgetwin",)
            title_keys = ("microsoft edge", "edge")
        elif "firefox" in e:
            class_keys = ("mozillawindowclass",)
            title_keys = ("mozilla firefox", "firefox")
        else:
            class_keys = ("chrome_widgetwin", "mozillawindowclass")
            title_keys = ("google chrome", "microsoft edge", "mozilla firefox")

        out: list[WindowInfo] = []
        for w in self.list_windows():
            tl = w.title.lower()
            cl = w.wm_class.lower()
            if "poltermouse" in tl or "poltermouse" in cl:
                continue
            if any(tk in tl for tk in title_keys):
                out.append(w)
            elif not e and any(ck in cl for ck in class_keys) and ("code" not in tl and "visual studio" not in tl):
                out.append(w)
            elif "firefox" in e and any(ck in cl for ck in class_keys):
                out.append(w)
        return out

    @staticmethod
    def _blank_tab_url(browser: str | None) -> str:
        name = os.path.basename(browser or "").lower()
        if "chrome" in name:
            return "chrome://newtab"
        if "edge" in name or "msedge" in name:
            return "edge://newtab"
        return "about:blank"

    def open_app(self, app: str, args: str = "", timeout_s: float = 4.0) -> tuple[bool, str, WindowInfo | None]:
        key = app.strip().lower()
        cmd = list(WIN_APP_ALIASES.get(key, [app.strip()]))
        if cmd[0] in ("chrome.exe", "msedge.exe", "firefox.exe") and not shutil.which(cmd[0]):
            found = self._find_browser()
            if found:
                cmd[0] = found
        if args.strip():
            cmd.extend(shlex.split(args, posix=False))

        before = {w.wid for w in self.list_windows()}
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            try:
                os.startfile(cmd[0])  # type: ignore[attr-defined]
            except Exception as e:
                return False, f"could not launch '{app}': {e}", None

        deadline = time.perf_counter() + timeout_s
        new_win: WindowInfo | None = None
        while time.perf_counter() < deadline:
            added = [w for w in self.list_windows() if w.wid not in before]
            if added:
                new_win = added[0]
                break
            time.sleep(0.03)
        if new_win:
            self.spawned_wids.append(new_win.wid)
            self.activate_wid(new_win.wid, wait_s=0.2)
            time.sleep(0.05)
            refreshed = self.active_window() or new_win
            return True, f"opened '{refreshed.title}' ({refreshed.w}x{refreshed.h})", refreshed
        return True, f"launched {cmd[0]}", self.active_window()

    def open_url(self, url: str, timeout_s: float = 4.5, new_window: bool = False) -> tuple[bool, str, WindowInfo | None]:
        browser = self._find_browser()
        raw = (url or "").strip()
        if not raw or raw.lower() in ("newtab", "new tab", "about:blank", "chrome://newtab", "edge://newtab"):
            u = self._blank_tab_url(browser)
        elif not raw.startswith(("http://", "https://", "file://", "chrome://", "edge://", "about:")):
            u = "https://" + raw
        else:
            u = raw

        existing = self._find_browser_windows(browser or "") if (browser and not new_window) else []
        if existing and browser and not new_window:
            target_win = existing[0]
            prev_title = target_win.title
            self.activate_wid(target_win.wid, wait_s=0.18)
            subprocess.Popen([browser, u], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            t_load = time.perf_counter() + min(1.2, timeout_s)
            refreshed = target_win
            while time.perf_counter() < t_load:
                aw = self.active_window()
                if aw and aw.wid == target_win.wid:
                    refreshed = aw
                    if aw.title and aw.title != prev_title and not aw.title.lower().startswith("untitled"):
                        time.sleep(0.08)
                        break
                time.sleep(0.03)
            return True, f"opened new tab in '{refreshed.title}'", refreshed

        before = {w.wid for w in self.list_windows()}
        if browser:
            cmd = [browser, "--new-window", u] if new_window else [browser, u]
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            webbrowser.open_new(u) if new_window else webbrowser.open_new_tab(u)

        deadline = time.perf_counter() + timeout_s
        new_win: WindowInfo | None = None
        while time.perf_counter() < deadline:
            added = [w for w in self.list_windows() if w.wid not in before]
            if added:
                new_win = added[0]
                break
            time.sleep(0.04)
        if new_win:
            self.spawned_wids.append(new_win.wid)
            self.activate_wid(new_win.wid, wait_s=0.2)
            t_load = time.perf_counter() + 1.2
            refreshed = new_win
            while time.perf_counter() < t_load:
                aw = self.active_window()
                if aw and aw.wid == new_win.wid:
                    refreshed = aw
                    if aw.title and not aw.title.lower().startswith(("untitled", "new tab", "about:blank")):
                        time.sleep(0.08)
                        break
                time.sleep(0.035)
            return True, f"opened URL in '{refreshed.title}'", refreshed
        return True, f"opened URL {u}", self.active_window()


# --------------------------------------------------------------------------
# Native Win32 Clipboard (<1 ms, zero external deps)
# --------------------------------------------------------------------------
class WinClipboard:
    """Thread-safe Win32 CF_UNICODETEXT clipboard."""

    def __init__(self):
        self._lock = threading.Lock()

    def set(self, text: str) -> bool:
        if not _ensure_win32_api():
            return False
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        data = text.encode("utf-16-le") + b"\x00\x00"
        with self._lock:
            if not user32.OpenClipboard(None):
                return False
            try:
                user32.EmptyClipboard()
                hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not hmem:
                    return False
                ptr = kernel32.GlobalLock(hmem)
                if not ptr:
                    kernel32.GlobalFree(hmem)
                    return False
                try:
                    ctypes.memmove(ptr, data, len(data))
                finally:
                    kernel32.GlobalUnlock(hmem)
                if not user32.SetClipboardData(CF_UNICODETEXT, hmem):
                    kernel32.GlobalFree(hmem)
                    return False
                return True
            finally:
                user32.CloseClipboard()

    def get(self) -> str:
        if not _ensure_win32_api():
            return ""
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        with self._lock:
            if not user32.OpenClipboard(None):
                return ""
            try:
                h = user32.GetClipboardData(CF_UNICODETEXT)
                if not h:
                    return ""
                ptr = kernel32.GlobalLock(h)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(h)
            finally:
                user32.CloseClipboard()

    def close(self) -> None:
        pass
