"""Poltermouse Editorial Theme System.

Three restrained, high-craft neutral themes (Graphite, Paper, Midnight Ink)
inspired by ChatGPT Desktop, Linear, and Apple macOS—zero neon blue-slate
clichés, zero heavy card-inside-card clutter, pure typographic hierarchy.
"""
from __future__ import annotations

from dataclasses import dataclass
import sys


@dataclass(frozen=True)
class Theme:
    id: str
    name: str
    tagline: str
    is_dark: bool
    # Core neutral surfaces
    bg: str               # Main canvas
    sidebar: str          # Quiet navigation rail
    surface: str          # Composer / popover / modal card
    surface_alt: str      # Subtle input / user bubble
    surface_hover: str    # Gentle hover tint
    # Hairline borders
    border: str
    border_strong: str
    # Ink hierarchy
    text: str
    text_secondary: str
    text_muted: str
    # Monochrome primary CTA (white-on-dark / black-on-light)
    primary_bg: str
    primary_hover: str
    primary_fg: str
    # Restrained semantic indicators (only for tiny status dots & destructive actions)
    accent: str           # Soft neutral/editorial highlight for active selection
    status_ok: str
    status_warn: str
    status_err: str
    err_soft: str
    # Overlay / HUD / Cursor
    hud_bg: str
    hud_border: str
    hud_text: str
    cursor_fill: str
    cursor_rim: str
    cursor_halo: str


THEMES: dict[str, Theme] = {
    "graphite": Theme(
        id="graphite",
        name="Graphite",
        tagline="Warm neutral charcoal with crisp monochrome contrast",
        is_dark=True,
        bg="#141416",
        sidebar="#18181b",
        surface="#1d1d21",
        surface_alt="#232328",
        surface_hover="#28282e",
        border="#27272c",
        border_strong="#36363d",
        text="#ededef",
        text_secondary="#a1a1aa",
        text_muted="#71717a",
        primary_bg="#f4f4f5",
        primary_hover="#ffffff",
        primary_fg="#111113",
        accent="#d4d4d8",
        status_ok="#34d399",
        status_warn="#f59e0b",
        status_err="#ef4444",
        err_soft="rgba(239, 68, 68, 0.12)",
        hud_bg="#18181b",
        hud_border="#34343b",
        hud_text="#f4f4f5",
        cursor_fill="#111113",
        cursor_rim="#ffffff",
        cursor_halo="#e4e4e7",
    ),
    "paper": Theme(
        id="paper",
        name="Paper",
        tagline="Warm alabaster daylight studio with pure obsidian ink",
        is_dark=False,
        bg="#faf9f6",
        sidebar="#f2f1ec",
        surface="#ffffff",
        surface_alt="#f3f2ed",
        surface_hover="#eae8e1",
        border="#e6e4dd",
        border_strong="#d1cec5",
        text="#18181b",
        text_secondary="#52525b",
        text_muted="#8b8b92",
        primary_bg="#18181b",
        primary_hover="#2c2c31",
        primary_fg="#ffffff",
        accent="#27272a",
        status_ok="#10b981",
        status_warn="#d97706",
        status_err="#dc2626",
        err_soft="rgba(220, 38, 38, 0.09)",
        hud_bg="#18181b",
        hud_border="#3f3f46",
        hud_text="#fafaf9",
        cursor_fill="#18181b",
        cursor_rim="#ffffff",
        cursor_halo="#71717a",
    ),
    "midnight": Theme(
        id="midnight",
        name="Midnight Ink",
        tagline="True OLED obsidian black for distraction-free focus",
        is_dark=True,
        bg="#0a0a0b",
        sidebar="#0e0e10",
        surface="#141416",
        surface_alt="#1a1a1d",
        surface_hover="#202024",
        border="#202024",
        border_strong="#303036",
        text="#f4f4f5",
        text_secondary="#a1a1aa",
        text_muted="#66666e",
        primary_bg="#ffffff",
        primary_hover="#e4e4e7",
        primary_fg="#0a0a0b",
        accent="#e4e4e7",
        status_ok="#34d399",
        status_warn="#f59e0b",
        status_err="#f87171",
        err_soft="rgba(248, 113, 113, 0.14)",
        hud_bg="#0e0e10",
        hud_border="#2c2c32",
        hud_text="#f4f4f5",
        cursor_fill="#0a0a0b",
        cursor_rim="#ffffff",
        cursor_halo="#d4d4d8",
    ),
}

THEME_ORDER = ["graphite", "paper", "midnight"]

_THEME_MIGRATION = {
    "obsidian": "graphite",
    "cobalt": "midnight",
    "aurora_light": "paper",
    "emerald": "graphite",
}

CURSOR_STYLES = [
    ("skydive", "Skydive Classic", "Obsidian sculpted pointer with crisp white rim & soft halo"),
    ("porcelain", "Porcelain", "Pearl-white sculpted pointer with fine charcoal border"),
    ("precision", "Studio Reticle", "Minimal editorial pointer with whisper-thin hairline ring"),
]

_CURSOR_MIGRATION = {
    "aurora": "skydive",
    "prism": "porcelain",
    "reticle": "precision",
}


def normalize_theme_id(theme_id: str) -> str:
    tid = _THEME_MIGRATION.get(theme_id, theme_id)
    return tid if tid in THEMES else "graphite"


def normalize_cursor_style(style: str) -> str:
    st = _CURSOR_MIGRATION.get(style, style)
    valid = {c[0] for c in CURSOR_STYLES}
    return st if st in valid else "skydive"


def get_theme(theme_id: str) -> Theme:
    return THEMES[normalize_theme_id(theme_id)]


def ui_font_family() -> str:
    if sys.platform == "win32":
        return "Segoe UI"
    if sys.platform == "darwin":
        return "SF Pro Text"
    return "Noto Sans"


def mono_font_family() -> str:
    if sys.platform == "win32":
        return "Cascadia Mono, Consolas"
    return "DejaVu Sans Mono"


def build_qss(t: Theme) -> str:
    sans = ui_font_family()
    mono = mono_font_family()
    working_accent = "#38bdf8" if t.is_dark else "#0284c7"
    error_accent = "#fb7185" if t.is_dark else "#e11d48"
    error_soft = "rgba(251, 113, 133, 0.14)" if t.is_dark else "rgba(225, 29, 72, 0.10)"
    ok_soft = "rgba(52, 211, 153, 0.14)" if t.is_dark else "rgba(16, 185, 129, 0.11)"
    warn_soft = "rgba(245, 158, 11, 0.14)" if t.is_dark else "rgba(217, 119, 6, 0.10)"
    work_soft = "rgba(56, 189, 248, 0.14)" if t.is_dark else "rgba(2, 132, 199, 0.10)"
    return f"""
    QMainWindow, QWidget#CentralRoot, QWidget#ScrollContent {{
        background-color: {t.bg};
        color: {t.text};
        font-family: "{sans}", "DejaVu Sans", sans-serif;
        font-size: 13px;
    }}
    QScrollArea, QScrollArea > QWidget > QWidget {{
        background-color: {t.bg};
        border: none;
    }}
    QWidget {{
        color: {t.text};
        font-family: "{sans}", "DejaVu Sans", sans-serif;
    }}

    /* Chrome & Layout */
    QFrame#Sidebar {{
        background-color: {t.sidebar};
        border-right: 1px solid {t.border};
    }}
    QFrame#HeaderBar {{
        background-color: {t.bg};
        border-bottom: 1px solid {t.border};
    }}
    QFrame#Hairline {{
        background-color: {t.border};
        max-height: 1px;
        min-height: 1px;
    }}

    /* Composer (ChatGPT / Claude / Skydive floating pill) */
    QFrame#Composer {{
        background-color: {t.surface};
        border: 1px solid {t.border_strong};
        border-radius: 18px;
    }}
    QLineEdit#ComposerInput {{
        background: transparent;
        border: none;
        color: {t.text};
        padding: 10px 6px 6px 6px;
        font-size: 14px;
    }}

    /* Subtle Flat Containers */
    QFrame#GroupBox {{
        background-color: {t.surface};
        border: 1px solid {t.border};
        border-radius: 12px;
    }}
    QFrame#ChoiceCard {{
        background-color: {t.surface};
        border: 1px solid {t.border};
        border-radius: 12px;
    }}
    QFrame#ChoiceCard:hover {{
        background-color: {t.surface_hover};
        border-color: {t.border_strong};
    }}
    QFrame#ChoiceCard[selected="true"] {{
        border: 1.5px solid {t.text};
        background-color: {t.surface_hover};
    }}

    /* Chat Bubbles & Suggestions */
    QFrame#UserBubble {{
        background-color: {t.surface_alt};
        border: 1px solid {t.border};
        border-radius: 16px;
    }}
    QFrame#ActivityBox {{
        background-color: transparent;
        border-left: 1.5px solid {t.border_strong};
    }}
    QFrame#MiniBarFrame {{
        background-color: {t.surface};
        border: 1px solid {t.border_strong};
        border-radius: 26px;
    }}
    QFrame#MiniBarFrame[state="idle"] {{
        border: 1px solid {t.border_strong};
    }}
    QFrame#MiniBarFrame[state="listening"] {{
        border: 1.5px solid {t.status_ok};
    }}
    QFrame#MiniBarFrame[state="working"] {{
        border: 1.5px solid {working_accent};
    }}
    QFrame#MiniBarFrame[state="paused"] {{
        border: 1.5px solid {t.status_warn};
    }}
    QFrame#MiniBarFrame[state="error"] {{
        border: 1.5px solid {error_accent};
    }}

    /* Mode Pill & Dock Action Controls */
    QPushButton#ModeBadge {{
        background-color: {ok_soft};
        color: {t.status_ok};
        border: 1px solid {t.status_ok};
        border-radius: 10px;
        padding: 2px 7px;
        font-size: 10.5px;
        font-weight: 700;
        letter-spacing: 0.2px;
    }}
    QPushButton#ModeBadge:hover {{
        background-color: {t.surface_hover};
    }}
    QPushButton#ModeBadge[mode="full"] {{
        background-color: {warn_soft};
        color: {t.status_warn};
        border: 1px solid {t.status_warn};
    }}
    QPushButton#ModeBadge[mode="full"]:hover {{
        background-color: {t.surface_hover};
    }}
    QPushButton#PauseBtn {{
        background-color: {work_soft};
        color: {working_accent};
        border: 1px solid {working_accent};
        border-radius: 14px;
        padding: 0px;
    }}
    QPushButton#PauseBtn:hover {{
        background-color: {t.surface_hover};
    }}
    QPushButton#PauseBtn[paused="true"] {{
        background-color: {warn_soft};
        color: {t.status_warn};
        border: 1px solid {t.status_warn};
    }}
    QPushButton#PauseBtn[paused="true"]:hover {{
        background-color: {t.surface_hover};
    }}
    QPushButton#QueueBtn {{
        background-color: {t.surface_alt};
        color: {t.text_secondary};
        border: 1px solid {t.border_strong};
        border-radius: 14px;
        padding: 0px;
    }}
    QPushButton#QueueBtn:hover {{
        background-color: {t.surface_hover};
        color: {t.text};
        border-color: {t.text_secondary};
    }}
    QPushButton#EndSessionBtn {{
        background-color: {error_soft};
        color: {error_accent};
        border: 1px solid {error_accent};
        border-radius: 14px;
        padding: 0px;
    }}
    QPushButton#EndSessionBtn:hover {{
        background-color: {error_accent};
        color: #ffffff;
    }}

    /* Compact Progress Pill & Expandable Task/Queue Popover */
    QFrame#ProgressPill {{
        background-color: {t.surface};
        border: 1px solid {t.border_strong};
        border-radius: 13px;
    }}
    QFrame#ProgressPill[state="working"] {{
        border: 1px solid {working_accent};
    }}
    QFrame#ProgressPill[state="paused"] {{
        border: 1px solid {t.status_warn};
    }}
    QFrame#ProgressPill[state="error"] {{
        border: 1px solid {error_accent};
    }}
    QFrame#ProgressPill[state="listening"] {{
        border: 1px solid {t.status_ok};
    }}
    QFrame#ProgressPill:hover {{
        background-color: {t.surface_hover};
    }}
    QFrame#TaskPopover {{
        background-color: {t.surface};
        border: 1px solid {t.border_strong};
        border-radius: 14px;
    }}
    QFrame#PopoverSection {{
        background-color: {t.surface_alt};
        border: 1px solid {t.border};
        border-radius: 10px;
    }}
    QFrame#PopoverPausedSection {{
        background-color: {warn_soft};
        border: 1px solid {t.status_warn};
        border-radius: 10px;
    }}
    QFrame#QueueRow {{
        background-color: {t.surface_alt};
        border: 1px solid {t.border};
        border-radius: 8px;
    }}
    QLabel[role="popover_title"] {{
        font-size: 10.5px;
        font-weight: 700;
        color: {t.text_muted};
        letter-spacing: 0.7px;
    }}
    QLabel[role="count_chip"] {{
        background-color: {t.surface_alt};
        color: {t.text_secondary};
        border: 1px solid {t.border};
        border-radius: 8px;
        padding: 1px 6px;
        font-size: 10.5px;
        font-weight: 600;
    }}
    QLabel[role="count_chip_warn"] {{
        background-color: {warn_soft};
        color: {t.status_warn};
        border: 1px solid {t.status_warn};
        border-radius: 8px;
        padding: 1px 6px;
        font-size: 10.5px;
        font-weight: 600;
    }}
    QPushButton[variant="mini_pill"] {{
        background-color: {t.surface};
        color: {t.text};
        border: 1px solid {t.border_strong};
        border-radius: 8px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
    }}
    QPushButton[variant="mini_pill"]:hover {{
        background-color: {t.surface_hover};
    }}
    QPushButton[variant="mini_primary"] {{
        background-color: {t.primary_bg};
        color: {t.primary_fg};
        border: none;
        border-radius: 8px;
        padding: 3px 9px;
        font-size: 11px;
        font-weight: 600;
    }}
    QPushButton[variant="mini_primary"]:hover {{
        background-color: {t.primary_hover};
    }}
    QPushButton[variant="mini_danger"] {{
        background-color: {error_soft};
        color: {error_accent};
        border: 1px solid transparent;
        border-radius: 8px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
    }}
    QPushButton[variant="mini_danger"]:hover {{
        border-color: {error_accent};
    }}
    QPushButton[variant="mini_icon"] {{
        background: transparent;
        color: {t.text_muted};
        border: none;
        border-radius: 6px;
        padding: 0px;
        font-size: 12px;
        font-weight: 600;
    }}
    QPushButton[variant="mini_icon"]:hover {{
        background-color: {t.surface_hover};
        color: {t.text};
    }}

    /* Consequential Action Approval Dialog */
    QDialog#ApprovalDialog {{
        background-color: {t.bg};
        color: {t.text};
    }}
    QFrame#ApprovalCard {{
        background-color: {t.surface};
        border: 1.5px solid {t.status_warn};
        border-radius: 12px;
    }}
    QLabel[role="approval_category"] {{
        background-color: {warn_soft};
        color: {t.status_warn};
        border: 1px solid {t.status_warn};
        border-radius: 9px;
        padding: 2px 9px;
        font-size: 11px;
        font-weight: 700;
    }}
    QLabel[role="approval_title"] {{
        font-size: 15px;
        font-weight: 600;
        color: {t.text};
    }}
    QLabel[role="approval_reason"] {{
        font-family: {mono}, monospace;
        font-size: 12px;
        color: {t.text};
    }}
    QLabel[role="muted_note"] {{
        font-size: 11.5px;
        color: {t.status_warn};
    }}

    QFrame#HudToastFrame {{
        background-color: {t.surface};
        border: 1px solid {t.border_strong};
        border-radius: 14px;
    }}
    QDialog#SettingsDialog {{
        background-color: {t.bg};
        color: {t.text};
    }}
    QPushButton[role="tab"] {{
        background: transparent;
        color: {t.text_secondary};
        border: none;
        border-radius: 8px;
        padding: 7px 14px;
        font-size: 12.5px;
        font-weight: 500;
    }}
    QPushButton[role="tab"]:hover {{
        background-color: {t.surface_hover};
        color: {t.text};
    }}
    QPushButton[role="tab"][active="true"] {{
        background-color: {t.surface_alt};
        color: {t.text};
        font-weight: 600;
    }}
    QPushButton[variant="circle_danger"] {{
        background-color: {t.status_err};
        color: #ffffff;
        border: none;
        border-radius: 17px;
        padding: 0px;
    }}
    QPushButton[variant="circle_danger"]:hover {{
        background-color: #dc2626;
    }}

    /* Typography */
    QLabel {{ background: transparent; color: {t.text}; }}
    QLabel[role="hero"] {{
        font-size: 25px;
        font-weight: 600;
        color: {t.text};
    }}
    QLabel[role="page_title"] {{
        font-size: 15px;
        font-weight: 600;
        color: {t.text};
    }}
    QLabel[role="section"] {{
        font-size: 11px;
        font-weight: 700;
        color: {t.text_muted};
        letter-spacing: 0.8px;
    }}
    QLabel[role="label"] {{
        font-size: 13px;
        font-weight: 500;
        color: {t.text};
    }}
    QLabel[role="muted"] {{
        font-size: 12px;
        color: {t.text_muted};
    }}
    QLabel[role="secondary"] {{
        font-size: 13px;
        color: {t.text_secondary};
    }}
    QLabel[role="mono"] {{
        font-family: {mono}, monospace;
        font-size: 11.5px;
        color: {t.text_secondary};
    }}
    QLabel[role="kpi"] {{
        font-family: {mono}, monospace;
        font-size: 22px;
        font-weight: 600;
        color: {t.text};
    }}
    QLabel[role="tag"] {{
        background-color: {t.surface_alt};
        color: {t.text_secondary};
        border: 1px solid {t.border};
        border-radius: 9px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 500;
    }}

    /* Sidebar Nav */
    QPushButton[role="nav"] {{
        text-align: left;
        background: transparent;
        color: {t.text_secondary};
        border: none;
        border-radius: 8px;
        padding: 8px 10px;
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton[role="nav"]:hover {{
        background-color: {t.surface_hover};
        color: {t.text};
    }}
    QPushButton[role="nav"][active="true"] {{
        background-color: {t.surface_alt};
        color: {t.text};
        font-weight: 600;
    }}

    /* Buttons (Quiet, Tactile, Monochrome) */
    QPushButton {{
        background-color: {t.surface_alt};
        color: {t.text};
        border: 1px solid {t.border};
        border-radius: 8px;
        padding: 7px 13px;
        font-size: 12.5px;
        font-weight: 500;
    }}
    QPushButton:hover {{
        background-color: {t.surface_hover};
        border-color: {t.border_strong};
    }}
    QPushButton:disabled {{
        color: {t.text_muted};
    }}
    QPushButton[variant="primary"] {{
        background-color: {t.primary_bg};
        color: {t.primary_fg};
        border: none;
        font-weight: 600;
    }}
    QPushButton[variant="primary"]:hover {{
        background-color: {t.primary_hover};
    }}
    QPushButton[variant="ghost"] {{
        background: transparent;
        border: none;
        color: {t.text_secondary};
        padding: 5px 9px;
        border-radius: 7px;
    }}
    QPushButton[variant="ghost"]:hover {{
        background-color: {t.surface_hover};
        color: {t.text};
    }}
    QPushButton[variant="pill"] {{
        background: transparent;
        border: 1px solid {t.border};
        color: {t.text_secondary};
        border-radius: 13px;
        padding: 4px 10px;
        font-size: 12px;
        font-weight: 500;
    }}
    QPushButton[variant="pill"]:hover {{
        background-color: {t.surface_hover};
        color: {t.text};
        border-color: {t.border_strong};
    }}
    QPushButton[variant="circle_primary"] {{
        background-color: {t.primary_bg};
        color: {t.primary_fg};
        border: none;
        border-radius: 16px;
        padding: 0px;
    }}
    QPushButton[variant="circle_primary"]:hover {{
        background-color: {t.primary_hover};
    }}
    QPushButton[variant="circle_ghost"] {{
        background-color: {t.surface_alt};
        color: {t.text};
        border: 1px solid {t.border};
        border-radius: 16px;
        padding: 0px;
    }}
    QPushButton[variant="circle_ghost"]:hover {{
        background-color: {t.surface_hover};
        border-color: {t.border_strong};
    }}
    QPushButton[variant="danger_ghost"] {{
        background-color: {t.err_soft};
        color: {t.status_err};
        border: 1px solid transparent;
        border-radius: 8px;
        padding: 7px 12px;
        font-weight: 600;
    }}
    QPushButton[variant="danger_ghost"]:hover {{
        border-color: {t.status_err};
    }}
    QPushButton[variant="suggestion"] {{
        text-align: left;
        background-color: {t.surface};
        color: {t.text_secondary};
        border: 1px solid {t.border};
        border-radius: 11px;
        padding: 12px 14px;
        font-size: 12.5px;
        font-weight: 400;
    }}
    QPushButton[variant="suggestion"]:hover {{
        background-color: {t.surface_hover};
        color: {t.text};
        border-color: {t.border_strong};
    }}

    /* Clean Popover Menus (replaces ugly QComboBox chrome on Studio) */
    QMenu {{
        background-color: {t.surface};
        color: {t.text};
        border: 1px solid {t.border_strong};
        border-radius: 10px;
        padding: 5px;
    }}
    QMenu::item {{
        padding: 7px 22px 7px 12px;
        border-radius: 6px;
        font-size: 12.5px;
    }}
    QMenu::item:selected {{
        background-color: {t.surface_hover};
        color: {t.text};
    }}

    /* Settings Inputs & Clean Selectors */
    QLineEdit {{
        background-color: {t.surface_alt};
        color: {t.text};
        border: 1px solid {t.border};
        border-radius: 8px;
        padding: 7px 11px;
        font-size: 13px;
        selection-background-color: {t.primary_bg};
        selection-color: {t.primary_fg};
    }}
    QLineEdit:focus {{
        border-color: {t.border_strong};
    }}
    QComboBox, QSpinBox {{
        background-color: {t.surface_alt};
        color: {t.text};
        border: 1px solid {t.border};
        border-radius: 8px;
        padding: 6px 10px;
        font-size: 12.5px;
        min-height: 20px;
    }}
    QComboBox:hover, QSpinBox:hover {{
        border-color: {t.border_strong};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 22px;
    }}
    QComboBox::down-arrow {{
        width: 0px; height: 0px;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 4px solid {t.text_muted};
    }}
    QComboBox QAbstractItemView {{
        background-color: {t.surface};
        color: {t.text};
        border: 1px solid {t.border_strong};
        selection-background-color: {t.surface_hover};
        selection-color: {t.text};
        outline: none;
        padding: 4px;
    }}

    QPlainTextEdit {{
        background-color: {t.surface};
        color: {t.text_secondary};
        border: 1px solid {t.border};
        border-radius: 12px;
        padding: 12px;
        font-family: {mono}, monospace;
        font-size: 12px;
    }}

    /* Minimal Hairline Scrollbars */
    QScrollBar:vertical {{
        background: transparent;
        width: 7px;
        margin: 4px 1px;
    }}
    QScrollBar::handle:vertical {{
        background: {t.border_strong};
        border-radius: 3px;
        min-height: 28px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: none; height: 0px;
    }}
    """
