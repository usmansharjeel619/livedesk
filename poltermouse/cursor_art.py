"""Restrained, Skydive-grade vector QPainter renderer for Poltermouse's AI cursor & HUD.

Designed to match the quiet visual craft of OpenAI Skydive & macOS/Figma cursors:
  - `skydive`   : Obsidian-black sculpted arrow, razor-sharp white rim, subtle diffused halo
  - `porcelain` : Pearl-white sculpted arrow, charcoal hairline rim, soft ambient shadow
  - `precision` : Editorial obsidian arrow paired with a fine 1px precision ring
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from PyQt5 import QtCore, QtGui

from .themes import Theme, normalize_cursor_style, ui_font_family


@dataclass
class ClickRipple:
    x: float
    y: float
    born: float
    duration: float = 0.42
    label: str = ""
    color: str = ""


@dataclass
class CalloutAnnotation:
    x: float
    y: float
    label: str = ""
    born: float = 0.0
    duration: float = 18.0   # <= 0 means persistent until cleared
    kind: str = "circle"     # "text" | "circle" | "box" | "arrow" | "underline" | "pen" | "freehand" | "marker" | "background"
    x2: float = 0.0
    y2: float = 0.0
    w: float = 0.0
    h: float = 0.0
    color: str = "amber"
    size: int = 0
    points: list[tuple[float, float]] = field(default_factory=list)
    id: str = ""
    opacity: float = 1.0

    def __post_init__(self) -> None:
        if self.points is None:
            self.points = []


_INK_COLORS: dict[str, str] = {
    "amber": "#f59e0b",
    "yellow": "#facc15",
    "coral": "#fb7185",
    "red": "#ef4444",
    "emerald": "#34d399",
    "green": "#22c55e",
    "sky": "#38bdf8",
    "blue": "#3b82f6",
    "violet": "#a78bfa",
    "white": "#f8fafc",
    "ink": "#18181b",
}

_VIEWPORT_MARGIN = 14.0
_ORB_SAFE_W = 260.0
_ORB_SAFE_H = 72.0


def _resolve_ink(color: str, fallback: str) -> str:
    c = (color or "").strip().lower()
    if c in _INK_COLORS:
        return _INK_COLORS[c]
    if c.startswith("#") and len(c) in (4, 7):
        return c
    return fallback


def _qcolor(hex_color: str, alpha: int = 255) -> QtGui.QColor:
    c = QtGui.QColor(hex_color)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


def _clamp_point(px: float, py: float, vw: float, vh: float, pad: float = 4.0) -> tuple[float, float]:
    max_x = max(pad, vw - pad)
    max_y = max(pad, vh - pad)
    return (max(pad, min(max_x, px)), max(pad, min(max_y, py)))


def _resolve_box_rect(
    a: CalloutAnnotation,
    min_w: float = 24.0,
    min_h: float = 20.0,
    default_w: float = 120.0,
    default_h: float = 72.0,
) -> tuple[float, float, float, float]:
    has_end = (a.x2 != 0.0 or a.y2 != 0.0)
    if a.w <= 0.0:
        if has_end:
            bx = min(a.x, a.x2)
            bw = max(min_w, abs(a.x2 - a.x))
        else:
            bx = a.x
            bw = max(min_w, default_w)
    else:
        bx = a.x
        bw = max(min_w, a.w)

    if a.h <= 0.0:
        if has_end:
            by = min(a.y, a.y2)
            bh = max(min_h, abs(a.y2 - a.y))
        else:
            by = a.y
            bh = max(min_h, default_h)
    else:
        by = a.y
        bh = max(min_h, a.h)
    return bx, by, bw, bh


def _resolve_line_end(a: CalloutAnnotation, default_dx: float = 80.0) -> tuple[float, float]:
    has_x2 = a.x2 != 0.0
    has_y2 = a.y2 != 0.0
    if has_x2 or has_y2:
        x2 = a.x2
        y2 = a.y2 if has_y2 else a.y
        return x2, y2
    return a.x + max(default_dx, a.w), a.y


def _resolve_arrow_endpoints(a: CalloutAnnotation) -> tuple[float, float, float, float]:
    if a.x2 == 0.0 and a.y2 == 0.0:
        return a.x - 90.0, a.y - 60.0, a.x, a.y
    return a.x, a.y, a.x2, a.y2


def _estimate_text_size(text: str, font_px: int, max_w: float) -> tuple[float, float]:
    if not text:
        return (48.0, float(font_px + 14))
    char_w = font_px * 0.58
    lines_in = [ln for ln in text.splitlines() if ln.strip()][:8] or [text]
    wrapped_count = 0
    max_line_w = 0.0
    for ln in lines_in:
        est = len(ln) * char_w
        if est <= max_w:
            wrapped_count += 1
            max_line_w = max(max_line_w, est)
        else:
            chunks = max(1, int(math.ceil(est / max(40.0, max_w))))
            wrapped_count += chunks
            max_line_w = max(max_line_w, max_w)
    wrapped_count = min(10, max(1, wrapped_count))
    lh = font_px + 6.0
    bw = max_line_w + 32.0
    bh = lh * wrapped_count + 12.0
    return (bw, bh)


def annotation_bounds(a: CalloutAnnotation) -> tuple[float, float, float, float]:
    """Pure offline bounding box helper returning (x, y, w, h) in annotation coordinates."""
    kind = (a.kind or "circle").lower()
    pts = a.points or []

    if kind == "text":
        font_px = max(13, min(36, int(a.size) if a.size > 0 else 18))
        bw, bh = _estimate_text_size(a.label or "", font_px, 460.0)
        return (float(a.x), float(a.y), bw, bh)

    if kind == "box":
        return _resolve_box_rect(a, min_w=24.0, min_h=20.0, default_w=120.0, default_h=72.0)

    if kind == "background":
        return _resolve_box_rect(a, min_w=24.0, min_h=20.0, default_w=240.0, default_h=120.0)

    if kind == "arrow":
        x1, y1, x2, y2 = _resolve_arrow_endpoints(a)
        pad = 18.0
        min_x = min(x1, x2) - pad
        min_y = min(y1, y2) - pad
        max_x = max(x1, x2) + pad
        max_y = max(y1, y2) + pad
        return (min_x, min_y, max_x - min_x, max_y - min_y)

    if kind == "underline":
        x1, y1 = float(a.x), float(a.y)
        x2, y2 = _resolve_line_end(a, default_dx=80.0)
        pad = 8.0
        min_x = min(x1, x2) - pad
        min_y = min(y1, y2) - pad
        max_x = max(x1, x2) + pad
        max_y = max(y1, y2) + pad
        return (min_x, min_y, max_x - min_x, max_y - min_y)

    if kind in ("pen", "freehand"):
        stroke_w = max(2.0, float(a.size) if a.size > 0 else 3.4)
        pad = max(6.0, stroke_w * 0.5 + 4.0)
        if len(pts) >= 2:
            xs = [float(pt[0]) for pt in pts]
            ys = [float(pt[1]) for pt in pts]
            min_x, max_x = min(xs) - pad, max(xs) + pad
            min_y, max_y = min(ys) - pad, max(ys) + pad
            return (min_x, min_y, max_x - min_x, max_y - min_y)
        if a.x2 != 0.0 or a.y2 != 0.0:
            min_x = min(a.x, a.x2) - pad
            min_y = min(a.y, a.y2) - pad
            max_x = max(a.x, a.x2) + pad
            max_y = max(a.y, a.y2) + pad
            return (min_x, min_y, max_x - min_x, max_y - min_y)
        if len(pts) == 1:
            return (float(pts[0][0]) - pad, float(pts[0][1]) - pad, pad * 2.0, pad * 2.0)
        return (float(a.x) - pad, float(a.y) - pad, pad * 2.0, pad * 2.0)

    if kind == "marker":
        stroke_w = max(14.0, float(a.size) if a.size > 0 else 22.0)
        pad = stroke_w * 0.5 + 2.0
        if len(pts) >= 2:
            xs = [float(pt[0]) for pt in pts]
            ys = [float(pt[1]) for pt in pts]
            min_x, max_x = min(xs) - pad, max(xs) + pad
            min_y, max_y = min(ys) - pad, max(ys) + pad
            return (min_x, min_y, max_x - min_x, max_y - min_y)
        if a.w > 0.0 or a.h > 0.0:
            return _resolve_box_rect(a, min_w=16.0, min_h=stroke_w, default_w=80.0, default_h=stroke_w)
        if a.x2 != 0.0 or a.y2 != 0.0:
            x2, y2 = _resolve_line_end(a, default_dx=80.0)
            min_x = min(a.x, x2) - pad
            min_y = min(a.y, y2) - pad
            max_x = max(a.x, x2) + pad
            max_y = max(a.y, y2) + pad
            return (min_x, min_y, max_x - min_x, max_y - min_y)
        return (float(a.x) - 40.0, float(a.y) - pad, 80.0, pad * 2.0)

    # Default: circle / ellipse
    rx = (a.w / 2.0) if a.w > 8 else float(a.size if a.size >= 12 else 28.0)
    ry = (a.h / 2.0) if a.h > 8 else rx
    pad = 4.0
    return (float(a.x) - rx - pad, float(a.y) - ry - pad, (rx + pad) * 2.0, (ry + pad) * 2.0)


def _segment_intersects_aabb(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    min_x: float,
    min_y: float,
    max_x: float,
    max_y: float,
) -> bool:
    """Liang-Barsky segment vs axis-aligned rectangle intersection test."""
    dx = x2 - x1
    dy = y2 - y1
    t0, t1 = 0.0, 1.0
    for p_val, q_val in (
        (-dx, x1 - min_x),
        (dx, max_x - x1),
        (-dy, y1 - min_y),
        (dy, max_y - y1),
    ):
        if p_val == 0.0:
            if q_val < 0.0:
                return False
        else:
            r = q_val / p_val
            if p_val < 0.0:
                if r > t1:
                    return False
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return False
                if r < t1:
                    t1 = r
    return t0 <= t1


def _rects_overlap(
    ax: float,
    ay: float,
    aw: float,
    ah: float,
    bx: float,
    by: float,
    bw: float,
    bh: float,
) -> bool:
    return not (ax + aw < bx or bx + bw < ax or ay + ah < by or by + bh < ay)


def annotation_intersects_rect(
    a: CalloutAnnotation,
    rx: float,
    ry: float,
    rw: float,
    rh: float,
) -> bool:
    """Return True if annotation `a` intersects rectangle `(rx, ry, rw, rh)`."""
    if rw < 0.0:
        rx += rw
        rw = -rw
    if rh < 0.0:
        ry += rh
        rh = -rh
    rmin_x, rmin_y, rmax_x, rmax_y = float(rx), float(ry), float(rx + rw), float(ry + rh)

    kind = (a.kind or "circle").lower()
    pts = a.points or []

    if kind in ("pen", "freehand", "marker"):
        stroke_w = (
            max(14.0, float(a.size) if a.size > 0 else 22.0)
            if kind == "marker"
            else max(2.0, float(a.size) if a.size > 0 else 3.4)
        )
        half = stroke_w * 0.5 + 2.0
        if len(pts) >= 2:
            for i in range(len(pts) - 1):
                if _segment_intersects_aabb(
                    float(pts[i][0]),
                    float(pts[i][1]),
                    float(pts[i + 1][0]),
                    float(pts[i + 1][1]),
                    rmin_x - half,
                    rmin_y - half,
                    rmax_x + half,
                    rmax_y + half,
                ):
                    return True
            return False
        if kind == "marker" and (a.w > 0.0 or a.h > 0.0):
            bx, by, bw, bh = _resolve_box_rect(a, min_w=16.0, min_h=stroke_w, default_w=80.0, default_h=stroke_w)
            return _rects_overlap(bx, by, bw, bh, rx, ry, rw, rh)
        if a.x2 != 0.0 or a.y2 != 0.0:
            x2, y2 = (_resolve_line_end(a) if kind == "marker" else (a.x2, a.y2))
            return _segment_intersects_aabb(
                float(a.x),
                float(a.y),
                float(x2),
                float(y2),
                rmin_x - half,
                rmin_y - half,
                rmax_x + half,
                rmax_y + half,
            )

    if kind == "arrow":
        x1, y1, x2, y2 = _resolve_arrow_endpoints(a)
        pad = 10.0
        return _segment_intersects_aabb(
            x1, y1, x2, y2, rmin_x - pad, rmin_y - pad, rmax_x + pad, rmax_y + pad
        )

    if kind == "underline":
        x1, y1 = float(a.x), float(a.y)
        x2, y2 = _resolve_line_end(a, default_dx=80.0)
        pad = 6.0
        return _segment_intersects_aabb(
            x1, y1, x2, y2, rmin_x - pad, rmin_y - pad, rmax_x + pad, rmax_y + pad
        )

    if kind not in ("text", "box", "background", "pen", "freehand", "marker", "arrow", "underline"):
        # Default circle/ellipse vs rect test
        erx = (a.w / 2.0) if a.w > 8 else float(a.size if a.size >= 12 else 28.0)
        ery = (a.h / 2.0) if a.h > 8 else erx
        erx = max(1.0, erx + 4.0)
        ery = max(1.0, ery + 4.0)
        closest_x = max(rmin_x, min(float(a.x), rmax_x))
        closest_y = max(rmin_y, min(float(a.y), rmax_y))
        nx = (closest_x - float(a.x)) / erx
        ny = (closest_y - float(a.y)) / ery
        return (nx * nx + ny * ny) <= 1.0

    bx, by, bw, bh = annotation_bounds(a)
    return _rects_overlap(bx, by, bw, bh, rx, ry, rw, rh)


def draw_comet_trail(
    p: QtGui.QPainter,
    trail: list[tuple[float, float, float]],
    now: float,
    theme: Theme,
    style: str = "skydive",
) -> None:
    """Whisper-soft translucent motion wake (short, calm, zero neon laser)."""
    if len(trail) < 2:
        return
    max_age = 0.20
    pts = [(x, y) for (x, y, t) in trail if now - t <= max_age]
    if len(pts) < 2:
        return

    path = QtGui.QPainterPath(QtCore.QPointF(pts[0][0], pts[0][1]))
    for i in range(1, len(pts) - 1):
        mx = (pts[i][0] + pts[i + 1][0]) * 0.5
        my = (pts[i][1] + pts[i + 1][1]) * 0.5
        path.quadTo(pts[i][0], pts[i][1], mx, my)
    path.lineTo(pts[-1][0], pts[-1][1])

    wake_hex = "#18181b" if (not theme.is_dark and style != "porcelain") else "#e4e4e7"
    grad = QtGui.QLinearGradient(pts[0][0], pts[0][1], pts[-1][0], pts[-1][1])
    grad.setColorAt(0.0, _qcolor(wake_hex, 0))
    grad.setColorAt(0.65, _qcolor(wake_hex, 38))
    grad.setColorAt(1.0, _qcolor(wake_hex, 85))

    pen = QtGui.QPen(QtGui.QBrush(grad), 2.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(QtCore.Qt.NoBrush)
    p.drawPath(path)


def draw_click_ripples(
    p: QtGui.QPainter,
    ripples: list[ClickRipple],
    now: float,
    theme: Theme,
    style: str = "skydive",
) -> None:
    """Clean single tactile tap ring (Apple / Skydive aesthetic, zero starbursts)."""
    for r in ripples:
        prog = (now - r.born) / max(0.05, r.duration)
        if prog < 0.0 or prog > 1.0:
            continue
        ease = 1.0 - (1.0 - prog) ** 3
        fade = max(0.0, 1.0 - prog)
        rad = 5.0 + 24.0 * ease

        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, int(90 * fade)), 2.6))
        p.drawEllipse(QtCore.QPointF(r.x, r.y), rad, rad)
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, int(225 * fade)), 1.4))
        p.drawEllipse(QtCore.QPointF(r.x, r.y), rad, rad)


def draw_ai_cursor(
    p: QtGui.QPainter,
    x: float,
    y: float,
    now: float,
    theme: Theme,
    style: str = "skydive",
    badge_text: str = "",
    thinking: bool = False,
    opacity: float = 1.0,
) -> None:
    """Draw the bespoke ergonomic Skydive pointer with exact hotspot at (x, y)."""
    if opacity <= 0.01:
        return
    style = normalize_cursor_style(style)
    p.save()
    p.setOpacity(max(0.0, min(1.0, opacity)))

    pulse = 0.5 + 0.5 * math.sin(now * (5.0 if thinking else 2.6))

    # 1. Soft diffused ambient halo
    halo_r = (22.0 + 4.0 * pulse) if thinking else 17.5
    halo_c = "#ffffff" if style != "porcelain" else "#94a3b8"
    grad_halo = QtGui.QRadialGradient(x + 6.0, y + 8.0, halo_r)
    grad_halo.setColorAt(0.0, _qcolor(halo_c, int(68 + 32 * pulse)))
    grad_halo.setColorAt(0.55, _qcolor(halo_c, int(22 + 12 * pulse)))
    grad_halo.setColorAt(1.0, _qcolor(halo_c, 0))
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(grad_halo)
    p.drawEllipse(QtCore.QPointF(x + 6.0, y + 8.0), halo_r, halo_r)

    # 2. Optional precision hairline ring or subtle thinking arc
    if style == "precision":
        p.save()
        rad = 11.5 + 1.5 * pulse
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 80), 2.0))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawEllipse(QtCore.QPointF(x, y), rad, rad)
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 210), 1.0))
        p.drawEllipse(QtCore.QPointF(x, y), rad, rad)
        p.restore()
    elif thinking:
        p.save()
        rect = QtCore.QRectF(x - 9.0, y - 9.0, 18.0, 18.0)
        pen_arc = QtGui.QPen(QtGui.QColor(255, 255, 255, 185), 1.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
        p.setPen(pen_arc)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawArc(rect, int((now * 240.0) % 360.0) * 16, 100 * 16)
        p.restore()

    # 3. Ergonomic sculpted Skydive / Apple-proportioned pointer silhouette (tip at exact x, y)
    path = QtGui.QPainterPath()
    path.moveTo(x, y)
    path.lineTo(x + 17.2, y + 12.6)
    path.quadTo(x + 10.6, y + 13.0, x + 9.4, y + 14.3)
    path.quadTo(x + 8.2, y + 15.6, x + 5.2, y + 21.8)
    path.closeSubpath()

    # Soft realistic elevation drop shadow
    p.save()
    p.translate(1.2, 2.2)
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(QtGui.QColor(0, 0, 0, 105))
    p.drawPath(path)
    p.restore()

    if style == "porcelain":
        grad_fill = QtGui.QLinearGradient(x, y, x + 16, y + 20)
        grad_fill.setColorAt(0.0, QtGui.QColor("#ffffff"))
        grad_fill.setColorAt(1.0, QtGui.QColor("#e4e4e7"))
        rim = QtGui.QColor("#18181b")
        rim_w = 1.4
    else:
        grad_fill = QtGui.QLinearGradient(x, y, x + 16, y + 20)
        grad_fill.setColorAt(0.0, QtGui.QColor("#2c2c32"))
        grad_fill.setColorAt(0.35, QtGui.QColor("#141417"))
        grad_fill.setColorAt(1.0, QtGui.QColor("#0a0a0c"))
        rim = QtGui.QColor("#ffffff")
        rim_w = 1.65

    p.setBrush(grad_fill)
    p.setPen(QtGui.QPen(rim, rim_w, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
    p.drawPath(path)

    # 4. Quiet minimalist pill tag (Figma / Skydive collaborator label)
    if badge_text:
        clean = badge_text.replace("Poltermouse · ", "").strip() or "Poltermouse"
        font = QtGui.QFont(ui_font_family(), 8)
        font.setWeight(QtGui.QFont.DemiBold)
        p.setFont(font)
        fm = QtGui.QFontMetrics(font)
        txt = clean[:22]
        tw = fm.horizontalAdvance(txt)
        pill_w = tw + 22
        pill_h = 20
        px = x + 18.0
        py = y + 18.0
        rect = QtCore.QRectF(px, py, pill_w, pill_h)

        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 85))
        p.drawRoundedRect(rect.translated(0, 1.5), 10, 10)

        p.setBrush(_qcolor(theme.hud_bg, 232))
        p.setPen(QtGui.QPen(_qcolor(theme.hud_border, 220), 1.0))
        p.drawRoundedRect(rect, 10, 10)

        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_qcolor("#f4f4f5" if not thinking else theme.status_ok, int(170 + 85 * pulse)))
        p.drawEllipse(QtCore.QPointF(px + 9.0, py + pill_h / 2.0), 2.5, 2.5)

        p.setPen(_qcolor(theme.hud_text, 240))
        p.drawText(
            QtCore.QRectF(px + 15.0, py, pill_w - 18.0, pill_h),
            QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
            txt,
        )

    p.restore()


def _measure_callout(
    p: QtGui.QPainter,
    text: str,
    font_px: int = 13,
    max_w: int = 420,
) -> tuple[QtGui.QFont, list[str], int, int, int, int]:
    font = QtGui.QFont(ui_font_family())
    font.setPixelSize(max(11, min(38, int(font_px))))
    font.setWeight(QtGui.QFont.DemiBold)
    p.setFont(font)
    fm = QtGui.QFontMetrics(font)

    lines = [ln for ln in text.splitlines() if ln.strip()][:8] or [text]
    wrapped: list[str] = []
    for ln in lines:
        if fm.horizontalAdvance(ln) <= max_w:
            wrapped.append(ln)
            continue
        cur = ""
        for word in ln.split(" "):
            cand = (cur + " " + word).strip()
            if cur and fm.horizontalAdvance(cand) > max_w:
                wrapped.append(cur)
                cur = word
            else:
                cur = cand
        if cur:
            wrapped.append(cur)
    wrapped = wrapped[:10]

    lh = fm.height() + 4
    tw = max((fm.horizontalAdvance(ln) for ln in wrapped), default=0)
    pad_x = 12
    pad_y = 7
    bw = tw + pad_x * 2 + 8
    bh = lh * len(wrapped) + pad_y * 2 - 2
    return font, wrapped, lh, tw, bw, bh


def _place_callout_rect(
    px: float,
    py: float,
    bw: float,
    bh: float,
    vw: float,
    vh: float,
    avoid_rect: QtCore.QRectF | None = None,
    occupied_rects: list[QtCore.QRectF] | None = None,
) -> QtCore.QRectF:
    """Place a callout pill cleanly inside the viewport avoiding target & prior pills."""
    margin = _VIEWPORT_MARGIN
    gap = 8.0

    def _clamp(x: float, y: float) -> QtCore.QRectF:
        cx = max(margin, min(max(margin, vw - bw - margin), x))
        cy = max(margin, min(max(margin, vh - bh - margin), y))
        return QtCore.QRectF(cx, cy, bw, bh)

    # Flip left or below avoid_rect if placing right of target clips viewport
    if avoid_rect is not None and (px + bw > vw - margin):
        cand_left = avoid_rect.left() - bw - 12.0
        if cand_left >= margin:
            px = cand_left
        else:
            px = avoid_rect.center().x() - bw / 2.0
            py = avoid_rect.bottom() + 10.0

    rect = _clamp(px, py)
    if not occupied_rects:
        return rect

    def _collides(r: QtCore.QRectF) -> QtCore.QRectF | None:
        expanded = r.adjusted(-gap * 0.5, -gap * 0.5, gap * 0.5, gap * 0.5)
        for occ in occupied_rects:
            if expanded.intersects(occ):
                return occ
        return None

    if _collides(rect) is None:
        return rect

    # Try clean candidate offsets around initial position (below, above, left, right)
    candidates: list[QtCore.QRectF] = []
    cur = rect
    for _ in range(8):
        hit = _collides(cur)
        if hit is None:
            return cur
        options = [
            _clamp(cur.x(), hit.bottom() + gap),
            _clamp(cur.x(), hit.top() - bh - gap),
            _clamp(hit.right() + gap, cur.y()),
            _clamp(hit.left() - bw - gap, cur.y()),
        ]
        free = next(
            (o for o in options if _collides(o) is None and (avoid_rect is None or not o.intersects(avoid_rect))),
            None,
        )
        if free is not None:
            return free
        # Otherwise pick first non-colliding even if near avoid_rect, else keep nudging down
        free_any = next((o for o in options if _collides(o) is None), None)
        if free_any is not None:
            return free_any
        candidates.extend(options)
        cur = options[0]
        if cur.y() >= vh - bh - margin:
            # Wrap back to right/left shifted option
            cur = options[2]

    # Final fallback: choose candidate with least overlap area
    def _overlap_area(r: QtCore.QRectF) -> float:
        total = 0.0
        for occ in occupied_rects:
            inter = r.intersected(occ)
            if not inter.isEmpty():
                total += inter.width() * inter.height()
        return total

    best = min([rect] + candidates, key=_overlap_area)
    return best


def _draw_callout_pill(
    p: QtGui.QPainter,
    px: float,
    py: float,
    text: str,
    ink_hex: str,
    theme: Theme,
    font_px: int = 13,
    max_w: int = 420,
    avoid_rect: QtCore.QRectF | None = None,
    occupied_rects: list[QtCore.QRectF] | None = None,
    reveal_chars: int | None = None,
) -> QtCore.QRectF | None:
    """Draw a themed frosted Skydive floating label/note plate without overlapping targets."""
    if not text:
        return None
    # Pre-measure using FULL text so typewriter reveals never resize or jitter near edges.
    font, wrapped_full, lh, tw, bw, bh = _measure_callout(p, text, font_px=font_px, max_w=max_w)
    pad_x = 12
    pad_y = 7

    vp = p.viewport()
    vw = float(vp.width()) if vp.width() > 0 else 1920.0
    vh = float(vp.height()) if vp.height() > 0 else 1080.0

    rect = _place_callout_rect(px, py, bw, bh, vw, vh, avoid_rect=avoid_rect, occupied_rects=occupied_rects)
    if occupied_rects is not None:
        occupied_rects.append(rect)

    # Soft elevation shadow (lighter on paper/light theme)
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(QtGui.QColor(0, 0, 0, 115 if theme.is_dark else 52))
    p.drawRoundedRect(rect.translated(0, 3), 9, 9)

    # Themed frosted surface card respecting theme surface / border / text colors
    p.setBrush(_qcolor(theme.surface, 240 if theme.is_dark else 244))
    p.setPen(QtGui.QPen(_qcolor(ink_hex if reveal_chars is not None else theme.border_strong, 210), 1.35))
    p.drawRoundedRect(rect, 9, 9)

    # Left ink accent bar
    bar = QtCore.QRectF(rect.x() + 6.0, rect.y() + 6.5, 3.0, rect.height() - 13.0)
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(_qcolor(ink_hex, 250))
    p.drawRoundedRect(bar, 1.5, 1.5)

    p.setFont(font)
    p.setPen(_qcolor(theme.text, 250))
    ty = rect.y() + pad_y
    remaining = reveal_chars
    for ln in wrapped_full:
        if remaining is None:
            draw_ln = ln
        elif remaining <= 0:
            break
        else:
            draw_ln = ln[:remaining]
            remaining -= len(ln)
        p.drawText(
            QtCore.QRectF(rect.x() + pad_x + 4.0, ty, tw + 8.0, lh),
            QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
            draw_ln,
        )
        ty += lh
    return rect


def _build_smooth_path(pts: list[tuple[float, float]]) -> QtGui.QPainterPath:
    path = QtGui.QPainterPath(QtCore.QPointF(pts[0][0], pts[0][1]))
    if len(pts) == 2:
        path.lineTo(pts[1][0], pts[1][1])
        return path
    for i in range(1, len(pts) - 1):
        mx = (pts[i][0] + pts[i + 1][0]) * 0.5
        my = (pts[i][1] + pts[i + 1][1]) * 0.5
        path.quadTo(pts[i][0], pts[i][1], mx, my)
    path.lineTo(pts[-1][0], pts[-1][1])
    return path


def draw_annotations(
    p: QtGui.QPainter,
    annotations: list[CalloutAnnotation],
    now: float,
    theme: Theme,
) -> None:
    """Skydive-style on-screen writing & drawing (text, circle, box, arrow, underline, pen, marker, background)."""
    vp = p.viewport()
    vw = float(vp.width()) if vp.width() > 0 else 1920.0
    vh = float(vp.height()) if vp.height() > 0 else 1080.0

    # Reserve top-center HUD / Live Orb safe zone + track placed pills for non-overlap
    orb_w = min(_ORB_SAFE_W, max(120.0, vw - 40.0))
    occupied_rects: list[QtCore.QRectF] = [
        QtCore.QRectF((vw - orb_w) * 0.5, 0.0, orb_w, _ORB_SAFE_H),
    ]

    for a in annotations:
        age = now - a.born
        if age < 0:
            continue
        if a.duration > 0 and age > a.duration:
            continue

        # Smooth entrance & fade-out
        enter = min(1.0, age / 0.36)
        ease = 1.0 - (1.0 - enter) ** 3
        if a.duration > 0 and age > a.duration - 0.45:
            fade = max(0.0, (a.duration - age) / 0.45)
        else:
            fade = min(1.0, age / 0.14) if age < 0.14 else 1.0

        base_opacity = max(0.0, min(1.0, float(a.opacity)))
        eff_opacity = fade * base_opacity
        if eff_opacity <= 0.005:
            continue

        ink = _resolve_ink(a.color, theme.status_warn)
        pulse = 0.5 + 0.5 * math.sin(now * 3.8)
        kind = (a.kind or "circle").lower()

        p.save()
        p.setOpacity(eff_opacity)

        if kind == "text":
            full_txt = a.label or ""
            n_chars = max(1, int(round(len(full_txt) * ease))) if full_txt else 0
            font_px = max(13, min(36, int(a.size) if a.size > 0 else 18))
            _draw_callout_pill(
                p,
                a.x,
                a.y,
                full_txt,
                ink,
                theme,
                font_px=font_px,
                max_w=460,
                occupied_rects=occupied_rects,
                reveal_chars=n_chars if ease < 0.999 else None,
            )

        elif kind == "background":
            bx, by, bw, bh = _resolve_box_rect(a, min_w=40.0, min_h=28.0, default_w=240.0, default_h=120.0)
            bx, by = _clamp_point(bx, by, vw, vh, pad=0.0)
            bw = min(bw, max(20.0, vw - bx))
            bh = min(bh, max(20.0, vh - by))
            rect = QtCore.QRectF(bx, by, bw, bh)

            c_raw = (a.color or "").strip().lower()
            use_ink = c_raw and c_raw != "ink"
            fill_hex = _resolve_ink(a.color, theme.surface) if use_ink else theme.surface
            fill_alpha = 72 if use_ink else 198
            border_hex = ink if use_ink else theme.border_strong
            border_alpha = 150 if use_ink else 190

            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(0, 0, 0, 55 if theme.is_dark else 28))
            p.drawRoundedRect(rect.translated(0, 3), 12, 12)

            p.setBrush(_qcolor(fill_hex, fill_alpha))
            p.setPen(QtGui.QPen(_qcolor(border_hex, border_alpha), 1.25))
            p.drawRoundedRect(rect, 12, 12)

            if a.label:
                font_px = max(12, min(28, int(a.size) if a.size > 0 else 14))
                font = QtGui.QFont(ui_font_family())
                font.setPixelSize(font_px)
                font.setWeight(QtGui.QFont.DemiBold)
                p.setFont(font)
                p.setPen(_qcolor(theme.text, 240))
                title_rect = rect.adjusted(14.0, 10.0, -14.0, -10.0)
                p.drawText(title_rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop | QtCore.Qt.TextWordWrap, a.label)

        elif kind == "box":
            bx, by, bw, bh = _resolve_box_rect(a, min_w=24.0, min_h=20.0, default_w=120.0, default_h=72.0)
            # Center-anchored entrance animation
            scale = 0.85 + 0.15 * ease
            cx = bx + bw * 0.5
            cy = by + bh * 0.5
            rw = bw * scale
            rh = bh * scale
            rect = QtCore.QRectF(cx - rw * 0.5, cy - rh * 0.5, rw, rh)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_qcolor(ink, int(24 + 12 * pulse)))
            p.drawRoundedRect(rect, 10, 10)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 120), 4.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.drawRoundedRect(rect, 10, 10)
            p.setPen(QtGui.QPen(_qcolor(ink, 245), 2.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.drawRoundedRect(rect, 10, 10)
            if a.label:
                _draw_callout_pill(
                    p,
                    bx,
                    max(_VIEWPORT_MARGIN, by - 36.0),
                    a.label,
                    ink,
                    theme,
                    font_px=13,
                    avoid_rect=rect,
                    occupied_rects=occupied_rects,
                )

        elif kind == "arrow":
            x1, y1, x2, y2 = _resolve_arrow_endpoints(a)
            cx = x1 + (x2 - x1) * ease
            cy = y1 + (y2 - y1) * ease
            dx, dy = x2 - x1, y2 - y1
            dist = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / dist, dx / dist
            bend = min(28.0, dist * 0.10)
            ctrl_x = (x1 + x2) * 0.5 + nx * bend
            ctrl_y = (y1 + y2) * 0.5 + ny * bend

            shaft = QtGui.QPainterPath(QtCore.QPointF(x1, y1))
            if ease >= 0.99:
                shaft.quadTo(ctrl_x, ctrl_y, x2, y2)
                tx, ty = x2 - ctrl_x, y2 - ctrl_y
            else:
                q0x = x1 + (ctrl_x - x1) * ease
                q0y = y1 + (ctrl_y - y1) * ease
                q1x = ctrl_x + (x2 - ctrl_x) * ease
                q1y = ctrl_y + (y2 - ctrl_y) * ease
                cx = q0x + (q1x - q0x) * ease
                cy = q0y + (q1y - q0y) * ease
                shaft.quadTo(q0x, q0y, cx, cy)
                tx, ty = cx - q0x, cy - q0y

            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 130), 6.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawPath(shaft)
            p.setPen(QtGui.QPen(_qcolor(ink, 250), 3.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawPath(shaft)

            ang = math.atan2(ty, tx)
            ah = 14.0
            aw = 0.48
            tip = QtCore.QPointF(cx, cy)
            p1 = QtCore.QPointF(cx - ah * math.cos(ang - aw), cy - ah * math.sin(ang - aw))
            p2 = QtCore.QPointF(cx - ah * math.cos(ang + aw), cy - ah * math.sin(ang + aw))
            head = QtGui.QPainterPath(tip)
            head.lineTo(p1)
            head.lineTo(p2)
            head.closeSubpath()
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 120), 1.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.setBrush(_qcolor(ink, 255))
            p.drawPath(head)

            if a.label:
                arrow_rect = QtCore.QRectF(
                    min(x1, x2) - 8.0,
                    min(y1, y2) - 8.0,
                    abs(x2 - x1) + 16.0,
                    abs(y2 - y1) + 16.0,
                )
                _draw_callout_pill(
                    p,
                    x1 - 12.0,
                    y1 - 36.0,
                    a.label,
                    ink,
                    theme,
                    font_px=13,
                    avoid_rect=arrow_rect,
                    occupied_rects=occupied_rects,
                )

        elif kind == "underline":
            x1, y1 = float(a.x), float(a.y)
            x2, y2 = _resolve_line_end(a, default_dx=80.0)
            cx = x1 + (x2 - x1) * ease
            cy = y1 + (y2 - y1) * ease
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 120), 6.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(x1, y1), QtCore.QPointF(cx, cy))
            p.setPen(QtGui.QPen(_qcolor(ink, 248), 3.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(x1, y1), QtCore.QPointF(cx, cy))
            if a.label:
                line_rect = QtCore.QRectF(
                    min(x1, x2),
                    min(y1, y2) - 4.0,
                    max(12.0, abs(x2 - x1)),
                    max(8.0, abs(y2 - y1) + 8.0),
                )
                _draw_callout_pill(
                    p,
                    min(x1, x2),
                    max(y1, y2) + 10.0,
                    a.label,
                    ink,
                    theme,
                    font_px=13,
                    avoid_rect=line_rect,
                    occupied_rects=occupied_rects,
                )

        elif kind in ("pen", "freehand"):
            raw_pts = a.points or []
            if len(raw_pts) >= 2:
                pts = [_clamp_point(float(pt[0]), float(pt[1]), vw, vh) for pt in raw_pts]
            elif a.x2 != 0.0 or a.y2 != 0.0:
                pts = [
                    _clamp_point(float(a.x), float(a.y), vw, vh),
                    _clamp_point(float(a.x2), float(a.y2), vw, vh),
                ]
            else:
                pts = [_clamp_point(float(a.x), float(a.y), vw, vh)]

            stroke_w = max(2.0, float(a.size) if a.size > 0 else 3.4)
            if len(pts) >= 2:
                n_pts = max(2, int(round(len(pts) * ease)))
                shown_pts = pts[:n_pts]
                path = _build_smooth_path(shown_pts)
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 120), stroke_w + 2.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
                p.drawPath(path)
                p.setPen(QtGui.QPen(_qcolor(ink, 250), stroke_w, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
                p.drawPath(path)
                end_pt = shown_pts[-1]
            else:
                end_pt = pts[0]
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(_qcolor(ink, 250))
                p.drawEllipse(QtCore.QPointF(end_pt[0], end_pt[1]), stroke_w, stroke_w)

            if a.label:
                xs = [pt[0] for pt in pts]
                ys = [pt[1] for pt in pts]
                stroke_rect = QtCore.QRectF(min(xs) - 4.0, min(ys) - 4.0, (max(xs) - min(xs)) + 8.0, (max(ys) - min(ys)) + 8.0)
                _draw_callout_pill(
                    p,
                    end_pt[0] + 12.0,
                    end_pt[1] - 18.0,
                    a.label,
                    ink,
                    theme,
                    font_px=13,
                    avoid_rect=stroke_rect,
                    occupied_rects=occupied_rects,
                )

        elif kind == "marker":
            stroke_w = max(14.0, float(a.size) if a.size > 0 else 22.0)
            marker_alpha = int(round(255 * 0.34))  # translucent highlighter, crisp text underneath
            raw_pts = a.points or []
            p.setBrush(QtCore.Qt.NoBrush)
            marker_pen = QtGui.QPen(_qcolor(ink, marker_alpha), stroke_w, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)

            label_anchor: tuple[float, float] | None = None
            avoid_r: QtCore.QRectF | None = None

            if len(raw_pts) >= 2:
                pts = [_clamp_point(float(pt[0]), float(pt[1]), vw, vh, pad=stroke_w * 0.5) for pt in raw_pts]
                n_pts = max(2, int(round(len(pts) * ease)))
                shown_pts = pts[:n_pts]
                path = _build_smooth_path(shown_pts)
                p.setPen(marker_pen)
                p.drawPath(path)
                xs = [pt[0] for pt in pts]
                ys = [pt[1] for pt in pts]
                avoid_r = QtCore.QRectF(
                    min(xs) - stroke_w * 0.5,
                    min(ys) - stroke_w * 0.5,
                    (max(xs) - min(xs)) + stroke_w,
                    (max(ys) - min(ys)) + stroke_w,
                )
                label_anchor = (shown_pts[-1][0] + 12.0, shown_pts[-1][1] - 16.0)
            elif a.w > 0.0 or a.h > 0.0:
                bx, by, bw, bh = _resolve_box_rect(a, min_w=16.0, min_h=stroke_w, default_w=80.0, default_h=stroke_w)
                bx, by = _clamp_point(bx, by, vw, vh, pad=0.0)
                bw = min(bw, max(16.0, vw - bx))
                bh = min(bh, max(stroke_w, vh - by))
                band = QtCore.QRectF(bx, by, bw * ease, bh)
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(_qcolor(ink, marker_alpha))
                p.drawRoundedRect(band, min(8.0, bh * 0.3), min(8.0, bh * 0.3))
                avoid_r = QtCore.QRectF(bx, by, bw, bh)
                label_anchor = (bx + bw + 10.0, by)
            else:
                x1, y1 = _clamp_point(float(a.x), float(a.y), vw, vh, pad=stroke_w * 0.5)
                rx2, ry2 = _resolve_line_end(a, default_dx=80.0)
                x2, y2 = _clamp_point(rx2, ry2, vw, vh, pad=stroke_w * 0.5)
                cx = x1 + (x2 - x1) * ease
                cy = y1 + (y2 - y1) * ease
                p.setPen(marker_pen)
                p.drawLine(QtCore.QPointF(x1, y1), QtCore.QPointF(cx, cy))
                avoid_r = QtCore.QRectF(
                    min(x1, x2) - stroke_w * 0.5,
                    min(y1, y2) - stroke_w * 0.5,
                    abs(x2 - x1) + stroke_w,
                    abs(y2 - y1) + stroke_w,
                )
                label_anchor = (max(x1, x2) + 12.0, min(y1, y2) - 10.0)

            if a.label and label_anchor is not None:
                _draw_callout_pill(
                    p,
                    label_anchor[0],
                    label_anchor[1],
                    a.label,
                    ink,
                    theme,
                    font_px=13,
                    avoid_rect=avoid_r,
                    occupied_rects=occupied_rects,
                )

        else:
            # Default: Animated Skydive Circle / Ellipse highlight
            rx = (a.w / 2.0) if a.w > 8 else float(a.size if a.size >= 12 else 28.0)
            ry = (a.h / 2.0) if a.h > 8 else rx
            rx_p = rx + 2.2 * pulse
            ry_p = ry + 2.2 * pulse
            rect = QtCore.QRectF(a.x - rx_p, a.y - ry_p, rx_p * 2.0, ry_p * 2.0)
            span = int(-360.0 * ease * 16)

            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_qcolor(ink, int(20 + 12 * pulse)))
            if ease >= 0.95:
                p.drawEllipse(rect)

            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 125), 5.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawArc(rect, 90 * 16, span)
            p.setPen(QtGui.QPen(_qcolor(ink, 250), 2.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawArc(rect, 90 * 16, span)

            if a.label:
                _draw_callout_pill(
                    p,
                    a.x + rx_p + 12.0,
                    a.y - 16.0,
                    a.label,
                    ink,
                    theme,
                    font_px=13,
                    avoid_rect=rect,
                    occupied_rects=occupied_rects,
                )

        p.restore()


def draw_top_hud(
    p: QtGui.QPainter,
    screen_w: int,
    status_text: str,
    status_color: str,
    now: float,
    theme: Theme,
) -> None:
    """Minimal frosted top-center Skydive status capsule."""
    if not status_text:
        return
    p.save()
    font = QtGui.QFont(ui_font_family(), 9)
    font.setWeight(QtGui.QFont.DemiBold)
    p.setFont(font)
    fm = QtGui.QFontMetrics(font)

    text = status_text[:68]
    hint = "Esc × 2"
    tw = fm.horizontalAdvance(text)
    font_s = QtGui.QFont(ui_font_family(), 8)
    hw = QtGui.QFontMetrics(font_s).horizontalAdvance(hint)

    pill_w = min(screen_w - 40, tw + hw + 58)
    pill_h = 30
    px = (screen_w - pill_w) / 2.0
    py = 36.0
    rect = QtCore.QRectF(px, py, pill_w, pill_h)

    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(QtGui.QColor(0, 0, 0, 95))
    p.drawRoundedRect(rect.translated(0, 3), 15, 15)

    p.setBrush(_qcolor(theme.hud_bg, 236))
    p.setPen(QtGui.QPen(_qcolor(theme.hud_border, 225), 1.0))
    p.drawRoundedRect(rect, 15, 15)

    pulse = 0.5 + 0.5 * math.sin(now * 4.0)
    c_dot = status_color or theme.status_ok
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(_qcolor(c_dot, int(55 + 45 * pulse)))
    p.drawEllipse(QtCore.QPointF(px + 16, py + pill_h / 2.0), 5.5, 5.5)
    p.setBrush(_qcolor(c_dot, 255))
    p.drawEllipse(QtCore.QPointF(px + 16, py + pill_h / 2.0), 3.0, 3.0)

    p.setFont(font)
    p.setPen(_qcolor(theme.hud_text, 245))
    p.drawText(
        QtCore.QRectF(px + 28, py, tw + 8, pill_h),
        QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
        text,
    )

    p.setFont(font_s)
    p.setPen(_qcolor(theme.text_muted, 225))
    p.drawText(
        QtCore.QRectF(px + pill_w - hw - 14, py, hw + 4, pill_h),
        QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight,
        hint,
    )
    p.restore()
