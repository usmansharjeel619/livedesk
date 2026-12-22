"""Poltermouse — Ambient Skydive-Style Desktop Operator (No Chatbot Window).

True desktop-native AI operator UI inspired by OpenAI Skydive & Raycast:
  - ZERO chatbot window, ZERO message bubbles, ZERO conversation scrollback
  - Sleek always-on-top Floating Command Dock (600×56 px glass capsule, draggable)
  - Ephemeral 1-line HUD Telemetry / Result Chip floating subtly above the dock
  - Sculptural 60 FPS Top-Center Live Orb for full-duplex GPT-Live 1.2 Voice + Video
  - Global system hotkeys (Ctrl+Shift+Space to summon bar, Alt+Shift+L for Live Voice)
  - System Tray menu + on-demand tabbed Preferences Sheet (Models, Voice, Appearance, Benchmarks)
  - Native Linux X11 + Windows 10/11 support (Per-Monitor V2 DPI aware)
"""
from __future__ import annotations

import ctypes
import inspect
import math
import os
import sys
import threading
import time

os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)

from PyQt5 import QtCore, QtGui, QtSvg, QtWidgets

from .audio import check_mic_health, list_input_devices
from .commands import plan_command
from .config import (
    CONFIG_PATH,
    PROVIDER_MODELS,
    PROVIDERS,
    SPEECH_EAGERNESS_LEVELS,
    VISION_MODELS,
    VOICE_MODES,
    VOICE_MODELS,
    VOICES,
    PoltermouseConfig,
    detect_cli_subscriptions,
    migrate_user_data,
)

if __name__ == "__main__":
    migrate_user_data()  # before the imports below create ~/.poltermouse
from .cursor_art import ClickRipple, draw_ai_cursor, draw_click_ripples, draw_comet_trail
from .dom_bridge import EXTENSION_DIR
from .grid_bench import OPENAI_REF, run_grid_test
from .icons import svg_icon
from .live_orb import LiveOrbWidget
from .local_voice import LocalVoiceSession
from .macros import MacroCache
from .overlay import Overlay, supports_click_through
from .platform import platform_label, restore_system_cursors
from .safety_policy import contains_secret_or_sensitive_input, redact_secrets
from .screen import list_monitors
from .skydive import SkydiveEngine, StepLog
from .themes import (
    CURSOR_STYLES,
    THEME_ORDER,
    THEMES,
    Theme,
    build_qss,
    get_theme,
    normalize_cursor_style,
    normalize_theme_id,
)
from .voice import GPTLiveSession

if "cv2" in os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH", ""):
    os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)


# ---------------------------------------------------------------------------
# Dock State Constants & Helpers
# ---------------------------------------------------------------------------
DOCK_STATES = ("idle", "listening", "working", "paused", "error")

_LOCAL_SVG_PATHS: dict[str, str] = {
    "pause": (
        '<rect x="6" y="4" width="4" height="16" rx="1" fill="currentColor" stroke="none"/>'
        '<rect x="14" y="4" width="4" height="16" rx="1" fill="currentColor" stroke="none"/>'
    ),
    "phone_off": (
        '<path d="M10.68 13.31a16 16 0 0 0 3.41 2.6l1.27-1.27a2 2 0 0 1 2.11-.45 '
        '12.84 12.84 0 0 0 2.81.7 2 2 0 0 1 1.72 2v3a2 2 0 0 1-2.18 2 '
        '19.79 19.79 0 0 1-8.63-3.07 19.42 19.42 0 0 1-3.33-2.67"/>'
        '<path d="M14.5 9.5l-1-1a16 16 0 0 1-2.6-3.41l1.27-1.27a2 2 0 0 0 .45-2.11 '
        '12.84 12.84 0 0 0-.7-2.81"/>'
        '<path d="M4.72 4.72A19.79 19.79 0 0 0 2 13.35 19.42 19.42 0 0 0 5.07 20"/>'
        '<line x1="2" y1="2" x2="22" y2="22"/>'
    ),
    "power": (
        '<path d="M18.36 6.64a9 9 0 1 1-12.73 0"/>'
        '<line x1="12" y1="2" x2="12" y2="12"/>'
    ),
    "alert": (
        '<circle cx="12" cy="12" r="9"/>'
        '<line x1="12" y1="8" x2="12" y2="12"/>'
        '<circle cx="12" cy="16" r="0.9" fill="currentColor" stroke="none"/>'
    ),
    "list": (
        '<line x1="8" y1="6" x2="21" y2="6"/>'
        '<line x1="8" y1="12" x2="21" y2="12"/>'
        '<line x1="8" y1="18" x2="21" y2="18"/>'
        '<circle cx="4" cy="6" r="1" fill="currentColor" stroke="none"/>'
        '<circle cx="4" cy="12" r="1" fill="currentColor" stroke="none"/>'
        '<circle cx="4" cy="18" r="1" fill="currentColor" stroke="none"/>'
    ),
    "shield": (
        '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>'
        '<line x1="12" y1="8" x2="12" y2="12"/>'
        '<circle cx="12" cy="16" r="0.9" fill="currentColor" stroke="none"/>'
    ),
}


def _local_svg_icon(name: str, color: str, size: int = 16, stroke_width: float = 1.8) -> QtGui.QIcon:
    body = _LOCAL_SVG_PATHS.get(name, "")
    if not body:
        return svg_icon(name, color, size, stroke_width)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" '
        f'stroke-width="{stroke_width}" stroke-linecap="round" stroke-linejoin="round">'
        f'{body.replace("currentColor", color)}</svg>'
    ).encode("utf-8")
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(svg))
    dpr = 2
    pm = QtGui.QPixmap(size * dpr, size * dpr)
    pm.setDevicePixelRatio(dpr)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    renderer.render(p, QtCore.QRectF(0, 0, size, size))
    p.end()
    return QtGui.QIcon(pm)


def _normalize_dock_state(state: str) -> str:
    s = (state or "idle").strip().lower()
    if s in DOCK_STATES:
        return s
    if s in ("thinking", "acting"):
        return "working"
    if s in ("connecting", "speaking", "muted"):
        return "listening"
    if s == "stopped":
        return "idle"
    return "idle"


def _supported_kwargs(callable_obj, kwargs: dict) -> dict:
    try:
        sig = inspect.signature(callable_obj)
    except (TypeError, ValueError):
        return kwargs
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return kwargs
    return {k: v for k, v in kwargs.items() if k in params}


def _infer_approval_category(reason: str) -> str:
    low = (reason or "").lower()
    if "key" in low or "alt+f4" in low or "ctrl+q" in low or "delete" in low and "combo" in low:
        return "Destructive Key Combo"
    if "command" in low or "pattern" in low or "shell" in low or "type" in low or "fill" in low:
        return "Destructive Text / Command"
    if "click" in low:
        return "Consequential Click"
    return "Consequential Action"


def _format_elapsed(seconds: float) -> str:
    secs = max(0, int(seconds))
    m, s = divmod(secs, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _format_checkpoint(cp) -> dict | None:
    if cp is None:
        return None
    if isinstance(cp, dict):
        return {
            "task": str(cp.get("task") or cp.get("goal") or cp.get("summary") or "").strip(),
            "step": int(cp.get("step", cp.get("step_index", 0)) or 0),
            "window": str(cp.get("window") or cp.get("active_window") or "").strip(),
            "last_action": str(cp.get("last_action") or cp.get("reason") or "").strip(),
            "raw": cp,
        }
    return {
        "task": str(getattr(cp, "task", "") or getattr(cp, "goal", "") or getattr(cp, "summary", "") or "").strip(),
        "step": int(getattr(cp, "step", getattr(cp, "step_index", 0)) or 0),
        "window": str(getattr(cp, "window", "") or getattr(cp, "active_window", "") or "").strip(),
        "last_action": str(getattr(cp, "last_action", "") or getattr(cp, "reason", "") or "").strip(),
        "raw": cp,
    }


# ---------------------------------------------------------------------------
# Global Hotkey Listener (Win32 RegisterHotKey & X11 libX11)
# ---------------------------------------------------------------------------
class _GlobalHotkeyListener(QtCore.QObject):
    """Non-blocking global hotkey bridge (Ctrl+Shift+Space = Dock, Alt+Shift+L = Live)."""

    summon_dock = QtCore.pyqtSignal()
    toggle_live = QtCore.pyqtSignal()
    status_changed = QtCore.pyqtSignal(object)

    _MOD_ALT = 0x0001
    _MOD_CONTROL = 0x0002
    _MOD_SHIFT = 0x0004
    _MOD_NOREPEAT = 0x4000
    _VK_SPACE = 0x20
    _VK_L = 0x4C
    _WM_HOTKEY = 0x0312
    _WM_QUIT = 0x0012
    _ID_SUMMON_DOCK = 1
    _ID_TOGGLE_LIVE = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._tid_lock = threading.Lock()
        self._win_tid: int = 0
        self.registration_status: dict[str, bool] = {
            "summon_dock": False,
            "toggle_live": False,
        }

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        target = self._run_win32 if sys.platform == "win32" else self._run_x11
        self._thread = threading.Thread(target=target, name="global-hotkeys", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if sys.platform == "win32":
            with self._tid_lock:
                tid = self._win_tid
            if tid:
                try:
                    from ctypes import wintypes

                    user32 = ctypes.windll.user32
                    user32.PostThreadMessageW.argtypes = [
                        wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                    ]
                    user32.PostThreadMessageW.restype = wintypes.BOOL
                    user32.PostThreadMessageW(tid, self._WM_QUIT, 0, 0)
                except Exception:
                    pass
        t = self._thread
        if t is not None and t is not threading.current_thread() and t.is_alive():
            t.join(timeout=0.6)
        self._thread = None

    def _run_win32(self) -> None:
        registered_ids: list[int] = []
        user32 = None
        try:
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32

            user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.UnregisterHotKey.restype = wintypes.BOOL
            user32.PeekMessageW.argtypes = [
                ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
            ]
            user32.PeekMessageW.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = [
                ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
            ]
            user32.GetMessageW.restype = ctypes.c_int
            user32.PostThreadMessageW.argtypes = [
                wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            ]
            user32.PostThreadMessageW.restype = wintypes.BOOL
            kernel32.GetCurrentThreadId.argtypes = []
            kernel32.GetCurrentThreadId.restype = wintypes.DWORD

            # Ensure this thread has a message queue before exposing _win_tid to stop().
            msg = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            with self._tid_lock:
                self._win_tid = int(kernel32.GetCurrentThreadId())

            ok_dock = bool(
                user32.RegisterHotKey(
                    None,
                    self._ID_SUMMON_DOCK,
                    self._MOD_CONTROL | self._MOD_SHIFT | self._MOD_NOREPEAT,
                    self._VK_SPACE,
                )
            )
            if ok_dock:
                registered_ids.append(self._ID_SUMMON_DOCK)

            ok_live = bool(
                user32.RegisterHotKey(
                    None,
                    self._ID_TOGGLE_LIVE,
                    self._MOD_ALT | self._MOD_SHIFT | self._MOD_NOREPEAT,
                    self._VK_L,
                )
            )
            if ok_live:
                registered_ids.append(self._ID_TOGGLE_LIVE)

            self.registration_status = {
                "summon_dock": ok_dock,
                "toggle_live": ok_live,
            }
            self.status_changed.emit(dict(self.registration_status))

            if not registered_ids or self._stop.is_set():
                return

            while not self._stop.is_set():
                ret = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if ret <= 0:
                    break
                if msg.message == self._WM_HOTKEY:
                    if int(msg.wParam) == self._ID_SUMMON_DOCK:
                        self.summon_dock.emit()
                    elif int(msg.wParam) == self._ID_TOGGLE_LIVE:
                        self.toggle_live.emit()
        except Exception:
            self.registration_status = {"summon_dock": False, "toggle_live": False}
            self.status_changed.emit(dict(self.registration_status))
        finally:
            if user32 is not None:
                for hk_id in registered_ids:
                    try:
                        user32.UnregisterHotKey(None, hk_id)
                    except Exception:
                        pass
            with self._tid_lock:
                self._win_tid = 0

    def _run_x11(self) -> None:
        try:
            x11 = ctypes.CDLL("libX11.so.6")
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            x11.XDefaultRootWindow.restype = ctypes.c_ulong
            x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
            x11.XStringToKeysym.restype = ctypes.c_ulong
            x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XKeysymToKeycode.restype = ctypes.c_ubyte
            x11.XGrabKey.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_uint,
                ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ]
            x11.XUngrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong]
            x11.XSelectInput.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_long]
            x11.XPending.argtypes = [ctypes.c_void_p]
            x11.XPending.restype = ctypes.c_int
            x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            x11.XFlush.argtypes = [ctypes.c_void_p]

            _ERR_CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
            self._err_cb = _ERR_CB(lambda dpy, ev: 0)
            x11.XSetErrorHandler.argtypes = [_ERR_CB]
            x11.XSetErrorHandler(self._err_cb)

            dpy = x11.XOpenDisplay(None)
            if not dpy:
                self.status_changed.emit(dict(self.registration_status))
                return
            root = x11.XDefaultRootWindow(dpy)
            kc_space = int(x11.XKeysymToKeycode(dpy, x11.XStringToKeysym(b"space")))
            kc_l = int(x11.XKeysymToKeycode(dpy, x11.XStringToKeysym(b"l")))

            # Shift=1, Lock=2, Control=4, Mod1(Alt)=8, Mod2(NumLock)=16
            combos = []
            if kc_space:
                combos.append((kc_space, 4 | 1, "dock"))   # Ctrl+Shift+Space
            if kc_l:
                combos.append((kc_l, 8 | 1, "live"))       # Alt+Shift+L

            for kc, base_mod, _ in combos:
                for extra in (0, 2, 16, 18):  # ignore CapsLock / NumLock
                    x11.XGrabKey(dpy, kc, base_mod | extra, root, 0, 1, 1)
            x11.XFlush(dpy)
            self.registration_status = {
                "summon_dock": bool(kc_space),
                "toggle_live": bool(kc_l),
            }
            self.status_changed.emit(dict(self.registration_status))

            class _XKeyEvent(ctypes.Structure):
                _fields_ = [
                    ("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                    ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("root", ctypes.c_ulong),
                    ("subwindow", ctypes.c_ulong), ("time", ctypes.c_ulong),
                    ("x", ctypes.c_int), ("y", ctypes.c_int), ("x_root", ctypes.c_int), ("y_root", ctypes.c_int),
                    ("state", ctypes.c_uint), ("keycode", ctypes.c_uint), ("same_screen", ctypes.c_int),
                    ("_pad", ctypes.c_long * 12),
                ]

            ev = _XKeyEvent()
            try:
                while not self._stop.is_set():
                    while x11.XPending(dpy):
                        x11.XNextEvent(dpy, ctypes.byref(ev))
                        if ev.type == 2:  # KeyPress
                            clean_mod = ev.state & ~(2 | 16)
                            for kc, base_mod, action in combos:
                                if int(ev.keycode) == kc and (clean_mod & base_mod) == base_mod:
                                    if action == "dock":
                                        self.summon_dock.emit()
                                    elif action == "live":
                                        self.toggle_live.emit()
                    self._stop.wait(0.03)
            finally:
                for kc, base_mod, _ in combos:
                    for extra in (0, 2, 16, 18):
                        x11.XUngrabKey(dpy, kc, base_mod | extra, root)
                x11.XCloseDisplay(dpy)
        except Exception:
            self.registration_status = {"summon_dock": False, "toggle_live": False}
            self.status_changed.emit(dict(self.registration_status))


# ---------------------------------------------------------------------------
# Minimal Custom Widgets (Orb Button, Toggle, Theme/Cursor Cards, Preview)
# ---------------------------------------------------------------------------
class MiniOrbButton(QtWidgets.QAbstractButton):
    """Sculptural 36×36 live orb toggle embedded in the left edge of the Skydive Dock."""

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._state = "idle"  # idle | connecting | listening | speaking | thinking | working | acting | paused | error | muted
        self._dock_state = "idle"
        self._dock_detail = ""
        self._voice_mode_label = "GPT-Live 1.2"
        self._hotkey_status: dict[str, bool] | None = None
        self._level = 0.0
        self._phase = 0.0
        self.setFixedSize(36, 36)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(80)
        self._update_tooltip()

    @property
    def dock_state(self) -> str:
        return self._dock_state

    def set_dock_state(self, state: str, detail: str = "") -> None:
        self._dock_state = _normalize_dock_state(state)
        self._dock_detail = (detail or "").strip()
        # Preserve orb sub-states when passed explicitly, else mirror dock_state
        raw = (state or "idle").strip().lower()
        if raw in ("idle", "connecting", "listening", "speaking", "thinking", "working", "acting", "paused", "error", "muted"):
            self.set_state(raw, self._level)
        else:
            self.set_state(self._dock_state, self._level)
        self._update_tooltip()

    def set_mode_info(self, voice_mode_label: str, hotkey_status: dict[str, bool] | None = None) -> None:
        self._voice_mode_label = voice_mode_label or "Voice"
        if hotkey_status is not None:
            self._hotkey_status = dict(hotkey_status)
        self._update_tooltip()

    def _update_tooltip(self) -> None:
        hk_txt = "Alt+Shift+L"
        if self._hotkey_status is not None:
            ok = bool(self._hotkey_status.get("toggle_live"))
            hk_txt = "Alt+Shift+L" if ok else "Alt+Shift+L unavailable"
        if self._state == "connecting":
            action = "Click to cancel connect"
        elif self._state in ("listening", "speaking", "muted"):
            action = "Click to mute/unmute mic"
        else:
            action = f"Start {self._voice_mode_label}"
        detail = f" · {self._dock_detail}" if self._dock_detail else ""
        self.setToolTip(f"{action} ({hk_txt}){detail}")

    def set_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.update()

    def set_state(self, state: str, level: float = 0.0) -> None:
        self._state = (state or "idle").strip().lower()
        self._level = max(0.0, min(1.0, float(level)))
        desired = 26 if self._state in ("connecting", "listening", "speaking", "thinking", "working", "acting") else 180
        if self._timer.interval() != desired:
            self._timer.setInterval(desired)
        self._update_tooltip()
        self.update()

    def _tick(self) -> None:
        if not self.isVisible() or self._state == "idle":
            return
        self._phase += 0.22
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        r = 15.5
        st = self._state
        t = self.theme
        working_col = "#38bdf8" if t.is_dark else "#0284c7"
        error_col = "#fb7185" if t.is_dark else "#e11d48"

        ring_map = {
            "idle": t.border_strong,
            "connecting": t.text_secondary,
            "listening": t.status_ok,
            "speaking": "#ffffff" if t.is_dark else t.primary_bg,
            "thinking": working_col,
            "working": working_col,
            "acting": working_col,
            "paused": t.status_warn,
            "error": error_col,
            "muted": t.text_muted,
        }
        ring_col = QtGui.QColor(ring_map.get(st, t.border_strong))

        # Outer live pulse ring when active
        if st in ("listening", "speaking", "working", "acting", "error"):
            glow_r = r + 1.5 + 1.5 * self._level
            c = QtGui.QColor(ring_col)
            c.setAlpha(72 if st == "error" else 65)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(c)
            p.drawEllipse(QtCore.QPointF(cx, cy), glow_r, glow_r)

        # Sphere body
        p.setBrush(QtGui.QColor(t.surface_alt if st == "idle" else "#121216"))
        p.setPen(QtGui.QPen(ring_col, 1.5 if st != "idle" else 1.1))
        p.drawEllipse(QtCore.QPointF(cx, cy), r - 1.0, r - 1.0)

        # Interior glyph
        if st == "idle":
            p.setPen(QtGui.QPen(QtGui.QColor(t.text_secondary), 1.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawRoundedRect(QtCore.QRectF(cx - 2.6, cy - 6.2, 5.2, 8.2), 2.6, 2.6)
            p.drawArc(QtCore.QRectF(cx - 5.6, cy - 3.2, 11.2, 8.8), 180 * 16, 180 * 16)
            p.drawLine(QtCore.QPointF(cx, cy + 5.6), QtCore.QPointF(cx, cy + 8.0))
        elif st in ("connecting", "thinking"):
            p.setBrush(QtCore.Qt.NoBrush)
            arc_c = working_col if st == "thinking" else "#f4f4f5"
            p.setPen(QtGui.QPen(QtGui.QColor(arc_c), 1.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawArc(QtCore.QRectF(cx - 8, cy - 8, 16, 16), int((self._phase * 95) % 360) * 16, 120 * 16)
        elif st == "listening":
            n = 5
            bw, gap = 2.0, 2.2
            x0 = cx - (n * bw + (n - 1) * gap) / 2.0
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(t.status_ok))
            for i in range(n):
                env = math.sin(math.pi * (i + 0.5) / n)
                wv = 0.5 + 0.5 * math.sin(self._phase * 1.4 + i * 0.9)
                bh = max(3.0, min(14.0, (0.24 + 0.76 * max(self._level * 1.5, 0.18 * wv)) * env * 14.5))
                p.drawRoundedRect(QtCore.QRectF(x0 + i * (bw + gap), cy - bh / 2.0, bw, bh), 1.0, 1.0)
        elif st == "speaking":
            path = QtGui.QPainterPath()
            amp = 2.5 + 5.5 * max(self._level, 0.35)
            for k in range(17):
                u = k / 16.0
                wx = cx - 9.0 + u * 18.0
                wy = cy + math.sin(wx * 0.35 + self._phase * 2.1) * amp * math.sin(math.pi * u)
                if k == 0:
                    path.moveTo(wx, wy)
                else:
                    path.lineTo(wx, wy)
            p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 1.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(path)
        elif st in ("working", "acting"):
            ptr = QtGui.QPainterPath()
            ptr.moveTo(cx - 4.0, cy - 6.0)
            ptr.lineTo(cx + 5.5, cy + 1.0)
            ptr.lineTo(cx + 1.0, cy + 2.0)
            ptr.lineTo(cx - 1.5, cy + 6.5)
            ptr.closeSubpath()
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(working_col))
            p.drawPath(ptr)
        elif st == "error":
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(error_col))
            p.drawRoundedRect(QtCore.QRectF(cx - 1.4, cy - 6.2, 2.8, 7.6), 1.4, 1.4)
            p.drawEllipse(QtCore.QPointF(cx, cy + 4.4), 1.6, 1.6)
        elif st == "muted":
            p.setPen(QtGui.QPen(QtGui.QColor(t.status_err), 1.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(cx - 5.5, cy - 5.5), QtCore.QPointF(cx + 5.5, cy + 5.5))
        else:  # paused
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(t.status_warn))
            p.drawRoundedRect(QtCore.QRectF(cx - 4.5, cy - 5.0, 3.0, 10.0), 1.5, 1.5)
            p.drawRoundedRect(QtCore.QRectF(cx + 1.5, cy - 5.0, 3.0, 10.0), 1.5, 1.5)
        p.end()


class ToggleSwitch(QtWidgets.QAbstractButton):
    """Restrained monochrome pill toggle switch."""

    def __init__(self, checked: bool = False, theme: Theme | None = None, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.theme = theme or get_theme("graphite")
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFixedSize(40, 22)
        self._pos = 1.0 if checked else 0.0
        self._anim = QtCore.QVariantAnimation(self)
        self._anim.setDuration(130)
        self._anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_val)
        self.toggled.connect(self._on_toggle)

    def set_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.update()

    def _on_val(self, v) -> None:
        self._pos = float(v)
        self.update()

    def _on_toggle(self, state: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if state else 0.0)
        self._anim.start()

    def paintEvent(self, _ev) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        bg = QtGui.QColor(self.theme.primary_bg if self.isChecked() else self.theme.border_strong)
        knob = QtGui.QColor(self.theme.primary_fg if self.isChecked() else self.theme.surface)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(QtCore.QRectF(0, 0, w, h), h / 2.0, h / 2.0)
        r = h - 6
        kx = 3.0 + self._pos * (w - r - 6.0)
        p.setBrush(knob)
        p.drawEllipse(QtCore.QRectF(kx, 3.0, r, r))
        p.end()


class _ThemeMini(QtWidgets.QWidget):
    def __init__(self, t: Theme, parent=None):
        super().__init__(parent)
        self.t = t
        self.setFixedHeight(52)

    def paintEvent(self, _ev) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        t = self.t
        p.setPen(QtGui.QPen(QtGui.QColor(t.border_strong), 1.0))
        p.setBrush(QtGui.QColor(t.bg))
        p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, w - 1, h - 1), 8, 8)
        # Floating Skydive pill preview
        pw = w * 0.72
        px = (w - pw) / 2.0
        p.setBrush(QtGui.QColor(t.surface))
        p.setPen(QtGui.QPen(QtGui.QColor(t.border_strong), 1.0))
        p.drawRoundedRect(QtCore.QRectF(px, h - 22, pw, 14), 7, 7)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(t.status_ok))
        p.drawEllipse(QtCore.QRectF(px + 5, h - 18, 6, 6))
        p.setBrush(QtGui.QColor(t.primary_bg))
        p.drawEllipse(QtCore.QRectF(px + pw - 12, h - 19, 8, 8))
        p.end()


class ThemeChoiceCard(QtWidgets.QFrame):
    clicked = QtCore.pyqtSignal(str)

    def __init__(self, preview_theme: Theme, selected: bool = False, parent=None):
        super().__init__(parent)
        self.preview_theme = preview_theme
        self.setObjectName("ChoiceCard")
        self.setProperty("selected", "true" if selected else "false")
        self.setCursor(QtCore.Qt.PointingHandCursor)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        lay.addWidget(_ThemeMini(preview_theme))

        row = QtWidgets.QHBoxLayout()
        tl = QtWidgets.QLabel(preview_theme.name)
        tl.setProperty("role", "label")
        row.addWidget(tl)
        row.addStretch()
        self.chk = QtWidgets.QLabel("✓")
        self.chk.setProperty("role", "label")
        self.chk.setVisible(selected)
        row.addWidget(self.chk)
        lay.addLayout(row)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        self.chk.setVisible(selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, ev) -> None:
        if ev.button() == QtCore.Qt.LeftButton:
            self.clicked.emit(self.preview_theme.id)
        super().mousePressEvent(ev)


class CursorChoiceCard(QtWidgets.QFrame):
    clicked = QtCore.pyqtSignal(str)

    def __init__(self, style_id: str, title: str, desc: str, selected: bool = False, parent=None):
        super().__init__(parent)
        self.style_id = style_id
        self.setObjectName("ChoiceCard")
        self.setProperty("selected", "true" if selected else "false")
        self.setCursor(QtCore.Qt.PointingHandCursor)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(11, 9, 11, 9)
        lay.setSpacing(3)
        row = QtWidgets.QHBoxLayout()
        tl = QtWidgets.QLabel(title)
        tl.setProperty("role", "label")
        row.addWidget(tl)
        row.addStretch()
        self.chk = QtWidgets.QLabel("✓")
        self.chk.setProperty("role", "label")
        self.chk.setVisible(selected)
        row.addWidget(self.chk)
        lay.addLayout(row)
        dl = QtWidgets.QLabel(desc)
        dl.setProperty("role", "muted")
        dl.setWordWrap(True)
        lay.addWidget(dl)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        self.chk.setVisible(selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, ev) -> None:
        if ev.button() == QtCore.Qt.LeftButton:
            self.clicked.emit(self.style_id)
        super().mousePressEvent(ev)


class SplitCursorPreview(QtWidgets.QWidget):
    """Split dark/light 60 FPS cursor preview stage inside Appearance preferences."""

    def __init__(self, theme: Theme, cursor_style: str = "skydive", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.cursor_style = normalize_cursor_style(cursor_style)
        self.setFixedHeight(140)
        self._start = time.perf_counter()
        self._trail: list[tuple[float, float, float]] = []
        self._ripples: list[ClickRipple] = []
        self._last_click = 0.0
        self._hover_xy: tuple[float, float] | None = None
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.BlankCursor)

        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)

    def set_appearance(self, theme: Theme, cursor_style: str) -> None:
        self.theme = theme
        self.cursor_style = normalize_cursor_style(cursor_style)
        self._trail.clear()
        self.update()

    def leaveEvent(self, _ev) -> None:
        self._hover_xy = None

    def mouseMoveEvent(self, ev) -> None:
        self._hover_xy = (float(ev.x()), float(ev.y()))

    def mousePressEvent(self, ev) -> None:
        self._ripples.append(ClickRipple(float(ev.x()), float(ev.y()), time.perf_counter(), 0.42))

    def _tick(self) -> None:
        if not self.isVisible():
            return
        now = time.perf_counter()
        w, h = max(240, self.width()), max(100, self.height())
        if self._hover_xy is not None:
            cx, cy = self._hover_xy
        else:
            t = (now - self._start) * 1.15
            cx = w * 0.5 + math.sin(t) * (w * 0.32)
            cy = h * 0.54 + math.sin(t * 2.0) * (h * 0.18)
            if now - self._last_click > 1.6:
                self._last_click = now
                self._ripples.append(ClickRipple(cx, cy, now, 0.42))
        self._trail.append((cx, cy, now))
        self._trail = [pt for pt in self._trail if now - pt[2] <= 0.22][-18:]
        self._ripples = [r for r in self._ripples if now - r.born <= r.duration]
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
        w, h = self.width(), self.height()
        now = time.perf_counter()
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(QtCore.QRectF(1, 1, w - 2, h - 2), 10, 10)
        p.setClipPath(clip)
        p.fillRect(QtCore.QRectF(0, 0, w / 2.0, h), QtGui.QColor("#141416"))
        p.fillRect(QtCore.QRectF(w / 2.0, 0, w / 2.0, h), QtGui.QColor("#f5f4f0"))
        p.setPen(QtGui.QPen(QtGui.QColor(self.theme.border), 1.0))
        p.drawLine(int(w / 2), 0, int(w / 2), h)
        if self._trail:
            draw_comet_trail(p, self._trail, now, self.theme, self.cursor_style)
            draw_click_ripples(p, self._ripples, now, self.theme, self.cursor_style)
            x, y, _ = self._trail[-1]
            draw_ai_cursor(
                p, x, y, now, self.theme,
                style=self.cursor_style, badge_text="Poltermouse", thinking=False, opacity=1.0,
            )
        p.setClipping(False)
        p.setPen(QtGui.QPen(QtGui.QColor(self.theme.border), 1.0))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, w - 1, h - 1), 10, 10)
        p.end()


# ---------------------------------------------------------------------------
# Ephemeral HUD Status / Result Chip (NOT a Chatbot Feed!)
# ---------------------------------------------------------------------------
class HudToast(QtWidgets.QWidget):
    """Single-line / compact floating telemetry & result pill anchored right above SkydiveDock."""

    open_settings = QtCore.pyqtSignal()

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._copy_text = ""
        self.setWindowFlags(
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.WindowDoesNotAcceptFocus
            | QtCore.Qt.Tool
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setFixedWidth(596)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)

        self.frame = QtWidgets.QFrame()
        self.frame.setObjectName("HudToastFrame")
        lay = QtWidgets.QHBoxLayout(self.frame)
        lay.setContentsMargins(14, 8, 10, 8)
        lay.setSpacing(9)

        self.dot = QtWidgets.QLabel("●")
        self.dot.setFixedWidth(12)
        lay.addWidget(self.dot, 0, QtCore.Qt.AlignTop)

        txt_col = QtWidgets.QVBoxLayout()
        txt_col.setContentsMargins(0, 0, 0, 0)
        txt_col.setSpacing(2)

        self.msg_lbl = QtWidgets.QLabel("")
        self.msg_lbl.setWordWrap(True)
        self.msg_lbl.setMaximumHeight(64)
        self.msg_lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        txt_col.addWidget(self.msg_lbl)

        self.meta_lbl = QtWidgets.QLabel("")
        self.meta_lbl.setProperty("role", "mono")
        self.meta_lbl.setVisible(False)
        txt_col.addWidget(self.meta_lbl)
        lay.addLayout(txt_col, 1)

        self.btn_key = QtWidgets.QPushButton("API Key")
        self.btn_key.setProperty("variant", "pill")
        self.btn_key.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_key.setVisible(False)
        self.btn_key.clicked.connect(self.open_settings.emit)
        lay.addWidget(self.btn_key, 0, QtCore.Qt.AlignVCenter)

        self.btn_copy = QtWidgets.QPushButton()
        self.btn_copy.setProperty("variant", "ghost")
        self.btn_copy.setFixedSize(26, 26)
        self.btn_copy.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_copy.setToolTip("Copy result")
        self.btn_copy.setVisible(False)
        self.btn_copy.clicked.connect(self._copy)
        lay.addWidget(self.btn_copy, 0, QtCore.Qt.AlignVCenter)

        self.btn_close = QtWidgets.QPushButton()
        self.btn_close.setProperty("variant", "ghost")
        self.btn_close.setFixedSize(24, 24)
        self.btn_close.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_close.setToolTip("Dismiss")
        self.btn_close.clicked.connect(self.hide)
        lay.addWidget(self.btn_close, 0, QtCore.Qt.AlignVCenter)

        outer.addWidget(self.frame)

        self._auto_hide = QtCore.QTimer(self)
        self._auto_hide.setSingleShot(True)
        self._auto_hide.timeout.connect(self.hide)
        self.apply_theme(theme)

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.setStyleSheet(build_qss(theme))
        self.btn_copy.setIcon(svg_icon("copy", theme.text_secondary, 13))
        self.btn_close.setIcon(svg_icon("close", theme.text_muted, 13))

    def show_message(
        self,
        text: str,
        *,
        meta: str = "",
        dot_color: str = "",
        copyable: bool = False,
        show_key_btn: bool = False,
        auto_hide_ms: int = 0,
        anchor: QtWidgets.QWidget | None = None,
        extra_offset_y: int = 0,
        extra_secrets: list[str] | None = None,
    ) -> None:
        clean = redact_secrets((text or "").strip(), extra_secrets)
        safe_meta = redact_secrets((meta or "").strip(), extra_secrets)
        if not clean:
            return
        self._auto_hide.stop()
        col = dot_color or self.theme.status_ok
        self.dot.setStyleSheet(f"color: {col}; font-size: 9px; padding-top: 3px;")
        self.msg_lbl.setText(clean[:280])
        self._copy_text = clean if copyable else ""
        self.meta_lbl.setText(safe_meta)
        self.meta_lbl.setVisible(bool(safe_meta))
        self.btn_copy.setVisible(copyable)
        self.btn_key.setVisible(show_key_btn)
        self.adjustSize()
        if anchor is not None:
            self.reposition_above(anchor, extra_offset_y=extra_offset_y)
        self.show()
        self.raise_()
        if auto_hide_ms > 0:
            self._auto_hide.start(auto_hide_ms)

    def reposition_above(self, anchor: QtWidgets.QWidget, extra_offset_y: int = 0) -> None:
        if not anchor.isVisible():
            return
        g = anchor.geometry()
        x = g.x() + (g.width() - self.width()) // 2
        y = g.y() - self.height() - 6 - max(0, int(extra_offset_y))
        if y < 12:
            y = g.y() + g.height() + 6 + max(0, int(extra_offset_y))
        self.move(x, y)

    def _copy(self) -> None:
        if self._copy_text:
            QtWidgets.QApplication.clipboard().setText(self._copy_text)
            self.btn_copy.setIcon(svg_icon("check", self.theme.status_ok, 13))
            QtCore.QTimer.singleShot(1200, lambda: self.btn_copy.setIcon(svg_icon("copy", self.theme.text_secondary, 13)))


# ---------------------------------------------------------------------------
# Thread-safe Consequential Action Approval Dialog
# ---------------------------------------------------------------------------
class ApprovalDialog(QtWidgets.QDialog):
    """Explicit Allow-Once / Deny dialog that stays on top and defaults to Deny."""

    def __init__(
        self,
        reason: str,
        theme: Theme,
        *,
        extra_secrets: list[str] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.theme = theme
        safe_reason = redact_secrets(str(reason or "Consequential desktop action"), extra_secrets)
        category = _infer_approval_category(safe_reason)

        self.setObjectName("ApprovalDialog")
        self.setWindowTitle("Poltermouse — Action Approval")
        self.setWindowFlags(
            QtCore.Qt.Dialog
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.CustomizeWindowHint
            | QtCore.Qt.WindowTitleHint
            | QtCore.Qt.WindowCloseButtonHint
        )
        self.setModal(False)
        self.setFixedWidth(440)
        self.setStyleSheet(build_qss(theme))

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(8)
        icon_lbl = QtWidgets.QLabel()
        icon_lbl.setPixmap(_local_svg_icon("shield", theme.status_warn, 18).pixmap(18, 18))
        hdr.addWidget(icon_lbl)
        title_lbl = QtWidgets.QLabel("Confirm consequential action")
        title_lbl.setProperty("role", "approval_title")
        hdr.addWidget(title_lbl, 1)
        cat_lbl = QtWidgets.QLabel(category)
        cat_lbl.setProperty("role", "approval_category")
        hdr.addWidget(cat_lbl)
        root.addLayout(hdr)

        card = QtWidgets.QFrame()
        card.setObjectName("ApprovalCard")
        cl = QtWidgets.QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(6)
        lbl_reason = QtWidgets.QLabel(safe_reason[:480])
        lbl_reason.setProperty("role", "approval_reason")
        lbl_reason.setWordWrap(True)
        lbl_reason.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        cl.addWidget(lbl_reason)
        note_lbl = QtWidgets.QLabel("Allowing grants permission for this single action only.")
        note_lbl.setProperty("role", "muted")
        cl.addWidget(note_lbl)
        root.addWidget(card)

        btns = QtWidgets.QHBoxLayout()
        btns.setSpacing(8)
        btns.addStretch()

        self.btn_deny = QtWidgets.QPushButton("Deny")
        self.btn_deny.setProperty("variant", "primary")
        self.btn_deny.setDefault(True)
        self.btn_deny.setAutoDefault(True)
        self.btn_deny.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_deny.clicked.connect(self.reject)
        btns.addWidget(self.btn_deny)

        self.btn_allow = QtWidgets.QPushButton("Allow once")
        self.btn_allow.setProperty("variant", "danger_ghost")
        self.btn_allow.setDefault(False)
        self.btn_allow.setAutoDefault(False)
        self.btn_allow.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_allow.clicked.connect(self.accept)
        btns.addWidget(self.btn_allow)
        root.addLayout(btns)

        self.btn_deny.setFocus()

    def keyPressEvent(self, ev: QtGui.QKeyEvent) -> None:
        if ev.key() == QtCore.Qt.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(ev)

    def closeEvent(self, ev: QtGui.QCloseEvent) -> None:
        if self.result() == 0:
            self.reject()
        ev.accept()


# ---------------------------------------------------------------------------
# Compact Progress Pill & Expandable Task/Queue/Paused Popover
# ---------------------------------------------------------------------------
class ProgressPill(QtWidgets.QWidget):
    """Slim 1-line clickable pill showing active step, mode badge, and paused/queued count."""

    clicked = QtCore.pyqtSignal()

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._expanded = False
        self.setWindowFlags(
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.WindowDoesNotAcceptFocus
            | QtCore.Qt.Tool
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFixedHeight(32)
        self.setMaximumWidth(520)

        outer = QtWidgets.QHBoxLayout(self)
        outer.setContentsMargins(4, 2, 4, 2)

        self.frame = QtWidgets.QFrame()
        self.frame.setObjectName("ProgressPill")
        self.frame.setProperty("state", "idle")
        lay = QtWidgets.QHBoxLayout(self.frame)
        lay.setContentsMargins(10, 3, 9, 3)
        lay.setSpacing(7)

        self.dot = QtWidgets.QLabel("●")
        self.dot.setStyleSheet(f"color: {theme.status_ok}; font-size: 8px;")
        lay.addWidget(self.dot)

        self.text_lbl = QtWidgets.QLabel("")
        self.text_lbl.setStyleSheet("font-size: 11.5px; font-weight: 500;")
        lay.addWidget(self.text_lbl, 1)

        self.mode_lbl = QtWidgets.QLabel("Pure M&K")
        self.mode_lbl.setProperty("role", "count_chip")
        lay.addWidget(self.mode_lbl)

        self.paused_chip = QtWidgets.QLabel("")
        self.paused_chip.setProperty("role", "count_chip_warn")
        self.paused_chip.setVisible(False)
        lay.addWidget(self.paused_chip)

        self.queue_chip = QtWidgets.QLabel("")
        self.queue_chip.setProperty("role", "count_chip")
        self.queue_chip.setVisible(False)
        lay.addWidget(self.queue_chip)

        self.chev = QtWidgets.QLabel()
        lay.addWidget(self.chev)

        outer.addWidget(self.frame)
        self.apply_theme(theme)

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.setStyleSheet(build_qss(theme))
        self._refresh_chev()

    def _refresh_chev(self) -> None:
        icon_name = "chevron_down" if self._expanded else "chevron_right"
        self.chev.setPixmap(svg_icon(icon_name, self.theme.text_muted, 12).pixmap(12, 12))

    def update_state(
        self,
        *,
        state: str,
        summary: str,
        pure_mk: bool,
        has_paused: bool,
        queue_count: int,
        expanded: bool,
    ) -> None:
        norm = _normalize_dock_state(state)
        self._expanded = expanded
        self.frame.setProperty("state", norm)
        self.frame.style().unpolish(self.frame)
        self.frame.style().polish(self.frame)

        t = self.theme
        working_col = "#38bdf8" if t.is_dark else "#0284c7"
        error_col = "#fb7185" if t.is_dark else "#e11d48"
        dot_col = {
            "working": working_col,
            "paused": t.status_warn,
            "error": error_col,
            "listening": t.status_ok,
        }.get(norm, t.text_muted)
        self.dot.setStyleSheet(f"color: {dot_col}; font-size: 8px;")
        clean = (summary or "Ready").replace("\n", " ").strip()
        if len(clean) > 48:
            clean = clean[:47] + "…"
        self.text_lbl.setText(clean)
        self.mode_lbl.setText("Pure M&K" if pure_mk else "Full")
        self.paused_chip.setText("Paused" if norm == "paused" else "Resume")
        self.paused_chip.setVisible(has_paused)
        self.queue_chip.setText(f"Q:{queue_count}")
        self.queue_chip.setVisible(queue_count > 0)
        self._refresh_chev()
        self.adjustSize()

    def position_for(self, dock: QtWidgets.QWidget, orb: QtWidgets.QWidget) -> None:
        if dock.isVisible():
            g = dock.geometry()
            x = g.x() + (g.width() - self.width()) // 2
            y = g.y() - self.height() - 4
            if y < 12:
                y = g.y() + g.height() + 4
            self.move(x, y)
        elif orb.isVisible():
            g = orb.geometry()
            x = g.x() + (g.width() - self.width()) // 2
            y = g.y() + g.height() + 4
            self.move(x, y)

    def mousePressEvent(self, ev: QtGui.QMouseEvent) -> None:
        if ev.button() == QtCore.Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(ev)


class TaskPopover(QtWidgets.QWidget):
    """Compact expandable popover showing current task, paused checkpoint, and queue."""

    pause_toggled = QtCore.pyqtSignal()
    stop_requested = QtCore.pyqtSignal()
    resume_checkpoint = QtCore.pyqtSignal()
    discard_checkpoint = QtCore.pyqtSignal()
    remove_queue_item = QtCore.pyqtSignal(int)
    run_queue_item = QtCore.pyqtSignal(int)
    clear_queue = QtCore.pyqtSignal()
    mode_clicked = QtCore.pyqtSignal()
    close_requested = QtCore.pyqtSignal()

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setWindowFlags(
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.Tool
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setFixedWidth(430)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)

        self.frame = QtWidgets.QFrame()
        self.frame.setObjectName("TaskPopover")
        self._body = QtWidgets.QVBoxLayout(self.frame)
        self._body.setContentsMargins(12, 10, 12, 12)
        self._body.setSpacing(8)

        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(6)
        title = QtWidgets.QLabel("TASK & QUEUE")
        title.setProperty("role", "popover_title")
        hdr.addWidget(title)
        hdr.addStretch()

        self.mode_badge = QtWidgets.QPushButton("M&K")
        self.mode_badge.setObjectName("ModeBadge")
        self.mode_badge.setCursor(QtCore.Qt.PointingHandCursor)
        self.mode_badge.clicked.connect(self.mode_clicked.emit)
        hdr.addWidget(self.mode_badge)

        self.btn_close = QtWidgets.QPushButton()
        self.btn_close.setProperty("variant", "mini_icon")
        self.btn_close.setFixedSize(22, 22)
        self.btn_close.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.close_requested.emit)
        hdr.addWidget(self.btn_close)
        self._body.addLayout(hdr)

        self._content_container = QtWidgets.QWidget()
        self._content_lay = QtWidgets.QVBoxLayout(self._content_container)
        self._content_lay.setContentsMargins(0, 0, 0, 0)
        self._content_lay.setSpacing(8)
        self._body.addWidget(self._content_container)

        outer.addWidget(self.frame)
        self.apply_theme(theme)

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.setStyleSheet(build_qss(theme))
        self.btn_close.setIcon(svg_icon("close", theme.text_muted, 12))

    def _clear_layout(self, lay: QtWidgets.QLayout) -> None:
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
            elif item.layout() is not None:
                self._clear_layout(item.layout())

    def update_data(
        self,
        *,
        dock_state: str,
        pure_mk: bool,
        active_task: str,
        step: int,
        elapsed_s: float,
        last_action: str,
        paused_ctx: dict | None,
        queue_items: list[str],
        extra_secrets: list[str] | None = None,
    ) -> None:
        self.mode_badge.setText("M&K" if pure_mk else "Full")
        self.mode_badge.setProperty("mode", "mk" if pure_mk else "full")
        self.mode_badge.setToolTip(
            "Pure Mouse & Keyboard mode — Click to toggle (idle) or open Preferences"
            if pure_mk
            else "Full mode (DOM/macros allowed) — Click to toggle (idle) or open Preferences"
        )
        self.mode_badge.style().unpolish(self.mode_badge)
        self.mode_badge.style().polish(self.mode_badge)

        self._clear_layout(self._content_lay)
        is_active = dock_state in ("working", "paused") and bool(active_task)
        has_any = False

        # 1. Current Task
        if is_active:
            has_any = True
            box = QtWidgets.QFrame()
            box.setObjectName("PopoverSection")
            bl = QtWidgets.QVBoxLayout(box)
            bl.setContentsMargins(10, 8, 10, 8)
            bl.setSpacing(4)

            top = QtWidgets.QHBoxLayout()
            st_lbl = QtWidgets.QLabel("CURRENT · PAUSED" if dock_state == "paused" else "CURRENT TASK")
            st_lbl.setProperty("role", "popover_title")
            top.addWidget(st_lbl)
            top.addStretch()
            meta_lbl = QtWidgets.QLabel(f"Step {max(1, step)} · {_format_elapsed(elapsed_s)} · {'Pure M&K' if pure_mk else 'Full'}")
            meta_lbl.setProperty("role", "mono")
            top.addWidget(meta_lbl)
            bl.addLayout(top)

            t_lbl = QtWidgets.QLabel(redact_secrets(active_task, extra_secrets)[:140])
            t_lbl.setProperty("role", "label")
            t_lbl.setWordWrap(True)
            bl.addWidget(t_lbl)

            if last_action:
                a_lbl = QtWidgets.QLabel(redact_secrets(last_action, extra_secrets)[:140])
                a_lbl.setProperty("role", "muted")
                a_lbl.setWordWrap(True)
                bl.addWidget(a_lbl)

            act_row = QtWidgets.QHBoxLayout()
            act_row.setSpacing(6)
            act_row.addStretch()
            b_pause = QtWidgets.QPushButton("Resume" if dock_state == "paused" else "Pause")
            b_pause.setProperty("variant", "mini_pill")
            b_pause.setCursor(QtCore.Qt.PointingHandCursor)
            b_pause.clicked.connect(self.pause_toggled.emit)
            act_row.addWidget(b_pause)

            b_stop = QtWidgets.QPushButton("Stop task")
            b_stop.setProperty("variant", "mini_danger")
            b_stop.setCursor(QtCore.Qt.PointingHandCursor)
            b_stop.clicked.connect(self.stop_requested.emit)
            act_row.addWidget(b_stop)
            bl.addLayout(act_row)
            self._content_lay.addWidget(box)

        # 2. Paused / Interrupted Checkpoint Context
        if paused_ctx:
            has_any = True
            pbox = QtWidgets.QFrame()
            pbox.setObjectName("PopoverPausedSection")
            pl = QtWidgets.QVBoxLayout(pbox)
            pl.setContentsMargins(10, 8, 10, 8)
            pl.setSpacing(4)

            top = QtWidgets.QHBoxLayout()
            pt = QtWidgets.QLabel("PAUSED / CHECKPOINT")
            pt.setProperty("role", "popover_title")
            top.addWidget(pt)
            top.addStretch()
            parts = []
            if paused_ctx.get("step"):
                parts.append(f"Step {paused_ctx['step']}")
            if paused_ctx.get("window"):
                parts.append(redact_secrets(paused_ctx["window"], extra_secrets)[:28])
            if parts:
                pm = QtWidgets.QLabel(" · ".join(parts))
                pm.setProperty("role", "mono")
                top.addWidget(pm)
            pl.addLayout(top)

            summary = paused_ctx.get("task") or paused_ctx.get("last_action") or "Interrupted task ready to resume"
            sl = QtWidgets.QLabel(redact_secrets(summary, extra_secrets)[:140])
            sl.setProperty("role", "label")
            sl.setWordWrap(True)
            pl.addWidget(sl)

            prow = QtWidgets.QHBoxLayout()
            prow.setSpacing(6)
            prow.addStretch()
            b_res = QtWidgets.QPushButton("Resume")
            b_res.setProperty("variant", "mini_primary")
            b_res.setCursor(QtCore.Qt.PointingHandCursor)
            b_res.clicked.connect(self.resume_checkpoint.emit)
            prow.addWidget(b_res)

            b_dis = QtWidgets.QPushButton("Discard")
            b_dis.setProperty("variant", "mini_pill")
            b_dis.setCursor(QtCore.Qt.PointingHandCursor)
            b_dis.clicked.connect(self.discard_checkpoint.emit)
            prow.addWidget(b_dis)
            pl.addLayout(prow)
            self._content_lay.addWidget(pbox)

        # 3. Queued Tasks
        if queue_items:
            has_any = True
            qh = QtWidgets.QHBoxLayout()
            ql = QtWidgets.QLabel(f"QUEUED ({len(queue_items)})")
            ql.setProperty("role", "popover_title")
            qh.addWidget(ql)
            qh.addStretch()
            b_clr = QtWidgets.QPushButton("Clear")
            b_clr.setProperty("variant", "mini_pill")
            b_clr.setCursor(QtCore.Qt.PointingHandCursor)
            b_clr.clicked.connect(self.clear_queue.emit)
            qh.addWidget(b_clr)
            self._content_lay.addLayout(qh)

            for idx, cmd in enumerate(queue_items[:8]):
                row_f = QtWidgets.QFrame()
                row_f.setObjectName("QueueRow")
                rl = QtWidgets.QHBoxLayout(row_f)
                rl.setContentsMargins(8, 5, 6, 5)
                rl.setSpacing(6)
                nl = QtWidgets.QLabel(f"{idx + 1}.")
                nl.setProperty("role", "mono")
                rl.addWidget(nl)
                cl = QtWidgets.QLabel(redact_secrets(cmd, extra_secrets)[:72])
                cl.setStyleSheet("font-size: 12px;")
                rl.addWidget(cl, 1)

                if not is_active:
                    b_run = QtWidgets.QPushButton()
                    b_run.setProperty("variant", "mini_icon")
                    b_run.setIcon(svg_icon("play", self.theme.status_ok, 11))
                    b_run.setFixedSize(20, 20)
                    b_run.setToolTip("Run now")
                    b_run.setCursor(QtCore.Qt.PointingHandCursor)
                    b_run.clicked.connect(lambda _c=False, i=idx: self.run_queue_item.emit(i))
                    rl.addWidget(b_run)

                b_rm = QtWidgets.QPushButton("×")
                b_rm.setProperty("variant", "mini_icon")
                b_rm.setFixedSize(20, 20)
                b_rm.setToolTip("Remove from queue")
                b_rm.setCursor(QtCore.Qt.PointingHandCursor)
                b_rm.clicked.connect(lambda _c=False, i=idx: self.remove_queue_item.emit(i))
                rl.addWidget(b_rm)
                self._content_lay.addWidget(row_f)

            if len(queue_items) > 8:
                more = QtWidgets.QLabel(f"+ {len(queue_items) - 8} more queued")
                more.setProperty("role", "muted")
                self._content_lay.addWidget(more)

        if not has_any:
            empty = QtWidgets.QLabel("No active or queued tasks. Press Ctrl+Enter while working to queue a follow-up command.")
            empty.setProperty("role", "muted")
            empty.setWordWrap(True)
            self._content_lay.addWidget(empty)

        self.adjustSize()

    def position_above(self, pill: QtWidgets.QWidget, dock: QtWidgets.QWidget, orb: QtWidgets.QWidget) -> None:
        anchor = pill if pill.isVisible() else (dock if dock.isVisible() else orb)
        if not anchor.isVisible():
            return
        g = anchor.geometry()
        x = g.x() + (g.width() - self.width()) // 2
        if anchor is orb and not dock.isVisible():
            y = g.y() + g.height() + 6
        else:
            y = g.y() - self.height() - 6
            if y < 12:
                y = g.y() + g.height() + 6
        self.move(x, y)


# ---------------------------------------------------------------------------
# Floating Skydive Command Dock (Primary Interface — Always-On-Top Capsule)
# ---------------------------------------------------------------------------
class _DockInput(QtWidgets.QLineEdit):
    escape_pressed = QtCore.pyqtSignal()
    queue_pressed = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._history: list[str] = []
        self._hist_idx: int = -1
        self._draft: str = ""

    def set_history(self, items: list[str]) -> None:
        self._history = [str(x) for x in items if str(x).strip()][-30:]
        self._hist_idx = -1

    def push_history(self, cmd: str) -> list[str]:
        clean = (cmd or "").strip()
        if clean and not contains_secret_or_sensitive_input(clean):
            if not self._history or self._history[-1] != clean:
                self._history.append(clean)
                self._history = self._history[-30:]
        self._hist_idx = -1
        self._draft = ""
        return list(self._history)

    def keyPressEvent(self, ev: QtGui.QKeyEvent) -> None:
        key = ev.key()
        if key == QtCore.Qt.Key_Escape:
            self.escape_pressed.emit()
            return
        if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and (ev.modifiers() & QtCore.Qt.ControlModifier):
            self.queue_pressed.emit()
            return
        if key == QtCore.Qt.Key_Up and self._history:
            if self._hist_idx == -1:
                self._draft = self.text()
                self._hist_idx = len(self._history) - 1
            elif self._hist_idx > 0:
                self._hist_idx -= 1
            self.setText(self._history[self._hist_idx])
            self.setCursorPosition(len(self.text()))
            return
        if key == QtCore.Qt.Key_Down and self._hist_idx != -1:
            if self._hist_idx < len(self._history) - 1:
                self._hist_idx += 1
                self.setText(self._history[self._hist_idx])
            else:
                self._hist_idx = -1
                self.setText(self._draft)
            self.setCursorPosition(len(self.text()))
            return
        super().keyPressEvent(ev)


class SkydiveDock(QtWidgets.QWidget):
    """Sleek always-on-top Skydive command capsule. Zero chatbot window!"""

    submit_command = QtCore.pyqtSignal(str)
    queue_command = QtCore.pyqtSignal(str)
    toggle_voice = QtCore.pyqtSignal()
    toggle_mute = QtCore.pyqtSignal()
    pause_toggled = QtCore.pyqtSignal()
    stop_requested = QtCore.pyqtSignal()
    end_session_requested = QtCore.pyqtSignal()
    mode_clicked = QtCore.pyqtSignal()
    toggle_popover = QtCore.pyqtSignal()
    clear_drawings = QtCore.pyqtSignal()
    open_settings = QtCore.pyqtSignal()
    hide_dock = QtCore.pyqtSignal()
    quit_app = QtCore.pyqtSignal()
    position_changed = QtCore.pyqtSignal(int, int)

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._busy = False
        self._paused = False
        self._voice_on = False
        self._voice_connecting = False
        self._muted = False
        self._pure_mk = True
        self._dock_state = "idle"
        self._dock_detail = ""
        self._drag_pos: QtCore.QPoint | None = None

        self.setWindowTitle("Poltermouse")
        self.setWindowFlags(
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.Tool
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setFixedSize(680, 60)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)

        self.frame = QtWidgets.QFrame()
        self.frame.setObjectName("MiniBarFrame")
        self.frame.setProperty("state", "idle")
        lay = QtWidgets.QHBoxLayout(self.frame)
        lay.setContentsMargins(9, 6, 9, 6)
        lay.setSpacing(6)

        self.orb_btn = MiniOrbButton(theme)
        self.orb_btn.clicked.connect(self.toggle_voice.emit)
        lay.addWidget(self.orb_btn)

        self.input = _DockInput()
        self.input.setObjectName("ComposerInput")
        self.input.setPlaceholderText("Tell Poltermouse what to do...  (Ctrl+Shift+Space)")
        self.input.returnPressed.connect(self._on_submit)
        self.input.queue_pressed.connect(self._on_queue)
        self.input.escape_pressed.connect(self._on_escape)
        lay.addWidget(self.input, 1)

        self.mode_badge = QtWidgets.QPushButton("M&K")
        self.mode_badge.setObjectName("ModeBadge")
        self.mode_badge.setProperty("mode", "mk")
        self.mode_badge.setFixedHeight(22)
        self.mode_badge.setCursor(QtCore.Qt.PointingHandCursor)
        self.mode_badge.setToolTip("Pure Mouse & Keyboard mode — Click to toggle (idle) or open Preferences")
        self.mode_badge.clicked.connect(self.mode_clicked.emit)
        lay.addWidget(self.mode_badge)

        self.usage_lbl = QtWidgets.QLabel("")
        self.usage_lbl.setProperty("role", "mono")
        self.usage_lbl.setVisible(False)
        lay.addWidget(self.usage_lbl)

        self.btn_mute = QtWidgets.QPushButton()
        self.btn_mute.setProperty("variant", "circle_ghost")
        self.btn_mute.setFixedSize(28, 28)
        self.btn_mute.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_mute.setToolTip("Mute / Unmute Microphone")
        self.btn_mute.setVisible(False)
        self.btn_mute.clicked.connect(self.toggle_mute.emit)
        lay.addWidget(self.btn_mute)

        self.btn_end_session = QtWidgets.QPushButton()
        self.btn_end_session.setObjectName("EndSessionBtn")
        self.btn_end_session.setFixedSize(28, 28)
        self.btn_end_session.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_end_session.setToolTip("End Live Session (disconnect voice & capture)")
        self.btn_end_session.setVisible(False)
        self.btn_end_session.clicked.connect(self.end_session_requested.emit)
        lay.addWidget(self.btn_end_session)

        self.btn_pause = QtWidgets.QPushButton()
        self.btn_pause.setObjectName("PauseBtn")
        self.btn_pause.setProperty("paused", "false")
        self.btn_pause.setFixedSize(28, 28)
        self.btn_pause.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_pause.setToolTip("Pause current task")
        self.btn_pause.setVisible(False)
        self.btn_pause.clicked.connect(self.pause_toggled.emit)
        lay.addWidget(self.btn_pause)

        self.btn_queue = QtWidgets.QPushButton()
        self.btn_queue.setObjectName("QueueBtn")
        self.btn_queue.setFixedSize(28, 28)
        self.btn_queue.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_queue.setToolTip("Queue follow-up command (Ctrl+Enter)")
        self.btn_queue.setVisible(False)
        self.btn_queue.clicked.connect(self._on_queue)
        lay.addWidget(self.btn_queue)

        self.btn_action = QtWidgets.QPushButton()
        self.btn_action.setProperty("variant", "circle_primary")
        self.btn_action.setFixedSize(34, 34)
        self.btn_action.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_action.setToolTip("Run command (Enter)")
        self.btn_action.clicked.connect(self._on_action)
        lay.addWidget(self.btn_action)

        self.btn_clear = QtWidgets.QPushButton()
        self.btn_clear.setProperty("variant", "ghost")
        self.btn_clear.setFixedSize(26, 26)
        self.btn_clear.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_clear.setToolTip("Clear on-screen drawings")
        self.btn_clear.clicked.connect(self.clear_drawings.emit)
        lay.addWidget(self.btn_clear)

        self.btn_settings = QtWidgets.QPushButton()
        self.btn_settings.setProperty("variant", "ghost")
        self.btn_settings.setFixedSize(26, 26)
        self.btn_settings.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_settings.setToolTip("Preferences (Models, Voice, Cursor, Mode)")
        self.btn_settings.clicked.connect(self.open_settings.emit)
        lay.addWidget(self.btn_settings)

        self.btn_hide = QtWidgets.QPushButton()
        self.btn_hide.setProperty("variant", "ghost")
        self.btn_hide.setFixedSize(24, 24)
        self.btn_hide.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_hide.setToolTip("Hide Dock (Ctrl+Shift+Space to bring back)")
        self.btn_hide.clicked.connect(self.hide_dock.emit)
        lay.addWidget(self.btn_hide)

        self.btn_quit = QtWidgets.QPushButton()
        self.btn_quit.setProperty("variant", "ghost")
        self.btn_quit.setFixedSize(24, 24)
        self.btn_quit.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_quit.setToolTip("Quit Poltermouse (Ctrl+Q)")
        self.btn_quit.clicked.connect(self.quit_app.emit)
        lay.addWidget(self.btn_quit)

        QtWidgets.QShortcut(QtGui.QKeySequence("Ctrl+Q"), self, self.quit_app.emit)

        outer.addWidget(self.frame)
        self.apply_theme(theme)
        self.set_dock_state("idle")

    @property
    def dock_state(self) -> str:
        return self._dock_state

    def set_dock_state(self, state: str, detail: str = "") -> None:
        norm = _normalize_dock_state(state)
        self._dock_state = norm
        self._dock_detail = (detail or "").strip()
        self._busy = norm in ("working", "paused")
        self._paused = norm == "paused"

        self.frame.setProperty("state", norm)
        self.frame.style().unpolish(self.frame)
        self.frame.style().polish(self.frame)
        self.frame.update()

        self.orb_btn.set_dock_state(state, detail)
        self._sync_contextual_buttons()
        self._update_placeholder()
        self._refresh_icons()

    def set_mode_badge(self, pure_mk: bool) -> None:
        self._pure_mk = bool(pure_mk)
        self.mode_badge.setText("M&K" if pure_mk else "Full")
        self.mode_badge.setProperty("mode", "mk" if pure_mk else "full")
        self.mode_badge.setToolTip(
            "Pure Mouse & Keyboard mode — Click to toggle (idle) or open Preferences"
            if pure_mk
            else "Full mode (DOM/macros allowed) — Click to toggle (idle) or open Preferences"
        )
        self.mode_badge.style().unpolish(self.mode_badge)
        self.mode_badge.style().polish(self.mode_badge)

    def _sync_contextual_buttons(self) -> None:
        show_task_ctrls = self._dock_state in ("working", "paused")
        self.btn_pause.setVisible(show_task_ctrls)
        self.btn_queue.setVisible(show_task_ctrls)
        show_voice_ctrls = self._voice_on or self._voice_connecting
        self.btn_mute.setVisible(self._voice_on)
        self.btn_end_session.setVisible(show_voice_ctrls)
        self.usage_lbl.setVisible(self._voice_on)

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.setStyleSheet(build_qss(theme))
        self.orb_btn.set_theme(theme)
        self._refresh_icons()

    def _refresh_icons(self) -> None:
        t = self.theme
        working_col = "#38bdf8" if t.is_dark else "#0284c7"
        error_col = "#fb7185" if t.is_dark else "#e11d48"

        self.btn_mute.setIcon(svg_icon("mic_off" if self._muted else "mic", t.status_warn if self._muted else t.text_secondary, 14))
        self.btn_end_session.setIcon(_local_svg_icon("phone_off", error_col, 13))

        self.btn_pause.setProperty("paused", "true" if self._paused else "false")
        self.btn_pause.style().unpolish(self.btn_pause)
        self.btn_pause.style().polish(self.btn_pause)
        if self._paused:
            self.btn_pause.setIcon(svg_icon("play", t.status_warn, 12))
            self.btn_pause.setToolTip("Resume paused task")
        else:
            self.btn_pause.setIcon(_local_svg_icon("pause", working_col, 12))
            self.btn_pause.setToolTip("Pause current task")

        self.btn_queue.setIcon(svg_icon("plus", t.text_secondary, 13))

        self.btn_action.setProperty("variant", "circle_danger" if self._busy else "circle_primary")
        self.btn_action.style().unpolish(self.btn_action)
        self.btn_action.style().polish(self.btn_action)
        self.btn_action.setIcon(svg_icon("square" if self._busy else "arrow_up", "#ffffff" if self._busy else t.primary_fg, 15))
        self.btn_action.setToolTip("Stop current task (Esc to stop task)" if self._busy else "Run command (Enter)")
        self.btn_clear.setIcon(svg_icon("eraser", t.text_muted, 14))
        self.btn_settings.setIcon(svg_icon("settings", t.text_muted, 14))
        self.btn_hide.setIcon(svg_icon("minus", t.text_muted, 14))
        self.btn_quit.setIcon(svg_icon("close", t.text_muted, 14))

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            if self._dock_state not in ("working", "paused"):
                self.set_dock_state("working")
                return
        elif self._dock_state in ("working", "paused"):
            self.set_dock_state("listening" if self._voice_on else "idle")
            return
        self._sync_contextual_buttons()
        self._update_placeholder()
        self._refresh_icons()

    def set_voice(self, on: bool, muted: bool = False, connecting: bool = False) -> None:
        self._voice_on = bool(on)
        self._voice_connecting = bool(connecting)
        self._muted = bool(muted) if on else False
        if not on and not connecting:
            self.usage_lbl.setText("")
            if not self._busy:
                self.set_dock_state("idle")
                return
        elif on and not self._busy:
            self.set_dock_state("muted" if self._muted else "listening")
            return
        elif connecting and not self._busy:
            self.set_dock_state("connecting")
            return
        self._sync_contextual_buttons()
        self._update_placeholder()
        self._refresh_icons()

    def _update_placeholder(self) -> None:
        if self._dock_state == "paused":
            self.input.setPlaceholderText("Task paused · Enter to steer · Ctrl+Enter queues · Esc stops")
        elif self._busy:
            self.input.setPlaceholderText("Steer: Enter · Queue: Ctrl+Enter · Esc to stop task")
        elif self._voice_connecting:
            self.input.setPlaceholderText("Connecting voice... click orb to cancel")
        elif self._voice_on:
            self.input.setPlaceholderText("Live listening... speak freely or type a command")
        elif self._dock_state == "error":
            self.input.setPlaceholderText("Retry or type a new command...  (Ctrl+Shift+Space)")
        else:
            self.input.setPlaceholderText("Tell Poltermouse what to do...  (Ctrl+Shift+Space)")

    def place_default(self, saved_x: int = -1, saved_y: int = -1) -> None:
        sc = QtWidgets.QApplication.primaryScreen()
        if not sc:
            return
        g = sc.availableGeometry()
        if saved_x >= g.x() and saved_y >= g.y() and saved_x + self.width() <= g.x() + g.width() + 20 and saved_y + self.height() <= g.y() + g.height() + 20:
            self.move(saved_x, saved_y)
        else:
            self.move(g.x() + (g.width() - self.width()) // 2, g.y() + g.height() - self.height() - 24)

    def _on_submit(self) -> None:
        txt = self.input.text().strip()
        if txt:
            self.input.clear()
            self.submit_command.emit(txt)

    def _on_queue(self) -> None:
        txt = self.input.text().strip()
        if txt:
            self.input.clear()
            self.queue_command.emit(txt)

    def _on_action(self) -> None:
        if self._busy:
            self.stop_requested.emit()
        else:
            self._on_submit()

    def _on_escape(self) -> None:
        if self.input.text():
            self.input.clear()
        elif self._busy or self._dock_state in ("working", "paused"):
            self.stop_requested.emit()
        else:
            self.hide_dock.emit()

    def mousePressEvent(self, ev: QtGui.QMouseEvent) -> None:
        if ev.button() == QtCore.Qt.LeftButton:
            self._drag_pos = ev.globalPos() - self.frameGeometry().topLeft()
        elif ev.button() == QtCore.Qt.RightButton:
            self._show_menu(ev.globalPos())

    def mouseMoveEvent(self, ev: QtGui.QMouseEvent) -> None:
        if self._drag_pos is not None and (ev.buttons() & QtCore.Qt.LeftButton):
            new_pt = ev.globalPos() - self._drag_pos
            self.move(new_pt)
            self.position_changed.emit(new_pt.x(), new_pt.y())

    def mouseReleaseEvent(self, _ev: QtGui.QMouseEvent) -> None:
        if self._drag_pos is not None:
            self._drag_pos = None
            p = self.pos()
            self.position_changed.emit(p.x(), p.y())

    def closeEvent(self, ev: QtGui.QCloseEvent) -> None:
        ev.accept()
        self.quit_app.emit()

    def _show_menu(self, gpos: QtCore.QPoint) -> None:
        menu = QtWidgets.QMenu(self)
        if self._voice_on:
            m_live = menu.addAction("Unmute Mic" if self._muted else "Mute Mic")
        elif self._voice_connecting:
            m_live = menu.addAction("Cancel Voice Connect")
        else:
            m_live = menu.addAction("Start Live Voice + Video")

        m_pause = menu.addAction("Resume Task" if self._paused else "Pause / Resume Task")
        m_pause.setEnabled(self._busy)

        m_stop = menu.addAction("Stop Current Task")
        m_stop.setEnabled(self._busy)

        m_end = menu.addAction("End Live Session")
        m_end.setEnabled(self._voice_on or self._voice_connecting)

        m_clear = menu.addAction("Clear Screen Drawings")
        menu.addSeparator()
        m_queue = menu.addAction("Task Queue && Progress...")
        m_prefs = menu.addAction("Preferences...")
        m_hide = menu.addAction("Hide Dock")
        menu.addSeparator()
        m_quit = menu.addAction("Quit Poltermouse")
        chosen = menu.exec_(gpos)
        if chosen == m_live:
            self.toggle_voice.emit()
        elif chosen == m_pause:
            self.pause_toggled.emit()
        elif chosen == m_stop:
            self.stop_requested.emit()
        elif chosen == m_end:
            self.end_session_requested.emit()
        elif chosen == m_clear:
            self.clear_drawings.emit()
        elif chosen == m_queue:
            self.toggle_popover.emit()
        elif chosen == m_prefs:
            self.open_settings.emit()
        elif chosen == m_hide:
            self.hide_dock.emit()
        elif chosen == m_quit:
            self.quit_app.emit()


# ---------------------------------------------------------------------------
# Compact On-Demand Preferences Dialog (Models, Voice, Appearance, Benchmarks)
# ---------------------------------------------------------------------------
class SettingsDialog(QtWidgets.QDialog):
    """Clean tabbed settings sheet — opens only on demand, never clutters desktop."""

    settings_saved = QtCore.pyqtSignal()
    theme_changed = QtCore.pyqtSignal(str)
    cursor_changed = QtCore.pyqtSignal(str)
    appearance_switched = QtCore.pyqtSignal()
    demo_cursor_requested = QtCore.pyqtSignal()
    run_bench_requested = QtCore.pyqtSignal(str, int)
    quit_requested = QtCore.pyqtSignal()

    def __init__(self, cfg: PoltermouseConfig, theme: Theme, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.theme = theme
        self._prov_labels = dict(PROVIDERS)
        self._prov_by_label = {v: k for k, v in PROVIDERS}

        self.setObjectName("SettingsDialog")
        self.setWindowTitle("Poltermouse Preferences")
        self.resize(700, 580)
        self.setMinimumSize(620, 480)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Top segmented tab header
        hdr = QtWidgets.QFrame()
        hdr.setObjectName("HeaderBar")
        hdr.setFixedHeight(50)
        hl = QtWidgets.QHBoxLayout(hdr)
        hl.setContentsMargins(16, 0, 16, 0)
        hl.setSpacing(4)

        self._tab_btns: list[QtWidgets.QPushButton] = []
        for idx, title in enumerate(("Models && Keys", "Voice && Live", "Appearance", "Limits && Speed")):
            b = QtWidgets.QPushButton(title)
            b.setProperty("role", "tab")
            b.setProperty("active", "true" if idx == 0 else "false")
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, i=idx: self._select_tab(i))
            hl.addWidget(b)
            self._tab_btns.append(b)
        hl.addStretch()
        os_lbl = QtWidgets.QLabel(platform_label())
        os_lbl.setProperty("role", "muted")
        hl.addWidget(os_lbl)
        root.addWidget(hdr)

        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self._build_models_tab())
        self.stack.addWidget(self._build_voice_tab())
        self.stack.addWidget(self._build_appearance_tab())
        self.stack.addWidget(self._build_limits_bench_tab())
        root.addWidget(self.stack, 1)

        # Bottom Save bar
        bot_line = QtWidgets.QFrame()
        bot_line.setObjectName("Hairline")
        root.addWidget(bot_line)

        footer = QtWidgets.QHBoxLayout()
        footer.setContentsMargins(18, 10, 18, 12)
        p_lbl = QtWidgets.QLabel(str(CONFIG_PATH))
        p_lbl.setProperty("role", "muted")
        footer.addWidget(p_lbl)
        footer.addStretch()
        self.save_toast = QtWidgets.QLabel("Saved")
        self.save_toast.setProperty("role", "muted")
        self.save_toast.setVisible(False)
        footer.addWidget(self.save_toast)
        self.btn_quit_app = QtWidgets.QPushButton("Quit Poltermouse")
        self.btn_quit_app.setProperty("variant", "danger_ghost")
        self.btn_quit_app.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_quit_app.clicked.connect(self.quit_requested.emit)
        footer.addWidget(self.btn_quit_app)
        self.btn_save = QtWidgets.QPushButton("Save && Apply")
        self.btn_save.setProperty("variant", "primary")
        self.btn_save.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_save.clicked.connect(self._on_save)
        footer.addWidget(self.btn_save)
        root.addLayout(footer)
        QtWidgets.QShortcut(QtGui.QKeySequence("Ctrl+Q"), self, self.quit_requested.emit)

        self.apply_theme(theme)

    def _select_tab(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        for i, b in enumerate(self._tab_btns):
            b.setProperty("active", "true" if i == idx else "false")
            b.style().unpolish(b)
            b.style().polish(b)

    def open_tab(self, idx: int = 0) -> None:
        self._select_tab(idx)
        self.show()
        self.raise_()
        self.activateWindow()

    def _make_scroll(self) -> tuple[QtWidgets.QScrollArea, QtWidgets.QVBoxLayout]:
        sc = QtWidgets.QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        w = QtWidgets.QWidget()
        w.setObjectName("ScrollContent")
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(20, 16, 20, 18)
        lay.setSpacing(10)
        sc.setWidget(w)
        return sc, lay

    def _section(self, lay: QtWidgets.QVBoxLayout, text: str) -> None:
        lbl = QtWidgets.QLabel(text)
        lbl.setProperty("role", "section")
        lbl.setContentsMargins(2, 4, 0, 0)
        lay.addWidget(lbl)

    def _group(self, lay: QtWidgets.QVBoxLayout) -> QtWidgets.QVBoxLayout:
        f = QtWidgets.QFrame()
        f.setObjectName("GroupBox")
        gl = QtWidgets.QVBoxLayout(f)
        gl.setContentsMargins(14, 10, 14, 10)
        gl.setSpacing(9)
        lay.addWidget(f)
        return gl

    def _div(self, lay: QtWidgets.QVBoxLayout) -> None:
        d = QtWidgets.QFrame()
        d.setObjectName("Hairline")
        lay.addWidget(d)

    def _combo_row(self, lay, title, sub, items, val, editable=False) -> QtWidgets.QComboBox:
        r = QtWidgets.QHBoxLayout()
        r.setSpacing(14)
        tl = QtWidgets.QVBoxLayout()
        tl.setSpacing(1)
        l1 = QtWidgets.QLabel(title)
        l1.setProperty("role", "label")
        l2 = QtWidgets.QLabel(sub)
        l2.setProperty("role", "muted")
        l2.setWordWrap(True)
        tl.addWidget(l1)
        tl.addWidget(l2)
        r.addLayout(tl, 1)
        cb = QtWidgets.QComboBox()
        cb.setEditable(editable)
        cb.addItems(items)
        cb.setCurrentText(val)
        cb.setFixedWidth(205)
        r.addWidget(cb)
        lay.addLayout(r)
        return cb

    def _spin_row(self, lay, title, sub, lo, hi, step, val) -> QtWidgets.QSpinBox:
        r = QtWidgets.QHBoxLayout()
        r.setSpacing(14)
        tl = QtWidgets.QVBoxLayout()
        tl.setSpacing(1)
        l1 = QtWidgets.QLabel(title)
        l1.setProperty("role", "label")
        l2 = QtWidgets.QLabel(sub)
        l2.setProperty("role", "muted")
        l2.setWordWrap(True)
        tl.addWidget(l1)
        tl.addWidget(l2)
        r.addLayout(tl, 1)
        sp = QtWidgets.QSpinBox()
        sp.setRange(lo, hi)
        sp.setSingleStep(step)
        sp.setValue(val)
        sp.setFixedWidth(108)
        r.addWidget(sp)
        lay.addLayout(r)
        return sp

    def _switch_row(self, lay, title, sub, checked, on_change=None) -> ToggleSwitch:
        r = QtWidgets.QHBoxLayout()
        r.setSpacing(14)
        tl = QtWidgets.QVBoxLayout()
        tl.setSpacing(1)
        l1 = QtWidgets.QLabel(title)
        l1.setProperty("role", "label")
        l2 = QtWidgets.QLabel(sub)
        l2.setProperty("role", "muted")
        l2.setWordWrap(True)
        tl.addWidget(l1)
        tl.addWidget(l2)
        r.addLayout(tl, 1)
        sw = ToggleSwitch(checked, self.theme)
        if on_change is not None:
            sw.toggled.connect(lambda _v: on_change())
        r.addWidget(sw)
        lay.addLayout(r)
        return sw

    def _build_models_tab(self) -> QtWidgets.QWidget:
        sc, col = self._make_scroll()
        self._section(col, "EXECUTION PROVIDER")
        gp = self._group(col)
        self.s_provider = self._combo_row(
            gp, "Active backend",
            "OpenAI WS Fast, local CLI subscriptions (Codex, Claude Code, Gemini), Gemini API, or DeepSeek",
            [v for _, v in PROVIDERS], self._prov_labels.get(self.cfg.provider, "OpenAI API (WS Fast)"),
        )
        self.s_provider.currentTextChanged.connect(self._on_provider_changed)
        self._div(gp)
        subs = detect_cli_subscriptions()
        sr = QtWidgets.QHBoxLayout()
        sl = QtWidgets.QLabel("Detected local CLIs")
        sl.setProperty("role", "muted")
        sr.addWidget(sl)
        sr.addStretch()
        for label, key_id in (("Codex", "codex_sub"), ("Claude Code", "claude_code"), ("Gemini / AGY", "gemini_sub")):
            ok = bool(subs.get(key_id))
            tag = QtWidgets.QLabel(f"{'● ' if ok else '○ '}{label}")
            tag.setProperty("role", "tag")
            if ok:
                tag.setStyleSheet(f"color: {self.theme.status_ok};")
            sr.addWidget(tag)
        gp.addLayout(sr)

        self._section(col, "API KEYS")
        gk = self._group(col)
        self._key_eye_buttons: dict[str, tuple[QtWidgets.QLineEdit, QtWidgets.QPushButton]] = {}

        def key_row(field_id, title, hint, val, ph):
            kr = QtWidgets.QHBoxLayout()
            kr.setSpacing(8)
            kl = QtWidgets.QVBoxLayout()
            kl.setSpacing(1)
            l1 = QtWidgets.QLabel(title)
            l1.setProperty("role", "label")
            l2 = QtWidgets.QLabel(hint)
            l2.setProperty("role", "muted")
            kl.addWidget(l1)
            kl.addWidget(l2)
            kr.addLayout(kl, 1)
            inp = QtWidgets.QLineEdit(val)
            inp.setEchoMode(QtWidgets.QLineEdit.Password)
            inp.setPlaceholderText(ph)
            inp.setFixedWidth(215)
            kr.addWidget(inp)
            eye = QtWidgets.QPushButton()
            eye.setProperty("variant", "ghost")
            eye.setFixedSize(28, 28)
            eye.setCursor(QtCore.Qt.PointingHandCursor)
            eye.setToolTip(f"Show / hide {title}")
            eye.clicked.connect(lambda _c=False, fid=field_id: self._toggle_show_key(fid))
            kr.addWidget(eye)
            self._key_eye_buttons[field_id] = (inp, eye)
            gk.addLayout(kr)
            return inp, l2

        self.in_key, self.key_hint = key_row(
            "openai",
            "OpenAI API Key",
            "Using env / saved key" if (not self.cfg.openai_api_key and self.cfg.resolve_api_key()) else "For OpenAI WS Fast & GPT-Live 1.2",
            self.cfg.openai_api_key, "sk-...",
        )
        self.btn_eye = self._key_eye_buttons["openai"][1]
        self._div(gk)
        self.in_gemini_key, _ = key_row("gemini", "Gemini API Key", "Optional direct Gemini API", self.cfg.gemini_api_key, "AIza...")
        self._div(gk)
        self.in_deepseek_key, _ = key_row("deepseek", "DeepSeek API Key", "Optional deepseek-flash vision", self.cfg.deepseek_api_key, "sk-...")

        self._section(col, "MODELS & ROUTING")
        gv = self._group(col)
        self.s_brain = self._combo_row(gv, "Brain mode", "Smart uses fast Luna + native text grounding, escalating to Terra only on misses", ["smart", "luna", "terra", "custom"], self.cfg.brain_mode)
        self._div(gv)
        self.s_primary = self._combo_row(gv, "Primary model", "Fast step execution model", PROVIDER_MODELS.get(self.cfg.provider, VISION_MODELS), self.cfg.primary_model, editable=True)
        self._div(gv)
        self.s_recovery = self._combo_row(gv, "Recovery model", "High-precision escalation on missed clicks or dense canvases", VISION_MODELS, self.cfg.recovery_model, editable=True)
        self._div(gv)
        self.s_tier = self._combo_row(gv, "Service tier", "OpenAI Fast tier minimizes per-step latency", ["fast", "default"], self.cfg.service_tier)
        self._div(gv)
        self.s_effort = self._combo_row(gv, "Reasoning effort", "Keep 'none' for sub-second speed", ["none", "low", "medium"], self.cfg.reasoning_effort)
        self._div(gv)
        self.sw_high_acc = self._switch_row(gv, "High-accuracy verification & recovery", "Enables 1:1 precision zoom recovery and pre-done verification gate", self.cfg.high_accuracy_mode)
        col.addStretch()
        return sc

    def _build_voice_tab(self) -> QtWidgets.QWidget:
        sc, col = self._make_scroll()
        self._section(col, "VOICE ENGINE & LIVE AUDIO")
        gv = self._group(col)
        self._vmode_by_label = {lbl: vid for vid, lbl in VOICE_MODES}
        vmode_labels = [lbl for _, lbl in VOICE_MODES]
        cur_vm_lbl = next((lbl for vid, lbl in VOICE_MODES if vid == self.cfg.voice_mode), vmode_labels[0])
        self.s_vmode = self._combo_row(
            gv,
            "Voice mode",
            "Local Free uses offline Whisper + your Codex/Claude/Gemini subscription ($0 API credits); GPT-Live 1.2 uses paid OpenAI API",
            vmode_labels,
            cur_vm_lbl,
        )
        self._div(gv)
        self.s_vmodel = self._combo_row(gv, "GPT-Live model (paid API only)", "Used only when Voice mode is OpenAI GPT-Live 1.2", VOICE_MODELS, self.cfg.voice_model, editable=True)
        self._div(gv)
        self.s_vname = self._combo_row(gv, "Voice preset", "Spoken output voice character", VOICES, self.cfg.voice_name)
        self._div(gv)
        self.s_veager = self._combo_row(gv, "Speech eagerness", "Turn-taking speed during natural pauses", SPEECH_EAGERNESS_LEVELS, self.cfg.speech_eagerness)
        self._div(gv)
        self.s_vback = self._combo_row(gv, "Voice tool backend", "gpt-6-luna is fastest & 10× cheaper; gpt-6.1-terra for dense visual scenes", VISION_MODELS, self.cfg.voice_backend_model, editable=True)
        self._div(gv)

        # Microphone selector + live gain warning
        self._mic_entries: list[tuple[str, str]] = [("", "System Default Microphone")]
        for dev_id, lbl, vol, muted in list_input_devices():
            tag = "muted" if muted else f"{vol}%"
            self._mic_entries.append((dev_id, f"{lbl[:34]} ({tag})"))
        mic_labels = [lbl for _, lbl in self._mic_entries]
        cur_mic_lbl = next((lbl for did, lbl in self._mic_entries if did == self.cfg.audio_input_device), mic_labels[0])
        mic_res = check_mic_health(self.cfg.audio_input_device)
        mic_warn = (mic_res.get("warning", "") if isinstance(mic_res, dict) else str(mic_res or "")).strip()
        self.s_mic = self._combo_row(
            gv,
            "Microphone input",
            mic_warn or "Pick your preferred microphone for Live Voice",
            mic_labels,
            cur_mic_lbl,
        )
        self._div(gv)
        self.sw_live_video = self._switch_row(gv, "Live screen video via WebRTC", "Adaptive 1.5–4.5 FPS live stream with instant post-action frame push", self.cfg.live_screen_video)
        self._div(gv)
        self.sw_auto_tuck = self._switch_row(gv, "Auto-tuck dock while Live Voice is active", "Hides the bottom bar when Live connects so only the top-center Orb stays visible", self.cfg.auto_tuck_dock_on_live)
        self._div(gv)
        self.sw_speech_int = self._switch_row(gv, "Mid-stream speech interruption & steering", "Pauses actions when you speak and redirects running tasks live", self.cfg.speech_interrupt)
        self._div(gv)
        self.sw_speak = self._switch_row(gv, "Speak replies aloud", "Off: answers are only written on screen", self.cfg.speak_replies)
        self._div(gv)
        self.s_standby = self._spin_row(gv, "Voice standby", "Pause inference after quiet seconds (5–60 s) until you speak", 0, 60, 5, self.cfg.standby_s)
        self.s_standby.setSpecialValueText("Off")
        self.s_standby.setSuffix(" s")
        self._div(gv)
        self.s_minutes = self._spin_row(gv, "Live session time limit", "Disconnect automatically after N minutes", 0, 240, 1, self.cfg.live_minutes)
        self.s_minutes.setSpecialValueText("Off")
        self.s_minutes.setSuffix(" min")
        col.addStretch()
        return sc

    def _build_appearance_tab(self) -> QtWidgets.QWidget:
        sc, col = self._make_scroll()
        self._section(col, "THEME")
        tr = QtWidgets.QHBoxLayout()
        tr.setSpacing(10)
        self._theme_cards: dict[str, ThemeChoiceCard] = {}
        for tid in THEME_ORDER:
            c = ThemeChoiceCard(THEMES[tid], selected=(tid == self.cfg.theme))
            c.clicked.connect(lambda picked=tid: self.theme_changed.emit(picked))
            tr.addWidget(c, 1)
            self._theme_cards[tid] = c
        col.addLayout(tr)

        self._section(col, "AI CURSOR")
        ch = QtWidgets.QHBoxLayout()
        cs = QtWidgets.QLabel("Replaces your OS cursor while Poltermouse operates on screen")
        cs.setProperty("role", "muted")
        ch.addWidget(cs)
        ch.addStretch()
        self.btn_demo_cur = QtWidgets.QPushButton("  Preview on desktop")
        self.btn_demo_cur.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_demo_cur.clicked.connect(self.demo_cursor_requested.emit)
        ch.addWidget(self.btn_demo_cur)
        col.addLayout(ch)

        self.cursor_preview = SplitCursorPreview(self.theme, self.cfg.cursor_style)
        col.addWidget(self.cursor_preview)

        cr = QtWidgets.QHBoxLayout()
        cr.setSpacing(8)
        self._cursor_cards: dict[str, CursorChoiceCard] = {}
        for cid, cname, cdesc in CURSOR_STYLES:
            cc = CursorChoiceCard(cid, cname, cdesc, selected=(cid == self.cfg.cursor_style))
            cc.clicked.connect(lambda s=cid: self.cursor_changed.emit(s))
            cr.addWidget(cc, 1)
            self._cursor_cards[cid] = cc
        col.addLayout(cr)

        self._section(col, "OVERLAY & SAFETY")
        gb = self._group(col)
        self.sw_replace_cur = self._switch_row(gb, "Transform system cursor during tasks", "Hides OS pointer while Poltermouse acts", self.cfg.replace_system_cursor, self.appearance_switched.emit)
        self._div(gb)
        self.sw_overlay = self._switch_row(gb, "On-screen annotations & tap ripples", "Draws Skydive circles, arrows, text, and click ripples on display", self.cfg.use_overlay, self.appearance_switched.emit)
        self._div(gb)
        self.sw_safety = self._switch_row(gb, "Physical kill switch", "Stops instantly if you move mouse >110 px or press Esc twice", self.cfg.use_safety, self.appearance_switched.emit)
        self._div(gb)
        self.sw_confirm = self._switch_row(gb, "Confirm consequential actions", "Asks before Alt+F4, Ctrl+Q, Shift+Delete, or destructive shell text", bool(self.cfg.confirm_risky_actions and self.cfg.confirm_risky), self.appearance_switched.emit)
        col.addStretch()
        return sc

    def _build_limits_bench_tab(self) -> QtWidgets.QWidget:
        sc, col = self._make_scroll()
        self._saved_dom_bridge = bool(self.cfg.use_dom_bridge)
        self._saved_macros = bool(self.cfg.use_macros)

        self._section(col, "CONTROL MODE & SAFETY")
        g_mode = self._group(col)
        self.sw_pure_mk = self._switch_row(
            g_mode,
            "Pure Mouse & Keyboard mode (Recommended)",
            "Restricts Poltermouse strictly to real mouse & keyboard actions — disables Chrome DOM bridge and macro shortcuts",
            bool(self.cfg.pure_mouse_keyboard),
            self._on_pure_mk_toggled,
        )
        self._div(g_mode)
        self.sw_overlay_tools = self._switch_row(
            g_mode,
            "Overlay annotations (text, pen, marker, background, eraser)",
            "Allows on-screen visual annotations and drawing tools during guidance",
            bool(self.cfg.enable_overlay_tools),
        )
        self._div(g_mode)
        self.sw_confirm_actions = self._switch_row(
            g_mode,
            "Confirm consequential actions",
            "Requires explicit Allow-once approval for risky keys, destructive commands, or sensitive clicks",
            bool(self.cfg.confirm_risky_actions and self.cfg.confirm_risky),
        )
        self.sw_confirm_actions.toggled.connect(lambda v: self.sw_confirm.setChecked(v) if self.sw_confirm.isChecked() != v else None)
        self.sw_confirm.toggled.connect(lambda v: self.sw_confirm_actions.setChecked(v) if self.sw_confirm_actions.isChecked() != v else None)

        self._section(col, "DOM BRIDGE, MACROS & DISPLAY")
        g_fast = self._group(col)
        self._mon_entries = list_monitors()
        mon_labels = [lbl for _, lbl in self._mon_entries]
        cur_mon_lbl = next((lbl for mid, lbl in self._mon_entries if mid == self.cfg.monitor_index), mon_labels[0])
        self.s_monitor = self._combo_row(g_fast, "Active display monitor", "Which monitor Poltermouse captures and operates on", mon_labels, cur_mon_lbl)
        self._div(g_fast)
        self.sw_dom = self._switch_row(g_fast, "Chrome DOM Bridge (3 ms zero-image web control)", f"Load unpacked extension from {EXTENSION_DIR.name}/ in chrome://extensions", self.cfg.use_dom_bridge)
        self.dom_pure_note = QtWidgets.QLabel("Disabled in Pure Mouse & Keyboard mode — no browser debugging bridge")
        self.dom_pure_note.setProperty("role", "muted_note")
        self.dom_pure_note.setWordWrap(True)
        g_fast.addWidget(self.dom_pure_note)
        ext_row = QtWidgets.QHBoxLayout()
        ext_row.setContentsMargins(0, 2, 0, 4)
        ext_row.setSpacing(8)
        ext_lbl = QtWidgets.QLineEdit(str(EXTENSION_DIR))
        ext_lbl.setReadOnly(True)
        ext_lbl.setMinimumWidth(0)
        ext_lbl.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        ext_lbl.setToolTip(str(EXTENSION_DIR))
        ext_row.addWidget(ext_lbl, 1)
        btn_cp_ext = QtWidgets.QPushButton("Copy path")
        btn_cp_ext.setProperty("variant", "pill")
        btn_cp_ext.setCursor(QtCore.Qt.PointingHandCursor)
        def _copy_ext():
            QtWidgets.QApplication.clipboard().setText(str(EXTENSION_DIR))
            btn_cp_ext.setText("Copied")
            QtCore.QTimer.singleShot(1400, lambda: btn_cp_ext.setText("Copy path"))
        btn_cp_ext.clicked.connect(_copy_ext)
        ext_row.addWidget(btn_cp_ext)
        g_fast.addLayout(ext_row)
        self._div(g_fast)
        self.sw_macros = self._switch_row(g_fast, "Local macro replay cache (0 tokens on repeat)", "Replays verified deterministic workflows locally in milliseconds", self.cfg.use_macros)
        self._on_pure_mk_toggled()
        m_row = QtWidgets.QHBoxLayout()
        self.macro_cnt_lbl = QtWidgets.QLabel(f"Saved local macros: {MacroCache().count()}")
        self.macro_cnt_lbl.setProperty("role", "muted")
        m_row.addWidget(self.macro_cnt_lbl, 1)
        btn_clr_m = QtWidgets.QPushButton("Clear macros")
        btn_clr_m.setProperty("variant", "pill")
        btn_clr_m.setCursor(QtCore.Qt.PointingHandCursor)
        btn_clr_m.clicked.connect(self._clear_macros)
        m_row.addWidget(btn_clr_m)
        g_fast.addLayout(m_row)

        self._section(col, "CAPTURE & BUDGET LIMITS")
        gc = self._group(col)
        self.s_full_w = self._spin_row(gc, "Full-screen capture width", "Balanced 960 px keeps text sharp while staying tiny", 512, 1440, 64, self.cfg.full_width)
        self._div(gc)
        self.s_win_w = self._spin_row(gc, "Active-window crop width", "Window auto-crop target width", 448, 1280, 64, self.cfg.window_width)
        self._div(gc)
        self.s_qual = self._spin_row(gc, "JPEG quality", "60 is crisp and compact", 40, 85, 5, self.cfg.jpeg_quality)
        self._div(gc)
        self.s_steps = self._spin_row(gc, "Max steps per task", "Safety cap on turns or Live tool calls", 5, 80, 1, self.cfg.max_steps)
        self._div(gc)
        self.s_budget = self._spin_row(gc, "Typed task token limit", "Stop before next turn once reported tokens reach limit", 0, 1000000, 1000, self.cfg.token_budget)
        self.s_budget.setSpecialValueText("Off")
        self._div(gc)
        self.sw_accessibility = self._switch_row(gc, "Read visible controls first", "Use control names and positions for clicks and planning. Send a screenshot when needed.", self.cfg.use_accessibility)
        self._div(gc)
        self.sw_auto_win = self._switch_row(gc, "Smart active-window auto-framing", "Crops focused windows for sharper precision and fewer tokens", self.cfg.auto_focus_window)

        self._section(col, "16×16 SKYDIVE GRID SPEED TEST")
        gr = self._group(col)
        rrow = QtWidgets.QHBoxLayout()
        self.b_model = QtWidgets.QComboBox()
        self.b_model.addItems(["gpt-6-luna", "gpt-6.1-terra", "oracle (local floor)"])
        self.b_model.setFixedWidth(175)
        rrow.addWidget(self.b_model)
        self.b_secs = QtWidgets.QSpinBox()
        self.b_secs.setRange(10, 60)
        self.b_secs.setSingleStep(5)
        self.b_secs.setValue(20)
        self.b_secs.setSuffix(" s")
        self.b_secs.setFixedWidth(78)
        rrow.addWidget(self.b_secs)
        rrow.addStretch()
        self.btn_grid = QtWidgets.QPushButton("Run 16×16 Test")
        self.btn_grid.setProperty("variant", "primary")
        self.btn_grid.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_grid.clicked.connect(lambda: self.run_bench_requested.emit(self.b_model.currentText(), self.b_secs.value()))
        rrow.addWidget(self.btn_grid)
        gr.addLayout(rrow)

        self.bench_out = QtWidgets.QPlainTextEdit()
        self.bench_out.setReadOnly(True)
        self.bench_out.setMinimumHeight(175)
        self.bench_out.appendPlainText("OpenAI Published Baselines (openai.com/index/meet-skydive):")
        for name, cpm, rt_ms in OPENAI_REF:
            self.bench_out.appendPlainText(f"  {name:34s}  {cpm:6.1f} /min  |  {rt_ms:5.0f} ms")
        col.addWidget(self.bench_out)
        col.addStretch()
        return sc

    def _on_provider_changed(self, label: str) -> None:
        pid = self._prov_by_label.get(label, "openai_api")
        models = PROVIDER_MODELS.get(pid, VISION_MODELS)
        self.s_primary.clear()
        self.s_primary.addItems(models)
        self.s_primary.setCurrentText(models[0])

    def _on_pure_mk_toggled(self) -> None:
        pure = self.sw_pure_mk.isChecked()
        if pure:
            if self.sw_dom.isEnabled():
                self._saved_dom_bridge = self.sw_dom.isChecked()
            if self.sw_macros.isEnabled():
                self._saved_macros = self.sw_macros.isChecked()
            self.sw_dom.setChecked(False)
            self.sw_dom.setEnabled(False)
            self.sw_macros.setChecked(False)
            self.sw_macros.setEnabled(False)
        else:
            self.sw_dom.setEnabled(True)
            self.sw_dom.setChecked(self._saved_dom_bridge)
            self.sw_macros.setEnabled(True)
            self.sw_macros.setChecked(self._saved_macros)
        self.dom_pure_note.setVisible(pure)

    def _toggle_show_key(self, field_id: str = "openai") -> None:
        pair = self._key_eye_buttons.get(field_id)
        if not pair:
            return
        inp, eye = pair
        hidden = inp.echoMode() == QtWidgets.QLineEdit.Password
        inp.setEchoMode(QtWidgets.QLineEdit.Normal if hidden else QtWidgets.QLineEdit.Password)
        eye.setIcon(svg_icon("eye_off" if hidden else "eye", self.theme.text_muted, 14))

    def sync_into_config(self) -> PoltermouseConfig:
        c = self.cfg
        c.provider = self._prov_by_label.get(self.s_provider.currentText(), "openai_api")
        c.openai_api_key = self.in_key.text().strip()
        c.gemini_api_key = self.in_gemini_key.text().strip()
        c.deepseek_api_key = self.in_deepseek_key.text().strip()
        c.brain_mode = self.s_brain.currentText()
        c.primary_model = self.s_primary.currentText().strip() or PROVIDER_MODELS.get(c.provider, VISION_MODELS)[0]
        c.recovery_model = self.s_recovery.currentText().strip() or "gpt-6.1-terra"
        c.service_tier = self.s_tier.currentText()
        c.reasoning_effort = self.s_effort.currentText()
        c.voice_mode = self._vmode_by_label.get(self.s_vmode.currentText(), "auto")
        c.voice_model = self.s_vmodel.currentText().strip() or "gpt-live-1.2"
        c.voice_name = self.s_vname.currentText().strip() or "marin"
        c.speech_eagerness = self.s_veager.currentText().strip() or "high"
        c.live_screen_video = self.sw_live_video.isChecked()
        c.auto_tuck_dock_on_live = self.sw_auto_tuck.isChecked()
        c.voice_backend_model = self.s_vback.currentText().strip() or "gpt-6-luna"
        mic_idx = self.s_mic.currentIndex()
        if 0 <= mic_idx < len(self._mic_entries):
            c.audio_input_device = self._mic_entries[mic_idx][0]
        mon_idx = self.s_monitor.currentIndex()
        if 0 <= mon_idx < len(self._mon_entries):
            c.monitor_index = self._mon_entries[mon_idx][0]
        c.pure_mouse_keyboard = self.sw_pure_mk.isChecked()
        c.enable_overlay_tools = self.sw_overlay_tools.isChecked()
        if c.pure_mouse_keyboard:
            c.use_dom_bridge = self._saved_dom_bridge
            c.use_macros = self._saved_macros
        else:
            c.use_dom_bridge = self.sw_dom.isChecked()
            c.use_macros = self.sw_macros.isChecked()
            self._saved_dom_bridge = c.use_dom_bridge
            self._saved_macros = c.use_macros
        c.full_width = self.s_full_w.value()
        c.window_width = self.s_win_w.value()
        c.jpeg_quality = self.s_qual.value()
        c.max_steps = self.s_steps.value()
        c.token_budget = self.s_budget.value()
        c.live_minutes = self.s_minutes.value()
        c.standby_s = max(5, self.s_standby.value()) if self.s_standby.value() else 0
        c.use_accessibility = self.sw_accessibility.isChecked()
        c.auto_focus_window = self.sw_auto_win.isChecked()
        c.high_accuracy_mode = self.sw_high_acc.isChecked()
        c.speech_interrupt = self.sw_speech_int.isChecked()
        c.speak_replies = self.sw_speak.isChecked()
        c.replace_system_cursor = self.sw_replace_cur.isChecked()
        c.use_overlay = self.sw_overlay.isChecked()
        c.use_safety = self.sw_safety.isChecked()
        confirm_on = self.sw_confirm_actions.isChecked()
        c.confirm_risky_actions = confirm_on
        c.confirm_risky = confirm_on
        self.key_hint.setText(
            "Using env / saved key" if (not c.openai_api_key and c.resolve_api_key())
            else "For OpenAI WS Fast & GPT-Live 1.2"
        )
        return c

    def refresh_mode_switches(self, cfg: PoltermouseConfig) -> None:
        self.sw_pure_mk.setChecked(bool(cfg.pure_mouse_keyboard))
        self._on_pure_mk_toggled()

    def _clear_macros(self) -> None:
        MacroCache().clear()
        self.macro_cnt_lbl.setText("Saved local macros: 0")

    def _on_save(self) -> None:
        self.settings_saved.emit()
        self.save_toast.setVisible(True)
        QtCore.QTimer.singleShot(2000, lambda: self.save_toast.setVisible(False))

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.setStyleSheet(build_qss(theme))
        self.cursor_preview.set_appearance(theme, self.cfg.cursor_style)
        for sw in (self.sw_accessibility, self.sw_auto_win, self.sw_high_acc, self.sw_live_video, self.sw_auto_tuck,
                   self.sw_speech_int, self.sw_pure_mk, self.sw_overlay_tools, self.sw_confirm_actions,
                   self.sw_dom, self.sw_macros,
                   self.sw_replace_cur, self.sw_overlay, self.sw_safety, self.sw_confirm):
            sw.set_theme(theme)
        for k, card in self._theme_cards.items():
            card.set_selected(k == theme.id)
        for k, card in self._cursor_cards.items():
            card.set_selected(k == self.cfg.cursor_style)
        for inp, eye in self._key_eye_buttons.values():
            hidden = inp.echoMode() == QtWidgets.QLineEdit.Password
            eye.setIcon(svg_icon("eye" if hidden else "eye_off", theme.text_muted, 14))
        self.btn_demo_cur.setIcon(svg_icon("play", theme.text_secondary, 13))

    def closeEvent(self, ev: QtGui.QCloseEvent) -> None:
        # Hide dialog without quitting Poltermouse!
        ev.ignore()
        self.hide()


# ---------------------------------------------------------------------------
# Thread-safe Worker Signal Bridge
# ---------------------------------------------------------------------------
class _UiBridge(QtCore.QObject):
    step_msg = QtCore.pyqtSignal(object)
    task_started = QtCore.pyqtSignal(str)
    task_done = QtCore.pyqtSignal(str, float, int, bool, bool)
    error_msg = QtCore.pyqtSignal(str)
    status_msg = QtCore.pyqtSignal(str, str)
    activity_msg = QtCore.pyqtSignal(str, str)
    live_caption = QtCore.pyqtSignal(str, str)
    voice_state = QtCore.pyqtSignal(bool)
    voice_connecting = QtCore.pyqtSignal(bool)
    bench_line = QtCore.pyqtSignal(str)
    bench_done = QtCore.pyqtSignal()
    confirm_req = QtCore.pyqtSignal(str, object, object)
    confirm_cancel = QtCore.pyqtSignal()
    end_session_req = QtCore.pyqtSignal()
    pause_state_req = QtCore.pyqtSignal(bool)
    privacy_notice = QtCore.pyqtSignal(str)


# ---------------------------------------------------------------------------
# Main Ambient Skydive Controller (No Chat Window!)
# ---------------------------------------------------------------------------
class SkydiveController(QtCore.QObject):
    """Orchestrates SkydiveDock, ProgressPill, TaskPopover, HudToast, LiveOrbWidget, Tray, Hotkeys & Engine."""

    def __init__(self, app: QtWidgets.QApplication):
        super().__init__()
        self._app = app
        self.cfg = PoltermouseConfig.load()
        self.cfg.theme = normalize_theme_id(self.cfg.theme)
        self.cfg.cursor_style = normalize_cursor_style(self.cfg.cursor_style)
        self.theme = get_theme(self.cfg.theme)

        self.engine: SkydiveEngine | None = None
        self.voice: GPTLiveSession | None = None
        self._demo_overlay: Overlay | None = None
        self._engine_lock = threading.Lock()
        self._restore_dock = False
        self._state_lock = threading.Lock()
        self._busy = False
        self._paused = False
        self._closing = False
        self._shutdown_done = False
        self._voice_connecting = False
        self._voice_connect_cancel = threading.Event()
        self._active_task = ""
        self._task_started_at = 0.0
        self._task_step = 0
        self._last_action = ""
        self._last_error = ""
        self._task_queue: list[str] = []
        self._paused_context: dict | None = None
        self._active_confirm: tuple[ApprovalDialog, threading.Event, list] | None = None
        self._muted = False
        self._engine_mode = "idle"
        self._engine_label = ""
        self._popover_open = False
        self._pending_notice = ""
        self._save_pos_timer = QtCore.QTimer(self)
        self._save_pos_timer.setSingleShot(True)
        self._save_pos_timer.timeout.connect(self._persist_dock_pos)

        self.bridge = _UiBridge()
        self.bridge.step_msg.connect(self._on_step)
        self.bridge.task_started.connect(self._on_task_started_ui)
        self.bridge.task_done.connect(self._on_task_done)
        self.bridge.error_msg.connect(self._on_error)
        self.bridge.status_msg.connect(self._on_status)
        self.bridge.activity_msg.connect(self._on_activity)
        self.bridge.live_caption.connect(self._on_live_caption)
        self.bridge.voice_state.connect(self._on_voice_ui)
        self.bridge.voice_connecting.connect(self._on_voice_connecting_ui)
        self.bridge.bench_line.connect(self._on_bench_line)
        self.bridge.bench_done.connect(self._on_bench_done)
        self.bridge.confirm_req.connect(self._handle_confirm_ui)
        self.bridge.confirm_cancel.connect(self._cancel_active_confirm_ui)
        self.bridge.end_session_req.connect(self._end_live_session)
        self.bridge.pause_state_req.connect(self._on_voice_pause_ui)
        self.bridge.privacy_notice.connect(self._on_privacy_notice)

        # 1. Floating Command Dock + Progress Pill + Popover + Ephemeral HUD Toast
        self.dock = SkydiveDock(self.theme)
        self.dock.input.set_history(self.cfg.command_history)
        self.dock.input.textEdited.connect(self._on_dock_typing)
        self.dock.place_default(self.cfg.dock_x, self.cfg.dock_y)
        self.dock.set_mode_badge(self.cfg.pure_mouse_keyboard)
        self.progress_pill = ProgressPill(self.theme)
        self.popover = TaskPopover(self.theme)
        self.toast = HudToast(self.theme)
        self.notice_toast = HudToast(self.theme)    # separate, so step and result messages cannot replace it

        self.dock.submit_command.connect(self._submit_command)
        self.dock.queue_command.connect(self._enqueue_command)
        self.dock.toggle_voice.connect(self._on_orb_clicked)
        self.dock.toggle_mute.connect(self._toggle_mute)
        self.dock.pause_toggled.connect(self._toggle_pause)
        self.dock.stop_requested.connect(self._stop_now)
        self.dock.end_session_requested.connect(self._end_live_session)
        self.dock.mode_clicked.connect(self._on_mode_badge_clicked)
        self.dock.toggle_popover.connect(self._toggle_popover)
        self.dock.clear_drawings.connect(self._clear_screen_drawings)
        self.dock.open_settings.connect(lambda: self.settings.open_tab(0))
        self.dock.hide_dock.connect(self._hide_dock)
        self.dock.quit_app.connect(self.quit)
        self.dock.position_changed.connect(self._on_dock_moved)
        self.toast.open_settings.connect(lambda: self.settings.open_tab(0))

        self.progress_pill.clicked.connect(self._toggle_popover)
        self.popover.pause_toggled.connect(self._toggle_pause)
        self.popover.stop_requested.connect(self._stop_now)
        self.popover.resume_checkpoint.connect(self._resume_checkpoint)
        self.popover.discard_checkpoint.connect(self._discard_checkpoint)
        self.popover.remove_queue_item.connect(self._remove_queued_task)
        self.popover.run_queue_item.connect(self._run_queued_now)
        self.popover.clear_queue.connect(self._clear_queue)
        self.popover.mode_clicked.connect(self._on_mode_badge_clicked)
        self.popover.close_requested.connect(self._close_popover)

        # 2. Top-Center Sculptural Live Orb
        self.live_orb = LiveOrbWidget(self.theme)
        self.live_orb.toggle_mute.connect(self._toggle_mute)
        self.live_orb.stop_task.connect(self._stop_now)
        self.live_orb.clear_drawings.connect(self._clear_screen_drawings)
        self.live_orb.open_studio.connect(self.show_dock)
        self.live_orb.open_settings.connect(lambda: self.settings.open_tab(1))
        self.live_orb.disconnect_live.connect(self._end_live_session)
        self.live_orb.quit_app.connect(self.quit)

        # 3. On-Demand Tabbed Preferences Sheet
        self.settings = SettingsDialog(self.cfg, self.theme)
        self.settings.settings_saved.connect(self._save_and_apply)
        self.settings.theme_changed.connect(lambda tid: self._apply_theme(tid, save=True))
        self.settings.cursor_changed.connect(self._select_cursor_style)
        self.settings.appearance_switched.connect(self._save_appearance_switches)
        self.settings.demo_cursor_requested.connect(self._demo_cursor_live)
        self.settings.run_bench_requested.connect(self._run_grid_benchmark)
        self.settings.quit_requested.connect(self.quit)

        # 4. System Tray Icon
        self._setup_tray()

        # 5. Global Hotkeys (Ctrl+Shift+Space & Alt+Shift+L)
        self.hotkeys = _GlobalHotkeyListener(self)
        self.hotkeys.summon_dock.connect(self._toggle_dock_visibility)
        self.hotkeys.toggle_live.connect(self._toggle_voice)
        self.hotkeys.status_changed.connect(self._on_hotkey_status)
        self.hotkeys.start()
        self._update_orb_tooltip()

        # 6. VU / Live state refresh timer
        self._vu_timer = QtCore.QTimer(self)
        self._vu_timer.timeout.connect(self._tick_vu)
        self._vu_timer.start(45)

        # Show ONLY the sleek Skydive Command Dock (NO chat window!)
        self.dock.show()
        self.dock.raise_()

        # Pre-warm engine socket + local OCR grounder in background right away
        QtCore.QTimer.singleShot(400, self._prewarm_engine)

    # ------------------------------------------------------------ Thread-Safe State Helpers
    def _is_busy(self) -> bool:
        with self._state_lock:
            return self._busy

    def _is_paused(self) -> bool:
        with self._state_lock:
            return self._paused

    def _is_closing(self) -> bool:
        with self._state_lock:
            return self._closing

    def _redact(self, text: str) -> str:
        return redact_secrets(text, self.cfg.configured_secrets())

    def _voice_mode_display(self) -> str:
        return "Local Free Voice" if self.cfg.effective_voice_mode() == "local_free" else self.cfg.voice_model

    def _update_orb_tooltip(self, hk_status: dict[str, bool] | None = None) -> None:
        self.dock.orb_btn.set_mode_info(
            self._voice_mode_display(),
            hk_status if hk_status is not None else self.hotkeys.registration_status,
        )

    def _on_hotkey_status(self, status: object) -> None:
        st = status if isinstance(status, dict) else {}
        self._update_orb_tooltip(st)
        dock_ok = bool(st.get("summon_dock"))
        live_ok = bool(st.get("toggle_live"))
        if hasattr(self, "tray"):
            if dock_ok and live_ok:
                self.tray.setToolTip("Poltermouse — Ctrl+Shift+Space (Dock) · Alt+Shift+L (Live)")
            else:
                self.tray.setToolTip("Poltermouse — Desktop Operator (global hotkey partially unavailable)")

    def _current_monitor_rect(self) -> tuple[int, int, int, int] | None:
        eng = self.engine
        if eng is None:
            return None
        fn = getattr(eng, "monitor_rect", None)
        if not callable(fn):
            return None
        try:
            rect = fn()
            if rect is not None and len(rect) == 4:
                return (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
        except Exception:
            pass
        return None

    def _engine_cancelled(self) -> bool:
        eng = self.engine
        if eng is None:
            return False
        flag = getattr(eng, "_cancel_flag", None)
        if flag is None:
            return False
        if callable(getattr(flag, "is_set", None)):
            return bool(flag.is_set())
        return bool(flag)

    def _refresh_checkpoint_from_engine(self) -> None:
        eng = self.engine
        if eng is None:
            return
        cp = getattr(eng, "last_checkpoint", None)
        formatted = _format_checkpoint(cp)
        with self._state_lock:
            if formatted is not None:
                self._paused_context = formatted
            elif self._paused_context is not None and self._paused_context.get("raw") is not None:
                self._paused_context = None

    def _show_toast(
        self,
        text: str,
        *,
        meta: str = "",
        dot_color: str = "",
        copyable: bool = False,
        show_key_btn: bool = False,
        auto_hide_ms: int = 0,
    ) -> None:
        extra_y = (self.progress_pill.height() + 4) if self.progress_pill.isVisible() else 0
        if self._popover_open and self.popover.isVisible():
            extra_y += self.popover.height() + 6
        self.toast.show_message(
            text,
            meta=meta,
            dot_color=dot_color,
            copyable=copyable,
            show_key_btn=show_key_btn,
            auto_hide_ms=auto_hide_ms,
            anchor=self.dock if self.dock.isVisible() else None,
            extra_offset_y=extra_y,
            extra_secrets=self.cfg.configured_secrets(),
        )

    def _reposition_floating_widgets(self) -> None:
        if self.progress_pill.isVisible():
            self.progress_pill.position_for(self.dock, self.live_orb)
        if self.popover.isVisible():
            self.popover.position_above(self.progress_pill, self.dock, self.live_orb)
        if self.toast.isVisible() and self.dock.isVisible():
            extra_y = (self.progress_pill.height() + 4) if self.progress_pill.isVisible() else 0
            if self.popover.isVisible():
                extra_y += self.popover.height() + 6
            self.toast.reposition_above(self.dock, extra_offset_y=extra_y)

    def _sync_progress_ui(self) -> None:
        with self._state_lock:
            busy = self._busy
            paused = self._paused
            active_task = self._active_task
            started_at = self._task_started_at
            step = self._task_step
            last_action = self._last_action
            last_error = self._last_error
            queue_items = list(self._task_queue)
            paused_ctx = dict(self._paused_context) if self._paused_context else None
            voice_conn = self._voice_connecting

        live_on = bool(self.voice and self.voice.connected)
        pure_mk = bool(self.cfg.pure_mouse_keyboard)
        dock_state = self.dock.dock_state

        should_show_pill = (
            busy
            or paused
            or paused_ctx is not None
            or len(queue_items) > 0
            or self._popover_open
        ) and (self.dock.isVisible() or self.live_orb.isVisible())

        if should_show_pill:
            if paused:
                summary = last_action or active_task or "Paused"
            elif busy:
                if last_action:
                    summary = f"Step {max(1, step)}: {last_action}"
                else:
                    summary = active_task or "Working..."
            elif paused_ctx:
                summary = f"Paused: {paused_ctx.get('task') or 'Resume available'}"
            elif queue_items:
                summary = f"Next: {queue_items[0]}"
            elif dock_state == "error" and last_error:
                summary = last_error
            else:
                summary = "Ready"
            self.progress_pill.update_state(
                state=dock_state,
                summary=self._redact(summary),
                pure_mk=pure_mk,
                has_paused=(paused or paused_ctx is not None),
                queue_count=len(queue_items),
                expanded=self._popover_open,
            )
            self.progress_pill.position_for(self.dock, self.live_orb)
            self.progress_pill.show()
            self.progress_pill.raise_()
        else:
            self.progress_pill.hide()

        if self._popover_open:
            elapsed = (time.monotonic() - started_at) if (busy and started_at > 0) else 0.0
            self.popover.update_data(
                dock_state=dock_state,
                pure_mk=pure_mk,
                active_task=active_task,
                step=step,
                elapsed_s=elapsed,
                last_action=last_action,
                paused_ctx=paused_ctx,
                queue_items=queue_items,
                extra_secrets=self.cfg.configured_secrets(),
            )
            self.popover.position_above(self.progress_pill, self.dock, self.live_orb)
            self.popover.show()
            self.popover.raise_()
        else:
            self.popover.hide()

        # Sync tray action states
        if hasattr(self, "_tray_pause_act"):
            self._tray_pause_act.setText("Resume Task" if paused else "Pause / Resume Task")
            self._tray_pause_act.setEnabled(busy or paused or paused_ctx is not None)
        if hasattr(self, "_tray_stop_act"):
            self._tray_stop_act.setEnabled(busy or paused)
        if hasattr(self, "_tray_end_act"):
            self._tray_end_act.setEnabled(live_on or voice_conn)
        if hasattr(self, "_tray_live_act"):
            if live_on:
                self._tray_live_act.setText("Unmute Mic" if self._muted else "Mute Mic")
            elif voice_conn:
                self._tray_live_act.setText("Cancel Voice Connect")
            else:
                self._tray_live_act.setText("Start Live Voice + Video")

        self._reposition_floating_widgets()

    def _toggle_popover(self) -> None:
        self._popover_open = not self._popover_open
        self._sync_progress_ui()

    def _close_popover(self) -> None:
        if self._popover_open:
            self._popover_open = False
            self._sync_progress_ui()

    def _on_mode_badge_clicked(self) -> None:
        if self._is_busy() or self._is_paused():
            self.settings.open_tab(3)
            return
        new_val = not bool(self.cfg.pure_mouse_keyboard)
        self.cfg.pure_mouse_keyboard = new_val
        self.cfg.save()
        self.dock.set_mode_badge(new_val)
        self.settings.refresh_mode_switches(self.cfg)
        if self.engine is not None:
            self.engine.close()
            self.engine = None
        label = "Pure Mouse & Keyboard mode ON" if new_val else "Full mode ON (DOM bridge & macros allowed)"
        self._show_toast(label, dot_color=self.theme.status_ok if new_val else self.theme.status_warn, auto_hide_ms=3000)
        self._sync_progress_ui()

    def _make_tray_icon(self) -> QtGui.QIcon:
        pm = QtGui.QPixmap(32, 32)
        pm.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor("#18181b"))
        p.drawRoundedRect(QtCore.QRectF(2, 2, 28, 28), 8, 8)
        path = QtGui.QPainterPath()
        path.moveTo(10.5, 8.0)
        path.lineTo(23.5, 16.5)
        path.quadTo(18.0, 17.0, 17.0, 18.2)
        path.quadTo(16.0, 19.4, 14.0, 24.0)
        path.closeSubpath()
        p.setBrush(QtGui.QColor("#f4f4f5"))
        p.drawPath(path)
        p.end()
        return QtGui.QIcon(pm)

    def _setup_tray(self) -> None:
        self.tray = QtWidgets.QSystemTrayIcon(self._make_tray_icon(), self)
        self.tray.setToolTip("Poltermouse — Ambient Desktop Operator (Ctrl+Shift+Space)")
        menu = QtWidgets.QMenu()
        menu.addAction("Show / Focus Command Bar", self.show_dock)
        self._tray_live_act = menu.addAction("Start Live Voice + Video", self._on_orb_clicked)
        self._tray_pause_act = menu.addAction("Pause / Resume Task", self._toggle_pause)
        self._tray_pause_act.setEnabled(False)
        self._tray_stop_act = menu.addAction("Stop Current Task", self._stop_now)
        self._tray_stop_act.setEnabled(False)
        self._tray_end_act = menu.addAction("End Live Session", self._end_live_session)
        self._tray_end_act.setEnabled(False)
        menu.addAction("Clear Screen Drawings", self._clear_screen_drawings)
        menu.addSeparator()
        menu.addAction("Task Queue && Progress...", self._toggle_popover)
        menu.addAction("Preferences...", lambda: self.settings.open_tab(0))
        menu.addSeparator()
        menu.addAction("Quit Poltermouse", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        if QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _on_tray_activated(self, reason) -> None:
        if reason in (QtWidgets.QSystemTrayIcon.Trigger, QtWidgets.QSystemTrayIcon.DoubleClick):
            self._toggle_dock_visibility()

    def _show_dock_inactive(self) -> None:
        handle = self.dock.windowHandle()
        if handle:
            handle.setFlag(QtCore.Qt.WindowDoesNotAcceptFocus, True)
        self.dock.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.dock.show()
        QtGui.QGuiApplication.sync()
        if handle:
            handle.setFlag(QtCore.Qt.WindowDoesNotAcceptFocus, False)
        self.dock.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, False)

    def show_dock(self) -> None:
        self.dock.show()
        self.dock.raise_()
        self.dock.activateWindow()
        self.dock.input.setFocus()
        self._sync_progress_ui()
        if self.engine is not None:
            self.engine.prewarm()  # a request usually follows

    def _on_dock_typing(self, text: str) -> None:
        # The first character of a request: the provider session is ready by the time Enter is pressed.
        if len(text) == 1 and self.engine is not None:
            self.engine.prewarm()

    def _hide_dock(self) -> None:
        self.toast.hide()
        self._popover_open = False
        self.popover.hide()
        self.dock.hide()
        self._sync_progress_ui()

    def _toggle_dock_visibility(self) -> None:
        if self.dock.isVisible() and self.dock.isActiveWindow():
            self._hide_dock()
        else:
            self.show_dock()

    def _on_dock_moved(self, x: int, y: int) -> None:
        self.cfg.dock_x = x
        self.cfg.dock_y = y
        self._reposition_floating_widgets()
        self._save_pos_timer.start(600)

    def _persist_dock_pos(self) -> None:
        self.cfg.save()

    def _prewarm_engine(self) -> None:
        def _work():
            try:
                self._ensure_engine(warmup=False).warmup()
            except Exception:
                pass
        threading.Thread(target=_work, name="engine-prewarm", daemon=True).start()

    # ------------------------------------------------------------ Appearance & Config
    def _apply_theme(self, theme_id: str, save: bool = True) -> None:
        tid = normalize_theme_id(theme_id)
        self.theme = get_theme(tid)
        self.cfg.theme = tid
        self.dock.apply_theme(self.theme)
        self.progress_pill.apply_theme(self.theme)
        self.popover.apply_theme(self.theme)
        self.toast.apply_theme(self.theme)
        self.notice_toast.apply_theme(self.theme)
        self.live_orb.set_theme(self.theme)
        self.settings.apply_theme(self.theme)
        if self.engine is not None:
            self.engine.apply_appearance(self.cfg.theme, self.cfg.cursor_style, self.cfg.replace_system_cursor)
        self._sync_progress_ui()
        if save:
            self.cfg.save()

    def _select_cursor_style(self, style: str) -> None:
        st = normalize_cursor_style(style)
        self.cfg.cursor_style = st
        self.cfg.save()
        self.settings.apply_theme(self.theme)
        if self.engine is not None:
            self.engine.apply_appearance(self.cfg.theme, self.cfg.cursor_style, self.cfg.replace_system_cursor)

    def _save_appearance_switches(self) -> None:
        c = self.settings.sync_into_config()
        c.save()
        self.dock.set_mode_badge(c.pure_mouse_keyboard)
        if self.engine is not None:
            self.engine.apply_appearance(c.theme, c.cursor_style, c.replace_system_cursor)

    def _save_and_apply(self) -> None:
        c = self.settings.sync_into_config()
        c.save()
        self.dock.set_mode_badge(c.pure_mouse_keyboard)
        self._update_orb_tooltip()
        restart_voice = bool(self.voice and (self.voice.connected or self.voice.reconnecting))
        if restart_voice:
            self._end_live_session()
        if self.engine is not None and not self._is_busy():
            self.engine.close()
            self.engine = None
        self._sync_progress_ui()
        if restart_voice:
            QtCore.QTimer.singleShot(450, self._toggle_voice)

    def _demo_cursor_live(self) -> None:
        if not supports_click_through():
            self._show_toast("Cursor preview requires X11 SHAPE 1.1 for click-through.", auto_hide_ms=3500)
            return
        if self.engine is not None and self.engine.overlay is not None:
            self.engine.apply_appearance(self.cfg.theme, self.cfg.cursor_style, self.cfg.replace_system_cursor)
            self.engine.overlay.demo_cursor(3.2)
            return
        self._cleanup_demo_overlay()
        self._demo_overlay = Overlay(
            theme_id=self.cfg.theme,
            cursor_style=self.cfg.cursor_style,
            replace_system_cursor=self.cfg.replace_system_cursor,
            monitor_rect=self._current_monitor_rect(),
        )
        QtCore.QTimer.singleShot(260, lambda: self._demo_overlay and self._demo_overlay.demo_cursor(3.2))
        QtCore.QTimer.singleShot(3800, self._cleanup_demo_overlay)

    def _cleanup_demo_overlay(self) -> None:
        if self._demo_overlay is not None:
            self._demo_overlay.close()
            self._demo_overlay = None

    # ------------------------------------------------------------ Engine Execution
    def _ensure_engine(self, warmup: bool = True) -> SkydiveEngine:
        with self._engine_lock:
            c = self.cfg
            key = c.resolve_api_key()
            gkey = c.resolve_gemini_key()
            dkey = c.resolve_deepseek_key()
            if c.provider == "gemini_api" and not gkey:
                raise RuntimeError("Missing Gemini API key. Open Preferences → Models & Keys.")
            if c.provider == "deepseek_api" and not dkey:
                raise RuntimeError("Missing DeepSeek API key. Open Preferences → Models & Keys.")
            if self.engine is not None and self.engine.provider != c.provider:
                self.engine.close()
                self.engine = None
            if self.engine is None:
                self._cleanup_demo_overlay()
                prim, rec = c.effective_models()
                eff_dom = False if c.pure_mouse_keyboard else c.use_dom_bridge
                eff_macros = False if c.pure_mouse_keyboard else c.use_macros
                eng_kwargs = dict(
                    key=(key if c.provider == "openai_api" else ""),
                    provider=c.provider,
                    gemini_key=gkey,
                    deepseek_key=dkey,
                    brain=c.brain_mode,
                    luna_model=prim,
                    terra_model=rec,
                    service_tier=c.service_tier,
                    reasoning_effort=c.reasoning_effort,
                    full_width=c.full_width,
                    window_width=c.window_width,
                    quality=c.jpeg_quality,
                    use_overlay=c.use_overlay,
                    use_safety=c.use_safety,
                    confirm_risky=bool(c.confirm_risky_actions and c.confirm_risky),
                    confirm_cb=self._confirm_risky_sync,
                    auto_focus_window=c.auto_focus_window,
                    use_accessibility=c.use_accessibility,
                    high_accuracy_mode=c.high_accuracy_mode,
                    theme_id=c.theme,
                    cursor_style=c.cursor_style,
                    replace_system_cursor=c.replace_system_cursor,
                    token_budget=c.token_budget,
                    monitor=c.monitor_index,
                    pure_mouse_keyboard=c.pure_mouse_keyboard,
                    enable_overlay_tools=c.enable_overlay_tools,
                    use_dom_bridge=eff_dom,
                    use_macros=eff_macros,
                    on_step=lambda s: self.bridge.step_msg.emit(s),
                    on_activity=lambda mode, label: self.bridge.activity_msg.emit(mode, label),
                    on_notice=lambda text: self.bridge.privacy_notice.emit(text),
                )
                self.engine = SkydiveEngine(**_supported_kwargs(SkydiveEngine.__init__, eng_kwargs))
                if self.engine.overlay and self.live_orb.isVisible():
                    self.engine.overlay.set_hud_visible(False)
                if warmup:
                    self.engine.warmup()
            return self.engine

    def _confirm_risky_sync(self, reason: str) -> bool:
        if self._is_closing() or self._engine_cancelled():
            return False
        safe_reason = self._redact(reason)
        ev = threading.Event()
        res = [False]
        self.bridge.confirm_req.emit(safe_reason, ev, res)
        deadline = time.monotonic() + 60.0
        while not ev.wait(0.1):
            if self._is_closing() or self._engine_cancelled() or time.monotonic() >= deadline:
                self.bridge.confirm_cancel.emit()
                return False
        return bool(res[0])

    def _cancel_active_confirm_ui(self) -> None:
        active = self._active_confirm
        if active is None:
            return
        dlg, ev, res = active
        self._active_confirm = None
        try:
            res[0] = False
        except Exception:
            pass
        try:
            dlg.reject()
            dlg.close()
        except Exception:
            pass
        ev.set()

    def _handle_confirm_ui(self, reason: str, ev: threading.Event, res: list) -> None:
        opened = False
        try:
            if self._is_closing() or self._engine_cancelled():
                res[0] = False
                return
            self._cancel_active_confirm_ui()
            parent = self.dock if self.dock.isVisible() else None
            dlg = ApprovalDialog(
                reason,
                self.theme,
                extra_secrets=self.cfg.configured_secrets(),
                parent=parent,
            )
            self._active_confirm = (dlg, ev, res)

            def _on_finished(result: int) -> None:
                if self._active_confirm is not None and self._active_confirm[0] is dlg:
                    self._active_confirm = None
                res[0] = result == QtWidgets.QDialog.Accepted
                ev.set()
                dlg.deleteLater()

            dlg.finished.connect(_on_finished)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            dlg.btn_deny.setFocus()
            opened = True
        except Exception:
            res[0] = False
        finally:
            if not opened:
                ev.set()

    def _run_desktop_task_sync(self, task: str) -> str:
        with self._state_lock:
            self._busy = True
            self._paused = False
            self._active_task = task
            self._task_started_at = time.monotonic()
            self._task_step = 0
            self._last_action = ""
        self.bridge.task_started.emit(task)
        try:
            eng = self._ensure_engine(warmup=False)
            eng.reset_safety()
            rep = eng.run_task(task, max_steps=self.cfg.max_steps)
            toks = rep.total_in_tokens + rep.total_out_tokens
            self.bridge.task_done.emit(rep.summary, rep.total_s, toks, rep.aborted, rep.completed)
            return rep.summary
        except Exception as e:
            self.bridge.task_done.emit("", 0.0, 0, True, False)
            self.bridge.error_msg.emit(str(e))
            return f"Error: {self._redact(str(e))}"
        finally:
            with self._state_lock:
                self._busy = False
                self._paused = False

    def _save_history_if_safe(self, txt: str) -> None:
        if not contains_secret_or_sensitive_input(txt):
            self.cfg.command_history = self.dock.input.push_history(txt)
            self.cfg.save()

    def _submit_command(self, text: str) -> None:
        txt = (text or "").strip()
        if not txt:
            return
        self._save_history_if_safe(txt)
        if (plan_command(txt) and not self._is_busy() and self.voice and self.voice.connected
                and not getattr(self.voice, "is_task_active", False)):
            self._launch_task(txt)
            return
        if self.voice and self.voice.connected:
            self.voice.send_text(txt)
            self._show_toast(f"Sent to Live: {txt}", dot_color=self.theme.status_ok, auto_hide_ms=3500)
            return
        if self._is_busy():
            if self.engine is not None:
                self.engine.steer(txt)
                self._show_toast(f"Steering: {txt}", dot_color=self.theme.status_warn)
                return
            return
        self._launch_task(txt)

    def _launch_task(self, txt: str) -> None:
        with self._state_lock:
            self._busy = True
            self._paused = False
            self._active_task = txt
            self._task_started_at = time.monotonic()
            self._task_step = 0
            self._last_action = ""
            self._last_error = ""
        # Return keyboard focus to the previous application before issuing native input.
        fast = plan_command(txt)
        if fast:
            self.toast.hide()
        if fast and self.dock.isVisible():
            self._restore_dock = True
            self.dock.hide()
            QtGui.QGuiApplication.sync()
        self.dock.set_dock_state("working", txt[:60])
        if not fast:
            self._show_toast(txt, meta="Starting...", dot_color=self.theme.status_warn)
        self._sync_progress_ui()
        threading.Thread(target=self._run_desktop_task_sync, args=(txt,), daemon=True).start()

    def _enqueue_command(self, text: str) -> None:
        txt = (text or "").strip()
        if not txt:
            return
        self._save_history_if_safe(txt)
        if not self._is_busy() and not self._is_paused():
            self._launch_task(txt)
            return
        with self._state_lock:
            self._task_queue.append(txt)
            pos = len(self._task_queue)
        self._show_toast(f"Queued (#{pos}): {txt}", dot_color=self.theme.status_ok, auto_hide_ms=3000)
        self._sync_progress_ui()

    def _remove_queued_task(self, idx: int) -> None:
        with self._state_lock:
            if 0 <= idx < len(self._task_queue):
                self._task_queue.pop(idx)
        self._sync_progress_ui()

    def _run_queued_now(self, idx: int) -> None:
        if self._is_busy():
            return
        with self._state_lock:
            if not (0 <= idx < len(self._task_queue)):
                return
            cmd = self._task_queue.pop(idx)
        self._launch_task(cmd)

    def _clear_queue(self) -> None:
        with self._state_lock:
            self._task_queue.clear()
        self._sync_progress_ui()

    def _on_privacy_notice(self, text: str) -> None:
        self._pending_notice = text
        self._flush_notice()

    def _flush_notice(self) -> None:
        """Show a held-back warning while no task is running, so it never covers what a task works on."""
        if not self._pending_notice or self._is_busy() or self._is_closing():
            return
        text, self._pending_notice = self._pending_notice, ""
        above = self.toast.height() if self.toast.isVisible() else 60     # leave the usual toast its place
        if self.progress_pill.isVisible():
            above += self.progress_pill.height() + 4
        self.notice_toast.show_message(
            text,
            dot_color=self.theme.status_warn,
            auto_hide_ms=30000,
            anchor=self.dock if self.dock.isVisible() else None,
            extra_offset_y=above + 6,
        )

    def _on_task_started_ui(self, task: str) -> None:
        if self.notice_toast.isVisible():   # not yet read or dismissed: show it again afterwards
            self._pending_notice = self.notice_toast.msg_lbl.text()
            self.notice_toast.hide()
        self.dock.set_dock_state("working", task[:60])
        self._sync_progress_ui()

    def _on_step(self, s: StepLog) -> None:
        acts = " → ".join(s.actions)
        with self._state_lock:
            self._task_step = s.step + 1
            self._last_action = acts[:140]
        meta = f"step {s.step + 1} · {s.total_ms:.0f} ms · {s.model} · {s.view}"
        self._show_toast(acts[:140], meta=meta, dot_color=self.theme.status_ok)
        self._sync_progress_ui()

    def _on_task_done(self, summary: str, total_s: float, tokens: int, aborted: bool, completed: bool) -> None:
        with self._state_lock:
            self._busy = False
            self._paused = False
            self._active_task = ""
            self._task_started_at = 0.0
        self._refresh_checkpoint_from_engine()
        if self._restore_dock and not self._is_closing():
            self._restore_dock = False
            self._show_dock_inactive()

        live_on = bool(self.voice and self.voice.connected)
        if live_on:
            self.dock.set_dock_state("muted" if self._muted else "listening")
        else:
            self.dock.set_dock_state("idle")

        if summary:
            col = self.theme.status_err if aborted else (self.theme.status_ok if completed else self.theme.status_warn)
            tok_part = f" · {tokens:,} tok" if tokens else " · local"
            meta = f"{'Stopped' if aborted else ('Done' if completed else 'Incomplete')} in {total_s:.2f}s{tok_part}"
            self._show_toast(summary, meta=meta, dot_color=col, copyable=True, auto_hide_ms=14000)

        # Auto-run next queued task only after a non-aborted completion
        next_cmd = None
        if not aborted and not self._is_closing():
            with self._state_lock:
                if self._task_queue and not self._paused:
                    next_cmd = self._task_queue.pop(0)
        self._sync_progress_ui()
        if next_cmd:
            QtCore.QTimer.singleShot(250, lambda c=next_cmd: (not self._is_busy() and not self._is_closing()) and self._launch_task(c))
        else:
            self._flush_notice()

    def _on_error(self, err: str) -> None:
        safe_err = self._redact(err)
        with self._state_lock:
            self._last_error = safe_err
            self._busy = False
            self._paused = False
        self.dock.set_dock_state("error", safe_err[:80])
        if self.live_orb.isVisible():
            self.live_orb.set_state("error", "Error")
        need_key = "api key" in safe_err.lower()
        self._show_toast(safe_err, dot_color=self.theme.status_err, show_key_btn=need_key, auto_hide_ms=12000)
        self._sync_progress_ui()

    def _on_status(self, text: str, color: str) -> None:
        if self.dock.isVisible() and not self._is_busy():
            self._show_toast(text, dot_color=color, auto_hide_ms=4000)

    def _on_live_caption(self, speaker: str, text: str) -> None:
        # Replies are not spoken by default, so answers and errors are shown even while the dock is tucked.
        if not self.dock.isVisible() and speaker not in ("Poltermouse", "Error"):
            return
        safe_text = self._redact(text)
        if speaker == "Error":
            self._on_error(safe_text)
        elif speaker == "Tool":
            self._show_toast(safe_text, meta="live-video", dot_color=self.theme.status_ok, auto_hide_ms=5000)
        elif speaker == "Poltermouse":
            self._show_toast(safe_text, dot_color=self.theme.status_ok, copyable=True, auto_hide_ms=8000)

    def _on_activity(self, mode: str, label: str) -> None:
        self._engine_mode = mode
        self._engine_label = label
        if mode in ("thinking", "acting", "working"):
            self.dock.set_dock_state(mode, label)
        elif mode == "paused":
            with self._state_lock:
                self._paused = True
            self.dock.set_dock_state("paused", label)
        elif mode == "error":
            self.dock.set_dock_state("error", label)
        elif mode == "idle":
            with self._state_lock:
                self._paused = False
            if self.voice and self.voice.connected:
                self.dock.set_dock_state("muted" if self._muted else "listening")
            elif not self._is_busy():
                self.dock.set_dock_state("idle")
        if self.live_orb.isVisible():
            if mode in ("thinking", "acting", "working", "paused", "error"):
                self.live_orb.set_state(mode, label)
            elif mode == "idle":
                if self._muted:
                    self.live_orb.set_state("muted", "Muted")
                elif self.voice and self.voice.connected:
                    self.live_orb.set_state("listening", "Listening")
        self._sync_progress_ui()

    # ------------------------------------------------------------ Pause / Resume & Checkpoint
    def _toggle_pause(self) -> None:
        eng = self.engine
        if self._is_paused():
            if eng is not None and callable(getattr(eng, "resume_task", None)):
                eng.resume_task()
                with self._state_lock:
                    self._paused = False
                self.dock.set_dock_state("working", "Resumed")
                if self.live_orb.isVisible():
                    self.live_orb.set_state("working", "Working")
                self._show_toast("Task resumed", dot_color=self.theme.status_ok, auto_hide_ms=2500)
                self._sync_progress_ui()
                return
            if self._paused_context is not None:
                self._resume_checkpoint()
                return
            self._show_toast("Engine does not expose resume_task() yet", dot_color=self.theme.status_warn, auto_hide_ms=3000)
            return

        if not self._is_busy():
            if self._paused_context is not None:
                self._resume_checkpoint()
            return

        if eng is not None and callable(getattr(eng, "pause_task", None)):
            eng.pause_task()
            self._refresh_checkpoint_from_engine()
            with self._state_lock:
                self._paused = True
                if self._paused_context is None:
                    self._paused_context = {
                        "task": self._active_task,
                        "step": self._task_step,
                        "window": "",
                        "last_action": self._last_action,
                        "raw": None,
                    }
            self.dock.set_dock_state("paused", "Paused by user")
            if self.live_orb.isVisible():
                self.live_orb.set_state("paused", "Paused")
            self._show_toast("Task paused — click Resume to continue", dot_color=self.theme.status_warn, auto_hide_ms=3500)
            self._sync_progress_ui()
        else:
            self._show_toast("Indefinite pause requires engine.pause_task()", dot_color=self.theme.status_warn, auto_hide_ms=3500)

    def _resume_checkpoint(self) -> None:
        with self._state_lock:
            ctx = dict(self._paused_context) if self._paused_context else None
        if not ctx:
            return
        if self._is_busy() and self._is_paused():
            self._toggle_pause()
            return
        if self._is_busy():
            return

        def _worker():
            try:
                eng = self._ensure_engine()
                resume_fn = getattr(eng, "resume_from_checkpoint", None)
                if not callable(resume_fn):
                    self.bridge.error_msg.emit("Engine does not expose resume_from_checkpoint() yet.")
                    return
                with self._state_lock:
                    self._busy = True
                    self._paused = False
                    self._active_task = ctx.get("task") or "Resumed task"
                    self._task_started_at = time.monotonic()
                    self._paused_context = None
                self.bridge.task_started.emit(self._active_task)
                rep = resume_fn(ctx.get("raw") if ctx.get("raw") is not None else ctx)
                if rep is not None:
                    toks = getattr(rep, "total_in_tokens", 0) + getattr(rep, "total_out_tokens", 0)
                    self.bridge.task_done.emit(
                        getattr(rep, "summary", ""),
                        getattr(rep, "total_s", 0.0),
                        toks,
                        bool(getattr(rep, "aborted", False)),
                        bool(getattr(rep, "completed", False)),
                    )
                else:
                    self.bridge.task_done.emit("Resumed task finished.", 0.0, 0, False, True)
            except Exception as e:
                self.bridge.task_done.emit("", 0.0, 0, True, False)
                self.bridge.error_msg.emit(str(e))
            finally:
                with self._state_lock:
                    self._busy = False
                    self._paused = False

        threading.Thread(target=_worker, daemon=True).start()

    def _discard_checkpoint(self) -> None:
        with self._state_lock:
            self._paused_context = None
        eng = self.engine
        if eng is not None:
            clr = getattr(eng, "clear_checkpoint", None)
            if callable(clr):
                try:
                    clr()
                except Exception:
                    pass
            elif hasattr(eng, "last_checkpoint"):
                try:
                    eng.last_checkpoint = None
                except Exception:
                    pass
        self._sync_progress_ui()

    # ------------------------------------------------------------ Voice Orb & Live Session
    def _on_orb_clicked(self) -> None:
        """Start voice, cancel in-flight connect, or toggle mute if already connected."""
        if self._voice_connecting:
            self._end_live_session()
            return
        if self.voice is not None and self.voice.connected:
            self._toggle_mute()
            return
        self._toggle_voice()

    def _on_voice_pause_ui(self, paused: bool) -> None:
        with self._state_lock:
            self._paused = bool(paused)
            if paused:
                self._paused_context = self._snapshot_pause_context()
        self.dock.set_paused(bool(paused))
        if self.live_orb.isVisible():
            self.live_orb.set_state("paused" if paused else "working", "Paused" if paused else "Working")
        self._sync_progress_ui()

    def _end_live_session(self) -> None:
        """Disconnect live voice & capture cleanly without blocking the GUI thread or quitting Poltermouse."""
        self._voice_connect_cancel.set()
        with self._state_lock:
            self._voice_connecting = False
        v = self.voice
        self.voice = None
        if self.engine is not None:
            try:
                self.engine.set_live_frame_push(None)
            except Exception:
                pass
        self._on_voice_ui(False)
        if v is not None:
            def _stop_voice_bg(sess=v):
                try:
                    sess.stop()
                except Exception:
                    pass
            threading.Thread(target=_stop_voice_bg, name="poltermouse-voice-stop", daemon=True).start()
            self._show_toast("Live session ended", dot_color=self.theme.text_muted, auto_hide_ms=2500)

    def _on_voice_connecting_ui(self, connecting: bool) -> None:
        with self._state_lock:
            self._voice_connecting = bool(connecting)
        self.dock.set_voice(bool(self.voice and self.voice.connected), self._muted, connecting=bool(connecting))
        self._sync_progress_ui()

    def _toggle_voice(self) -> None:
        if self._voice_connecting or (self.voice is not None and (self.voice.connected or self.voice.reconnecting)):
            self._end_live_session()
            return

        c = self.cfg
        vmode = c.effective_voice_mode()
        self._voice_connect_cancel.clear()
        with self._state_lock:
            self._voice_connecting = True
        self.dock.set_voice(False, False, connecting=True)

        # ---- Zero-API-credit Local Voice Mode (offline faster-whisper + Codex/Claude/Gemini subscription!) ----
        if vmode == "local_free":
            self.dock.set_dock_state("connecting", "Loading local mic")
            self.live_orb.set_state("connecting", "Loading Mic")
            self.live_orb.show_orb(monitor_rect=self._current_monitor_rect())
            if self.dock.isVisible():
                self._show_toast(
                    f"Starting Local Free Voice ({c.whisper_model} + {c.provider} · $0 API)...",
                    dot_color=self.theme.status_warn,
                )
            if self.engine and self.engine.overlay:
                self.engine.overlay.set_hud_visible(False)

            def local_worker():
                try:
                    eng = self._ensure_engine(warmup=False)
                    if self._voice_connect_cancel.is_set() or self._is_closing():
                        self.bridge.voice_connecting.emit(False)
                        self.bridge.voice_state.emit(False)
                        return
                    if not c.pure_mouse_keyboard:
                        threading.Thread(target=eng.grounder.warmup, daemon=True).start()
                    if eng.overlay:
                        eng.overlay.set_hud_visible(False)

                    def _lv_pause():
                        if callable(getattr(eng, "pause_task", None)):
                            eng.pause_task("Paused by voice")
                        self.bridge.pause_state_req.emit(True)
                        return "Paused."

                    def _lv_resume():
                        if callable(getattr(eng, "resume_task", None)):
                            eng.resume_task()
                        self.bridge.pause_state_req.emit(False)
                        return "Resumed."

                    lv_kwargs = dict(
                        whisper_model=c.whisper_model,
                        input_device=c.audio_input_device,
                        provider_label=c.provider,
                        speak_replies=c.speak_replies,
                        on_run_task=self._run_desktop_task_sync,
                        on_early_transcript=lambda text: eng.prepare_command(text, warm_cli=True),
                        on_steer_task=lambda instr: (eng.steer(instr), f"Steering: {instr}")[1],
                        on_pause_task=_lv_pause,
                        on_resume_task=_lv_resume,
                        on_stop_task=lambda: (eng.abort("Stopped by voice"), "Stopped.")[1],
                        on_end_session=lambda: self.bridge.end_session_req.emit(),
                        on_clear_drawings=eng.clear_screen_drawings,
                        on_status=lambda m: self.bridge.status_msg.emit(m, self.theme.status_ok),
                        on_transcript=lambda sp, tx: self.bridge.live_caption.emit(sp, tx),
                        on_error=lambda err: self.bridge.error_msg.emit(err),
                        on_disconnected=lambda _why: self.bridge.voice_state.emit(False),
                        is_task_busy=self._is_busy,
                    )
                    lv = LocalVoiceSession(**_supported_kwargs(LocalVoiceSession.__init__, lv_kwargs))
                    self.voice = lv
                    lv.start()
                    deadline = time.perf_counter() + 25.0
                    while not lv.connected and time.perf_counter() < deadline:
                        if lv._stop_evt.is_set() or self._voice_connect_cancel.is_set() or self._is_closing():
                            break
                        time.sleep(0.08)
                    if self._voice_connect_cancel.is_set() or self._is_closing():
                        lv.stop()
                        if self.voice is lv:
                            self.voice = None
                        self.bridge.voice_connecting.emit(False)
                        self.bridge.voice_state.emit(False)
                        return
                    if lv.connected:
                        self.bridge.voice_connecting.emit(False)
                        self.bridge.voice_state.emit(True)
                    else:
                        lv.stop()
                        if self.voice is lv:
                            self.voice = None
                        self.bridge.voice_connecting.emit(False)
                        self.bridge.voice_state.emit(False)
                except Exception as e:
                    self.voice = None
                    self.bridge.voice_connecting.emit(False)
                    self.bridge.voice_state.emit(False)
                    if not self._voice_connect_cancel.is_set():
                        self.bridge.error_msg.emit(f"Local Voice error: {e}")

            threading.Thread(target=local_worker, daemon=True).start()
            return

        # ---- OpenAI GPT-Live 1.2 WebRTC (Paid OpenAI API credits) ----
        key = c.resolve_api_key()
        if not key:
            with self._state_lock:
                self._voice_connecting = False
            self.dock.set_voice(False, False, connecting=False)
            self.show_dock()
            self._on_error("OpenAI API key required for GPT-Live 1.2 (or switch Voice mode to Local Free for $0 API).")
            self.settings.open_tab(1)
            return

        self.dock.set_dock_state("connecting", f"Connecting {c.voice_model}")
        self.live_orb.set_state("connecting", "Connecting")
        self.live_orb.show_orb(monitor_rect=self._current_monitor_rect())
        if self.dock.isVisible():
            self._show_toast(f"Connecting {c.voice_model} (WebRTC live video)...", dot_color=self.theme.status_warn)
        if self.engine and self.engine.overlay:
            self.engine.overlay.set_hud_visible(False)

        def worker():
            try:
                need_ws_warmup = not (c.voice_model.startswith("gpt-live-1.2") and c.live_screen_video)
                eng = self._ensure_engine(warmup=need_ws_warmup)
                if self._voice_connect_cancel.is_set() or self._is_closing():
                    self.bridge.voice_connecting.emit(False)
                    self.bridge.voice_state.emit(False)
                    return
                if not c.pure_mouse_keyboard:
                    threading.Thread(target=eng.grounder.warmup, daemon=True).start()
                if eng.overlay:
                    eng.overlay.set_hud_visible(False)

                def _early_prep(_partial: str) -> None:
                    try:
                        eng.prepare_command(_partial)
                        eng.feed.grab_now(timeout=0.08)
                        if not c.pure_mouse_keyboard and eng.dom and eng.dom.connected:
                            eng.dom.snapshot(max_elements=40, max_text=800)
                    except Exception:
                        pass

                eff_dom = False if c.pure_mouse_keyboard else c.use_dom_bridge
                eff_macros = False if c.pure_mouse_keyboard else c.use_macros
                v_kwargs = dict(
                    api_key=key,
                    voice_model=c.voice_model,
                    backend_model=c.voice_backend_model,
                    voice_name=c.voice_name,
                    speech_eagerness=c.speech_eagerness,
                    live_screen_video=c.live_screen_video,
                    input_device=c.audio_input_device,
                    get_screen_frame=lambda: eng.get_live_video_frame(1024),
                    on_direct_tool=eng.exec_live_video_tool,
                    on_live_task=eng.live_task_state,
                    max_live_steps=c.max_steps,
                    standby_s=c.standby_s,
                    live_minutes=c.live_minutes,
                    pure_mouse_keyboard=c.pure_mouse_keyboard,
                    enable_overlay_tools=c.enable_overlay_tools,
                    use_dom_bridge=eff_dom,
                    use_macros=eff_macros,
                    on_video_state=eng.set_live_video_streaming,
                    on_run_task=self._run_desktop_task_sync,
                    on_draw_screen=eng.draw_on_screen,
                    on_clear_drawings=eng.clear_screen_drawings,
                    on_steer_task=lambda instr: (eng.steer(instr), f"Steering active task: {instr}")[1],
                    on_resume_task=lambda: (eng.resume_after_speech(), "Resumed desktop task.")[1],
                    on_stop_task=lambda: (eng.abort("Stopped by voice"), "Stopped.")[1],
                    on_end_session=lambda: self.bridge.end_session_req.emit(),
                    on_speech_interrupt=lambda: eng.pause_for_speech("Listening (paused)"),
                    on_describe=eng.describe_screen,
                    on_status=lambda m: self.bridge.status_msg.emit(m, self.theme.status_ok),
                    on_transcript=lambda sp, tx: self.bridge.live_caption.emit(sp, tx),
                    on_early_transcript=_early_prep,
                    on_error=lambda err: self.bridge.error_msg.emit(err),
                    on_disconnected=lambda _why: self.bridge.voice_state.emit(False),
                    speech_interrupt_enabled=c.speech_interrupt,
                    enable_speaker=c.speak_replies,
                )
                v = GPTLiveSession(**_supported_kwargs(GPTLiveSession.__init__, v_kwargs))
                eng.set_live_frame_push(v.push_video_frame)
                if v.start(wait_timeout=10.0) and not self._voice_connect_cancel.is_set() and not self._is_closing():
                    self.voice = v
                    self.bridge.voice_connecting.emit(False)
                    self.bridge.voice_state.emit(True)
                else:
                    eng.set_live_frame_push(None)
                    v.stop()
                    self.bridge.voice_connecting.emit(False)
                    self.bridge.voice_state.emit(False)
                    if not self._voice_connect_cancel.is_set():
                        self.bridge.error_msg.emit("GPT-Live connection timed out.")
            except Exception as e:
                self.bridge.voice_connecting.emit(False)
                self.bridge.voice_state.emit(False)
                if not self._voice_connect_cancel.is_set():
                    self.bridge.error_msg.emit(f"GPT-Live error: {e}")

        threading.Thread(target=worker, daemon=True).start()

    def _on_voice_ui(self, connected: bool) -> None:
        with self._state_lock:
            self._voice_connecting = False
        self.dock.set_voice(connected, self._muted if connected else False, connecting=False)
        if connected:
            if not self._is_busy():
                self.dock.set_dock_state("listening")
            self.live_orb.set_state("listening", "Listening")
            self.live_orb.show_orb(monitor_rect=self._current_monitor_rect())
            if self.cfg.auto_tuck_dock_on_live:
                self._hide_dock()
            elif self.dock.isActiveWindow():
                self.dock.hide()
                self._show_dock_inactive()
            if self.engine and self.engine.overlay:
                self.engine.overlay.set_hud_visible(False)
        else:
            self._muted = False
            if not self._is_busy():
                self.dock.set_dock_state("idle")
            self.live_orb.hide()
            if self.engine and self.engine.overlay:
                self.engine.overlay.set_hud_visible(True)
        self._sync_progress_ui()

    def _toggle_mute(self) -> None:
        if not self.voice:
            return
        self._muted = not self._muted
        self.voice.set_muted(self._muted)
        self.dock.set_voice(True, self._muted)
        if self._engine_mode == "idle":
            st = "muted" if self._muted else "listening"
            self.dock.orb_btn.set_state(st)
            if self.live_orb.isVisible():
                self.live_orb.set_state(st, "Muted" if self._muted else "Listening")
        self._sync_progress_ui()

    def _clear_screen_drawings(self) -> None:
        if self.engine is not None:
            self.engine.clear_screen_drawings()
            if self.dock.isVisible():
                self._show_toast("Cleared screen drawings", dot_color=self.theme.status_ok, auto_hide_ms=2000)

    def _stop_now(self) -> None:
        """Stop current desktop task WITHOUT disconnecting the live voice session."""
        self._cancel_active_confirm_ui()
        if self.voice and self.voice.connected:
            self.voice.stop_actions()
        elif self.engine:
            self.engine.abort("Stopped")
        with self._state_lock:
            self._busy = False
            self._paused = False
        live_on = bool(self.voice and self.voice.connected)
        if live_on:
            self.dock.set_dock_state("muted" if self._muted else "listening")
        else:
            self.dock.set_dock_state("idle")
        if self.live_orb.isVisible():
            self.live_orb.set_state("stopped", "Stopped")
            QtCore.QTimer.singleShot(
                900,
                lambda: self.live_orb.isVisible()
                and self._engine_mode == "idle"
                and self.live_orb.set_state("muted" if self._muted else "listening"),
            )
        self._sync_progress_ui()

    def _tick_vu(self) -> None:
        conn = bool(self.voice and self.voice.connected)
        reconn = bool(self.voice and self.voice.reconnecting)
        mic = self.voice.mic_level if (conn and not reconn and not self._muted) else 0.0
        spk = self.voice.speaker_level if (conn and not reconn) else 0.0
        if conn:
            label = self.voice.usage_label
            if self.dock.usage_lbl.text() != label:
                self.dock.usage_lbl.setText(label)
                if isinstance(self.voice, LocalVoiceSession):
                    self.dock.usage_lbl.setToolTip(
                        f"Local offline Whisper ({self.voice.whisper_model_name}) + {self.cfg.provider} · $0 OpenAI API credits"
                    )
                else:
                    self.dock.usage_lbl.setToolTip(
                        f"Backend: {self.voice.backend_input:,} in ({self.voice.backend_cached:,} cached) · "
                        f"{self.voice.backend_output:,} out"
                    )
            if self._engine_mode == "idle":
                if reconn:
                    self.dock.orb_btn.set_state("connecting")
                elif self.voice.is_speaking:
                    self.dock.orb_btn.set_state("speaking", spk)
                elif self._muted:
                    self.dock.orb_btn.set_state("muted")
                else:
                    self.dock.orb_btn.set_state("listening", mic)

        if self.live_orb.isVisible():
            self.live_orb.set_levels(mic, spk)
            if reconn and self._engine_mode == "idle":
                if self.live_orb._state != "connecting":
                    self.live_orb.set_state("connecting", "Reconnecting")
            elif conn and self._engine_mode == "idle":
                if self.voice and self.voice.is_speaking:
                    if self.live_orb._state != "speaking":
                        self.live_orb.set_state("speaking", "Speaking")
                elif self._muted:
                    if self.live_orb._state != "muted":
                        self.live_orb.set_state("muted", "Muted")
                else:
                    if self.live_orb._state not in ("listening", "stopped"):
                        self.live_orb.set_state("listening", "Listening")

        if self._popover_open and self._is_busy():
            self._sync_progress_ui()

    # ------------------------------------------------------------ Benchmarks
    def _run_grid_benchmark(self, sel: str, secs: int) -> None:
        c = self.settings.sync_into_config()
        prov = "oracle" if sel.startswith("oracle") else ("terra" if "terra" in sel else "luna")
        mod = "local" if prov == "oracle" else sel
        key = c.resolve_api_key()
        if prov != "oracle" and not key:
            QtWidgets.QMessageBox.warning(self.settings, "API Key Required", "Set your OpenAI API key in Models & Keys first.")
            return
        self.settings.btn_grid.setEnabled(False)
        self.settings.btn_grid.setText("Running...")
        self.settings.bench_out.appendPlainText(f"\nRunning 16×16 Grid Test ({mod}, {secs}s, tier={c.service_tier})...")

        def worker():
            try:
                res = run_grid_test(
                    prov, mod, secs, seed=42, api_key=key, img_size=512, tier=c.service_tier,
                    on_progress=lambda st, h, m, rt: self.bridge.bench_line.emit(
                        f"  click #{st:3d}  hits={h:3d}  miss={m:2d}  reaction={rt:5.0f} ms"
                    ) if st % 4 == 0 or st <= 2 else None,
                )
                self.bridge.bench_line.emit(
                    f"Result · {res['label']}: {res['clicks_per_min']} /min | "
                    f"{res['avg_reaction_ms']} ms avg (best {res['min_reaction_ms']} ms) | {res['accuracy_pct']}% acc"
                )
            except Exception as e:
                self.bridge.bench_line.emit(f"Error: {e}")
            finally:
                self.bridge.bench_done.emit()

        threading.Thread(target=worker, daemon=True).start()

    def _on_bench_line(self, line: str) -> None:
        self.settings.bench_out.appendPlainText(self._redact(line))

    def _on_bench_done(self) -> None:
        self.settings.btn_grid.setEnabled(True)
        self.settings.btn_grid.setText("Run 16×16 Test")

    # ------------------------------------------------------------ Clean GUI-Thread Shutdown
    def _shutdown_once(self) -> None:
        with self._state_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
            self._closing = True
        self._voice_connect_cancel.set()

        # 1. GUI-thread timers, dialogs, overlays, and windows
        try:
            self._vu_timer.stop()
        except Exception:
            pass
        try:
            if self._save_pos_timer.isActive():
                self._save_pos_timer.stop()
                self._persist_dock_pos()
        except Exception:
            pass
        try:
            self._cancel_active_confirm_ui()
        except Exception:
            pass
        try:
            self.hotkeys.stop()
        except Exception:
            pass
        try:
            self._cleanup_demo_overlay()
        except Exception:
            pass

        # Close in-process engine overlay on the GUI thread before tearing down worker resources
        eng = self.engine
        if eng is not None:
            ov = getattr(eng, "overlay", None)
            if ov is not None and callable(getattr(ov, "close", None)):
                try:
                    ov.close()
                except Exception:
                    pass

        for w in (
            getattr(self, "tray", None),
            getattr(self, "popover", None),
            getattr(self, "progress_pill", None),
            getattr(self, "toast", None),
            getattr(self, "notice_toast", None),
            getattr(self, "live_orb", None),
            getattr(self, "settings", None),
            getattr(self, "dock", None),
        ):
            if w is None:
                continue
            try:
                w.hide()
                if callable(getattr(w, "close", None)):
                    w.close()
            except Exception:
                pass

        # 2. Stop network/audio/capture with bounded join (releases held inputs & ScreenFeed)
        def _cleanup_io():
            v = self.voice
            self.voice = None
            if v is not None:
                try:
                    v.stop()
                except Exception:
                    pass
            e = self.engine
            self.engine = None
            if e is not None:
                try:
                    e.close()
                except Exception:
                    pass

        t = threading.Thread(target=_cleanup_io, name="poltermouse-shutdown", daemon=True)
        t.start()
        t.join(timeout=2.5)

        # 3. Always restore OS system cursors BEFORE exiting!
        try:
            restore_system_cursors()
        except Exception:
            pass

    def quit(self) -> None:
        self._shutdown_once()
        self._app.quit()


PoltermouseWindow = SkydiveController


def main() -> None:
    if "cv2" in os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH", ""):
        os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
    if sys.platform == "win32":
        from .platform_win import enable_windows_dpi_awareness
        enable_windows_dpi_awareness()
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("Poltermouse")
    app.setQuitOnLastWindowClosed(False)
    ctrl = SkydiveController(app)
    app.aboutToQuit.connect(ctrl._shutdown_once)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
