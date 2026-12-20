"""LiveDesk — Ambient Skydive-Style Desktop Operator (No Chatbot Window).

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
import math
import os
import sys
import threading
import time

os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)

from PyQt5 import QtCore, QtGui, QtWidgets

from .audio import check_mic_health, list_input_devices
from .config import (
    CONFIG_PATH,
    PROVIDER_MODELS,
    PROVIDERS,
    SPEECH_EAGERNESS_LEVELS,
    VISION_MODELS,
    VOICE_MODES,
    VOICE_MODELS,
    VOICES,
    LiveDeskConfig,
    detect_cli_subscriptions,
)
from .cursor_art import ClickRipple, draw_ai_cursor, draw_click_ripples, draw_comet_trail
from .dom_bridge import EXTENSION_DIR
from .grid_bench import OPENAI_REF, run_grid_test
from .icons import svg_icon
from .live_orb import LiveOrbWidget
from .local_voice import LocalVoiceSession
from .macros import MacroCache
from .overlay import Overlay
from .platform import platform_label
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
    ui_font_family,
)
from .voice import GPTLiveSession

if "cv2" in os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH", ""):
    os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)


# ---------------------------------------------------------------------------
# Global X11 Hotkey Listener (Ctrl+Shift+Space = Dock, Alt+Shift+L = Live)
# ---------------------------------------------------------------------------
class _GlobalHotkeyListener(QtCore.QObject):
    """Non-blocking X11 global hotkey bridge via ctypes libX11 (fails silently on Wayland/Win)."""

    summon_dock = QtCore.pyqtSignal()
    toggle_live = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if sys.platform == "win32":
            return
        self._thread = threading.Thread(target=self._run_x11, name="global-hotkeys", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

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
            pass


# ---------------------------------------------------------------------------
# Minimal Custom Widgets (Orb Button, Toggle, Theme/Cursor Cards, Preview)
# ---------------------------------------------------------------------------
class MiniOrbButton(QtWidgets.QAbstractButton):
    """Sculptural 36×36 live orb toggle embedded in the left edge of the Skydive Dock."""

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._state = "idle"  # idle | connecting | listening | speaking | thinking | acting | paused | muted
        self._level = 0.0
        self._phase = 0.0
        self.setFixedSize(36, 36)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setToolTip("Toggle GPT-Live 1.2 Voice + Live Video (Alt+Shift+L)")
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(80)

    def set_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.update()

    def set_state(self, state: str, level: float = 0.0) -> None:
        self._state = state or "idle"
        self._level = max(0.0, min(1.0, float(level)))
        desired = 26 if self._state in ("connecting", "listening", "speaking", "thinking", "acting") else 180
        if self._timer.interval() != desired:
            self._timer.setInterval(desired)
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

        ring_map = {
            "idle": t.border_strong,
            "connecting": t.text_secondary,
            "listening": t.status_ok,
            "speaking": "#ffffff" if t.is_dark else t.primary_bg,
            "thinking": t.text_secondary,
            "acting": t.status_ok,
            "paused": t.status_warn,
            "muted": t.text_muted,
        }
        ring_col = QtGui.QColor(ring_map.get(st, t.border_strong))

        # Outer live pulse ring when active
        if st in ("listening", "speaking", "acting"):
            glow_r = r + 1.5 + 1.5 * self._level
            c = QtGui.QColor(ring_col)
            c.setAlpha(65)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(c)
            p.drawEllipse(QtCore.QPointF(cx, cy), glow_r, glow_r)

        # Sphere body
        p.setBrush(QtGui.QColor(t.surface_alt if st == "idle" else "#121216"))
        p.setPen(QtGui.QPen(ring_col, 1.5 if st != "idle" else 1.1))
        p.drawEllipse(QtCore.QPointF(cx, cy), r - 1.0, r - 1.0)

        # Interior glyph
        if st == "idle":
            # Crisp microphone / pointer hybrid dot
            p.setPen(QtGui.QPen(QtGui.QColor(t.text_secondary), 1.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawRoundedRect(QtCore.QRectF(cx - 2.6, cy - 6.2, 5.2, 8.2), 2.6, 2.6)
            p.drawArc(QtCore.QRectF(cx - 5.6, cy - 3.2, 11.2, 8.8), 180 * 16, 180 * 16)
            p.drawLine(QtCore.QPointF(cx, cy + 5.6), QtCore.QPointF(cx, cy + 8.0))
        elif st in ("connecting", "thinking"):
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#f4f4f5"), 1.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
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
        elif st == "acting":
            ptr = QtGui.QPainterPath()
            ptr.moveTo(cx - 4.0, cy - 6.0)
            ptr.lineTo(cx + 5.5, cy + 1.0)
            ptr.lineTo(cx + 1.0, cy + 2.0)
            ptr.lineTo(cx - 1.5, cy + 6.5)
            ptr.closeSubpath()
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(t.status_ok))
            p.drawPath(ptr)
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
                style=self.cursor_style, badge_text="LiveDesk", thinking=False, opacity=1.0,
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
    ) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        self._auto_hide.stop()
        col = dot_color or self.theme.status_ok
        self.dot.setStyleSheet(f"color: {col}; font-size: 9px; padding-top: 3px;")
        self.msg_lbl.setText(clean[:280])
        self._copy_text = clean if copyable else ""
        self.meta_lbl.setText(meta)
        self.meta_lbl.setVisible(bool(meta))
        self.btn_copy.setVisible(copyable)
        self.btn_key.setVisible(show_key_btn)
        self.adjustSize()
        if anchor is not None:
            self.reposition_above(anchor)
        self.show()
        self.raise_()
        if auto_hide_ms > 0:
            self._auto_hide.start(auto_hide_ms)

    def reposition_above(self, anchor: QtWidgets.QWidget) -> None:
        if not anchor.isVisible():
            return
        g = anchor.geometry()
        x = g.x() + (g.width() - self.width()) // 2
        y = g.y() - self.height() - 6
        if y < 12:
            y = g.y() + g.height() + 6
        self.move(x, y)

    def _copy(self) -> None:
        if self._copy_text:
            QtWidgets.QApplication.clipboard().setText(self._copy_text)
            self.btn_copy.setIcon(svg_icon("check", self.theme.status_ok, 13))
            QtCore.QTimer.singleShot(1200, lambda: self.btn_copy.setIcon(svg_icon("copy", self.theme.text_secondary, 13)))


# ---------------------------------------------------------------------------
# Floating Skydive Command Dock (Primary Interface — Always-On-Top Capsule)
# ---------------------------------------------------------------------------
class _DockInput(QtWidgets.QLineEdit):
    escape_pressed = QtCore.pyqtSignal()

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
        if clean:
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
    """Sleek always-on-top Skydive command capsule (600×58 px). Zero chatbot window!"""

    submit_command = QtCore.pyqtSignal(str)
    toggle_voice = QtCore.pyqtSignal()
    toggle_mute = QtCore.pyqtSignal()
    stop_requested = QtCore.pyqtSignal()
    clear_drawings = QtCore.pyqtSignal()
    open_settings = QtCore.pyqtSignal()
    hide_dock = QtCore.pyqtSignal()
    quit_app = QtCore.pyqtSignal()
    position_changed = QtCore.pyqtSignal(int, int)

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._busy = False
        self._voice_on = False
        self._muted = False
        self._drag_pos: QtCore.QPoint | None = None

        self.setWindowTitle("LiveDesk")
        self.setWindowFlags(
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.Tool
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setFixedSize(640, 60)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)

        self.frame = QtWidgets.QFrame()
        self.frame.setObjectName("MiniBarFrame")
        lay = QtWidgets.QHBoxLayout(self.frame)
        lay.setContentsMargins(9, 6, 9, 6)
        lay.setSpacing(7)

        self.orb_btn = MiniOrbButton(theme)
        self.orb_btn.clicked.connect(self.toggle_voice.emit)
        lay.addWidget(self.orb_btn)

        self.input = _DockInput()
        self.input.setObjectName("ComposerInput")
        self.input.setPlaceholderText("Tell LiveDesk what to do...  (Ctrl+Shift+Space)")
        self.input.returnPressed.connect(self._on_submit)
        self.input.escape_pressed.connect(self._on_escape)
        lay.addWidget(self.input, 1)

        self.usage_lbl = QtWidgets.QLabel("")
        self.usage_lbl.setProperty("role", "mono")
        self.usage_lbl.setVisible(False)
        lay.addWidget(self.usage_lbl)

        self.btn_mute = QtWidgets.QPushButton()
        self.btn_mute.setProperty("variant", "circle_ghost")
        self.btn_mute.setFixedSize(30, 30)
        self.btn_mute.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_mute.setToolTip("Mute / Unmute Microphone")
        self.btn_mute.setVisible(False)
        self.btn_mute.clicked.connect(self.toggle_mute.emit)
        lay.addWidget(self.btn_mute)

        self.btn_action = QtWidgets.QPushButton()
        self.btn_action.setProperty("variant", "circle_primary")
        self.btn_action.setFixedSize(34, 34)
        self.btn_action.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_action.setToolTip("Run command (Enter)")
        self.btn_action.clicked.connect(self._on_action)
        lay.addWidget(self.btn_action)

        self.btn_clear = QtWidgets.QPushButton()
        self.btn_clear.setProperty("variant", "ghost")
        self.btn_clear.setFixedSize(28, 28)
        self.btn_clear.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_clear.setToolTip("Clear on-screen drawings")
        self.btn_clear.clicked.connect(self.clear_drawings.emit)
        lay.addWidget(self.btn_clear)

        self.btn_settings = QtWidgets.QPushButton()
        self.btn_settings.setProperty("variant", "ghost")
        self.btn_settings.setFixedSize(28, 28)
        self.btn_settings.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_settings.setToolTip("Preferences (Models, Voice, Cursor, Benchmarks)")
        self.btn_settings.clicked.connect(self.open_settings.emit)
        lay.addWidget(self.btn_settings)

        self.btn_hide = QtWidgets.QPushButton()
        self.btn_hide.setProperty("variant", "ghost")
        self.btn_hide.setFixedSize(26, 26)
        self.btn_hide.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_hide.setToolTip("Tuck away (Ctrl+Shift+Space to bring back)")
        self.btn_hide.clicked.connect(self.hide_dock.emit)
        lay.addWidget(self.btn_hide)

        self.btn_quit = QtWidgets.QPushButton()
        self.btn_quit.setProperty("variant", "ghost")
        self.btn_quit.setFixedSize(26, 26)
        self.btn_quit.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_quit.setToolTip("Quit LiveDesk (Ctrl+Q)")
        self.btn_quit.clicked.connect(self.quit_app.emit)
        lay.addWidget(self.btn_quit)

        QtWidgets.QShortcut(QtGui.QKeySequence("Ctrl+Q"), self, self.quit_app.emit)

        outer.addWidget(self.frame)
        self.apply_theme(theme)

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.setStyleSheet(build_qss(theme))
        self.orb_btn.set_theme(theme)
        self._refresh_icons()

    def _refresh_icons(self) -> None:
        t = self.theme
        self.btn_mute.setIcon(svg_icon("mic_off" if self._muted else "mic", t.status_warn if self._muted else t.text_secondary, 14))
        self.btn_action.setProperty("variant", "circle_danger" if self._busy else "circle_primary")
        self.btn_action.style().unpolish(self.btn_action)
        self.btn_action.style().polish(self.btn_action)
        self.btn_action.setIcon(svg_icon("square" if self._busy else "arrow_up", "#ffffff" if self._busy else t.primary_fg, 15))
        self.btn_action.setToolTip("Stop now (Esc × 2)" if self._busy else "Run command (Enter)")
        self.btn_clear.setIcon(svg_icon("eraser", t.text_muted, 14))
        self.btn_settings.setIcon(svg_icon("settings", t.text_muted, 14))
        self.btn_hide.setIcon(svg_icon("minus", t.text_muted, 14))
        self.btn_quit.setIcon(svg_icon("close", t.text_muted, 14))

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_placeholder()
        self._refresh_icons()

    def set_voice(self, on: bool, muted: bool = False) -> None:
        self._voice_on = on
        self._muted = muted
        self.btn_mute.setVisible(on)
        self.usage_lbl.setVisible(on)
        if not on:
            self.usage_lbl.setText("")
            self.orb_btn.set_state("idle")
        self._update_placeholder()
        self._refresh_icons()

    def _update_placeholder(self) -> None:
        if self._busy:
            self.input.setPlaceholderText("Steer mid-flight...  (Enter to redirect · Esc × 2 stops)")
        elif self._voice_on:
            self.input.setPlaceholderText("Live listening... speak freely or type a command")
        else:
            self.input.setPlaceholderText("Tell LiveDesk what to do...  (Ctrl+Shift+Space)")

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

    def _on_action(self) -> None:
        if self._busy:
            self.stop_requested.emit()
        else:
            self._on_submit()

    def _on_escape(self) -> None:
        if self.input.text():
            self.input.clear()
        elif self._busy:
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
        m_live = menu.addAction("Disconnect Live Voice" if self._voice_on else "Start Live Voice + Video")
        m_stop = menu.addAction("Stop Current Task")
        m_clear = menu.addAction("Clear Screen Drawings")
        menu.addSeparator()
        m_prefs = menu.addAction("Preferences...")
        m_hide = menu.addAction("Hide Command Bar")
        menu.addSeparator()
        m_quit = menu.addAction("Quit LiveDesk")
        chosen = menu.exec_(gpos)
        if chosen == m_live:
            self.toggle_voice.emit()
        elif chosen == m_stop:
            self.stop_requested.emit()
        elif chosen == m_clear:
            self.clear_drawings.emit()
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

    def __init__(self, cfg: LiveDeskConfig, theme: Theme, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.theme = theme
        self._prov_labels = dict(PROVIDERS)
        self._prov_by_label = {v: k for k, v in PROVIDERS}

        self.setObjectName("SettingsDialog")
        self.setWindowTitle("LiveDesk Preferences")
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
        self.btn_quit_app = QtWidgets.QPushButton("Quit LiveDesk")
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

        def key_row(title, hint, val, ph, with_eye=False):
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
            if with_eye:
                self.btn_eye = QtWidgets.QPushButton()
                self.btn_eye.setProperty("variant", "ghost")
                self.btn_eye.setFixedSize(28, 28)
                self.btn_eye.setCursor(QtCore.Qt.PointingHandCursor)
                self.btn_eye.clicked.connect(self._toggle_show_key)
                kr.addWidget(self.btn_eye)
            gk.addLayout(kr)
            return inp, l2

        self.in_key, self.key_hint = key_row(
            "OpenAI API Key",
            "Using env / saved key" if (not self.cfg.openai_api_key and self.cfg.resolve_api_key()) else "For OpenAI WS Fast & GPT-Live 1.2",
            self.cfg.openai_api_key, "sk-...", with_eye=True,
        )
        self._div(gk)
        self.in_gemini_key, _ = key_row("Gemini API Key", "Optional direct Gemini API", self.cfg.gemini_api_key, "AIza...")
        self._div(gk)
        self.in_deepseek_key, _ = key_row("DeepSeek API Key", "Optional deepseek-flash vision", self.cfg.deepseek_api_key, "sk-...")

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
        mic_warn = check_mic_health(self.cfg.audio_input_device)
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
        cs = QtWidgets.QLabel("Replaces your OS cursor while LiveDesk operates on screen")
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
        self.sw_replace_cur = self._switch_row(gb, "Transform system cursor during tasks", "Hides OS pointer while LiveDesk acts", self.cfg.replace_system_cursor, self.appearance_switched.emit)
        self._div(gb)
        self.sw_overlay = self._switch_row(gb, "On-screen annotations & tap ripples", "Draws Skydive circles, arrows, text, and click ripples on display", self.cfg.use_overlay, self.appearance_switched.emit)
        self._div(gb)
        self.sw_safety = self._switch_row(gb, "Physical kill switch", "Stops instantly if you move mouse >110 px or press Esc twice", self.cfg.use_safety, self.appearance_switched.emit)
        self._div(gb)
        self.sw_confirm = self._switch_row(gb, "Confirm destructive actions", "Asks before Alt+F4, Ctrl+Q, Shift+Delete, or destructive shell text", self.cfg.confirm_risky, self.appearance_switched.emit)
        col.addStretch()
        return sc

    def _build_limits_bench_tab(self) -> QtWidgets.QWidget:
        sc, col = self._make_scroll()
        self._section(col, "DOM BRIDGE, MACROS & DISPLAY")
        g_fast = self._group(col)
        self._mon_entries = list_monitors()
        mon_labels = [lbl for _, lbl in self._mon_entries]
        cur_mon_lbl = next((lbl for mid, lbl in self._mon_entries if mid == self.cfg.monitor_index), mon_labels[0])
        self.s_monitor = self._combo_row(g_fast, "Active display monitor", "Which monitor LiveDesk captures and operates on", mon_labels, cur_mon_lbl)
        self._div(g_fast)
        self.sw_dom = self._switch_row(g_fast, "Chrome DOM Bridge (3 ms zero-image web control)", f"Load unpacked extension from {EXTENSION_DIR.name}/ in chrome://extensions", self.cfg.use_dom_bridge)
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

    def _toggle_show_key(self) -> None:
        hidden = self.in_key.echoMode() == QtWidgets.QLineEdit.Password
        mode = QtWidgets.QLineEdit.Normal if hidden else QtWidgets.QLineEdit.Password
        for w in (self.in_key, self.in_gemini_key, self.in_deepseek_key):
            w.setEchoMode(mode)
        self.btn_eye.setIcon(svg_icon("eye" if not hidden else "eye_off", self.theme.text_muted, 14))

    def sync_into_config(self) -> LiveDeskConfig:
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
        c.use_dom_bridge = self.sw_dom.isChecked()
        c.use_macros = self.sw_macros.isChecked()
        c.full_width = self.s_full_w.value()
        c.window_width = self.s_win_w.value()
        c.jpeg_quality = self.s_qual.value()
        c.max_steps = self.s_steps.value()
        c.token_budget = self.s_budget.value()
        c.live_minutes = self.s_minutes.value()
        c.standby_s = max(5, self.s_standby.value()) if self.s_standby.value() else 0
        c.auto_focus_window = self.sw_auto_win.isChecked()
        c.high_accuracy_mode = self.sw_high_acc.isChecked()
        c.speech_interrupt = self.sw_speech_int.isChecked()
        c.replace_system_cursor = self.sw_replace_cur.isChecked()
        c.use_overlay = self.sw_overlay.isChecked()
        c.use_safety = self.sw_safety.isChecked()
        c.confirm_risky = self.sw_confirm.isChecked()
        self.key_hint.setText(
            "Using env / saved key" if (not c.openai_api_key and c.resolve_api_key())
            else "For OpenAI WS Fast & GPT-Live 1.2"
        )
        return c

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
        for sw in (self.sw_auto_win, self.sw_high_acc, self.sw_live_video, self.sw_auto_tuck,
                   self.sw_speech_int, self.sw_dom, self.sw_macros,
                   self.sw_replace_cur, self.sw_overlay, self.sw_safety, self.sw_confirm):
            sw.set_theme(theme)
        for k, card in self._theme_cards.items():
            card.set_selected(k == theme.id)
        for k, card in self._cursor_cards.items():
            card.set_selected(k == self.cfg.cursor_style)
        hidden = self.in_key.echoMode() == QtWidgets.QLineEdit.Password
        self.btn_eye.setIcon(svg_icon("eye" if hidden else "eye_off", theme.text_muted, 14))
        self.btn_demo_cur.setIcon(svg_icon("play", theme.text_secondary, 13))

    def closeEvent(self, ev: QtGui.QCloseEvent) -> None:
        # Hide dialog without quitting LiveDesk!
        ev.ignore()
        self.hide()


# ---------------------------------------------------------------------------
# Thread-safe Worker Signal Bridge
# ---------------------------------------------------------------------------
class _UiBridge(QtCore.QObject):
    step_msg = QtCore.pyqtSignal(object)
    task_done = QtCore.pyqtSignal(str, float, int, bool, bool)
    error_msg = QtCore.pyqtSignal(str)
    status_msg = QtCore.pyqtSignal(str, str)
    activity_msg = QtCore.pyqtSignal(str, str)
    live_caption = QtCore.pyqtSignal(str, str)
    voice_state = QtCore.pyqtSignal(bool)
    bench_line = QtCore.pyqtSignal(str)
    bench_done = QtCore.pyqtSignal()
    confirm_req = QtCore.pyqtSignal(str, object, object)


# ---------------------------------------------------------------------------
# Main Ambient Skydive Controller (No Chat Window!)
# ---------------------------------------------------------------------------
class SkydiveController(QtCore.QObject):
    """Orchestrates SkydiveDock, HudToast, LiveOrbWidget, System Tray, Hotkeys & Engine."""

    def __init__(self, app: QtWidgets.QApplication):
        super().__init__()
        self._app = app
        self.cfg = LiveDeskConfig.load()
        self.cfg.theme = normalize_theme_id(self.cfg.theme)
        self.cfg.cursor_style = normalize_cursor_style(self.cfg.cursor_style)
        self.theme = get_theme(self.cfg.theme)

        self.engine: SkydiveEngine | None = None
        self.voice: GPTLiveSession | None = None
        self._demo_overlay: Overlay | None = None
        self._engine_lock = threading.Lock()
        self._busy = False
        self._muted = False
        self._engine_mode = "idle"
        self._engine_label = ""
        self._save_pos_timer = QtCore.QTimer(self)
        self._save_pos_timer.setSingleShot(True)
        self._save_pos_timer.timeout.connect(self._persist_dock_pos)

        self.bridge = _UiBridge()
        self.bridge.step_msg.connect(self._on_step)
        self.bridge.task_done.connect(self._on_task_done)
        self.bridge.error_msg.connect(self._on_error)
        self.bridge.status_msg.connect(self._on_status)
        self.bridge.activity_msg.connect(self._on_activity)
        self.bridge.live_caption.connect(self._on_live_caption)
        self.bridge.voice_state.connect(self._on_voice_ui)
        self.bridge.bench_line.connect(self._on_bench_line)
        self.bridge.bench_done.connect(self._on_bench_done)
        self.bridge.confirm_req.connect(self._handle_confirm_ui)

        # 1. Floating Command Dock + Ephemeral HUD Toast
        self.dock = SkydiveDock(self.theme)
        self.dock.input.set_history(self.cfg.command_history)
        self.dock.place_default(self.cfg.dock_x, self.cfg.dock_y)
        self.toast = HudToast(self.theme)

        self.dock.submit_command.connect(self._submit_command)
        self.dock.toggle_voice.connect(self._toggle_voice)
        self.dock.toggle_mute.connect(self._toggle_mute)
        self.dock.stop_requested.connect(self._stop_now)
        self.dock.clear_drawings.connect(self._clear_screen_drawings)
        self.dock.open_settings.connect(lambda: self.settings.open_tab(0))
        self.dock.hide_dock.connect(self._hide_dock)
        self.dock.quit_app.connect(self.quit)
        self.dock.position_changed.connect(self._on_dock_moved)
        self.toast.open_settings.connect(lambda: self.settings.open_tab(0))

        # 2. Top-Center Sculptural Live Orb
        self.live_orb = LiveOrbWidget(self.theme)
        self.live_orb.toggle_mute.connect(self._toggle_mute)
        self.live_orb.stop_task.connect(self._stop_now)
        self.live_orb.clear_drawings.connect(self._clear_screen_drawings)
        self.live_orb.open_studio.connect(self.show_dock)
        self.live_orb.open_settings.connect(lambda: self.settings.open_tab(1))
        self.live_orb.disconnect_live.connect(self._toggle_voice)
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
        self.hotkeys.start()

        # 6. VU / Live state refresh timer
        self._vu_timer = QtCore.QTimer(self)
        self._vu_timer.timeout.connect(self._tick_vu)
        self._vu_timer.start(45)

        # Show ONLY the sleek Skydive Command Dock (NO chat window!)
        self.dock.show()
        self.dock.raise_()

        # Pre-warm engine socket + local OCR grounder in background right away
        QtCore.QTimer.singleShot(400, self._prewarm_engine)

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
        self.tray.setToolTip("LiveDesk — Ambient Desktop Operator (Ctrl+Shift+Space)")
        menu = QtWidgets.QMenu()
        menu.addAction("Show / Focus Command Bar", self.show_dock)
        self._tray_live_act = menu.addAction("Start Live Voice + Video", self._toggle_voice)
        menu.addAction("Clear Screen Drawings", self._clear_screen_drawings)
        menu.addSeparator()
        menu.addAction("Preferences...", lambda: self.settings.open_tab(0))
        menu.addSeparator()
        menu.addAction("Quit LiveDesk", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        if QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _on_tray_activated(self, reason) -> None:
        if reason in (QtWidgets.QSystemTrayIcon.Trigger, QtWidgets.QSystemTrayIcon.DoubleClick):
            self._toggle_dock_visibility()

    def show_dock(self) -> None:
        self.dock.show()
        self.dock.raise_()
        self.dock.activateWindow()
        self.dock.input.setFocus()
        if self.toast.isVisible():
            self.toast.reposition_above(self.dock)

    def _hide_dock(self) -> None:
        self.toast.hide()
        self.dock.hide()

    def _toggle_dock_visibility(self) -> None:
        if self.dock.isVisible() and self.dock.isActiveWindow():
            self._hide_dock()
        else:
            self.show_dock()

    def _on_dock_moved(self, x: int, y: int) -> None:
        self.cfg.dock_x = x
        self.cfg.dock_y = y
        if self.toast.isVisible():
            self.toast.reposition_above(self.dock)
        self._save_pos_timer.start(600)

    def _persist_dock_pos(self) -> None:
        self.cfg.save()

    def _prewarm_engine(self) -> None:
        def _work():
            try:
                self._ensure_engine(warmup=True)
            except Exception:
                pass
        threading.Thread(target=_work, name="engine-prewarm", daemon=True).start()

    # ------------------------------------------------------------ Appearance & Config
    def _apply_theme(self, theme_id: str, save: bool = True) -> None:
        tid = normalize_theme_id(theme_id)
        self.theme = get_theme(tid)
        self.cfg.theme = tid
        self.dock.apply_theme(self.theme)
        self.toast.apply_theme(self.theme)
        self.live_orb.set_theme(self.theme)
        self.settings.apply_theme(self.theme)
        if self.engine is not None:
            self.engine.apply_appearance(self.cfg.theme, self.cfg.cursor_style, self.cfg.replace_system_cursor)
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
        if self.engine is not None:
            self.engine.apply_appearance(c.theme, c.cursor_style, c.replace_system_cursor)

    def _save_and_apply(self) -> None:
        c = self.settings.sync_into_config()
        c.save()
        restart_voice = bool(self.voice and (self.voice.connected or self.voice.reconnecting))
        if restart_voice:
            self._toggle_voice()
        if self.engine is not None and not self._busy:
            self.engine.close()
            self.engine = None
        if restart_voice:
            QtCore.QTimer.singleShot(450, self._toggle_voice)

    def _demo_cursor_live(self) -> None:
        if self.engine is not None and self.engine.overlay is not None:
            self.engine.apply_appearance(self.cfg.theme, self.cfg.cursor_style, self.cfg.replace_system_cursor)
            self.engine.overlay.demo_cursor(3.2)
            return
        self._cleanup_demo_overlay()
        self._demo_overlay = Overlay(
            theme_id=self.cfg.theme,
            cursor_style=self.cfg.cursor_style,
            replace_system_cursor=self.cfg.replace_system_cursor,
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
            if c.provider == "openai_api" and not key:
                raise RuntimeError("Missing OpenAI API key. Open Preferences → Models & Keys to add it.")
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
                self.engine = SkydiveEngine(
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
                    confirm_risky=c.confirm_risky,
                    confirm_cb=self._confirm_risky_sync,
                    auto_focus_window=c.auto_focus_window,
                    high_accuracy_mode=c.high_accuracy_mode,
                    theme_id=c.theme,
                    cursor_style=c.cursor_style,
                    replace_system_cursor=c.replace_system_cursor,
                    token_budget=c.token_budget,
                    monitor=c.monitor_index,
                    use_dom_bridge=c.use_dom_bridge,
                    use_macros=c.use_macros,
                    on_step=lambda s: self.bridge.step_msg.emit(s),
                    on_activity=lambda m, l: self.bridge.activity_msg.emit(m, l),
                )
                if self.engine.overlay and self.live_orb.isVisible():
                    self.engine.overlay.set_hud_visible(False)
                if warmup:
                    self.engine.warmup()
            return self.engine

    def _confirm_risky_sync(self, reason: str) -> bool:
        ev = threading.Event()
        res = [False]
        self.bridge.confirm_req.emit(reason, ev, res)
        ev.wait()
        return res[0]

    def _handle_confirm_ui(self, reason: str, ev: threading.Event, res: list) -> None:
        ans = QtWidgets.QMessageBox.question(
            self.dock, "Confirm Action", f"Allow LiveDesk to run:\n\n{reason}?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No,
        )
        res[0] = ans == QtWidgets.QMessageBox.Yes
        ev.set()

    def _run_desktop_task_sync(self, task: str) -> str:
        self._busy = True
        try:
            eng = self._ensure_engine()
            eng.reset_safety()
            rep = eng.run_task(task, max_steps=self.cfg.max_steps)
            toks = rep.total_in_tokens + rep.total_out_tokens
            self.bridge.task_done.emit(rep.summary, rep.total_s, toks, rep.aborted, rep.completed)
            return rep.summary
        except Exception as e:
            self.bridge.task_done.emit("", 0.0, 0, True, False)
            self.bridge.error_msg.emit(str(e))
            return f"Error: {e}"
        finally:
            self._busy = False

    def _submit_command(self, text: str) -> None:
        txt = (text or "").strip()
        if not txt:
            return
        self.cfg.command_history = self.dock.input.push_history(txt)
        self.cfg.save()
        if self.voice and self.voice.connected:
            self.voice.send_text(txt)
            self.toast.show_message(f"Sent to Live: {txt}", dot_color=self.theme.status_ok, auto_hide_ms=3500, anchor=self.dock)
            return
        if self._busy:
            if self.engine is not None:
                self.engine.steer(txt)
                self.toast.show_message(f"Steering: {txt}", dot_color=self.theme.status_warn, anchor=self.dock)
                return
            return
        self._busy = True
        self.dock.set_busy(True)
        self.dock.orb_btn.set_state("thinking")
        self.toast.show_message(txt, meta="Starting...", dot_color=self.theme.status_warn, anchor=self.dock)
        threading.Thread(target=self._run_desktop_task_sync, args=(txt,), daemon=True).start()

    def _on_step(self, s: StepLog) -> None:
        acts = " → ".join(s.actions)
        meta = f"step {s.step + 1} · {s.total_ms:.0f} ms · {s.model} · {s.view}"
        self.toast.show_message(acts[:140], meta=meta, dot_color=self.theme.status_ok, anchor=self.dock)

    def _on_task_done(self, summary: str, total_s: float, tokens: int, aborted: bool, completed: bool) -> None:
        self.dock.set_busy(False)
        if not (self.voice and self.voice.connected):
            self.dock.orb_btn.set_state("idle")
        if summary:
            col = self.theme.status_err if aborted else (self.theme.status_ok if completed else self.theme.status_warn)
            tok_part = f" · {tokens:,} tok" if tokens else " · local"
            meta = f"{'Stopped' if aborted else ('Done' if completed else 'Incomplete')} in {total_s:.2f}s{tok_part}"
            self.toast.show_message(summary, meta=meta, dot_color=col, copyable=True, auto_hide_ms=14000, anchor=self.dock)

    def _on_error(self, err: str) -> None:
        self.dock.set_busy(False)
        need_key = "api key" in err.lower()
        self.toast.show_message(err, dot_color=self.theme.status_err, show_key_btn=need_key, auto_hide_ms=12000, anchor=self.dock)

    def _on_status(self, text: str, color: str) -> None:
        if self.dock.isVisible() and not self._busy:
            self.toast.show_message(text, dot_color=color, auto_hide_ms=4000, anchor=self.dock)

    def _on_live_caption(self, speaker: str, text: str) -> None:
        if not self.dock.isVisible():
            return
        if speaker == "Error":
            self._on_error(text)
        elif speaker == "Tool":
            self.toast.show_message(text, meta="live-video", dot_color=self.theme.status_ok, auto_hide_ms=5000, anchor=self.dock)
        elif speaker == "LiveDesk":
            self.toast.show_message(text, dot_color=self.theme.status_ok, copyable=True, auto_hide_ms=8000, anchor=self.dock)

    def _on_activity(self, mode: str, label: str) -> None:
        self._engine_mode = mode
        self._engine_label = label
        if mode in ("thinking", "acting", "paused"):
            self.dock.orb_btn.set_state(mode)
        elif mode == "idle":
            if self.voice and self.voice.connected:
                self.dock.orb_btn.set_state("muted" if self._muted else "listening")
            else:
                self.dock.orb_btn.set_state("idle")
        if self.live_orb.isVisible():
            if mode in ("thinking", "acting", "paused"):
                self.live_orb.set_state(mode, label)
            elif mode == "idle":
                if self._muted:
                    self.live_orb.set_state("muted", "Muted")
                elif self.voice and self.voice.connected:
                    self.live_orb.set_state("listening", "Listening")

    # ------------------------------------------------------------ GPT-Live 1.2 Voice + Video
    def _toggle_voice(self) -> None:
        if self.voice is not None and (self.voice.connected or self.voice.reconnecting):
            self.voice.stop()
            self.voice = None
            if self.engine is not None:
                self.engine.set_live_frame_push(None)
            self._on_voice_ui(False)
            return

        c = self.cfg
        vmode = c.effective_voice_mode()

        # ---- Zero-API-credit Local Voice Mode (offline faster-whisper + Codex/Claude/Gemini subscription!) ----
        if vmode == "local_free":
            self.dock.orb_btn.set_state("connecting")
            self.live_orb.set_state("connecting", "Loading Mic")
            self.live_orb.show_orb()
            if self.dock.isVisible():
                self.toast.show_message(
                    f"Starting Local Free Voice ({c.whisper_model} + {c.provider} · $0 API)...",
                    dot_color=self.theme.status_warn,
                    anchor=self.dock,
                )
            if self.engine and self.engine.overlay:
                self.engine.overlay.set_hud_visible(False)

            def local_worker():
                try:
                    eng = self._ensure_engine(warmup=False)
                    threading.Thread(target=eng.grounder.warmup, daemon=True).start()
                    if eng.overlay:
                        eng.overlay.set_hud_visible(False)

                    lv = LocalVoiceSession(
                        whisper_model=c.whisper_model,
                        input_device=c.audio_input_device,
                        on_run_task=self._run_desktop_task_sync,
                        on_steer_task=lambda instr: (eng.steer(instr), f"Steering: {instr}")[1],
                        on_stop_task=lambda: (eng.abort("Stopped by voice"), "Stopped.")[1],
                        on_clear_drawings=eng.clear_screen_drawings,
                        on_status=lambda m: self.bridge.status_msg.emit(m, self.theme.status_ok),
                        on_transcript=lambda sp, tx: self.bridge.live_caption.emit(sp, tx),
                        on_error=lambda err: self.bridge.error_msg.emit(err),
                        on_disconnected=lambda _why: self.bridge.voice_state.emit(False),
                        is_task_busy=lambda: self._busy,
                    )
                    self.voice = lv
                    lv.start()
                    deadline = time.perf_counter() + 25.0
                    while not lv.connected and time.perf_counter() < deadline:
                        if lv._stop_evt.is_set():
                            break
                        time.sleep(0.08)
                    if lv.connected:
                        self.bridge.voice_state.emit(True)
                    else:
                        lv.stop()
                        self.voice = None
                        self.bridge.voice_state.emit(False)
                except Exception as e:
                    self.voice = None
                    self.bridge.voice_state.emit(False)
                    self.bridge.error_msg.emit(f"Local Voice error: {e}")

            threading.Thread(target=local_worker, daemon=True).start()
            return

        # ---- OpenAI GPT-Live 1.2 WebRTC (Paid OpenAI API credits) ----
        key = c.resolve_api_key()
        if not key:
            self.show_dock()
            self._on_error("OpenAI API key required for GPT-Live 1.2 (or switch Voice mode to Local Free for $0 API).")
            self.settings.open_tab(1)
            return

        self.dock.orb_btn.set_state("connecting")
        self.live_orb.set_state("connecting", "Connecting")
        self.live_orb.show_orb()
        if self.dock.isVisible():
            self.toast.show_message(f"Connecting {c.voice_model} (WebRTC live video)...", dot_color=self.theme.status_warn, anchor=self.dock)
        if self.engine and self.engine.overlay:
            self.engine.overlay.set_hud_visible(False)

        def worker():
            try:
                need_ws_warmup = not (c.voice_model.startswith("gpt-live-1.2") and c.live_screen_video)
                eng = self._ensure_engine(warmup=need_ws_warmup)
                # Always warm local text grounder in background for live click_text/fill_text!
                threading.Thread(target=eng.grounder.warmup, daemon=True).start()
                if eng.overlay:
                    eng.overlay.set_hud_visible(False)
                def _early_prep(_partial: str) -> None:
                    # Pre-capture crisp desktop frame & warm DOM bridge while user is still talking!
                    try:
                        eng.feed.grab_now(timeout=0.08)
                        if eng.dom and eng.dom.connected:
                            eng.dom.snapshot(max_elements=40, max_text=800)
                    except Exception:
                        pass

                v = GPTLiveSession(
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
                    on_video_state=eng.set_live_video_streaming,
                    on_run_task=self._run_desktop_task_sync,
                    on_draw_screen=eng.draw_on_screen,
                    on_clear_drawings=eng.clear_screen_drawings,
                    on_steer_task=lambda instr: (eng.steer(instr), f"Steering active task: {instr}")[1],
                    on_resume_task=lambda: (eng.resume_after_speech(), "Resumed desktop task.")[1],
                    on_stop_task=lambda: (eng.abort("Stopped by voice"), "Stopped.")[1],
                    on_speech_interrupt=lambda: eng.pause_for_speech("Listening (paused)"),
                    on_describe=eng.describe_screen,
                    on_status=lambda m: self.bridge.status_msg.emit(m, self.theme.status_ok),
                    on_transcript=lambda sp, tx: self.bridge.live_caption.emit(sp, tx),
                    on_early_transcript=_early_prep,
                    on_error=lambda err: self.bridge.error_msg.emit(err),
                    on_disconnected=lambda _why: self.bridge.voice_state.emit(False),
                    speech_interrupt_enabled=c.speech_interrupt,
                )
                eng.set_live_frame_push(v.push_video_frame)
                if v.start(wait_timeout=10.0):
                    self.voice = v
                    self.bridge.voice_state.emit(True)
                else:
                    eng.set_live_frame_push(None)
                    v.stop()
                    self.bridge.voice_state.emit(False)
                    self.bridge.error_msg.emit("GPT-Live connection timed out.")
            except Exception as e:
                self.bridge.voice_state.emit(False)
                self.bridge.error_msg.emit(f"GPT-Live error: {e}")

        threading.Thread(target=worker, daemon=True).start()

    def _on_voice_ui(self, connected: bool) -> None:
        self._tray_live_act.setText("Disconnect Live Voice" if connected else "Start Live Voice + Video")
        self.dock.set_voice(connected, self._muted if connected else False)
        if connected:
            self.dock.orb_btn.set_state("listening")
            self.live_orb.set_state("listening", "Listening")
            self.live_orb.show_orb()
            if self.cfg.auto_tuck_dock_on_live:
                self._hide_dock()
            if self.engine and self.engine.overlay:
                self.engine.overlay.set_hud_visible(False)
        else:
            self._muted = False
            self.dock.orb_btn.set_state("idle")
            self.live_orb.hide()
            if self.engine and self.engine.overlay:
                self.engine.overlay.set_hud_visible(True)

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

    def _clear_screen_drawings(self) -> None:
        if self.engine is not None:
            self.engine.clear_screen_drawings()
            if self.dock.isVisible():
                self.toast.show_message("Cleared screen drawings", dot_color=self.theme.status_ok, auto_hide_ms=2000, anchor=self.dock)

    def _stop_now(self) -> None:
        if self.voice and self.voice.connected:
            self.voice.stop_actions()
        elif self.engine:
            self.engine.abort("Stopped")
        self.dock.set_busy(False)
        if self.live_orb.isVisible():
            self.live_orb.set_state("stopped", "Stopped")
            QtCore.QTimer.singleShot(
                900,
                lambda: self.live_orb.isVisible()
                and self._engine_mode == "idle"
                and self.live_orb.set_state("muted" if self._muted else "listening"),
            )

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
        self.settings.bench_out.appendPlainText(line)

    def _on_bench_done(self) -> None:
        self.settings.btn_grid.setEnabled(True)
        self.settings.btn_grid.setText("Run 16×16 Test")

    # ------------------------------------------------------------ Clean Shutdown
    def quit(self) -> None:
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        # Hide all windows immediately (<10ms) so closing feels instantaneous
        try:
            self.tray.hide()
            self.live_orb.hide()
            self.toast.hide()
            self.settings.hide()
            self.dock.hide()
        except Exception:
            pass

        def _cleanup():
            try:
                self.hotkeys.stop()
            except Exception:
                pass
            try:
                self._cleanup_demo_overlay()
            except Exception:
                pass
            try:
                if self.voice:
                    self.voice.stop()
                    self.voice = None
            except Exception:
                pass
            try:
                if self.engine:
                    self.engine.close()
                    self.engine = None
            except Exception:
                pass

        t = threading.Thread(target=_cleanup, name="livedesk-shutdown", daemon=True)
        t.start()
        t.join(timeout=1.5)
        self._app.quit()
        # Guaranteed exit even if an audio/WebRTC thread refuses to terminate
        QtCore.QTimer.singleShot(400, lambda: os._exit(0))


LiveDeskWindow = SkydiveController


def main() -> None:
    if "cv2" in os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH", ""):
        os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
    if sys.platform == "win32":
        from .platform_win import enable_windows_dpi_awareness
        enable_windows_dpi_awareness()
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("LiveDesk")
    app.setQuitOnLastWindowClosed(False)
    ctrl = SkydiveController(app)
    app.aboutToQuit.connect(lambda: ctrl.hotkeys.stop())
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
