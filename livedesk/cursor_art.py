"""Restrained, Skydive-grade vector QPainter renderer for LiveDesk's AI cursor & HUD.

Designed to match the quiet visual craft of OpenAI Skydive & macOS/Figma cursors:
  - `skydive`   : Obsidian-black sculpted arrow, razor-sharp white rim, subtle diffused halo
  - `porcelain` : Pearl-white sculpted arrow, charcoal hairline rim, soft ambient shadow
  - `precision` : Editorial obsidian arrow paired with a fine 1px precision ring
"""
from __future__ import annotations

import math
from dataclasses import dataclass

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
    kind: str = "circle"     # "text" | "circle" | "box" | "arrow" | "underline" | "freehand"
    x2: float = 0.0
    y2: float = 0.0
    w: float = 0.0
    h: float = 0.0
    color: str = "amber"
    size: int = 0
    points: list[tuple[float, float]] | None = None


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

        # Subtle dark contrast under-ring + crisp light outer ring (visible on any backdrop)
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

    # 1. Soft diffused ambient halo (matching OpenAI Skydive's subtle frosted aura)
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
        clean = badge_text.replace("LiveDesk · ", "").strip() or "LiveDesk"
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

        # Tiny status dot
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
    tw = max(fm.horizontalAdvance(ln) for ln in wrapped)
    pad_x = 12
    pad_y = 7
    bw = tw + pad_x * 2 + 8
    bh = lh * len(wrapped) + pad_y * 2 - 2
    return font, wrapped, lh, tw, bw, bh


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
) -> None:
    """Draw a high-contrast Skydive floating label/note plate without overlapping its target."""
    if not text:
        return
    font, wrapped, lh, tw, bw, bh = _measure_callout(p, text, font_px=font_px, max_w=max_w)
    pad_x = 12
    pad_y = 7

    vp = p.viewport()
    vw = float(vp.width()) if vp.width() > 0 else 1920.0
    vh = float(vp.height()) if vp.height() > 0 else 1080.0

    # If placing right of target would clip viewport, flip below or left of target cleanly
    if avoid_rect is not None and (px + bw > vw - 14.0):
        # Try left of avoid_rect first, then cleanly below
        cand_left = avoid_rect.left() - bw - 12.0
        if cand_left >= 14.0:
            px = cand_left
        else:
            px = avoid_rect.center().x() - bw / 2.0
            py = avoid_rect.bottom() + 10.0

    px = max(14.0, min(vw - bw - 14.0, px))
    py = max(14.0, min(vh - bh - 14.0, py))

    rect = QtCore.QRectF(px, py, bw, bh)
    # Soft elevation shadow
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(QtGui.QColor(0, 0, 0, 125))
    p.drawRoundedRect(rect.translated(0, 3), 9, 9)

    # Frosted dark high-contrast glass card (crisp on both white pages & dark IDEs)
    p.setBrush(QtGui.QColor(16, 18, 22, 238))
    p.setPen(QtGui.QPen(_qcolor(ink_hex, 215), 1.35))
    p.drawRoundedRect(rect, 9, 9)

    # Left ink accent bar
    bar = QtCore.QRectF(px + 6.0, py + 6.5, 3.0, bh - 13.0)
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(_qcolor(ink_hex, 250))
    p.drawRoundedRect(bar, 1.5, 1.5)

    p.setFont(font)
    p.setPen(QtGui.QColor(248, 250, 252, 250))
    ty = py + pad_y
    for ln in wrapped:
        p.drawText(
            QtCore.QRectF(px + pad_x + 4.0, ty, tw + 8.0, lh),
            QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
            ln,
        )
        ty += lh


def draw_annotations(
    p: QtGui.QPainter,
    annotations: list[CalloutAnnotation],
    now: float,
    theme: Theme,
) -> None:
    """Skydive-style on-screen writing & drawing (text, circle, box, arrow, underline, freehand)."""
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

        ink = _resolve_ink(a.color, theme.status_warn)
        pulse = 0.5 + 0.5 * math.sin(now * 3.8)
        kind = (a.kind or "circle").lower()

        p.save()
        p.setOpacity(fade)

        if kind == "text":
            # Animated Skydive screen writing! Reveals smoothly like live marker/typewriter text
            full_txt = a.label or ""
            n_chars = max(1, int(round(len(full_txt) * ease))) if full_txt else 0
            shown = full_txt[:n_chars]
            font_px = max(13, min(36, int(a.size) if a.size > 0 else 18))
            _draw_callout_pill(p, a.x, a.y, shown, ink, theme, font_px=font_px, max_w=460)

        elif kind == "box":
            bw = max(24.0, a.w if a.w > 0 else abs(a.x2 - a.x))
            bh = max(20.0, a.h if a.h > 0 else abs(a.y2 - a.y))
            bx = min(a.x, a.x2) if (a.w <= 0 and a.x2 > 0) else a.x
            by = min(a.y, a.y2) if (a.h <= 0 and a.y2 > 0) else a.y
            rect = QtCore.QRectF(bx, by, bw * (0.85 + 0.15 * ease), bh * (0.85 + 0.15 * ease))
            # Soft translucent tint fill
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_qcolor(ink, int(24 + 12 * pulse)))
            p.drawRoundedRect(rect, 10, 10)
            # Dark contrast outer stroke + crisp ink stroke
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 120), 4.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.drawRoundedRect(rect, 10, 10)
            p.setPen(QtGui.QPen(_qcolor(ink, 245), 2.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.drawRoundedRect(rect, 10, 10)
            if a.label:
                _draw_callout_pill(p, bx, max(14.0, by - 36.0), a.label, ink, theme, font_px=13)

        elif kind == "arrow":
            x1, y1 = a.x, a.y
            x2, y2 = a.x2, a.y2
            if x2 == 0 and y2 == 0:
                x1, y1, x2, y2 = a.x - 90.0, a.y - 60.0, a.x, a.y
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
                _draw_callout_pill(p, x1 - 12.0, y1 - 36.0, a.label, ink, theme, font_px=13)

        elif kind == "underline":
            x1, y1 = a.x, a.y
            x2 = a.x2 if a.x2 > 0 else (a.x + max(80.0, a.w))
            y2 = a.y2 if a.y2 > 0 else a.y
            cx = x1 + (x2 - x1) * ease
            cy = y1 + (y2 - y1) * ease
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 120), 6.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(x1, y1), QtCore.QPointF(cx, cy))
            p.setPen(QtGui.QPen(_qcolor(ink, 248), 3.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(x1, y1), QtCore.QPointF(cx, cy))
            if a.label:
                _draw_callout_pill(p, x1, y1 + 10.0, a.label, ink, theme, font_px=13)

        elif kind == "freehand" and a.points and len(a.points) >= 2:
            n_pts = max(2, int(round(len(a.points) * ease)))
            pts = a.points[:n_pts]
            path = QtGui.QPainterPath(QtCore.QPointF(pts[0][0], pts[0][1]))
            for i in range(1, len(pts) - 1):
                mx = (pts[i][0] + pts[i + 1][0]) * 0.5
                my = (pts[i][1] + pts[i + 1][1]) * 0.5
                path.quadTo(pts[i][0], pts[i][1], mx, my)
            path.lineTo(pts[-1][0], pts[-1][1])
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 125), 6.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.drawPath(path)
            p.setPen(QtGui.QPen(_qcolor(ink, 250), 3.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.drawPath(path)
            if a.label:
                _draw_callout_pill(p, pts[-1][0] + 12.0, pts[-1][1] - 18.0, a.label, ink, theme, font_px=13)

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
