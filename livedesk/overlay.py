"""Skydive-style 60 FPS animated AI cursor & click-through desktop overlay (Linux X11 + Windows).

Runs in an isolated PyQt5 subprocess (`python -m livedesk.overlay`) communicating
over non-blocking JSON-lines stdin so it never interferes with the main app loop
and works identically from GUI, CLI, Voice, and Benchmark runners.

Features:
  - Replaces the system pointer while LiveDesk is operating (crash-safe XFixesHideCursor
    on Linux X11; SetSystemCursor + SPI_SETCURSORS restore on Windows)
  - 60 FPS antialiased glowing vector AI cursor (Aurora / Prism / Reticle styles)
  - Silky smooth cubic glide + tapering luminous comet trail
  - Concentric click-burst ripples + sparkle rays + compact frosted action badge
  - Sleek top-center Skydive status capsule + pulsing `annotate(x, y, label)` callouts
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
def _make_click_through(win_id: int) -> None:
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            hwnd = int(win_id)
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_NOACTIVATE = 0x08000000
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(
                hwnd,
                GWL_EXSTYLE,
                style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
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


# ---------------------------------------------------------------------------
# Crash-safe OS cursor hide/show while LiveDesk AI cursor is active
# ---------------------------------------------------------------------------
class _SystemCursorController:
    """Hides the standard OS pointer while LiveDesk draws its glowing AI cursor."""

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
                # Create a 32x32 completely transparent cursor and apply to OCR_NORMAL (32512)
                and_mask = (ctypes.c_ubyte * 128)(*([0xFF] * 128))
                xor_mask = (ctypes.c_ubyte * 128)(*([0x00] * 128))
                user32.CreateCursor.argtypes = [
                    ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                    ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                ]
                user32.CreateCursor.restype = ctypes.c_void_p
                user32.SetSystemCursor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
                for cid in (32512, 32513, 32649):  # Arrow, IBeam, Hand
                    hcur = user32.CreateCursor(None, 0, 0, 32, 32, and_mask, xor_mask)
                    if hcur:
                        user32.SetSystemCursor(hcur, cid)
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
            try:
                SPI_SETCURSORS = 0x0057
                ctypes.windll.user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0)
            except Exception:
                pass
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
# Controller (used by SkydiveEngine & LiveDeskApp)
# ---------------------------------------------------------------------------
class Overlay:
    """Non-blocking JSON-lines IPC controller for the 60 FPS AI cursor & HUD subprocess."""

    def __init__(
        self,
        theme_id: str = "graphite",
        cursor_style: str = "skydive",
        replace_system_cursor: bool = True,
    ):
        self.proc = subprocess.Popen(
            [
                sys.executable, "-m", "livedesk.overlay",
                "--theme", theme_id,
                "--cursor", cursor_style,
                "--replace-cursor", "1" if replace_system_cursor else "0",
            ],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )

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

    def annotate(self, x: int, y: int, label: str = "", duration_s: float = 12.0, color: str = "amber", size: int = 28) -> None:
        self._send(
            cmd="draw",
            kind="circle",
            x=int(x),
            y=int(y),
            label=label,
            color=color,
            size=int(size),
            duration_s=float(duration_s),
        )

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
    ) -> None:
        self._send(
            cmd="draw",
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
            points=points or [],
        )

    def clear_annotations(self) -> None:
        self._send(cmd="clear_annotations")

    def set_theme(self, theme_id: str) -> None:
        self._send(cmd="config", theme=theme_id)

    def set_cursor_style(self, cursor_style: str) -> None:
        self._send(cmd="config", cursor_style=cursor_style)

    def set_replace_cursor(self, enabled: bool) -> None:
        self._send(cmd="config", replace_cursor=bool(enabled))

    def set_hud_visible(self, visible: bool) -> None:
        self._send(cmd="config", show_hud=bool(visible))

    def demo_cursor(self, duration_s: float = 3.2) -> None:
        self._send(cmd="demo", duration_s=float(duration_s))

    def close(self) -> None:
        self._send(cmd="quit")
        if self.proc.poll() is None:
            try:
                self.proc.wait(timeout=1.2)
            except subprocess.TimeoutExpired:
                self.proc.terminate()


# ---------------------------------------------------------------------------
# Subprocess: 60 FPS PyQt5 Translucent Click-Through Desktop Canvas
# ---------------------------------------------------------------------------
def _run_qt_overlay(theme_id: str, cursor_style: str, replace_cursor: bool) -> None:
    import os
    os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
    from PyQt5 import QtCore, QtGui, QtWidgets

    from .cursor_art import (
        CalloutAnnotation,
        ClickRipple,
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

            pt = QtGui.QCursor.pos()
            self.cur_x = float(pt.x())
            self.cur_y = float(pt.y())
            self.target_x = self.cur_x
            self.target_y = self.cur_y
            self.last_explicit_move = 0.0
            self.cursor_opacity = 0.0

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

            screen = app.primaryScreen()
            geo = screen.geometry() if screen else QtCore.QRect(0, 0, 1920, 1080)
            self.setGeometry(geo)
            self.show()
            self.raise_()
            _make_click_through(int(self.winId()))

            self.timer = QtCore.QTimer(self)
            self.timer.timeout.connect(self._tick)
            self.timer.start(16)  # ~60 FPS

        def _set_active(self, active: bool) -> None:
            if active and not self.active:
                pt = QtGui.QCursor.pos()
                self.cur_x = self.target_x = float(pt.x())
                self.cur_y = self.target_y = float(pt.y())
                self.trail.clear()
                if self.replace_cursor:
                    sys_cursor.hide()
            elif not active and self.active:
                sys_cursor.show()
                self.thinking = False
                self.badge_text = ""
            self.active = active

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
                elif cmd == "cursor_move":
                    if not self.active:
                        self._set_active(True)
                    self.target_x = float(msg["x"])
                    self.target_y = float(msg["y"])
                    self.last_explicit_move = now
                    b = msg.get("badge", "")
                    if b:
                        self.badge_text = b
                        self.badge_until = now + 1.4
                    dirty = True
                elif cmd == "ripple":
                    rx, ry = float(msg["x"]), float(msg["y"])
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
                    pts_raw = msg.get("points") or []
                    pts = [(float(pt[0]), float(pt[1])) for pt in pts_raw if isinstance(pt, (list, tuple)) and len(pt) >= 2]
                    self.annotations.append(
                        CalloutAnnotation(
                            x=float(msg.get("x", 0)),
                            y=float(msg.get("y", 0)),
                            label=str(msg.get("label", msg.get("text", ""))),
                            born=now,
                            duration=float(msg.get("duration_s", 18.0 if cmd == "draw" else 12.0)),
                            kind=str(msg.get("kind", "circle")),
                            x2=float(msg.get("x2", 0)),
                            y2=float(msg.get("y2", 0)),
                            w=float(msg.get("w", 0)),
                            h=float(msg.get("h", 0)),
                            color=str(msg.get("color", "amber")),
                            size=int(msg.get("size", 0)),
                            points=pts or None,
                        )
                    )
                    dirty = True
                elif cmd == "clear_annotations":
                    self.annotations.clear()
                    dirty = True
                elif cmd == "demo":
                    dur = max(1.5, float(msg.get("duration_s", 3.2)))
                    self.demo_start = now
                    self.demo_end = now + dur
                    self.demo_last_click = 0.0
                    self._set_active(True)
                    self.status_text = f"LiveDesk · {self.cursor_style.title()} Cursor"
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
                    self.badge_text = "LiveDesk · Thinking" if self.thinking else "LiveDesk · Gliding"
                    self.badge_until = now + 0.5
                    if now - self.demo_last_click > 0.95 and (now - self.demo_start) > 0.7:
                        self.demo_last_click = now
                        self.ripples.append(ClickRipple(self.cur_x, self.cur_y, now, 0.58, "Click"))
                        self.badge_text = "LiveDesk · Click"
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
                    pt = QtGui.QCursor.pos()
                    self.target_x = float(pt.x())
                    self.target_y = float(pt.y())
                # Smooth spring interpolation toward target
                dx = self.target_x - self.cur_x
                dy = self.target_y - self.cur_y
                dist = math.hypot(dx, dy)
                if dist > 0.4:
                    # Fast exponential ease: covers 90% in ~55ms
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
            if self.annotations:
                self.annotations = [
                    a for a in self.annotations
                    if a.duration <= 0 or (now - a.born) <= a.duration
                ]
                dirty = True
            if self.badge_text and now > self.badge_until:
                self.badge_text = ""
                dirty = True
            if self.show_hud and self.status_text:
                dirty = True

            # Adaptive refresh: 60 FPS only when animating; 0 repaints & 75ms poll when completely idle!
            has_visuals = (
                self.active
                or self.cursor_opacity > 0.01
                or bool(self.trail)
                or bool(self.ripples)
                or bool(self.annotations)
                or (self.show_hud and bool(self.status_text))
                or (self.demo_end > 0)
            )
            desired_ms = 16 if has_visuals else 75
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
    args, _ = ap.parse_known_args()

    _run_qt_overlay(args.theme, args.cursor, args.replace_cursor != "0")


if __name__ == "__main__":
    _run_overlay_process()
