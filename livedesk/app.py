"""LiveDesk — Restrained, Editorial Cross-Platform Desktop Operator (PyQt5).

Designed with Linear / ChatGPT Desktop / OpenAI Skydive restraint:
  - 3 neutral themes (Graphite, Paper, Midnight Ink) — zero neon blue-slate clichés
  - Clean centered conversational workspace + collapsible inline action timeline
  - Floating pill composer with inline popover model/voice pickers & circular Send/Stop CTA
  - Compact always-on-top Floating Mini-Bar mode (540×54 px) so the app stays out of your way
  - 60 FPS Skydive-grade minimal AI cursor that seamlessly replaces the OS pointer while active
  - Native Linux X11 + Windows 10/11 support (Per-Monitor V2 DPI aware)
"""
from __future__ import annotations

import math
import os
import sys
import threading
import time

os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)

from PyQt5 import QtCore, QtGui, QtWidgets

from .config import (
    CONFIG_PATH,
    PROVIDER_MODELS,
    PROVIDERS,
    SPEECH_EAGERNESS_LEVELS,
    VISION_MODELS,
    VOICE_MODELS,
    VOICES,
    LiveDeskConfig,
    detect_cli_subscriptions,
)
from .cursor_art import ClickRipple, draw_ai_cursor, draw_click_ripples, draw_comet_trail
from .grid_bench import OPENAI_REF, run_grid_test
from .icons import svg_icon
from .live_orb import LiveOrbWidget
from .overlay import Overlay
from .platform import platform_label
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
# Refined Minimal Custom Widgets
# ---------------------------------------------------------------------------
class BrandMark(QtWidgets.QWidget):
    """Minimal monochrome sculpted pointer mark."""

    def __init__(self, theme: Theme, size: int = 28, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._sz = size
        self.setFixedSize(size, size)

    def set_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        s = float(self._sz)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(self.theme.primary_bg))
        p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, s - 1, s - 1), s * 0.28, s * 0.28)

        # Clean sculpted pointer glyph inside
        sc = s / 28.0
        path = QtGui.QPainterPath()
        path.moveTo(9.0 * sc, 7.2 * sc)
        path.lineTo(20.2 * sc, 14.8 * sc)
        path.quadTo(15.4 * sc, 15.3 * sc, 14.5 * sc, 16.3 * sc)
        path.quadTo(13.6 * sc, 17.3 * sc, 11.9 * sc, 21.4 * sc)
        path.closeSubpath()
        p.setBrush(QtGui.QColor(self.theme.primary_fg))
        p.drawPath(path)
        p.end()


class SubtleWaveform(QtWidgets.QWidget):
    """Compact monochrome 7-bar voice activity meter inside composer."""

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._level = 0.0
        self._active = False
        self._phase = 0.0
        self.setFixedSize(36, 18)
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(35)

    def set_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.update()

    def set_state(self, active: bool, level: float) -> None:
        self._active = active
        self._level = max(0.0, min(1.0, level))

    def _tick(self) -> None:
        if self._active:
            self._phase += 0.25
            self.update()

    def paintEvent(self, _ev) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        n = 7
        w, h = self.width(), self.height()
        gap = 2.5
        bw = (w - gap * (n - 1)) / n
        mid = h / 2.0
        col = QtGui.QColor(self.theme.status_ok if self._active else self.theme.text_muted)
        for i in range(n):
            env = math.sin(math.pi * (i + 0.5) / n)
            if self._active:
                wv = 0.5 + 0.5 * math.sin(self._phase + i * 0.9)
                amp = min(1.0, (0.24 + 0.76 * max(self._level * 1.5, 0.14 * wv)) * env * (0.65 + 0.35 * wv))
            else:
                amp = 0.22 * env
            bh = max(2.5, amp * (h - 2.0))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(QtCore.QRectF(i * (bw + gap), mid - bh / 2.0, bw, bh), bw / 2.0, bw / 2.0)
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


class PopoverPill(QtWidgets.QPushButton):
    """Quiet pill button that opens a clean QMenu (replaces ugly QComboBox in composer)."""

    changed = QtCore.pyqtSignal(str)

    def __init__(self, value: str, options: list[str], prefix: str = "", parent=None):
        super().__init__(parent)
        self._value = value
        self._options = list(options)
        self._prefix = prefix
        self.setProperty("variant", "pill")
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.clicked.connect(self._open_menu)
        self._refresh_label()

    def value(self) -> str:
        return self._value

    def set_value(self, val: str) -> None:
        self._value = val
        self._refresh_label()

    def set_options(self, options: list[str], value: str | None = None) -> None:
        self._options = list(options)
        if value is not None:
            self._value = value
        elif self._value not in self._options and self._options:
            self._value = self._options[0]
        self._refresh_label()

    def _refresh_label(self) -> None:
        txt = f"{self._prefix}{self._value}" if self._prefix else self._value
        self.setText(f"{txt}  ▾")

    def _open_menu(self) -> None:
        menu = QtWidgets.QMenu(self)
        for opt in self._options:
            act = menu.addAction(("✓  " if opt == self._value else "    ") + opt)
            act.triggered.connect(lambda _c=False, v=opt: self._pick(v))
        menu.exec_(self.mapToGlobal(QtCore.QPoint(0, self.height() + 4)))

    def _pick(self, val: str) -> None:
        if val != self._value:
            self._value = val
            self._refresh_label()
            self.changed.emit(val)


class SuggestionCard(QtWidgets.QFrame):
    """Editorial clickable suggestion card with proper word wrapping (no QPushButton clipping)."""

    clicked = QtCore.pyqtSignal(str)

    def __init__(self, title: str, desc: str, prompt: str, parent=None):
        super().__init__(parent)
        self._prompt = prompt
        self.setObjectName("ChoiceCard")
        self.setCursor(QtCore.Qt.PointingHandCursor)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(3)
        t = QtWidgets.QLabel(title)
        t.setProperty("role", "label")
        d = QtWidgets.QLabel(desc)
        d.setProperty("role", "muted")
        d.setWordWrap(True)
        lay.addWidget(t)
        lay.addWidget(d)

    def mousePressEvent(self, ev) -> None:
        if ev.button() == QtCore.Qt.LeftButton:
            self.clicked.emit(self._prompt)
        super().mousePressEvent(ev)


class ThemeChoiceCard(QtWidgets.QFrame):
    """Minimal neutral theme card with crisp miniature studio swatch."""

    clicked = QtCore.pyqtSignal(str)

    def __init__(self, preview_theme: Theme, selected: bool = False, parent=None):
        super().__init__(parent)
        self.preview_theme = preview_theme
        self.setObjectName("ChoiceCard")
        self.setProperty("selected", "true" if selected else "false")
        self.setCursor(QtCore.Qt.PointingHandCursor)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        lay.addWidget(_ThemeMini(preview_theme))

        row = QtWidgets.QHBoxLayout()
        t_lbl = QtWidgets.QLabel(preview_theme.name)
        t_lbl.setProperty("role", "label")
        row.addWidget(t_lbl)
        row.addStretch()
        self.chk = QtWidgets.QLabel("✓")
        self.chk.setProperty("role", "label")
        self.chk.setVisible(selected)
        row.addWidget(self.chk)
        lay.addLayout(row)

        sub = QtWidgets.QLabel(preview_theme.tagline)
        sub.setProperty("role", "muted")
        sub.setWordWrap(True)
        lay.addWidget(sub)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        self.chk.setVisible(selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, ev) -> None:
        if ev.button() == QtCore.Qt.LeftButton:
            self.clicked.emit(self.preview_theme.id)
        super().mousePressEvent(ev)


class _ThemeMini(QtWidgets.QWidget):
    def __init__(self, t: Theme, parent=None):
        super().__init__(parent)
        self.t = t
        self.setFixedHeight(64)

    def paintEvent(self, _ev) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        t = self.t
        p.setPen(QtGui.QPen(QtGui.QColor(t.border_strong), 1.0))
        p.setBrush(QtGui.QColor(t.bg))
        p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, w - 1, h - 1), 8, 8)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(t.sidebar))
        p.drawRoundedRect(QtCore.QRectF(1.5, 1.5, 34, h - 3), 7, 7)
        p.setBrush(QtGui.QColor(t.border_strong))
        p.drawRoundedRect(QtCore.QRectF(8, 12, 18, 4), 2, 2)
        p.drawRoundedRect(QtCore.QRectF(8, 22, 14, 4), 2, 2)
        p.setBrush(QtGui.QColor(t.surface))
        p.setPen(QtGui.QPen(QtGui.QColor(t.border), 1.0))
        p.drawRoundedRect(QtCore.QRectF(44, h - 26, w - 54, 18), 7, 7)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(t.primary_bg))
        p.drawEllipse(QtCore.QRectF(w - 24, h - 22, 10, 10))
        p.end()


class CursorChoiceCard(QtWidgets.QFrame):
    """Minimal cursor choice card."""

    clicked = QtCore.pyqtSignal(str)

    def __init__(self, style_id: str, title: str, desc: str, selected: bool = False, parent=None):
        super().__init__(parent)
        self.style_id = style_id
        self.setObjectName("ChoiceCard")
        self.setProperty("selected", "true" if selected else "false")
        self.setCursor(QtCore.Qt.PointingHandCursor)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)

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
    """Split dark/light 60 FPS preview stage so you verify cursor legibility on both surfaces."""

    def __init__(self, theme: Theme, cursor_style: str = "skydive", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.cursor_style = normalize_cursor_style(cursor_style)
        self.setFixedHeight(170)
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
        now = time.perf_counter()
        w, h = max(240, self.width()), max(120, self.height())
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
        clip.addRoundedRect(QtCore.QRectF(1, 1, w - 2, h - 2), 12, 12)
        p.setClipPath(clip)

        # Left half: dark workspace; Right half: warm paper browser
        p.fillRect(QtCore.QRectF(0, 0, w / 2.0, h), QtGui.QColor("#141416"))
        p.fillRect(QtCore.QRectF(w / 2.0, 0, w / 2.0, h), QtGui.QColor("#f5f4f0"))
        p.setPen(QtGui.QPen(QtGui.QColor(self.theme.border), 1.0))
        p.drawLine(int(w / 2), 0, int(w / 2), h)

        f = QtGui.QFont(ui_font_family(), 8)
        p.setFont(f)
        p.setPen(QtGui.QColor("#71717a"))
        p.drawText(QtCore.QRectF(14, 10, w / 2 - 20, 16), QtCore.Qt.AlignLeft, "DARK SURFACE")
        p.setPen(QtGui.QColor("#8b8b92"))
        p.drawText(QtCore.QRectF(w / 2 + 14, 10, w / 2 - 28, 16), QtCore.Qt.AlignRight, "LIGHT SURFACE")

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
        p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, w - 1, h - 1), 12, 12)
        p.end()


class CollapsibleActivity(QtWidgets.QWidget):
    """Quiet collapsible step timeline accordion (keeps chat clean & scannable)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._expanded = False
        self._steps: list[StepLog] = []

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 4)
        lay.setSpacing(6)

        self.toggle_btn = QtWidgets.QPushButton("▸  Running...")
        self.toggle_btn.setProperty("variant", "ghost")
        self.toggle_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.toggle_btn.setSizePolicy(QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Fixed)
        self.toggle_btn.clicked.connect(self._toggle)
        lay.addWidget(self.toggle_btn, 0, QtCore.Qt.AlignLeft)

        self.detail_box = QtWidgets.QFrame()
        self.detail_box.setObjectName("ActivityBox")
        self.detail_lay = QtWidgets.QVBoxLayout(self.detail_box)
        self.detail_lay.setContentsMargins(12, 2, 0, 2)
        self.detail_lay.setSpacing(4)
        self.detail_box.setVisible(False)
        lay.addWidget(self.detail_box)

    def add_step(self, s: StepLog) -> None:
        self._steps.append(s)
        short_m = s.model
        acts = " → ".join(s.actions)
        lbl = QtWidgets.QLabel(f"{s.total_ms / 1000.0:.2f}s  ·  {short_m}/{s.view}  ·  {acts}")
        lbl.setToolTip(f"{s.in_tokens:,} input ({s.cached_tokens:,} cached) · {s.out_tokens:,} output · {s.tier}")
        lbl.setProperty("role", "mono")
        lbl.setWordWrap(True)
        self.detail_lay.addWidget(lbl)
        self._refresh_header(running=True)

    def add_live_action(self, text: str) -> None:
        lbl = QtWidgets.QLabel(f"live-video  ·  {text}")
        lbl.setProperty("role", "mono")
        lbl.setWordWrap(True)
        self.detail_lay.addWidget(lbl)
        cnt = self.detail_lay.count()
        noun = "action" if cnt == 1 else "actions"
        arrow = "▾" if self._expanded else "▸"
        self.toggle_btn.setText(f"{arrow}  Live video · {cnt} {noun}")

    def finish(self, total_s: float, aborted: bool = False, completed: bool = True) -> None:
        n = len(self._steps)
        noun = "action" if n == 1 else "actions"
        verb = "Stopped after" if aborted else ("Completed" if completed else "Incomplete after")
        tokens = sum(s.in_tokens + s.out_tokens for s in self._steps)
        usage = f" · {tokens:,} tokens" if tokens else ""
        arrow = "▾" if self._expanded else "▸"
        self.toggle_btn.setText(f"{arrow}  {verb} {n} {noun} in {total_s:.2f}s{usage}")

    def _refresh_header(self, running: bool = False) -> None:
        n = len(self._steps)
        arrow = "▾" if self._expanded else "▸"
        if running:
            last = self._steps[-1]
            self.toggle_btn.setText(f"{arrow}  Running · step {n} ({last.total_ms:.0f} ms)")

    def _toggle(self) -> None:
        self._expanded = not self._expanded
        self.detail_box.setVisible(self._expanded)
        txt = self.toggle_btn.text()
        if txt.startswith("▸"):
            self.toggle_btn.setText("▾" + txt[1:])
        elif txt.startswith("▾"):
            self.toggle_btn.setText("▸" + txt[1:])


# ---------------------------------------------------------------------------
# Compact Floating Skydive Mini-Bar (540×54 px, always-on-top, draggable)
# ---------------------------------------------------------------------------
class FloatingMiniBar(QtWidgets.QWidget):
    """Sleek Skydive-style floating pill bar so LiveDesk stays out of your desktop's way."""

    submit_text = QtCore.pyqtSignal(str)
    toggle_voice = QtCore.pyqtSignal()
    stop_requested = QtCore.pyqtSignal()
    expand_requested = QtCore.pyqtSignal()

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._drag_pos: QtCore.QPoint | None = None
        self.setWindowFlags(
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.Tool
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setFixedSize(560, 56)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)

        self.frame = QtWidgets.QFrame()
        self.frame.setObjectName("MiniBarFrame")
        lay = QtWidgets.QHBoxLayout(self.frame)
        lay.setContentsMargins(14, 6, 8, 6)
        lay.setSpacing(8)

        self.dot = QtWidgets.QLabel("●")
        self.dot.setStyleSheet(f"color: {theme.status_ok}; font-size: 9px;")
        lay.addWidget(self.dot)

        self.input = QtWidgets.QLineEdit()
        self.input.setObjectName("ComposerInput")
        self.input.setPlaceholderText("Ask LiveDesk...")
        self.input.returnPressed.connect(self._on_submit)
        lay.addWidget(self.input, 1)

        self.btn_mic = QtWidgets.QPushButton()
        self.btn_mic.setProperty("variant", "circle_ghost")
        self.btn_mic.setFixedSize(32, 32)
        self.btn_mic.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_mic.setToolTip("Toggle GPT-Live Voice")
        self.btn_mic.clicked.connect(self.toggle_voice.emit)
        lay.addWidget(self.btn_mic)

        self.btn_send = QtWidgets.QPushButton()
        self.btn_send.setProperty("variant", "circle_primary")
        self.btn_send.setFixedSize(32, 32)
        self.btn_send.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_send.clicked.connect(self._on_action)
        lay.addWidget(self.btn_send)

        self.btn_expand = QtWidgets.QPushButton()
        self.btn_expand.setProperty("variant", "ghost")
        self.btn_expand.setFixedSize(30, 30)
        self.btn_expand.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_expand.setToolTip("Expand LiveDesk Window")
        self.btn_expand.clicked.connect(self.expand_requested.emit)
        lay.addWidget(self.btn_expand)

        outer.addWidget(self.frame)
        self._busy = False
        self._voice_on = False
        self.apply_theme(theme)

    def apply_theme(self, theme: Theme) -> None:
        self.theme = theme
        self.setStyleSheet(build_qss(theme))
        self.btn_mic.setIcon(svg_icon("mic", theme.status_ok if self._voice_on else theme.text_secondary, 15))
        self.btn_send.setIcon(svg_icon("square" if self._busy else "arrow_up", theme.primary_fg, 15))
        self.btn_expand.setIcon(svg_icon("expand", theme.text_muted, 14))

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.dot.setStyleSheet(f"color: {self.theme.status_warn if busy else self.theme.status_ok}; font-size: 9px;")
        self.btn_send.setIcon(svg_icon("square" if busy else "arrow_up", self.theme.primary_fg, 15))

    def set_voice(self, on: bool) -> None:
        self._voice_on = on
        self.btn_mic.setIcon(svg_icon("mic", self.theme.status_ok if on else self.theme.text_secondary, 15))

    def place_bottom_center(self) -> None:
        sc = QtWidgets.QApplication.primaryScreen()
        if sc:
            g = sc.availableGeometry()
            self.move(g.x() + (g.width() - self.width()) // 2, g.y() + g.height() - self.height() - 28)

    def _on_submit(self) -> None:
        txt = self.input.text().strip()
        if txt:
            self.input.clear()
            self.submit_text.emit(txt)

    def _on_action(self) -> None:
        if self._busy:
            self.stop_requested.emit()
        else:
            self._on_submit()

    def mousePressEvent(self, ev) -> None:
        if ev.button() == QtCore.Qt.LeftButton:
            self._drag_pos = ev.globalPos() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, ev) -> None:
        if self._drag_pos is not None and ev.buttons() & QtCore.Qt.LeftButton:
            self.move(ev.globalPos() - self._drag_pos)

    def mouseReleaseEvent(self, _ev) -> None:
        self._drag_pos = None


# ---------------------------------------------------------------------------
# Thread-safe Worker Signal Bridge
# ---------------------------------------------------------------------------
class _UiBridge(QtCore.QObject):
    add_reply = QtCore.pyqtSignal(str, str)
    step_msg = QtCore.pyqtSignal(object)
    task_done = QtCore.pyqtSignal(float, bool, bool)
    status_msg = QtCore.pyqtSignal(str, str)
    activity_msg = QtCore.pyqtSignal(str, str)
    voice_state = QtCore.pyqtSignal(bool)
    bench_line = QtCore.pyqtSignal(str)
    bench_kpis = QtCore.pyqtSignal(str, str, str)
    bench_done = QtCore.pyqtSignal()
    confirm_req = QtCore.pyqtSignal(str, object, object)


# ---------------------------------------------------------------------------
# Main LiveDesk Editorial Desktop Application
# ---------------------------------------------------------------------------
class LiveDeskWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = LiveDeskConfig.load()
        self.cfg.theme = normalize_theme_id(self.cfg.theme)
        self.cfg.cursor_style = normalize_cursor_style(self.cfg.cursor_style)
        self.theme = get_theme(self.cfg.theme)

        self.engine: SkydiveEngine | None = None
        self.voice: GPTLiveSession | None = None
        self._demo_overlay: Overlay | None = None
        self._busy = False
        self._muted = False
        self._active_activity: CollapsibleActivity | None = None
        self._has_messages = False
        self._engine_mode = "idle"
        self._engine_label = ""

        self.bridge = _UiBridge()
        self.bridge.add_reply.connect(self._on_reply)
        self.bridge.step_msg.connect(self._on_step)
        self.bridge.task_done.connect(self._on_task_done)
        self.bridge.status_msg.connect(self._set_status)
        self.bridge.activity_msg.connect(self._on_activity)
        self.bridge.voice_state.connect(self._on_voice_ui)
        self.bridge.bench_line.connect(self._append_bench)
        self.bridge.bench_kpis.connect(self._update_bench_kpis)
        self.bridge.bench_done.connect(self._on_bench_done)
        self.bridge.confirm_req.connect(self._handle_confirm_ui)

        self.setWindowTitle("LiveDesk")
        self.resize(1060, 720)
        self.setMinimumSize(860, 580)

        self.mini_bar = FloatingMiniBar(self.theme)
        self.mini_bar.submit_text.connect(self._submit_command)
        self.mini_bar.toggle_voice.connect(self._toggle_voice)
        self.mini_bar.stop_requested.connect(self._stop_now)
        self.mini_bar.expand_requested.connect(self._exit_mini_bar)

        self.live_orb = LiveOrbWidget(self.theme)
        self.live_orb.toggle_mute.connect(self._toggle_mute)
        self.live_orb.stop_task.connect(self._stop_now)
        self.live_orb.clear_drawings.connect(self._clear_screen_drawings)
        self.live_orb.open_studio.connect(self._exit_mini_bar)
        self.live_orb.disconnect_live.connect(self._toggle_voice)

        self._build_ui()
        self._apply_theme(self.cfg.theme, save=False)

        self._vu_timer = QtCore.QTimer(self)
        self._vu_timer.timeout.connect(self._tick_vu)
        self._vu_timer.start(40)

        # Build the engine and open + warm the model socket in the background right away,
        # so the first command doesn't pay ~1-2.5 s of setup.
        self._engine_lock = threading.Lock()
        QtCore.QTimer.singleShot(600, self._prewarm_engine)

    def _prewarm_engine(self) -> None:
        def _work():
            try:
                self._ensure_engine(warmup=True)
            except Exception:
                pass
        threading.Thread(target=_work, name="engine-prewarm", daemon=True).start()

    # ------------------------------------------------------------ Build Layout
    def _build_ui(self) -> None:
        root = QtWidgets.QWidget()
        root.setObjectName("CentralRoot")
        self.setCentralWidget(root)

        outer = QtWidgets.QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- Quiet 212px Navigation Sidebar ----
        sidebar = QtWidgets.QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(212)
        sb = QtWidgets.QVBoxLayout(sidebar)
        sb.setContentsMargins(12, 16, 12, 14)
        sb.setSpacing(4)

        brand = QtWidgets.QHBoxLayout()
        brand.setContentsMargins(6, 2, 6, 12)
        brand.setSpacing(9)
        self.brand_mark = BrandMark(self.theme, 26)
        brand.addWidget(self.brand_mark)
        btxt = QtWidgets.QVBoxLayout()
        btxt.setSpacing(0)
        bt = QtWidgets.QLabel("LiveDesk")
        bt.setStyleSheet("font-size: 14px; font-weight: 600;")
        bo = QtWidgets.QLabel(platform_label())
        bo.setProperty("role", "muted")
        bo.setStyleSheet("font-size: 11px;")
        btxt.addWidget(bt)
        btxt.addWidget(bo)
        brand.addLayout(btxt)
        brand.addStretch()
        sb.addLayout(brand)

        self._nav_defs = [
            ("Studio", "terminal", 0),
            ("Models && Voice", "sliders", 1),
            ("Appearance", "pointer", 2),
            ("Benchmarks", "gauge", 3),
        ]
        self._nav_btns: list[QtWidgets.QPushButton] = []
        for text, icon_name, idx in self._nav_defs:
            btn = QtWidgets.QPushButton(f"  {text}")
            btn.setProperty("role", "nav")
            btn.setProperty("active", "true" if idx == 0 else "false")
            btn.setIconSize(QtCore.QSize(15, 15))
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, i=idx: self._select_page(i))
            sb.addWidget(btn)
            self._nav_btns.append(btn)

        sb.addStretch()

        # Quiet Hairline + Minimal Footer Controls (NO heavy boxed card!)
        hl = QtWidgets.QFrame()
        hl.setObjectName("Hairline")
        sb.addWidget(hl)
        sb.addSpacing(8)

        st_row = QtWidgets.QHBoxLayout()
        st_row.setContentsMargins(6, 2, 6, 2)
        st_row.setSpacing(7)
        self.status_dot = QtWidgets.QLabel("●")
        self.status_dot.setStyleSheet(f"color: {self.theme.status_ok}; font-size: 8px;")
        self.status_lbl = QtWidgets.QLabel("Ready")
        self.status_lbl.setProperty("role", "muted")
        st_row.addWidget(self.status_dot)
        st_row.addWidget(self.status_lbl, 1)

        self.btn_theme_icon = QtWidgets.QPushButton()
        self.btn_theme_icon.setProperty("variant", "ghost")
        self.btn_theme_icon.setFixedSize(28, 28)
        self.btn_theme_icon.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_theme_icon.setToolTip("Switch Theme")
        self.btn_theme_icon.clicked.connect(self._cycle_theme)
        st_row.addWidget(self.btn_theme_icon)
        sb.addLayout(st_row)

        self.btn_stop_sb = QtWidgets.QPushButton("Stop  (Esc × 2)")
        self.btn_stop_sb.setProperty("variant", "ghost")
        self.btn_stop_sb.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_stop_sb.clicked.connect(self._stop_now)
        sb.addWidget(self.btn_stop_sb)

        outer.addWidget(sidebar)

        # ---- Main Right Content Column ----
        right = QtWidgets.QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)

        # Minimal 48px Header
        hdr = QtWidgets.QFrame()
        hdr.setObjectName("HeaderBar")
        hdr.setFixedHeight(48)
        hl_top = QtWidgets.QHBoxLayout(hdr)
        hl_top.setContentsMargins(20, 0, 16, 0)
        hl_top.setSpacing(8)

        self.page_title = QtWidgets.QLabel("Studio")
        self.page_title.setProperty("role", "page_title")
        hl_top.addWidget(self.page_title)
        hl_top.addStretch()

        self.btn_new_chat = QtWidgets.QPushButton("  New")
        self.btn_new_chat.setProperty("variant", "ghost")
        self.btn_new_chat.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_new_chat.setVisible(False)
        self.btn_new_chat.clicked.connect(self._clear_conversation)
        hl_top.addWidget(self.btn_new_chat)

        self.btn_float = QtWidgets.QPushButton("  Float bar")
        self.btn_float.setProperty("variant", "ghost")
        self.btn_float.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_float.setToolTip("Shrink into an always-on-top Skydive floating bar")
        self.btn_float.clicked.connect(self._enter_mini_bar)
        hl_top.addWidget(self.btn_float)

        right.addWidget(hdr)

        self.pages = QtWidgets.QStackedWidget()
        self.pages.addWidget(self._build_studio_page())
        self.pages.addWidget(self._build_models_page())
        self.pages.addWidget(self._build_appearance_page())
        self.pages.addWidget(self._build_bench_page())
        right.addWidget(self.pages, 1)

        outer.addLayout(right, 1)

    # ------------------------------------------------------------ Page 0: Studio
    def _build_studio_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(24, 0, 24, 20)
        lay.setSpacing(0)

        # Conversation / Welcome Stack
        self.studio_stack = QtWidgets.QStackedWidget()

        # 0A: Serene Welcome Canvas
        welcome = QtWidgets.QWidget()
        wl = QtWidgets.QVBoxLayout(welcome)
        wl.setAlignment(QtCore.Qt.AlignCenter)
        wl.setContentsMargins(0, 24, 0, 24)
        wl.setSpacing(14)

        w_inner = QtWidgets.QWidget()
        w_inner.setMaximumWidth(680)
        wil = QtWidgets.QVBoxLayout(w_inner)
        wil.setContentsMargins(0, 0, 0, 0)
        wil.setSpacing(10)

        self.hero_mark = BrandMark(self.theme, 38)
        wil.addWidget(self.hero_mark, 0, QtCore.Qt.AlignHCenter)
        wil.addSpacing(4)

        hero = QtWidgets.QLabel("What would you like LiveDesk to do?")
        hero.setProperty("role", "hero")
        hero.setAlignment(QtCore.Qt.AlignCenter)
        wil.addWidget(hero)

        sub = QtWidgets.QLabel("Speak with GPT-Live or type below · move mouse or press Esc × 2 anytime to stop")
        sub.setProperty("role", "muted")
        sub.setAlignment(QtCore.Qt.AlignCenter)
        wil.addWidget(sub)
        wil.addSpacing(18)

        # Clean 2x2 editorial prompt cards
        sgrid = QtWidgets.QGridLayout()
        sgrid.setSpacing(10)
        prompts = [
            ("Describe my screen", "Summarize what is currently open in one sentence", "Describe what is currently on my screen in 1 sentence."),
            ("Compute & copy", "Open calculator, compute 482 × 19 + 137, copy result", "Open calculator, compute 482 * 19 + 137, copy the result, and tell me the answer."),
            ("Research on Wikipedia", "Open browser, search Alan Turing, read birth year", "Open https://en.wikipedia.org in a new browser window, search for 'Alan Turing', open the article, and tell me his birth year."),
            ("Arrange workspace", "Open Calculator and Text Editor tiled side by side", "Open calculator and tile it left, then open text editor and tile it right."),
        ]
        for idx, (title, desc, full_prompt) in enumerate(prompts):
            card = SuggestionCard(title, desc, full_prompt)
            card.clicked.connect(self._submit_command)
            sgrid.addWidget(card, idx // 2, idx % 2)
        wil.addLayout(sgrid)
        wl.addWidget(w_inner)
        self.studio_stack.addWidget(welcome)

        # 0B: Native Scrollable Conversation Thread
        self.chat_scroll = QtWidgets.QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        chat_wrap = QtWidgets.QWidget()
        chat_wrap.setObjectName("ScrollContent")
        cw_lay = QtWidgets.QHBoxLayout(chat_wrap)
        cw_lay.setContentsMargins(0, 20, 0, 20)
        cw_lay.addStretch()

        self.chat_col_widget = QtWidgets.QWidget()
        self.chat_col_widget.setMaximumWidth(720)
        self.chat_col_widget.setMinimumWidth(520)
        self.chat_lay = QtWidgets.QVBoxLayout(self.chat_col_widget)
        self.chat_lay.setContentsMargins(0, 0, 0, 0)
        self.chat_lay.setSpacing(14)
        self.chat_lay.addStretch()

        cw_lay.addWidget(self.chat_col_widget, 1)
        cw_lay.addStretch()
        self.chat_scroll.setWidget(chat_wrap)
        self.studio_stack.addWidget(self.chat_scroll)

        lay.addWidget(self.studio_stack, 1)

        # ---- Centered Floating Pill Composer ----
        comp_outer = QtWidgets.QHBoxLayout()
        comp_outer.addStretch()

        composer = QtWidgets.QFrame()
        composer.setObjectName("Composer")
        composer.setMaximumWidth(740)
        composer.setMinimumWidth(520)
        cl = QtWidgets.QVBoxLayout(composer)
        cl.setContentsMargins(14, 6, 12, 10)
        cl.setSpacing(6)

        self.cmd_input = QtWidgets.QLineEdit()
        self.cmd_input.setObjectName("ComposerInput")
        self.cmd_input.setPlaceholderText("Ask LiveDesk to control your desktop...")
        self.cmd_input.returnPressed.connect(self._submit_command)
        cl.addWidget(self.cmd_input)

        # Quiet bottom utility row INSIDE the composer pill
        brow = QtWidgets.QHBoxLayout()
        brow.setContentsMargins(2, 0, 0, 0)
        brow.setSpacing(6)

        self._prov_labels = dict(PROVIDERS)
        self._prov_by_label = {v: k for k, v in PROVIDERS}

        self.pill_provider = PopoverPill(
            self._prov_labels.get(self.cfg.provider, "OpenAI API (WS Fast)"),
            [v for _, v in PROVIDERS],
        )
        self.pill_provider.changed.connect(self._on_provider_pill_changed)
        brow.addWidget(self.pill_provider)

        cur_models = PROVIDER_MODELS.get(self.cfg.provider, VISION_MODELS)
        self.pill_model = PopoverPill(self.cfg.primary_model, cur_models)
        self.pill_model.changed.connect(self._on_pill_changed)
        brow.addWidget(self.pill_model)

        self.pill_tier = PopoverPill(self.cfg.service_tier, ["fast", "default"])
        self.pill_tier.setVisible(self.cfg.provider == "openai_api")
        self.pill_tier.changed.connect(self._on_pill_changed)
        brow.addWidget(self.pill_tier)

        brow.addStretch()

        self.live_usage = QtWidgets.QLabel()
        self.live_usage.setProperty("role", "muted")
        self.live_usage.setSizePolicy(QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Preferred)
        self.live_usage.setVisible(False)
        self.live_usage.setToolTip("Elapsed time and reported backend tokens. Voice and additional tools are billed separately.")
        brow.addWidget(self.live_usage)
        self.waveform = SubtleWaveform(self.theme)
        self.waveform.setVisible(False)
        brow.addWidget(self.waveform)

        self.btn_mute = QtWidgets.QPushButton()
        self.btn_mute.setProperty("variant", "circle_ghost")
        self.btn_mute.setFixedSize(32, 32)
        self.btn_mute.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_mute.setToolTip("Mute / Unmute Microphone")
        self.btn_mute.setVisible(False)
        self.btn_mute.clicked.connect(self._toggle_mute)
        brow.addWidget(self.btn_mute)

        self.btn_voice = QtWidgets.QPushButton("  Voice")
        self.btn_voice.setProperty("variant", "pill")
        self.btn_voice.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_voice.setToolTip("Start live GPT-Live voice session")
        self.btn_voice.clicked.connect(self._toggle_voice)
        brow.addWidget(self.btn_voice)

        self.btn_send = QtWidgets.QPushButton()
        self.btn_send.setProperty("variant", "circle_primary")
        self.btn_send.setFixedSize(32, 32)
        self.btn_send.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_send.setToolTip("Run Task (Enter)")
        self.btn_send.clicked.connect(self._on_primary_action)
        brow.addWidget(self.btn_send)

        cl.addLayout(brow)
        comp_outer.addWidget(composer, 1)
        comp_outer.addStretch()
        lay.addLayout(comp_outer)
        return page

    # ------------------------------------------------------------ Page 1: Models & Voice
    def _build_models_page(self) -> QtWidgets.QWidget:
        scroll, col = self._make_centered_scroll(680)

        # Provider & Local Subscriptions
        self._add_section(col, "PROVIDER & SUBSCRIPTIONS")
        g_prov = self._make_group(col)
        self.s_provider = self._add_combo_row(
            g_prov,
            "Active backend",
            "Use OpenAI API, Codex / Claude Code / Gemini subscriptions, Gemini API, or DeepSeek API",
            [v for _, v in PROVIDERS],
            self._prov_labels.get(self.cfg.provider, "OpenAI API (WS Fast)"),
        )
        self.s_provider.currentTextChanged.connect(self._on_settings_provider_changed)

        self._add_divider(g_prov)
        subs = detect_cli_subscriptions()
        sub_row = QtWidgets.QHBoxLayout()
        sub_row.setSpacing(8)
        sl = QtWidgets.QLabel("Detected local CLIs")
        sl.setProperty("role", "muted")
        sub_row.addWidget(sl)
        sub_row.addStretch()
        for label, key_id in (("Codex CLI", "codex_sub"), ("Claude Code", "claude_code"), ("Gemini / AGY", "gemini_sub")):
            ok = bool(subs.get(key_id))
            tag = QtWidgets.QLabel(f"{'● ' if ok else '○ '}{label}")
            tag.setProperty("role", "tag")
            if ok:
                tag.setStyleSheet(f"color: {self.theme.status_ok};")
            sub_row.addWidget(tag)
        g_prov.addLayout(sub_row)

        # Credentials
        self._add_section(col, "API KEYS")
        g_key = self._make_group(col)

        def add_key_row(title: str, hint_txt: str, val: str, placeholder: str, with_eye: bool = False):
            kr = QtWidgets.QHBoxLayout()
            kr.setSpacing(10)
            kl = QtWidgets.QVBoxLayout()
            kl.setSpacing(2)
            l1 = QtWidgets.QLabel(title)
            l1.setProperty("role", "label")
            l2 = QtWidgets.QLabel(hint_txt)
            l2.setProperty("role", "muted")
            kl.addWidget(l1)
            kl.addWidget(l2)
            kr.addLayout(kl, 1)
            inp = QtWidgets.QLineEdit(val)
            inp.setEchoMode(QtWidgets.QLineEdit.Password)
            inp.setPlaceholderText(placeholder)
            inp.setFixedWidth(220)
            kr.addWidget(inp)
            if with_eye:
                self.btn_eye = QtWidgets.QPushButton()
                self.btn_eye.setProperty("variant", "ghost")
                self.btn_eye.setFixedSize(30, 30)
                self.btn_eye.setCursor(QtCore.Qt.PointingHandCursor)
                self.btn_eye.clicked.connect(self._toggle_show_key)
                kr.addWidget(self.btn_eye)
            g_key.addLayout(kr)
            return inp, l2

        self.in_key, self.key_hint = add_key_row(
            "OpenAI API Key",
            "Using env / saved key" if (not self.cfg.openai_api_key and self.cfg.resolve_api_key()) else "For OpenAI WS Fast & GPT-Live Voice",
            self.cfg.openai_api_key, "sk-...", with_eye=True,
        )
        self._add_divider(g_key)
        self.in_gemini_key, _ = add_key_row(
            "Gemini API Key",
            "Using GEMINI_API_KEY env" if (not self.cfg.gemini_api_key and self.cfg.resolve_gemini_key()) else "Optional · for direct Gemini API",
            self.cfg.gemini_api_key, "AIza...",
        )
        self._add_divider(g_key)
        self.in_deepseek_key, _ = add_key_row(
            "DeepSeek API Key",
            "Using DEEPSEEK_API_KEY env" if (not self.cfg.deepseek_api_key and self.cfg.resolve_deepseek_key()) else "Optional · for deepseek-flash vision & chat",
            self.cfg.deepseek_api_key, "sk-...",
        )

        # Models & Routing
        self._add_section(col, "VISION, ACCURACY & ROUTING")
        g_vis = self._make_group(col)
        self.s_brain = self._add_combo_row(g_vis, "Brain mode", "Smart routes fast Luna steps with Terra recovery", ["smart", "luna", "terra", "custom"], self.cfg.brain_mode)
        self._add_divider(g_vis)
        self.s_primary = self._add_combo_row(g_vis, "Primary model", "Model for the selected provider", PROVIDER_MODELS.get(self.cfg.provider, VISION_MODELS), self.cfg.primary_model, editable=True)
        self._add_divider(g_vis)
        self.s_recovery = self._add_combo_row(g_vis, "Precision recovery model", "Fallback model on missed clicks or dense screens", VISION_MODELS, self.cfg.recovery_model, editable=True)
        self._add_divider(g_vis)
        self.s_tier = self._add_combo_row(g_vis, "Service tier", "OpenAI Fast tier minimizes per-step latency", ["fast", "default"], self.cfg.service_tier)
        self._add_divider(g_vis)
        self.s_effort = self._add_combo_row(g_vis, "Reasoning effort", "Keep 'none' for sub-second speed; auto-escalates on recovery", ["none", "low", "medium"], self.cfg.reasoning_effort)
        self._add_divider(g_vis)
        self.sw_high_acc = self._add_switch_row(
            g_vis, "High-accuracy mode (80%+ complex tasks)",
            "Enables 1:1 precision zoom recovery, Terra escalation, and pre-done verification gate",
            self.cfg.high_accuracy_mode,
        )

        # GPT-Live Voice
        self._add_section(col, "GPT-LIVE 1.2 VOICE, VIDEO & INTERRUPTION")
        g_vox = self._make_group(col)
        self.s_vmodel = self._add_combo_row(g_vox, "Voice model", "gpt-live-1.2 adds native full-duplex live screen video + faster conversation", VOICE_MODELS, self.cfg.voice_model, editable=True)
        self._add_divider(g_vox)
        self.s_vname = self._add_combo_row(g_vox, "Voice preset", "Spoken output voice character", VOICES, self.cfg.voice_name)
        self._add_divider(g_vox)
        self.s_veager = self._add_combo_row(g_vox, "Speech eagerness", "How quickly GPT-Live 1.2 jumps in during pauses (high = snappiest)", SPEECH_EAGERNESS_LEVELS, self.cfg.speech_eagerness)
        self._add_divider(g_vox)
        self.s_vback = self._add_combo_row(g_vox, "Voice tool backend", "Choose gpt-6-luna for lower cost or gpt-6.1-terra for dense screens.", VISION_MODELS, self.cfg.voice_backend_model, editable=True)
        self._add_divider(g_vox)
        self.sw_live_video = self._add_switch_row(
            g_vox, "Pure Live-Video Mode via WebRTC (gpt-live-1.2)",
            "Stream the desktop at 3 FPS. Live can inspect sharp regions on demand.",
            self.cfg.live_screen_video,
        )
        self._add_divider(g_vox)
        self.sw_speech_int = self._add_switch_row(
            g_vox, "Mid-stream speech interruption & live steering",
            "Pauses mouse/typing within 160 ms when you speak and redirects the running task in-place",
            self.cfg.speech_interrupt,
        )

        self._add_divider(g_vox)
        self.s_standby = self._add_spin_row(g_vox, "Voice standby", "After 5–60 quiet seconds, pause inference until you speak. Wake-up can take longer.", 0, 60, 5, self.cfg.standby_s)
        self.s_standby.setSpecialValueText("Off")
        self.s_standby.setSuffix(" s")
        self._add_divider(g_vox)
        self.s_minutes = self._add_spin_row(g_vox, "Live time limit", "Disconnect after this many minutes, including reconnects.", 0, 240, 1, self.cfg.live_minutes)
        self.s_minutes.setSpecialValueText("Off")
        self.s_minutes.setSuffix(" min")

        # Capture & Precision
        self._add_section(col, "CAPTURE & LIMITS")
        g_cap = self._make_group(col)
        self.s_full_w = self._add_spin_row(g_cap, "Full-screen capture width", "Downscale target width in pixels (512–1440)", 512, 1440, 64, self.cfg.full_width)
        self._add_divider(g_cap)
        self.s_win_w = self._add_spin_row(g_cap, "Active-window crop width", "1:1 crop width for compact focused windows", 448, 1280, 64, self.cfg.window_width)
        self._add_divider(g_cap)
        self.s_qual = self._add_spin_row(g_cap, "JPEG quality", "Lower shrinks upload bytes; 55 is balanced", 40, 85, 5, self.cfg.jpeg_quality)
        self._add_divider(g_cap)
        self.s_steps = self._add_spin_row(g_cap, "Max steps per task", "Limits typed turns or Live tool calls per delegation.", 5, 80, 1, self.cfg.max_steps)
        self._add_divider(g_cap)
        self.s_budget = self._add_spin_row(g_cap, "Typed task token limit", "Check reported input and output after each turn. A turn may exceed the limit.", 0, 1000000, 1000, self.cfg.token_budget)
        self.s_budget.setSpecialValueText("Off")
        self._add_divider(g_cap)
        self.sw_auto_win = self._add_switch_row(g_cap, "Smart active-window auto-framing", "Crops focused windows for sharper precision and faster replies", self.cfg.auto_focus_window)

        # Bottom Save Row
        srow = QtWidgets.QHBoxLayout()
        srow.setContentsMargins(0, 6, 0, 12)
        self.btn_save = QtWidgets.QPushButton("Save changes")
        self.btn_save.setProperty("variant", "primary")
        self.btn_save.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_save.clicked.connect(self._save_and_apply)
        srow.addWidget(self.btn_save)
        self.save_toast = QtWidgets.QLabel("Saved")
        self.save_toast.setProperty("role", "muted")
        self.save_toast.setVisible(False)
        srow.addWidget(self.save_toast)
        srow.addStretch()
        p_lbl = QtWidgets.QLabel(str(CONFIG_PATH))
        p_lbl.setProperty("role", "muted")
        srow.addWidget(p_lbl)
        col.addLayout(srow)
        col.addStretch()
        return scroll

    # ------------------------------------------------------------ Page 2: Appearance
    def _build_appearance_page(self) -> QtWidgets.QWidget:
        scroll, col = self._make_centered_scroll(680)

        self._add_section(col, "THEME")
        trow = QtWidgets.QHBoxLayout()
        trow.setSpacing(12)
        self._theme_cards: dict[str, ThemeChoiceCard] = {}
        for tid in THEME_ORDER:
            card = ThemeChoiceCard(THEMES[tid], selected=(tid == self.cfg.theme))
            card.clicked.connect(lambda picked=tid: self._apply_theme(picked, save=True))
            trow.addWidget(card, 1)
            self._theme_cards[tid] = card
        col.addLayout(trow)

        self._add_section(col, "AI CURSOR")
        cur_hdr = QtWidgets.QHBoxLayout()
        cur_sub = QtWidgets.QLabel("Replaces your system pointer while LiveDesk operates on screen")
        cur_sub.setProperty("role", "muted")
        cur_hdr.addWidget(cur_sub)
        cur_hdr.addStretch()
        self.btn_demo_cur = QtWidgets.QPushButton("  Preview on desktop")
        self.btn_demo_cur.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_demo_cur.clicked.connect(self._demo_cursor_live)
        cur_hdr.addWidget(self.btn_demo_cur)
        col.addLayout(cur_hdr)

        self.cursor_preview = SplitCursorPreview(self.theme, self.cfg.cursor_style)
        col.addWidget(self.cursor_preview)

        crow = QtWidgets.QHBoxLayout()
        crow.setSpacing(10)
        self._cursor_cards: dict[str, CursorChoiceCard] = {}
        for cid, cname, cdesc in CURSOR_STYLES:
            cc = CursorChoiceCard(cid, cname, cdesc, selected=(cid == self.cfg.cursor_style))
            cc.clicked.connect(lambda s=cid: self._select_cursor_style(s))
            crow.addWidget(cc, 1)
            self._cursor_cards[cid] = cc
        col.addLayout(crow)

        self._add_section(col, "OVERLAY & SAFETY")
        g_beh = self._make_group(col)
        self.sw_replace_cur = self._add_switch_row(
            g_beh, "Transform system cursor during tasks",
            "Seamlessly hides the OS arrow while LiveDesk acts and restores it on finish",
            self.cfg.replace_system_cursor, self._save_appearance_switches,
        )
        self._add_divider(g_beh)
        self.sw_overlay = self._add_switch_row(
            g_beh, "On-screen HUD capsule & annotations",
            "Shows subtle top status pill, tap ripples, and Skydive focus callouts",
            self.cfg.use_overlay, self._save_appearance_switches,
        )
        self._add_divider(g_beh)
        self.sw_safety = self._add_switch_row(
            g_beh, "Physical kill switch",
            "Stops immediately if you move your mouse >55 px or press Esc twice",
            self.cfg.use_safety, self._save_appearance_switches,
        )
        self._add_divider(g_beh)
        self.sw_confirm = self._add_switch_row(
            g_beh, "Confirm destructive actions",
            "Asks before Alt+F4, Ctrl+Q, Shift+Delete, or destructive shell commands",
            self.cfg.confirm_risky, self._save_appearance_switches,
        )
        col.addStretch()
        return scroll

    # ------------------------------------------------------------ Page 3: Benchmarks
    def _build_bench_page(self) -> QtWidgets.QWidget:
        scroll, col = self._make_centered_scroll(720)

        self._add_section(col, "OPENAI 16×16 SKYDIVE GRID SPEED TEST")
        krow = QtWidgets.QHBoxLayout()
        krow.setSpacing(12)

        def kpi_box(label: str, val: str, note: str):
            f = QtWidgets.QFrame()
            f.setObjectName("GroupBox")
            fl = QtWidgets.QVBoxLayout(f)
            fl.setContentsMargins(16, 14, 16, 14)
            fl.setSpacing(3)
            l1 = QtWidgets.QLabel(label)
            l1.setProperty("role", "muted")
            l2 = QtWidgets.QLabel(val)
            l2.setProperty("role", "kpi")
            l3 = QtWidgets.QLabel(note)
            l3.setProperty("role", "muted")
            fl.addWidget(l1)
            fl.addWidget(l2)
            fl.addWidget(l3)
            krow.addWidget(f, 1)
            return l2

        self.kpi_cpm = kpi_box("LiveDesk (gpt-6-luna)", "66.0 /min", "5.1× faster than ChatGPT CUA")
        self.kpi_rt = kpi_box("Avg. reaction", "915 ms", "Best click: 490 ms")
        self.kpi_floor = kpi_box("Local pipeline floor", "789 /min", "70 ms avg · XShm + XTest")
        col.addLayout(krow)

        g_run = self._make_group(col)
        rrow = QtWidgets.QHBoxLayout()
        rrow.setSpacing(10)
        self.b_model = QtWidgets.QComboBox()
        self.b_model.addItems(["gpt-6-luna", "gpt-6.1-terra", "oracle (local floor)"])
        self.b_model.setFixedWidth(180)
        rrow.addWidget(self.b_model)

        self.b_secs = QtWidgets.QSpinBox()
        self.b_secs.setRange(10, 60)
        self.b_secs.setSingleStep(5)
        self.b_secs.setValue(20)
        self.b_secs.setSuffix(" s")
        self.b_secs.setFixedWidth(84)
        rrow.addWidget(self.b_secs)
        rrow.addStretch()

        self.btn_grid = QtWidgets.QPushButton("Run 16×16 Grid Test")
        self.btn_grid.setProperty("variant", "primary")
        self.btn_grid.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_grid.clicked.connect(self._run_grid_benchmark)
        rrow.addWidget(self.btn_grid)
        g_run.addLayout(rrow)

        self.bench_out = QtWidgets.QPlainTextEdit()
        self.bench_out.setReadOnly(True)
        self.bench_out.setMinimumHeight(290)
        self.bench_out.appendPlainText("OpenAI Published Baselines (openai.com/index/meet-skydive):")
        for name, cpm, rt_ms in OPENAI_REF:
            self.bench_out.appendPlainText(f"  {name:36s}  {cpm:6.1f} clicks/min  |  {rt_ms:5.0f} ms")
        self.bench_out.appendPlainText("\nLiveDesk Measured (20s live runs):")
        self.bench_out.appendPlainText(f"  {'LiveDesk · gpt-6-luna (WS Fast)':36s}    66.0 clicks/min  |    915 ms (best 490 ms)")
        self.bench_out.appendPlainText(f"  {'LiveDesk · gpt-6.1-terra (WS Fast)':36s}    45.0 clicks/min  |   1395 ms (best 817 ms)")
        self.bench_out.appendPlainText(f"  {'LiveDesk Local Floor (XShm+XTest)':36s}   789.0 clicks/min  |     70 ms (best 13.4 ms)")
        col.addWidget(self.bench_out, 1)
        return scroll

    # ------------------------------------------------------------ Layout Builders
    def _make_centered_scroll(self, max_w: int) -> tuple[QtWidgets.QScrollArea, QtWidgets.QVBoxLayout]:
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        outer = QtWidgets.QWidget()
        outer.setObjectName("ScrollContent")
        hl = QtWidgets.QHBoxLayout(outer)
        hl.setContentsMargins(24, 22, 24, 24)
        hl.addStretch()
        col_w = QtWidgets.QWidget()
        col_w.setMaximumWidth(max_w)
        col_w.setMinimumWidth(min(max_w, 540))
        col = QtWidgets.QVBoxLayout(col_w)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(12)
        hl.addWidget(col_w, 1)
        hl.addStretch()
        scroll.setWidget(outer)
        return scroll, col

    def _add_section(self, lay: QtWidgets.QVBoxLayout, title: str) -> None:
        lbl = QtWidgets.QLabel(title)
        lbl.setProperty("role", "section")
        lbl.setContentsMargins(2, 8, 0, 0)
        lay.addWidget(lbl)

    def _make_group(self, lay: QtWidgets.QVBoxLayout) -> QtWidgets.QVBoxLayout:
        f = QtWidgets.QFrame()
        f.setObjectName("GroupBox")
        gl = QtWidgets.QVBoxLayout(f)
        gl.setContentsMargins(16, 12, 16, 12)
        gl.setSpacing(10)
        lay.addWidget(f)
        return gl

    def _add_divider(self, lay: QtWidgets.QVBoxLayout) -> None:
        d = QtWidgets.QFrame()
        d.setObjectName("Hairline")
        lay.addWidget(d)

    def _add_combo_row(
        self, lay: QtWidgets.QVBoxLayout, title: str, subtitle: str,
        items: list[str], value: str, editable: bool = False,
    ) -> QtWidgets.QComboBox:
        r = QtWidgets.QHBoxLayout()
        r.setSpacing(16)
        tl = QtWidgets.QVBoxLayout()
        tl.setSpacing(1)
        l1 = QtWidgets.QLabel(title)
        l1.setProperty("role", "label")
        l2 = QtWidgets.QLabel(subtitle)
        l2.setProperty("role", "muted")
        l2.setWordWrap(True)
        tl.addWidget(l1)
        tl.addWidget(l2)
        r.addLayout(tl, 1)
        cb = QtWidgets.QComboBox()
        cb.setEditable(editable)
        cb.addItems(items)
        cb.setCurrentText(value)
        cb.setFixedWidth(210)
        r.addWidget(cb)
        lay.addLayout(r)
        return cb

    def _add_spin_row(
        self, lay: QtWidgets.QVBoxLayout, title: str, subtitle: str,
        lo: int, hi: int, step: int, value: int,
    ) -> QtWidgets.QSpinBox:
        r = QtWidgets.QHBoxLayout()
        r.setSpacing(16)
        tl = QtWidgets.QVBoxLayout()
        tl.setSpacing(1)
        l1 = QtWidgets.QLabel(title)
        l1.setProperty("role", "label")
        l2 = QtWidgets.QLabel(subtitle)
        l2.setProperty("role", "muted")
        l2.setWordWrap(True)
        tl.addWidget(l1)
        tl.addWidget(l2)
        r.addLayout(tl, 1)
        sp = QtWidgets.QSpinBox()
        sp.setRange(lo, hi)
        sp.setSingleStep(step)
        sp.setValue(value)
        sp.setFixedWidth(110)
        r.addWidget(sp)
        lay.addLayout(r)
        return sp

    def _add_switch_row(
        self, lay: QtWidgets.QVBoxLayout, title: str, subtitle: str,
        checked: bool, on_change=None,
    ) -> ToggleSwitch:
        r = QtWidgets.QHBoxLayout()
        r.setSpacing(16)
        tl = QtWidgets.QVBoxLayout()
        tl.setSpacing(1)
        l1 = QtWidgets.QLabel(title)
        l1.setProperty("role", "label")
        l2 = QtWidgets.QLabel(subtitle)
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

    # ------------------------------------------------------------ Theme & Icons
    def _refresh_icons(self) -> None:
        t = self.theme
        for idx, (_text, icon_name, _) in enumerate(self._nav_defs):
            active = idx == self.pages.currentIndex()
            self._nav_btns[idx].setIcon(svg_icon(icon_name, t.text if active else t.text_muted, 15))
        self.btn_theme_icon.setIcon(svg_icon("sun" if t.is_dark else "moon", t.text_muted, 15))
        self.btn_new_chat.setIcon(svg_icon("plus", t.text_secondary, 14))
        self.btn_float.setIcon(svg_icon("float_bar", t.text_secondary, 14))
        self.btn_demo_cur.setIcon(svg_icon("play", t.text_secondary, 13))
        hidden = self.in_key.echoMode() == QtWidgets.QLineEdit.Password
        self.btn_eye.setIcon(svg_icon("eye" if hidden else "eye_off", t.text_muted, 15))
        voice_on = bool(self.voice and self.voice.connected)
        self.btn_voice.setIcon(svg_icon("mic", t.status_ok if voice_on else t.text_secondary, 14))
        self.btn_mute.setIcon(svg_icon("mic_off" if self._muted else "mic", t.status_warn if self._muted else t.text_secondary, 14))
        self.btn_send.setIcon(svg_icon("square" if self._busy else "arrow_up", t.primary_fg, 15))

    def _apply_theme(self, theme_id: str, save: bool = True) -> None:
        tid = normalize_theme_id(theme_id)
        self.theme = get_theme(tid)
        self.cfg.theme = tid
        self.setStyleSheet(build_qss(self.theme))
        self.mini_bar.apply_theme(self.theme)
        self.live_orb.set_theme(self.theme)
        self.brand_mark.set_theme(self.theme)
        self.hero_mark.set_theme(self.theme)
        self.waveform.set_theme(self.theme)
        self.cursor_preview.set_appearance(self.theme, self.cfg.cursor_style)
        for sw in (self.sw_auto_win, self.sw_high_acc, self.sw_live_video, self.sw_speech_int, self.sw_replace_cur, self.sw_overlay, self.sw_safety, self.sw_confirm):
            sw.set_theme(self.theme)
        for k, card in self._theme_cards.items():
            card.set_selected(k == tid)
        self._refresh_icons()
        if self.engine is not None:
            self.engine.apply_appearance(self.cfg.theme, self.cfg.cursor_style, self.cfg.replace_system_cursor)
        if save:
            self.cfg.save()

    def _cycle_theme(self) -> None:
        i = (THEME_ORDER.index(self.cfg.theme) + 1) % len(THEME_ORDER) if self.cfg.theme in THEME_ORDER else 0
        self._apply_theme(THEME_ORDER[i], save=True)

    def _select_page(self, idx: int) -> None:
        self.pages.setCurrentIndex(idx)
        titles = ["Studio", "Models & Voice", "Appearance & Cursor", "Skydive Benchmarks"]
        self.page_title.setText(titles[idx])
        self.btn_new_chat.setVisible(idx == 0 and self._has_messages)
        for i, b in enumerate(self._nav_btns):
            b.setProperty("active", "true" if i == idx else "false")
            b.style().unpolish(b)
            b.style().polish(b)
        self._refresh_icons()

    def _select_cursor_style(self, style: str) -> None:
        st = normalize_cursor_style(style)
        self.cfg.cursor_style = st
        self.cfg.save()
        self.cursor_preview.set_appearance(self.theme, st)
        for cid, card in self._cursor_cards.items():
            card.set_selected(cid == st)
        if self.engine is not None:
            self.engine.apply_appearance(self.cfg.theme, self.cfg.cursor_style, self.cfg.replace_system_cursor)

    def _save_appearance_switches(self) -> None:
        self.cfg.replace_system_cursor = self.sw_replace_cur.isChecked()
        self.cfg.use_overlay = self.sw_overlay.isChecked()
        self.cfg.use_safety = self.sw_safety.isChecked()
        self.cfg.confirm_risky = self.sw_confirm.isChecked()
        self.cfg.save()
        if self.engine is not None:
            self.engine.apply_appearance(self.cfg.theme, self.cfg.cursor_style, self.cfg.replace_system_cursor)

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
        QtCore.QTimer.singleShot(280, lambda: self._demo_overlay and self._demo_overlay.demo_cursor(3.2))
        QtCore.QTimer.singleShot(3900, self._cleanup_demo_overlay)

    def _cleanup_demo_overlay(self) -> None:
        if self._demo_overlay is not None:
            self._demo_overlay.close()
            self._demo_overlay = None

    def _toggle_show_key(self) -> None:
        hidden = self.in_key.echoMode() == QtWidgets.QLineEdit.Password
        mode = QtWidgets.QLineEdit.Normal if hidden else QtWidgets.QLineEdit.Password
        self.in_key.setEchoMode(mode)
        self.in_gemini_key.setEchoMode(mode)
        self.in_deepseek_key.setEchoMode(mode)
        self._refresh_icons()

    def _enter_mini_bar(self) -> None:
        self.hide()
        self.mini_bar.place_bottom_center()
        self.mini_bar.show()
        self.mini_bar.raise_()
        self.mini_bar.input.setFocus()

    def _exit_mini_bar(self) -> None:
        self.mini_bar.hide()
        self.show()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------ Config Sync
    def _on_provider_pill_changed(self, label: str) -> None:
        pid = self._prov_by_label.get(label, "openai_api")
        models = PROVIDER_MODELS.get(pid, VISION_MODELS)
        self.s_provider.blockSignals(True)
        self.s_provider.setCurrentText(label)
        self.s_provider.blockSignals(False)
        self.s_primary.clear()
        self.s_primary.addItems(models)
        self.s_primary.setCurrentText(models[0])
        self.pill_model.set_options(models, models[0])
        self.pill_tier.setVisible(pid == "openai_api")
        c = self._sync_cfg()
        c.save()
        if self.engine is not None and not self._busy:
            self.engine.close()
            self.engine = None

    def _on_settings_provider_changed(self, label: str) -> None:
        pid = self._prov_by_label.get(label, "openai_api")
        models = PROVIDER_MODELS.get(pid, VISION_MODELS)
        self.s_primary.clear()
        self.s_primary.addItems(models)
        self.s_primary.setCurrentText(models[0])
        self.pill_provider.set_value(label)
        self.pill_model.set_options(models, models[0])
        self.pill_tier.setVisible(pid == "openai_api")

    def _on_pill_changed(self, _val: str) -> None:
        self.s_primary.setCurrentText(self.pill_model.value())
        self.s_tier.setCurrentText(self.pill_tier.value())
        c = self._sync_cfg()
        c.save()
        if self.engine is not None:
            prim, rec = c.effective_models()
            self.engine.luna_model = prim
            self.engine.terra_model = rec
            self.engine.service_tier = c.service_tier

    def _sync_cfg(self) -> LiveDeskConfig:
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
        c.voice_model = self.s_vmodel.currentText().strip() or "gpt-live-1.2"
        c.voice_name = self.s_vname.currentText().strip() or "marin"
        c.speech_eagerness = self.s_veager.currentText().strip() or "high"
        c.live_screen_video = self.sw_live_video.isChecked()
        c.voice_backend_model = self.s_vback.currentText().strip() or "gpt-6.1-terra"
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
        self.pill_provider.set_value(self._prov_labels.get(c.provider, "OpenAI API (WS Fast)"))
        self.pill_model.set_options(PROVIDER_MODELS.get(c.provider, VISION_MODELS), c.primary_model)
        self.pill_tier.set_value(c.service_tier)
        self.pill_tier.setVisible(c.provider == "openai_api")
        self.key_hint.setText(
            "Using env / saved key" if (not c.openai_api_key and c.resolve_api_key())
            else "For OpenAI WS Fast & GPT-Live Voice"
        )
        return c

    def _save_and_apply(self) -> None:
        c = self._sync_cfg()
        c.save()
        restart_voice = self.voice and (self.voice.connected or self.voice.reconnecting)
        if restart_voice:
            self._toggle_voice()
        if self.engine is not None and not self._busy:
            self.engine.close()
            self.engine = None
        self.save_toast.setVisible(True)
        QtCore.QTimer.singleShot(2200, lambda: self.save_toast.setVisible(False))
        if restart_voice:
            QtCore.QTimer.singleShot(450, self._toggle_voice)

    # ------------------------------------------------------------ Conversation UI
    def _ensure_chat_visible(self) -> None:
        if not self._has_messages:
            self._has_messages = True
            self.studio_stack.setCurrentIndex(1)
            if self.pages.currentIndex() == 0:
                self.btn_new_chat.setVisible(True)

    def _clear_conversation(self) -> None:
        while self.chat_lay.count() > 1:
            item = self.chat_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._active_activity = None
        self._has_messages = False
        self.studio_stack.setCurrentIndex(0)
        self.btn_new_chat.setVisible(False)

    def _scroll_chat_bottom(self) -> None:
        QtCore.QTimer.singleShot(20, lambda: self.chat_scroll.verticalScrollBar().setValue(
            self.chat_scroll.verticalScrollBar().maximum()
        ))

    def _add_user_bubble(self, text: str) -> None:
        self._ensure_chat_visible()
        row = QtWidgets.QWidget()
        hl = QtWidgets.QHBoxLayout(row)
        hl.setContentsMargins(0, 4, 0, 0)
        hl.addStretch()

        bub = QtWidgets.QFrame()
        bub.setObjectName("UserBubble")
        bub.setMaximumWidth(520)
        bl = QtWidgets.QVBoxLayout(bub)
        bl.setContentsMargins(14, 10, 14, 10)
        lbl = QtWidgets.QLabel(text)
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        bl.addWidget(lbl)
        hl.addWidget(bub)

        self.chat_lay.insertWidget(self.chat_lay.count() - 1, row)
        self._scroll_chat_bottom()

    def _start_activity_block(self) -> CollapsibleActivity:
        self._ensure_chat_visible()
        act = CollapsibleActivity()
        self.chat_lay.insertWidget(self.chat_lay.count() - 1, act)
        self._active_activity = act
        self._scroll_chat_bottom()
        return act

    def _add_assistant_reply(self, text: str, is_error: bool = False) -> None:
        self._ensure_chat_visible()
        lbl = QtWidgets.QLabel(text)
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        lbl.setContentsMargins(2, 2, 24, 6)
        if is_error:
            lbl.setStyleSheet(f"color: {self.theme.status_err}; font-size: 13.5px;")
        else:
            lbl.setStyleSheet("font-size: 13.5px; line-height: 1.5;")
        self.chat_lay.insertWidget(self.chat_lay.count() - 1, lbl)
        self._scroll_chat_bottom()

    # ------------------------------------------------------------ Engine Execution
    def _ensure_engine(self, warmup: bool = True) -> SkydiveEngine:
        with self._engine_lock:
            return self._ensure_engine_locked(warmup)

    def _ensure_engine_locked(self, warmup: bool) -> SkydiveEngine:
        c = self._sync_cfg()
        key = c.resolve_api_key()
        gkey = c.resolve_gemini_key()
        dkey = c.resolve_deepseek_key()
        if c.provider == "openai_api" and not key:
            raise RuntimeError("Missing OpenAI API key. Set it in Models & Voice, or switch to a local CLI subscription.")
        if c.provider == "gemini_api" and not gkey:
            raise RuntimeError("Missing Gemini API key. Set it in Models & Voice, or switch to Gemini Subscription (CLI).")
        if c.provider == "deepseek_api" and not dkey:
            raise RuntimeError("Missing DeepSeek API key. Set it in Models & Voice.")
        if self.engine is not None and self.engine.provider != c.provider:
            self.engine.close()
            self.engine = None
        if self.engine is None:
            self._cleanup_demo_overlay()
            prim, rec = c.effective_models()
            self.engine = SkydiveEngine(
                key=key,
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
            self, "Confirm Action", f"Allow LiveDesk to run:\n\n{reason}?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No,
        )
        res[0] = ans == QtWidgets.QMessageBox.Yes
        ev.set()

    def _set_busy_ui(self, busy: bool) -> None:
        self._busy = busy
        self.mini_bar.set_busy(busy)
        self.cmd_input.setPlaceholderText(
            "Steer or interrupt running task mid-flight (Enter)..." if busy
            else "Ask LiveDesk to control your desktop..."
        )
        self.btn_stop_sb.setProperty("variant", "danger_ghost" if busy else "ghost")
        self.btn_stop_sb.style().unpolish(self.btn_stop_sb)
        self.btn_stop_sb.style().polish(self.btn_stop_sb)
        self._refresh_icons()

    def _run_desktop_task_sync(self, task: str) -> str:
        self._busy = True
        self.bridge.status_msg.emit("Running...", self.theme.status_warn)
        try:
            eng = self._ensure_engine()
            eng.reset_safety()
            rep = eng.run_task(task, max_steps=self.cfg.max_steps)
            self.bridge.task_done.emit(rep.total_s, rep.aborted, rep.completed)
            self.bridge.add_reply.emit("LiveDesk", rep.summary)
            self.bridge.status_msg.emit(
                "Listening" if (self.voice and self.voice.connected) else "Ready",
                self.theme.status_ok,
            )
            return rep.summary
        except Exception as e:
            self.bridge.task_done.emit(0.0, True, False)
            self.bridge.add_reply.emit("Error", str(e))
            self.bridge.status_msg.emit("Error", self.theme.status_err)
            return f"Error: {e}"
        finally:
            self._busy = False

    def _on_primary_action(self) -> None:
        if self._busy:
            self._stop_now()
        else:
            self._submit_command()

    def _submit_command(self, preset_text: str | None = None) -> None:
        txt = (preset_text if preset_text is not None else self.cmd_input.text()).strip()
        if not txt:
            return
        if preset_text is None:
            self.cmd_input.clear()
        self._add_user_bubble(txt)
        if self.voice and self.voice.connected:
            self.voice.send_text(txt)
            return
        if self._busy:
            if self.engine is not None:
                self.engine.steer(txt)
                self._set_status("Steering live...", self.theme.status_warn)
                return
            self._add_assistant_reply("Already running a task — press Stop or Esc × 2 first.", is_error=True)
            return
        self._set_busy_ui(True)
        self._start_activity_block()
        threading.Thread(target=self._run_desktop_task_sync, args=(txt,), daemon=True).start()

    def _on_step(self, s: StepLog) -> None:
        if self._active_activity is None:
            self._start_activity_block()
        self._active_activity.add_step(s)
        self._scroll_chat_bottom()

    def _on_task_done(self, total_s: float, aborted: bool, completed: bool) -> None:
        if self._active_activity is not None:
            self._active_activity.finish(total_s, aborted=aborted, completed=completed)
            self._active_activity = None
        self._set_busy_ui(False)

    def _on_reply(self, speaker: str, text: str) -> None:
        if speaker == "You":
            self._add_user_bubble(text)
        elif speaker == "Error":
            self._add_assistant_reply(text, is_error=True)
        elif speaker == "Tool":
            if self._active_activity is None:
                self._start_activity_block()
            if text.startswith("Live "):
                self._active_activity.add_live_action(text[5:])
                self._scroll_chat_bottom()
        else:
            if self._active_activity is not None and not self._busy:
                self._active_activity = None
            self._add_assistant_reply(text, is_error=False)

    # ------------------------------------------------------------ GPT-Live Voice
    def _on_activity(self, mode: str, label: str) -> None:
        self._engine_mode = mode
        self._engine_label = label
        if self.live_orb.isVisible():
            if mode in ("thinking", "acting", "paused"):
                self.live_orb.set_state(mode, label)
            elif mode == "idle":
                if self._muted:
                    self.live_orb.set_state("muted", "Muted")
                elif self.voice and self.voice.connected:
                    self.live_orb.set_state("listening", "Listening")

    def _toggle_voice(self) -> None:
        if self.voice is not None and (self.voice.connected or self.voice.reconnecting):
            self.voice.stop()
            self.voice = None
            self._on_voice_ui(False)
            self._set_status("Ready", self.theme.status_ok)
            return

        c = self._sync_cfg()
        key = c.resolve_api_key()
        if not key:
            QtWidgets.QMessageBox.warning(self, "API Key Required", "Set your OpenAI API key in Models & Voice first.")
            self._select_page(1)
            return

        self.btn_voice.setEnabled(False)
        self.btn_voice.setText("  Connecting...")
        self.live_orb.set_state("connecting", "Connecting")
        self.live_orb.show_orb()
        if self.engine and self.engine.overlay:
            self.engine.overlay.set_hud_visible(False)

        def worker():
            try:
                # Pure live-video gpt-live-1.2 doesn't need screenshot-loop WS warmup!
                need_ws_warmup = not (c.voice_model.startswith("gpt-live-1.2") and c.live_screen_video)
                eng = self._ensure_engine(warmup=need_ws_warmup)
                if eng.overlay:
                    eng.overlay.set_hud_visible(False)
                v = GPTLiveSession(
                    api_key=key,
                    voice_model=c.voice_model,
                    backend_model=c.voice_backend_model,
                    voice_name=c.voice_name,
                    speech_eagerness=c.speech_eagerness,
                    live_screen_video=c.live_screen_video,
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
                    on_transcript=lambda sp, tx: self.bridge.add_reply.emit(sp, tx),
                    on_error=lambda err: self.bridge.add_reply.emit("Error", err),
                    on_disconnected=lambda _why: self.bridge.voice_state.emit(False),
                    speech_interrupt_enabled=c.speech_interrupt,
                )
                if v.start(wait_timeout=10.0):
                    self.voice = v
                    self.bridge.voice_state.emit(True)
                    self.bridge.status_msg.emit("Listening", self.theme.status_ok)
                else:
                    v.stop()
                    self.bridge.voice_state.emit(False)
                    self.bridge.add_reply.emit("Error", "GPT-Live connection timed out.")
            except Exception as e:
                self.bridge.voice_state.emit(False)
                self.bridge.add_reply.emit("Error", f"GPT-Live error: {e}")

        threading.Thread(target=worker, daemon=True).start()

    def _on_voice_ui(self, connected: bool) -> None:
        self.btn_voice.setEnabled(True)
        self.btn_voice.setText("  Live" if connected else "  Voice")
        self.live_usage.setVisible(connected)
        self.waveform.setVisible(connected)
        self.btn_mute.setVisible(connected)
        self.mini_bar.set_voice(connected)
        if connected:
            self.live_orb.set_state("listening", "Listening")
            self.live_orb.show_orb()
            if self.engine and self.engine.overlay:
                self.engine.overlay.set_hud_visible(False)
        else:
            self._muted = False
            self.live_orb.hide()
            if self.engine and self.engine.overlay:
                self.engine.overlay.set_hud_visible(True)
        self._refresh_icons()

    def _toggle_mute(self) -> None:
        if not self.voice:
            return
        self._muted = not self._muted
        self.voice.set_muted(self._muted)
        self._set_status("Muted" if self._muted else "Listening", self.theme.status_warn if self._muted else self.theme.status_ok)
        if self.live_orb.isVisible() and self._engine_mode == "idle":
            self.live_orb.set_state("muted" if self._muted else "listening", "Muted" if self._muted else "Listening")
        self._refresh_icons()

    def _clear_screen_drawings(self) -> None:
        if self.engine is not None:
            self.engine.clear_screen_drawings()

    def _stop_now(self) -> None:
        if self.voice and self.voice.connected:
            self.voice.stop_actions()
        elif self.engine:
            self.engine.abort("Stopped")
        self._set_busy_ui(False)
        self._set_status("Stopped", self.theme.status_err)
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
            if self.live_usage.text() != label:
                self.live_usage.setText(label)
                self.live_usage.setToolTip(
                    f"Backend · {self.voice.backend_input:,} input ({self.voice.backend_cached:,} cached) · "
                    f"{self.voice.backend_output:,} output. Voice time and extra tools billed separately."
                )
        self.waveform.set_state(conn and not reconn and not self._muted, mic)
        if self.live_orb.isVisible():
            self.live_orb.set_levels(mic, spk)
            # Smoothly switch between reconnecting / speaking / listening / muted when engine is idle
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

    def _set_status(self, text: str, color: str) -> None:
        self.status_lbl.setText(text)
        self.status_dot.setStyleSheet(f"color: {color}; font-size: 8px;")

    # ------------------------------------------------------------ Benchmarks
    def _run_grid_benchmark(self) -> None:
        c = self._sync_cfg()
        sel = self.b_model.currentText()
        prov = "oracle" if sel.startswith("oracle") else ("terra" if "terra" in sel else "luna")
        mod = "local" if prov == "oracle" else sel
        secs = self.b_secs.value()
        key = c.resolve_api_key()
        if prov != "oracle" and not key:
            QtWidgets.QMessageBox.warning(self, "API Key Required", "Set your OpenAI API key in Models & Voice first.")
            return

        self.btn_grid.setEnabled(False)
        self.btn_grid.setText("Running...")
        self.bench_out.appendPlainText(f"\nRunning 16×16 Grid Test ({mod}, {secs}s, tier={c.service_tier})...")

        def worker():
            try:
                res = run_grid_test(
                    prov, mod, secs, seed=42, api_key=key, img_size=512, tier=c.service_tier,
                    on_progress=lambda st, h, m, rt: self.bridge.bench_line.emit(
                        f"  click #{st:3d}  hits={h:3d}  miss={m:2d}  reaction={rt:5.0f} ms"
                    ) if st % 4 == 0 or st <= 2 else None,
                )
                self.bridge.bench_kpis.emit(
                    f"{res['clicks_per_min']:.1f} /min",
                    f"{res['avg_reaction_ms']:.0f} ms",
                    f"{res['accuracy_pct']:.1f}%",
                )
                self.bridge.bench_line.emit(
                    f"Result · {res['label']}: {res['clicks_per_min']} clicks/min | "
                    f"{res['avg_reaction_ms']} ms avg (best {res['min_reaction_ms']} ms) | {res['accuracy_pct']}% acc"
                )
            except Exception as e:
                self.bridge.bench_line.emit(f"Error: {e}")
            finally:
                self.bridge.bench_done.emit()

        threading.Thread(target=worker, daemon=True).start()

    def _append_bench(self, line: str) -> None:
        self.bench_out.appendPlainText(line)

    def _update_bench_kpis(self, cpm: str, rt: str, acc: str) -> None:
        self.kpi_cpm.setText(cpm)
        self.kpi_rt.setText(rt)
        self.kpi_floor.setText(acc)

    def _on_bench_done(self) -> None:
        self.btn_grid.setEnabled(True)
        self.btn_grid.setText("Run 16×16 Grid Test")

    def closeEvent(self, ev) -> None:
        self.live_orb.close()
        self.mini_bar.close()
        self._cleanup_demo_overlay()
        if self.voice:
            self.voice.stop()
        if self.engine:
            self.engine.close()
        super().closeEvent(ev)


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
    win = LiveDeskWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
