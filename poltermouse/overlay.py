"""Skydive-style 60 FPS animated AI cursor & click-through desktop overlay (Linux X11 + Windows).

Runs in an isolated PyQt5 subprocess (`python -m poltermouse.overlay`) communicating
over non-blocking JSON-lines stdin so it never interferes with the main app loop
and works identically from GUI, CLI, Voice, and Benchmark runners.

Features:
  - Replaces the system pointer while Poltermouse is operating (crash-safe XFixesHideCursor
    on Linux X11; SetSystemCursor + parent-side SPI_SETCURSORS restore on Windows)
  - Multi-monitor & Per-Monitor V2 DPI aware coordinate translation
  - 60 FPS antialiased glowing vector AI cursor (Skydive / Porcelain / Precision styles)
  - Pointer-independent on-screen annotations (text, pen, freehand, marker, background,
    circle, box, arrow, underline) + eraser by id, region, or undo
  - Adaptive idle repaint efficiency (~250ms when only static persistent annotations exist)
"""
from __future__ import annotations

import atexit
import ctypes
import json
import math
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Click-through helper (belt-and-suspenders on top of Qt.WindowTransparentForInput)
# ---------------------------------------------------------------------------
def supports_click_through() -> bool:
    """X11 SHAPE 1.0 has no separate input region. A fullscreen HUD would eat clicks."""
    if sys.platform == "win32":
        return True
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        xext = ctypes.CDLL("libXext.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        xext.XShapeQueryVersion.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                                             ctypes.POINTER(ctypes.c_int)]
        display = x11.XOpenDisplay(None)
        if not display:
            return False
        try:
            major, minor = ctypes.c_int(), ctypes.c_int()
            if not xext.XShapeQueryVersion(display, ctypes.byref(major), ctypes.byref(minor)):
                return False
            return (major.value, minor.value) >= (1, 1)
        finally:
            x11.XCloseDisplay(display)
    except (OSError, AttributeError):
        return False


def _make_click_through(win_id: int) -> None:
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            hwnd = ctypes.c_void_p(int(win_id))
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_NOACTIVATE = 0x08000000
            SWP_NOSIZE = 0x0001
            SWP_NOMOVE = 0x0002
            SWP_NOZORDER = 0x0004
            SWP_NOACTIVATE = 0x0010
            SWP_FRAMECHANGED = 0x0020
            ex_flags = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE

            is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
            get_fn = (
                user32.GetWindowLongPtrW
                if (is_64 and hasattr(user32, "GetWindowLongPtrW"))
                else user32.GetWindowLongW
            )
            set_fn = (
                user32.SetWindowLongPtrW
                if (is_64 and hasattr(user32, "SetWindowLongPtrW"))
                else user32.SetWindowLongW
            )
            long_t = ctypes.c_ssize_t if is_64 else ctypes.c_long

            get_fn.argtypes = [ctypes.c_void_p, ctypes.c_int]
            get_fn.restype = long_t
            set_fn.argtypes = [ctypes.c_void_p, ctypes.c_int, long_t]
            set_fn.restype = long_t
            user32.SetWindowPos.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_uint,
            ]
            user32.SetWindowPos.restype = ctypes.c_bool

            style = int(get_fn(hwnd, GWL_EXSTYLE))
            set_fn(hwnd, GWL_EXSTYLE, style | ex_flags)
            user32.SetWindowPos(
                hwnd, None, 0, 0, 0, 0,
                SWP_FRAMECHANGED | SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER,
            )
        except Exception:
            pass
        return
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        xext = ctypes.CDLL("libXext.so.6")
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        xext.XShapeCombineRectangles.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
            ctypes.c_int, ctypes.c_int,
        ]
        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return
        try:
            # ShapeInput = 2, empty rectangle list => 100% mouse pass-through
            xext.XShapeCombineRectangles(dpy, int(win_id), 2, 0, 0, None, 0, 0, 0)
            x11.XFlush(dpy)
        finally:
            x11.XCloseDisplay(dpy)
    except Exception:
        pass


def _restore_win_system_cursors() -> None:
    if sys.platform != "win32":
        return
    try:
        SPI_SETCURSORS = 0x0057
        ctypes.windll.user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0)
    except Exception:
        pass


def _enable_win_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
        DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
        user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def _parse_monitor_rect(raw: str | None) -> tuple[int, int, int, int] | None:
    if not raw:
        return None
    parts = [p.strip() for p in str(raw).split(",")]
    if len(parts) != 4:
        return None
    try:
        x, y, w, h = (int(float(p)) for p in parts)
        if w <= 0 or h <= 0:
            return None
        return (x, y, w, h)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Crash-safe OS cursor hide/show while Poltermouse AI cursor is active
# ---------------------------------------------------------------------------
class _SystemCursorController:
    """Hides the standard OS pointer while Poltermouse draws its glowing AI cursor."""

    def __init__(self):
        self._hidden = False
        self._dpy = None
        self._root = 0
        self._x11 = None
        self._xfixes = None
        if sys.platform != "win32":
            try:
                x11 = ctypes.CDLL("libX11.so.6")
                xfixes = ctypes.CDLL("libXfixes.so.3")
                x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
                x11.XOpenDisplay.restype = ctypes.c_void_p
                x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
                x11.XDefaultRootWindow.restype = ctypes.c_ulong
                x11.XFlush.argtypes = [ctypes.c_void_p]
                x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
                xfixes.XFixesHideCursor.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                xfixes.XFixesShowCursor.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                dpy = x11.XOpenDisplay(None)
                if dpy:
                    self._dpy = dpy
                    self._root = x11.XDefaultRootWindow(dpy)
                    self._x11 = x11
                    self._xfixes = xfixes
            except Exception:
                pass
        atexit.register(self.show)

    def hide(self) -> None:
        if self._hidden:
            return
        if sys.platform == "win32":
            try:
                user32 = ctypes.windll.user32
                and_mask = (ctypes.c_ubyte * 128)(*([0xFF] * 128))
                xor_mask = (ctypes.c_ubyte * 128)(*([0x00] * 128))
                user32.CreateCursor.argtypes = [
                    ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                    ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                ]
                user32.CreateCursor.restype = ctypes.c_void_p
                user32.SetSystemCursor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
                user32.SetSystemCursor.restype = ctypes.c_bool
                user32.DestroyCursor.argtypes = [ctypes.c_void_p]
                user32.DestroyCursor.restype = ctypes.c_bool

                replaced_any = False
                for cid in (32512, 32513, 32649):  # Arrow, IBeam, Hand
                    hcur = user32.CreateCursor(None, 0, 0, 32, 32, and_mask, xor_mask)
                    if hcur:
                        if user32.SetSystemCursor(hcur, cid):
                            replaced_any = True
                        else:
                            user32.DestroyCursor(hcur)
                if replaced_any:
                    self._hidden = True
            except Exception:
                pass
            return

        if self._dpy and self._xfixes:
            try:
                self._xfixes.XFixesHideCursor(self._dpy, self._root)
                self._x11.XFlush(self._dpy)
                self._hidden = True
            except Exception:
                pass

    def show(self) -> None:
        if not self._hidden:
            return
        if sys.platform == "win32":
            _restore_win_system_cursors()
            self._hidden = False
            return

        if self._dpy and self._xfixes:
            try:
                self._xfixes.XFixesShowCursor(self._dpy, self._root)
                self._x11.XFlush(self._dpy)
            except Exception:
                pass
        self._hidden = False

    def close(self) -> None:
        self.show()
        if self._dpy and self._x11:
            try:
                self._x11.XCloseDisplay(self._dpy)
            except Exception:
                pass
            self._dpy = None


# ---------------------------------------------------------------------------
# Controller (used by SkydiveEngine & PoltermouseApp)
# ---------------------------------------------------------------------------
class Overlay:
    """Non-blocking JSON-lines IPC controller for the 60 FPS AI cursor & HUD subprocess."""

    def __init__(
        self,
        theme_id: str = "graphite",
        cursor_style: str = "skydive",
        replace_system_cursor: bool = True,
        monitor_rect: tuple[int, int, int, int] | None = None,
    ):
        self._replace_system_cursor = bool(replace_system_cursor)
        self._monitor_rect: tuple[int, int, int, int] | None = (
            (int(monitor_rect[0]), int(monitor_rect[1]), int(monitor_rect[2]), int(monitor_rect[3]))
            if monitor_rect is not None and len(monitor_rect) == 4
            else None
        )
        self._ann_seq = 0
        self._ann_lock = threading.Lock()

        cmd = [
            sys.executable, "-m", "poltermouse.overlay",
            "--theme", theme_id,
            "--cursor", cursor_style,
            "--replace-cursor", "1" if replace_system_cursor else "0",
        ]
        if self._monitor_rect is not None:
            mx, my, mw, mh = self._monitor_rect
            cmd.extend(["--monitor-rect", f"{mx},{my},{mw},{mh}"])

        self.proc = subprocess.Popen(
            cmd,
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )

    def _next_ann_id(self, ann_id: str = "") -> str:
        clean = str(ann_id or "").strip()
        if clean:
            return clean
        with self._ann_lock:
            self._ann_seq += 1
            return f"ann-{self._ann_seq}"

    def _send(self, **msg) -> None:
        if self.proc.poll() is not None or self.proc.stdin is None:
            return
        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
        except Exception:
            pass

    def status(self, text: str, color: str = "#10b981") -> None:
        self._send(cmd="status", text=text, color=color)

    def cursor_active(self, active: bool, badge: str = "", thinking: bool = False) -> None:
        self._send(cmd="cursor_active", active=bool(active), badge=badge, thinking=bool(thinking))

    def cursor_move(self, x: int, y: int, badge: str = "") -> None:
        self._send(cmd="cursor_move", x=int(x), y=int(y), badge=badge)

    def ripple(self, x: int, y: int, label: str = "") -> None:
        self._send(cmd="ripple", x=int(x), y=int(y), label=label)

    def annotate(
        self,
        x: int,
        y: int,
        label: str = "",
        duration_s: float = 12.0,
        color: str = "amber",
        size: int = 28,
        ann_id: str = "",
        opacity: float = 1.0,
    ) -> str:
        aid = self._next_ann_id(ann_id)
        self._send(
            cmd="draw",
            id=aid,
            kind="circle",
            x=int(x),
            y=int(y),
            label=label,
            color=color,
            size=int(size),
            duration_s=float(duration_s),
            opacity=max(0.0, min(1.0, float(opacity))),
        )
        return aid

    def draw(
        self,
        kind: str,
        x: int,
        y: int,
        x2: int = 0,
        y2: int = 0,
        w: int = 0,
        h: int = 0,
        text: str = "",
        color: str = "amber",
        size: int = 0,
        duration_s: float = 18.0,
        points: list[tuple[int, int]] | None = None,
        ann_id: str = "",
        opacity: float = 1.0,
    ) -> str:
        """Draw a pointer-independent annotation on screen and return its annotation id."""
        aid = self._next_ann_id(ann_id)
        self._send(
            cmd="draw",
            id=aid,
            kind=str(kind or "text"),
            x=int(x),
            y=int(y),
            x2=int(x2),
            y2=int(y2),
            w=int(w),
            h=int(h),
            label=str(text or ""),
            color=str(color or "amber"),
            size=int(size),
            duration_s=float(duration_s),
            points=[[int(px), int(py)] for px, py in (points or [])],
            opacity=max(0.0, min(1.0, float(opacity))),
        )
        return aid

    def draw_screen(
        self,
        kind: str,
        x: int,
        y: int,
        x2: int = 0,
        y2: int = 0,
        w: int = 0,
        h: int = 0,
        text: str = "",
        color: str = "amber",
        size: int = 0,
        duration_s: float = 18.0,
        points: list[tuple[int, int]] | None = None,
        ann_id: str = "",
        opacity: float = 1.0,
    ) -> str:
        """Backward-compatible wrapper around `draw()`."""
        return self.draw(
            kind=kind,
            x=x,
            y=y,
            x2=x2,
            y2=y2,
            w=w,
            h=h,
            text=text,
            color=color,
            size=size,
            duration_s=duration_s,
            points=points,
            ann_id=ann_id,
            opacity=opacity,
        )

    def erase(
        self,
        ann_id: str = "",
        x: int = 0,
        y: int = 0,
        w: int = 0,
        h: int = 0,
        undo_last: bool = False,
    ) -> None:
        """Remove annotations by id, intersecting screen rect, or undo the most recent one."""
        self._send(
            cmd="erase",
            id=str(ann_id or ""),
            x=int(x),
            y=int(y),
            w=int(w),
            h=int(h),
            undo_last=bool(undo_last),
        )

    def clear_annotations(self) -> None:
        self._send(cmd="clear_annotations")

    def set_monitor_rect(self, x: int, y: int, w: int, h: int) -> None:
        self._monitor_rect = (int(x), int(y), int(w), int(h))
        self._send(cmd="config", monitor_rect=[int(x), int(y), int(w), int(h)])

    def set_theme(self, theme_id: str) -> None:
        self._send(cmd="config", theme=theme_id)

    def set_cursor_style(self, cursor_style: str) -> None:
        self._send(cmd="config", cursor_style=cursor_style)

    def set_replace_cursor(self, enabled: bool) -> None:
        self._replace_system_cursor = bool(enabled)
        self._send(cmd="config", replace_cursor=bool(enabled))

    def set_hud_visible(self, visible: bool) -> None:
        self._send(cmd="config", show_hud=bool(visible))

    def demo_cursor(self, duration_s: float = 3.2) -> None:
        self._send(cmd="demo", duration_s=float(duration_s))

    def close(self) -> None:
        self._send(cmd="quit")
        if self.proc.stdin is not None:
            try:
                self.proc.stdin.close()
            except Exception:
                pass
        if self.proc.poll() is None:
            try:
                self.proc.wait(timeout=1.2)
            except subprocess.TimeoutExpired:
                try:
                    self.proc.terminate()
                    self.proc.wait(timeout=0.6)
                except Exception:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
        if sys.platform == "win32" and self._replace_system_cursor:
            _restore_win_system_cursors()


# ---------------------------------------------------------------------------
# Subprocess: 60 FPS PyQt5 Translucent Click-Through Desktop Canvas
# ---------------------------------------------------------------------------
def _run_qt_overlay(
    theme_id: str,
    cursor_style: str,
    replace_cursor: bool,
    monitor_rect: tuple[int, int, int, int] | None = None,
) -> None:
    import os
    os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)

    # Enable Per-Monitor V2 DPI awareness BEFORE creating QApplication.
    _enable_win_dpi_awareness()

    from PyQt5 import QtCore, QtGui, QtWidgets

    from .cursor_art import (
        CalloutAnnotation,
        ClickRipple,
        annotation_intersects_rect,
        draw_ai_cursor,
        draw_annotations,
        draw_click_ripples,
        draw_comet_trail,
        draw_top_hud,
    )
    from .themes import get_theme

    q: queue.Queue = queue.Queue()

    def reader() -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                q.put(json.loads(line))
            except Exception:
                pass
        q.put({"cmd": "quit"})

    threading.Thread(target=reader, daemon=True).start()

    app = QtWidgets.QApplication(sys.argv[:1])
    sys_cursor = _SystemCursorController()

    class SkydiveOverlayWindow(QtWidgets.QWidget):
        def __init__(self):
            super().__init__()
            self.theme = get_theme(theme_id)
            self.cursor_style = cursor_style
            self.replace_cursor = replace_cursor
            self.show_hud = True

            self.status_text = ""
            self.status_color = self.theme.status_ok
            self.active = False
            self.thinking = False
            self.badge_text = ""
            self.badge_until = 0.0

            self.mon_x = 0.0
            self.mon_y = 0.0
            self.mon_w = 1920.0
            self.mon_h = 1080.0
            self.dpr = 1.0
            self._local_ann_seq = 0

            self.trail: list[tuple[float, float, float]] = []
            self.ripples: list[ClickRipple] = []
            self.annotations: list[CalloutAnnotation] = []
            self.demo_start = 0.0
            self.demo_end = 0.0
            self.demo_last_click = 0.0

            flags = (
                QtCore.Qt.FramelessWindowHint
                | QtCore.Qt.WindowStaysOnTopHint
                | QtCore.Qt.WindowTransparentForInput
                | QtCore.Qt.WindowDoesNotAcceptFocus
                | (QtCore.Qt.Tool if sys.platform == "win32" else QtCore.Qt.X11BypassWindowManagerHint)
            )
            self.setWindowFlags(flags)
            self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
            self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
            self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)

            self._apply_monitor_rect(monitor_rect)
            pt_local = self.mapFromGlobal(QtGui.QCursor.pos())
            self.cur_x = float(pt_local.x())
            self.cur_y = float(pt_local.y())
            self.target_x = self.cur_x
            self.target_y = self.cur_y
            self.last_explicit_move = 0.0
            self.cursor_opacity = 0.0

            self.show()
            self.raise_()
            _make_click_through(int(self.winId()))

            self.timer = QtCore.QTimer(self)
            self.timer.timeout.connect(self._tick)
            self.timer.start(75)

        def _widget_dpr(self, screen: QtGui.QScreen | None = None) -> float:
            try:
                if hasattr(self, "devicePixelRatioF"):
                    v = float(self.devicePixelRatioF())
                    if v > 0.0:
                        return v
            except Exception:
                pass
            if screen is not None:
                try:
                    v = float(screen.devicePixelRatio())
                    if v > 0.0:
                        return v
                except Exception:
                    pass
            return 1.0

        def _apply_monitor_rect(self, rect: tuple[int, int, int, int] | None) -> None:
            screens = list(app.screens())
            chosen = app.primaryScreen()
            if rect is None:
                geo = chosen.geometry() if chosen else QtCore.QRect(0, 0, 1920, 1080)
                self.setGeometry(geo)
                dpr = self._widget_dpr(chosen)
                self.dpr = dpr
                self.mon_x = float(geo.x()) * dpr
                self.mon_y = float(geo.y()) * dpr
                self.mon_w = float(geo.width()) * dpr
                self.mon_h = float(geo.height()) * dpr
                return

            mx, my, mw, mh = (float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3]))
            self.mon_x = mx
            self.mon_y = my
            self.mon_w = mw
            self.mon_h = mh

            best_screen = None
            best_score = float("inf")
            best_scaled = False
            for scr in screens:
                g = scr.geometry()
                sdpr = float(scr.devicePixelRatio() or 1.0)
                raw_score = abs(g.x() - mx) + abs(g.y() - my) + abs(g.width() - mw) + abs(g.height() - mh)
                scaled_score = (
                    abs(g.x() * sdpr - mx)
                    + abs(g.y() * sdpr - my)
                    + abs(g.width() * sdpr - mw)
                    + abs(g.height() * sdpr - mh)
                )
                if raw_score < best_score:
                    best_score = raw_score
                    best_screen = scr
                    best_scaled = False
                if scaled_score < best_score:
                    best_score = scaled_score
                    best_screen = scr
                    best_scaled = True

            if best_screen is not None and best_score <= 16.0:
                geo = best_screen.geometry()
                self.setGeometry(geo)
                if best_scaled:
                    self.dpr = float(best_screen.devicePixelRatio() or self._widget_dpr(best_screen))
                else:
                    self.dpr = self._widget_dpr(best_screen)
                    # If Qt coords match physical rect 1:1, keep dpr at 1.0 for coordinate mapping.
                    if abs(geo.width() - mw) <= 4.0 and abs(geo.height() - mh) <= 4.0:
                        self.dpr = 1.0
            else:
                self.setGeometry(QtCore.QRect(int(mx), int(my), max(1, int(mw)), max(1, int(mh))))
                self.dpr = self._widget_dpr(best_screen or chosen)

        def _to_local(self, x: float, y: float) -> tuple[float, float]:
            dpr = self.dpr if self.dpr > 0.0 else 1.0
            return ((float(x) - self.mon_x) / dpr, (float(y) - self.mon_y) / dpr)

        def _scale_len(self, v: float) -> float:
            dpr = self.dpr if self.dpr > 0.0 else 1.0
            return float(v) / dpr

        def _set_active(self, active: bool) -> None:
            if active and not self.active:
                pt_local = self.mapFromGlobal(QtGui.QCursor.pos())
                self.cur_x = self.target_x = float(pt_local.x())
                self.cur_y = self.target_y = float(pt_local.y())
                self.trail.clear()
                if self.replace_cursor:
                    sys_cursor.hide()
            elif not active and self.active:
                sys_cursor.show()
                self.thinking = False
                self.badge_text = ""
            self.active = active

        def _next_local_id(self, raw_id: str) -> str:
            clean = str(raw_id or "").strip()
            if clean:
                return clean
            self._local_ann_seq += 1
            return f"sub-{self._local_ann_seq}"

        def _tick(self) -> None:
            now = time.perf_counter()
            dirty = False

            while True:
                try:
                    msg = q.get_nowait()
                except queue.Empty:
                    break
                cmd = msg.get("cmd")
                if cmd == "quit":
                    sys_cursor.close()
                    app.quit()
                    return
                elif cmd == "status":
                    self.status_text = msg.get("text", "")
                    self.status_color = msg.get("color", self.theme.status_ok)
                    dirty = True
                elif cmd == "config":
                    if "theme" in msg:
                        self.theme = get_theme(msg["theme"])
                    if "cursor_style" in msg:
                        self.cursor_style = msg["cursor_style"]
                    if "replace_cursor" in msg:
                        self.replace_cursor = bool(msg["replace_cursor"])
                        if self.active:
                            if self.replace_cursor:
                                sys_cursor.hide()
                            else:
                                sys_cursor.show()
                    if "show_hud" in msg:
                        self.show_hud = bool(msg["show_hud"])
                    if "monitor_rect" in msg:
                        mr = msg["monitor_rect"]
                        if isinstance(mr, (list, tuple)) and len(mr) == 4:
                            self._apply_monitor_rect((int(mr[0]), int(mr[1]), int(mr[2]), int(mr[3])))
                            self.raise_()
                            _make_click_through(int(self.winId()))
                    dirty = True
                elif cmd == "cursor_active":
                    self._set_active(bool(msg.get("active", False)))
                    self.thinking = bool(msg.get("thinking", False))
                    b = msg.get("badge", "")
                    if b:
                        self.badge_text = b
                        self.badge_until = now + 2.5
                    elif not self.active:
                        self.badge_text = ""
                    dirty = True
                elif cmd in ("cursor_move", "cursor"):
                    if not self.active:
                        self._set_active(True)
                    lx, ly = self._to_local(float(msg["x"]), float(msg["y"]))
                    self.target_x = lx
                    self.target_y = ly
                    self.last_explicit_move = now
                    b = msg.get("badge", "")
                    if b:
                        self.badge_text = b
                        self.badge_until = now + 1.4
                    dirty = True
                elif cmd == "ripple":
                    rx, ry = self._to_local(float(msg["x"]), float(msg["y"]))
                    lbl = msg.get("label", "")
                    if not self.active:
                        self._set_active(True)
                    self.target_x = rx
                    self.target_y = ry
                    self.last_explicit_move = now
                    self.ripples.append(ClickRipple(rx, ry, now, 0.55, lbl))
                    if lbl:
                        self.badge_text = lbl
                        self.badge_until = now + 1.15
                    dirty = True
                elif cmd in ("annotate", "draw"):
                    # Pointer-independent: never hides/moves OS cursor or activates AI pointer.
                    lx, ly = self._to_local(float(msg.get("x", 0)), float(msg.get("y", 0)))
                    raw_x2 = float(msg.get("x2", 0))
                    raw_y2 = float(msg.get("y2", 0))
                    if raw_x2 != 0.0 or raw_y2 != 0.0:
                        lx2, ly2 = self._to_local(raw_x2, raw_y2)
                    else:
                        lx2, ly2 = 0.0, 0.0
                    lw = self._scale_len(float(msg.get("w", 0)))
                    lh = self._scale_len(float(msg.get("h", 0)))
                    pts_raw = msg.get("points") or []
                    pts = [
                        self._to_local(float(pt[0]), float(pt[1]))
                        for pt in pts_raw
                        if isinstance(pt, (list, tuple)) and len(pt) >= 2
                    ]
                    aid = self._next_local_id(msg.get("id", ""))
                    self.annotations.append(
                        CalloutAnnotation(
                            x=lx,
                            y=ly,
                            label=str(msg.get("label", msg.get("text", ""))),
                            born=now,
                            duration=float(msg.get("duration_s", 18.0 if cmd == "draw" else 12.0)),
                            kind=str(msg.get("kind", "circle")),
                            x2=lx2,
                            y2=ly2,
                            w=lw,
                            h=lh,
                            color=str(msg.get("color", "amber")),
                            size=int(msg.get("size", 0)),
                            points=pts,
                            id=aid,
                            opacity=max(0.0, min(1.0, float(msg.get("opacity", 1.0)))),
                        )
                    )
                    dirty = True
                elif cmd in ("erase", "erase_region"):
                    # Pointer-independent eraser.
                    target_id = str(msg.get("id", "") or "").strip()
                    ew = float(msg.get("w", 0))
                    eh = float(msg.get("h", 0))
                    if target_id:
                        before = len(self.annotations)
                        self.annotations = [a for a in self.annotations if a.id != target_id]
                        if len(self.annotations) != before:
                            dirty = True
                    elif ew > 0.0 and eh > 0.0:
                        lx, ly = self._to_local(float(msg.get("x", 0)), float(msg.get("y", 0)))
                        lw = self._scale_len(ew)
                        lh = self._scale_len(eh)
                        before = len(self.annotations)
                        self.annotations = [
                            a for a in self.annotations
                            if not annotation_intersects_rect(a, lx, ly, lw, lh)
                        ]
                        if len(self.annotations) != before:
                            dirty = True
                    elif msg.get("undo_last"):
                        if self.annotations:
                            self.annotations.pop()
                            dirty = True
                elif cmd == "clear_annotations":
                    if self.annotations:
                        self.annotations.clear()
                        dirty = True
                elif cmd == "demo":
                    dur = max(1.5, float(msg.get("duration_s", 3.2)))
                    self.demo_start = now
                    self.demo_end = now + dur
                    self.demo_last_click = 0.0
                    self._set_active(True)
                    self.status_text = f"Poltermouse · {self.cursor_style.title()} Cursor"
                    self.status_color = self.theme.status_ok
                    dirty = True

            # Demo animation (glides a graceful figure-8 near screen center with clicks)
            if self.demo_end > 0:
                if now < self.demo_end:
                    cx = self.width() * 0.52
                    cy = self.height() * 0.48
                    t = (now - self.demo_start) * 2.1
                    self.target_x = cx + math.sin(t) * 220.0
                    self.target_y = cy + math.sin(t * 2.0) * 95.0
                    self.last_explicit_move = now
                    self.thinking = (now - self.demo_start) < 0.7
                    self.badge_text = "Poltermouse · Thinking" if self.thinking else "Poltermouse · Gliding"
                    self.badge_until = now + 0.5
                    if now - self.demo_last_click > 0.95 and (now - self.demo_start) > 0.7:
                        self.demo_last_click = now
                        self.ripples.append(ClickRipple(self.cur_x, self.cur_y, now, 0.58, "Click"))
                        self.badge_text = "Poltermouse · Click"
                        self.badge_until = now + 0.6
                    dirty = True
                else:
                    self.demo_end = 0.0
                    self._set_active(False)
                    self.status_text = ""
                    dirty = True

            # Track OS cursor position when active and no explicit move is mid-flight
            if self.active:
                if now - self.last_explicit_move > 0.14:
                    pt_local = self.mapFromGlobal(QtGui.QCursor.pos())
                    self.target_x = float(pt_local.x())
                    self.target_y = float(pt_local.y())
                dx = self.target_x - self.cur_x
                dy = self.target_y - self.cur_y
                dist = math.hypot(dx, dy)
                if dist > 0.4:
                    alpha = 0.42 if dist < 600 else 0.55
                    self.cur_x += dx * alpha
                    self.cur_y += dy * alpha
                    self.trail.append((self.cur_x, self.cur_y, now))
                    if len(self.trail) > 26:
                        self.trail = self.trail[-26:]
                    dirty = True
                if self.cursor_opacity < 1.0:
                    self.cursor_opacity = min(1.0, self.cursor_opacity + 0.18)
                    dirty = True
                dirty = True  # keep subtle aura/spinner breathing at 60fps while active
            else:
                if self.cursor_opacity > 0.0:
                    self.cursor_opacity = max(0.0, self.cursor_opacity - 0.16)
                    dirty = True

            # Expire old trail segments, ripples, annotations, and badges
            if self.trail:
                self.trail = [pt for pt in self.trail if now - pt[2] <= 0.36]
                dirty = True
            if self.ripples:
                self.ripples = [r for r in self.ripples if now - r.born <= r.duration]
                dirty = True
            annotations_animating = False
            if self.annotations:
                before = len(self.annotations)
                self.annotations = [
                    a for a in self.annotations
                    if a.duration <= 0 or (now - a.born) <= a.duration
                ]
                if len(self.annotations) != before:
                    dirty = True
                for a in self.annotations:
                    age = now - a.born
                    entering = age < 0.45
                    fading = a.duration > 0 and age >= (a.duration - 0.55)
                    if entering or fading:
                        annotations_animating = True
                        dirty = True
                        break
            if self.badge_text and now > self.badge_until:
                self.badge_text = ""
                dirty = True
            if self.show_hud and self.status_text:
                dirty = True

            # Adaptive refresh:
            #  - 16 ms (~60 FPS) when actively animating cursor/ripples/HUD/entering/fading annotations
            #  - 250 ms when only static persistent annotations exist (near-0% idle CPU)
            #  - 75 ms command poll when completely empty
            has_fast_visuals = (
                self.active
                or self.cursor_opacity > 0.01
                or bool(self.trail)
                or bool(self.ripples)
                or annotations_animating
                or (self.show_hud and bool(self.status_text))
                or (self.demo_end > 0)
            )
            if has_fast_visuals:
                desired_ms = 16
            elif self.annotations:
                desired_ms = 250
            else:
                desired_ms = 75
            if self.timer.interval() != desired_ms:
                self.timer.setInterval(desired_ms)

            if dirty:
                self.update()

        def paintEvent(self, _ev) -> None:
            now = time.perf_counter()
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

            if self.trail:
                draw_comet_trail(p, self.trail, now, self.theme, self.cursor_style)
            if self.ripples:
                draw_click_ripples(p, self.ripples, now, self.theme, self.cursor_style)
            if self.annotations:
                draw_annotations(p, self.annotations, now, self.theme)
            if self.cursor_opacity > 0.01:
                draw_ai_cursor(
                    p,
                    self.cur_x,
                    self.cur_y,
                    now,
                    self.theme,
                    style=self.cursor_style,
                    badge_text=self.badge_text,
                    thinking=self.thinking,
                    opacity=self.cursor_opacity,
                )
            if self.show_hud and self.status_text:
                draw_top_hud(p, self.width(), self.status_text, self.status_color, now, self.theme)
            p.end()

        def closeEvent(self, ev) -> None:
            sys_cursor.close()
            super().closeEvent(ev)

    win = SkydiveOverlayWindow()
    try:
        app.exec_()
    finally:
        sys_cursor.close()
        del win


def _run_overlay_process() -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--theme", default="graphite")
    ap.add_argument("--cursor", default="skydive")
    ap.add_argument("--replace-cursor", default="1")
    ap.add_argument("--monitor-rect", default="")
    args, _ = ap.parse_known_args()

    mon_rect = _parse_monitor_rect(args.monitor_rect)
    _run_qt_overlay(args.theme, args.cursor, args.replace_cursor != "0", monitor_rect=mon_rect)


if __name__ == "__main__":
    _run_overlay_process()
