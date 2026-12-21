"""Poltermouse Circular Top-of-Screen Animated Live Orb (60 FPS, Cross-Platform).

Appears centered at the top of the screen whenever GPT-Live Voice is active
(or when running live desktop tasks), morphing smoothly at 60 FPS to reflect
exactly what Poltermouse is doing:
  - connecting : rotating orbital arc
  - listening  : live mic-reactive acoustic bars & concentric breath rings
  - speaking   : flowing harmonic wave ribbons synced to speaker output amplitude
  - thinking   : dual counter-rotating orbital crescents & luminous breathing core
  - acting     : emerald precision ring + sculpted pointer glyph + live action caption
  - paused     : amber breathing ring + pause glyph (mid-stream speech interruption)
  - muted      : quiet matte orb with muted-mic indicator
  - stopped    : brief coral flash

Interactions:
  - Click       : toggle Mute / Unmute
  - Double-click: open / focus Poltermouse Studio
  - Drag        : reposition anywhere on screen
  - Right-click : quick menu (Mute, Stop Task, Open Studio, Disconnect Live)
"""
from __future__ import annotations

import math
import sys
import time

from PyQt5 import QtCore, QtGui, QtWidgets

from .themes import Theme, get_theme, ui_font_family


def _qcolor(hex_c: str, alpha: int = 255) -> QtGui.QColor:
    c = QtGui.QColor(hex_c)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


class LiveOrbWidget(QtWidgets.QWidget):
    """Frameless, translucent, always-on-top circular Live status orb."""

    toggle_mute = QtCore.pyqtSignal()
    stop_task = QtCore.pyqtSignal()
    clear_drawings = QtCore.pyqtSignal()
    open_studio = QtCore.pyqtSignal()
    open_settings = QtCore.pyqtSignal()
    disconnect_live = QtCore.pyqtSignal()
    quit_app = QtCore.pyqtSignal()

    def __init__(self, theme: Theme | None = None, parent=None):
        super().__init__(parent)
        self.theme = theme or get_theme("graphite")
        self._state = "listening"   # connecting | listening | speaking | thinking | acting | paused | muted | stopped
        self._label = "Listening"
        self._mic_level = 0.0
        self._spk_level = 0.0
        self._smooth_lvl = 0.0
        self._hovered = False
        self._drag_origin: QtCore.QPoint | None = None
        self._drag_moved = False
        self._custom_pos = False
        self._monitor_rect: tuple[int, int, int, int] | None = None
        self._t0 = time.perf_counter()

        self._click_timer = QtCore.QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(200)
        self._click_timer.timeout.connect(self.toggle_mute.emit)

        flags = (
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.WindowDoesNotAcceptFocus
            | QtCore.Qt.Tool
        )
        self.setWindowFlags(flags)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setToolTip("Poltermouse Live · Click: Mute · Double-click: Command Bar · Right-click: Menu · Drag: Move")
        self.setFixedSize(176, 128)

        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(38)  # adaptive 8-45 FPS (low CPU, silky animation)

    # ------------------------------------------------------------ Public API
    def set_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.update()

    def set_state(self, state: str, label: str = "") -> None:
        self._state = state or "listening"
        if label:
            self._label = label[:22]
        else:
            defaults = {
                "idle": "Ready",
                "connecting": "Connecting",
                "listening": "Listening",
                "speaking": "Speaking",
                "thinking": "Thinking",
                "working": "Working",
                "acting": "Acting",
                "paused": "Paused",
                "error": "Error",
                "muted": "Muted",
                "stopped": "Stopped",
            }
            self._label = defaults.get(self._state, self._state.title())
        if self._state in ("speaking", "acting", "working", "thinking", "connecting"):
            desired_ms = 22
        elif self._state in ("muted", "paused", "error", "idle"):
            desired_ms = 120
        else:
            desired_ms = 38
        if self._timer.interval() != desired_ms:
            self._timer.setInterval(desired_ms)
        self.update()

    def set_levels(self, mic_level: float, speaker_level: float) -> None:
        self._mic_level = max(0.0, min(1.0, float(mic_level)))
        self._spk_level = max(0.0, min(1.0, float(speaker_level)))

    def place_top_center(self, monitor_rect: tuple[int, int, int, int] | None = None) -> None:
        if monitor_rect is not None and len(monitor_rect) == 4:
            self._monitor_rect = (
                int(monitor_rect[0]),
                int(monitor_rect[1]),
                int(monitor_rect[2]),
                int(monitor_rect[3]),
            )
        if self._custom_pos:
            return
        top_y = 14 if sys.platform == "win32" else 34
        rect = self._monitor_rect
        if rect is not None:
            mx, my, mw, mh = rect
            # Map physical rect to Qt screen logical coords if a scaled screen matches.
            best_scr = None
            best_score = float("inf")
            best_scaled = False
            for scr in QtWidgets.QApplication.screens():
                sg = scr.geometry()
                dpr = float(scr.devicePixelRatio() or 1.0)
                raw_score = abs(sg.x() - mx) + abs(sg.y() - my) + abs(sg.width() - mw) + abs(sg.height() - mh)
                scaled_score = (
                    abs(sg.x() * dpr - mx)
                    + abs(sg.y() * dpr - my)
                    + abs(sg.width() * dpr - mw)
                    + abs(sg.height() * dpr - mh)
                )
                if raw_score < best_score:
                    best_score = raw_score
                    best_scr = scr
                    best_scaled = False
                if scaled_score < best_score:
                    best_score = scaled_score
                    best_scr = scr
                    best_scaled = True
            if best_scr is not None and best_score <= 16.0:
                g = best_scr.geometry()
                self.move(g.x() + (g.width() - self.width()) // 2, g.y() + top_y)
                return
            if best_scr is not None and best_scaled:
                dpr = float(best_scr.devicePixelRatio() or 1.0)
                rx, ry, rw = int(round(mx / dpr)), int(round(my / dpr)), int(round(mw / dpr))
                self.move(rx + (rw - self.width()) // 2, ry + top_y)
                return
            self.move(mx + (mw - self.width()) // 2, my + top_y)
            return
        sc = QtWidgets.QApplication.primaryScreen()
        if sc:
            g = sc.geometry()
            self.move(g.x() + (g.width() - self.width()) // 2, g.y() + top_y)

    def show_orb(self, monitor_rect: tuple[int, int, int, int] | None = None) -> None:
        self.place_top_center(monitor_rect=monitor_rect)
        self.show()
        self.raise_()

    # ------------------------------------------------------------ Animation Tick
    def _tick(self) -> None:
        if not self.isVisible():
            return
        target = self._spk_level if self._state == "speaking" else self._mic_level
        self._smooth_lvl += (target - self._smooth_lvl) * 0.28
        self.update()

    # ------------------------------------------------------------ Paint (60 FPS)
    def paintEvent(self, _ev) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)

        now = time.perf_counter() - self._t0
        st = self._state
        lvl = self._smooth_lvl
        cx = self.width() / 2.0
        cy = 50.0
        R = 29.0
        pulse = 0.5 + 0.5 * math.sin(now * 3.4)

        # Pick subtle state ring accent (restrained Apple/Skydive palette)
        if st in ("acting", "working"):
            ring_hex = self.theme.status_ok      # crisp emerald while operating desktop
        elif st == "paused":
            ring_hex = self.theme.status_warn    # steady amber ring when paused
        elif st == "error":
            ring_hex = "#fb7185"                 # crisp coral/red error indicator
        elif st == "stopped":
            ring_hex = self.theme.status_err     # coral flash on stop
        elif st == "speaking":
            ring_hex = "#ffffff"
        elif st == "thinking":
            ring_hex = "#e4e4e7"
        elif st == "muted":
            ring_hex = "#71717a"
        else:
            ring_hex = "#f4f4f5"

        # 1. Soft ambient outer aura / state-reactive waves
        if st == "listening":
            for k in range(2):
                wave = (now * 0.75 + k * 0.5) % 1.0
                rad = R + 2.0 + (12.0 + 10.0 * lvl) * wave
                alpha = int((1.0 - wave) * (50 + 95 * lvl))
                p.setPen(QtGui.QPen(_qcolor(ring_hex, alpha), 1.4))
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)
        elif st == "speaking":
            for k in range(3):
                wave = (now * 1.15 + k / 3.0) % 1.0
                rad = R + 2.0 + (14.0 + 12.0 * lvl) * wave
                alpha = int((1.0 - wave) * (65 + 110 * lvl))
                p.setPen(QtGui.QPen(_qcolor("#ffffff", alpha), 1.6))
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)
        elif st in ("acting", "working"):
            wave = (now * 1.35) % 1.0
            rad = R + 3.0 + 13.0 * wave
            p.setPen(QtGui.QPen(_qcolor(ring_hex, int((1.0 - wave) * 145)), 1.8))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)
        elif st == "paused":
            # Steady amber halo ring
            rad = R + 5.5
            p.setPen(QtGui.QPen(_qcolor(ring_hex, 155), 2.0))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)
        elif st == "error":
            # Crisp steady coral/red halo ring
            rad = R + 5.5
            p.setPen(QtGui.QPen(_qcolor(ring_hex, 195), 2.0))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)

        # Soft diffused radial glow behind sphere
        aura_r = R + 12.0 + (4.0 * lvl if st in ("listening", "speaking") else (3.0 if st in ("paused", "error") else 2.5 * pulse))
        aura_alpha = 78 if st == "error" else (70 if st == "paused" else (58 if st != "muted" else 18))
        g_aura = QtGui.QRadialGradient(cx, cy, aura_r)
        g_aura.setColorAt(0.55, _qcolor(ring_hex, aura_alpha))
        g_aura.setColorAt(1.0, _qcolor(ring_hex, 0))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(g_aura)
        p.drawEllipse(QtCore.QPointF(cx, cy), aura_r, aura_r)

        # Realistic elevation drop shadow
        p.setBrush(QtGui.QColor(0, 0, 0, 115))
        p.drawEllipse(QtCore.QPointF(cx, cy + 3.5), R + 0.5, R + 0.5)

        # 2. Main Sculptural Circular Glass Sphere
        sphere_rect = QtCore.QRectF(cx - R, cy - R, R * 2.0, R * 2.0)
        g_sph = QtGui.QRadialGradient(cx - R * 0.28, cy - R * 0.32, R * 1.45)
        if st == "speaking":
            g_sph.setColorAt(0.0, QtGui.QColor("#36363e"))
            g_sph.setColorAt(0.65, QtGui.QColor("#18181c"))
            g_sph.setColorAt(1.0, QtGui.QColor("#0d0d10"))
        elif st in ("acting", "working"):
            g_sph.setColorAt(0.0, QtGui.QColor("#1d2c26"))
            g_sph.setColorAt(0.65, QtGui.QColor("#111715"))
            g_sph.setColorAt(1.0, QtGui.QColor("#0a0d0c"))
        elif st == "paused":
            g_sph.setColorAt(0.0, QtGui.QColor("#332919"))
            g_sph.setColorAt(0.65, QtGui.QColor("#1a1611"))
            g_sph.setColorAt(1.0, QtGui.QColor("#0e0c0a"))
        elif st == "error":
            g_sph.setColorAt(0.0, QtGui.QColor("#381d23"))
            g_sph.setColorAt(0.65, QtGui.QColor("#1d1114"))
            g_sph.setColorAt(1.0, QtGui.QColor("#0f090b"))
        elif st == "muted":
            g_sph.setColorAt(0.0, QtGui.QColor("#242428"))
            g_sph.setColorAt(1.0, QtGui.QColor("#121215"))
        else:
            g_sph.setColorAt(0.0, QtGui.QColor("#2b2b31"))
            g_sph.setColorAt(0.62, QtGui.QColor("#151518"))
            g_sph.setColorAt(1.0, QtGui.QColor("#0b0b0d"))

        p.setBrush(g_sph)
        border_a = 225 if self._hovered else 175
        p.setPen(QtGui.QPen(_qcolor(ring_hex, border_a), 1.4))
        p.drawEllipse(sphere_rect)

        # Subtle top specular glass reflection arc
        p.save()
        clip = QtGui.QPainterPath()
        clip.addEllipse(sphere_rect.adjusted(1.5, 1.5, -1.5, -1.5))
        p.setClipPath(clip)

        g_spec = QtGui.QLinearGradient(cx, cy - R, cx, cy)
        g_spec.setColorAt(0.0, QtGui.QColor(255, 255, 255, 42))
        g_spec.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(g_spec)
        p.drawEllipse(QtCore.QRectF(cx - R * 0.72, cy - R * 0.92, R * 1.44, R * 0.85))

        # 3. State-Specific Interior Living Animation
        if st == "listening":
            # 5 silky vertical acoustic bars reacting smoothly to mic_level
            n_bars = 5
            bw = 3.2
            gap = 4.0
            total_w = n_bars * bw + (n_bars - 1) * gap
            x0 = cx - total_w / 2.0
            for i in range(n_bars):
                env = math.sin(math.pi * (i + 0.5) / n_bars)
                idle_wave = 0.5 + 0.5 * math.sin(now * 4.2 + i * 0.95)
                h_norm = (0.18 + 0.82 * max(lvl * 1.45, 0.16 * idle_wave)) * env
                bh = max(4.0, min(28.0, h_norm * 28.0))
                p.setBrush(_qcolor("#f4f4f5", int(185 + 70 * env)))
                p.drawRoundedRect(QtCore.QRectF(x0 + i * (bw + gap), cy - bh / 2.0, bw, bh), bw / 2.0, bw / 2.0)

        elif st == "speaking":
            # Flowing layered harmonic wave ribbons synced to speaker output
            amp = 4.5 + 11.5 * max(lvl, 0.25 + 0.2 * pulse)
            for layer, (alpha, freq, speed, width) in enumerate([
                (230, 0.14, 7.5, 2.2),
                (125, 0.19, -5.8, 1.5),
            ]):
                path = QtGui.QPainterPath()
                steps = 28
                for k in range(steps + 1):
                    u = k / steps
                    wx = (cx - R + 4.0) + u * (2.0 * R - 8.0)
                    env = math.sin(math.pi * u)
                    wy = cy + math.sin(wx * freq + now * speed + layer * 1.4) * amp * env
                    if k == 0:
                        path.moveTo(wx, wy)
                    else:
                        path.lineTo(wx, wy)
                p.setPen(QtGui.QPen(_qcolor("#ffffff", alpha), width, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawPath(path)

        elif st in ("thinking", "connecting"):
            # Dual counter-rotating orbital crescents + soft breathing core
            core_r = 5.0 + 2.5 * pulse
            g_core = QtGui.QRadialGradient(cx, cy, core_r * 2.2)
            g_core.setColorAt(0.0, _qcolor("#ffffff", int(170 + 75 * pulse)))
            g_core.setColorAt(1.0, _qcolor("#ffffff", 0))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(g_core)
            p.drawEllipse(QtCore.QPointF(cx, cy), core_r * 2.0, core_r * 2.0)

            arc_r1 = QtCore.QRectF(cx - 17, cy - 17, 34, 34)
            arc_r2 = QtCore.QRectF(cx - 11.5, cy - 11.5, 23, 23)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(_qcolor("#ffffff", 225), 2.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawArc(arc_r1, int((now * 210) % 360) * 16, 115 * 16)
            p.setPen(QtGui.QPen(_qcolor("#a1a1aa", 190), 1.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawArc(arc_r2, int((-now * 280) % 360) * 16, 95 * 16)

        elif st in ("acting", "working"):
            # Crisp sculpted pointer glyph + precision orbiting spark dot
            s_off = math.sin(now * 6.0) * 1.4
            px0, py0 = cx - 6.5 + s_off * 0.4, cy - 9.5 + s_off * 0.4
            ptr = QtGui.QPainterPath()
            ptr.moveTo(px0, py0)
            ptr.lineTo(px0 + 14.5, py0 + 10.6)
            ptr.quadTo(px0 + 8.8, py0 + 11.0, px0 + 7.8, py0 + 12.1)
            ptr.quadTo(px0 + 6.8, py0 + 13.3, px0 + 4.3, py0 + 18.6)
            ptr.closeSubpath()
            p.setBrush(QtGui.QColor("#ffffff"))
            p.setPen(QtGui.QPen(_qcolor(ring_hex, 230), 1.1, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.drawPath(ptr)

            # Orbiting precision emerald spark around inside rim
            ang = now * 3.8
            sx = cx + math.cos(ang) * (R - 5.5)
            sy = cy + math.sin(ang) * (R - 5.5)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_qcolor(ring_hex, 255))
            p.drawEllipse(QtCore.QPointF(sx, sy), 2.8, 2.8)

        elif st == "paused":
            # Clean two-bar pause glyph
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_qcolor(ring_hex, 245))
            p.drawRoundedRect(QtCore.QRectF(cx - 7.5, cy - 9.0, 4.8, 18.0), 2.4, 2.4)
            p.drawRoundedRect(QtCore.QRectF(cx + 2.7, cy - 9.0, 4.8, 18.0), 2.4, 2.4)

        elif st == "error":
            # Crisp exclamation indicator
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_qcolor(ring_hex, 250))
            p.drawRoundedRect(QtCore.QRectF(cx - 2.3, cy - 11.0, 4.6, 13.5), 2.3, 2.3)
            p.drawEllipse(QtCore.QPointF(cx, cy + 8.0), 2.6, 2.6)

        elif st == "idle":
            # Calm steady center dot
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_qcolor(ring_hex, 215))
            p.drawEllipse(QtCore.QPointF(cx, cy), 5.0, 5.0)

        elif st == "muted":
            # Minimal muted-mic icon
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor("#a1a1aa"), 1.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawRoundedRect(QtCore.QRectF(cx - 4.0, cy - 9.5, 8.0, 12.5), 4.0, 4.0)
            p.drawArc(QtCore.QRectF(cx - 8.5, cy - 5.0, 17.0, 13.0), 180 * 16, 180 * 16)
            p.drawLine(QtCore.QPointF(cx, cy + 8.0), QtCore.QPointF(cx, cy + 12.0))
            p.setPen(QtGui.QPen(QtGui.QColor("#ef4444"), 2.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(cx - 10.0, cy - 10.0), QtCore.QPointF(cx + 10.0, cy + 10.0))

        else:
            # Stopped / idle square
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_qcolor(ring_hex, 235))
            p.drawRoundedRect(QtCore.QRectF(cx - 6.5, cy - 6.5, 13.0, 13.0), 3.0, 3.0)

        p.restore()

        # 4. Crisp Floating State Pill Below Orb
        if self._label:
            font = QtGui.QFont(ui_font_family(), 8)
            font.setWeight(QtGui.QFont.DemiBold)
            p.setFont(font)
            fm = QtGui.QFontMetrics(font)
            txt = self._label
            tw = fm.horizontalAdvance(txt)
            pw = min(self.width() - 10, tw + 26)
            ph = 22
            px = (self.width() - pw) / 2.0
            py = cy + R + 10.0
            rect = QtCore.QRectF(px, py, pw, ph)

            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(0, 0, 0, 95))
            p.drawRoundedRect(rect.translated(0, 1.5), 11, 11)

            p.setBrush(_qcolor(self.theme.hud_bg, 236))
            p.setPen(QtGui.QPen(_qcolor(self.theme.hud_border, 220), 1.0))
            p.drawRoundedRect(rect, 11, 11)

            # Tiny live state indicator dot
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_qcolor(ring_hex, 245))
            p.drawEllipse(QtCore.QPointF(px + 10.5, py + ph / 2.0), 2.7, 2.7)

            p.setPen(_qcolor(self.theme.hud_text, 245))
            p.drawText(
                QtCore.QRectF(px + 16.0, py, pw - 20.0, ph),
                QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                txt,
            )

        p.end()

    # ------------------------------------------------------------ Pointer Events
    def enterEvent(self, _ev) -> None:
        self._hovered = True
        self.update()

    def leaveEvent(self, _ev) -> None:
        self._hovered = False
        self.update()

    def mousePressEvent(self, ev) -> None:
        if ev.button() == QtCore.Qt.LeftButton:
            self._drag_origin = ev.globalPos() - self.frameGeometry().topLeft()
            self._drag_moved = False
        elif ev.button() == QtCore.Qt.RightButton:
            self._click_timer.stop()
            self._show_menu(ev.globalPos())

    def mouseMoveEvent(self, ev) -> None:
        if self._drag_origin is not None and (ev.buttons() & QtCore.Qt.LeftButton):
            new_pos = ev.globalPos() - self._drag_origin
            if (new_pos - self.pos()).manhattanLength() > 4:
                self._drag_moved = True
                self._custom_pos = True
            self.move(new_pos)

    def mouseReleaseEvent(self, ev) -> None:
        if ev.button() == QtCore.Qt.LeftButton and self._drag_origin is not None:
            moved = self._drag_moved
            self._drag_origin = None
            if not moved:
                self._click_timer.start()

    def mouseDoubleClickEvent(self, ev) -> None:
        if ev.button() == QtCore.Qt.LeftButton:
            self._click_timer.stop()
            self._drag_origin = None
            self.open_studio.emit()

    def _show_menu(self, gpos: QtCore.QPoint) -> None:
        menu = QtWidgets.QMenu(self)
        m_mute = menu.addAction("Unmute Mic" if self._state == "muted" else "Mute Mic")
        m_stop = menu.addAction("Stop Current Task")
        m_clear = menu.addAction("Clear Screen Drawings")
        menu.addSeparator()
        m_open = menu.addAction("Show Command Bar")
        m_prefs = menu.addAction("Preferences...")
        m_disc = menu.addAction("Disconnect Live Voice")
        menu.addSeparator()
        m_quit = menu.addAction("Quit Poltermouse")

        chosen = menu.exec_(gpos)
        if chosen == m_mute:
            self.toggle_mute.emit()
        elif chosen == m_stop:
            self.stop_task.emit()
        elif chosen == m_clear:
            self.clear_drawings.emit()
        elif chosen == m_open:
            self.open_studio.emit()
        elif chosen == m_prefs:
            self.open_settings.emit()
        elif chosen == m_disc:
            self.disconnect_live.emit()
        elif chosen == m_quit:
            self.quit_app.emit()
