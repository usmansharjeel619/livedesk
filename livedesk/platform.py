"""Cross-platform backend selector (Linux X11/Wayland, Windows Win32, macOS)."""
from __future__ import annotations

import os
import sys

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"
IS_WAYLAND = (
    not IS_WINDOWS
    and not IS_MACOS
    and (os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY")))
    and not os.environ.get("DISPLAY")
)


def platform_label() -> str:
    if IS_WINDOWS:
        return "Windows Win32"
    if IS_MACOS:
        return "macOS"
    if IS_WAYLAND:
        return "Linux Wayland"
    return "Linux X11"


def create_desktop_wm():
    if IS_WINDOWS:
        from .platform_win import WinDesktopWM
        return WinDesktopWM()
    if IS_WAYLAND:
        raise RuntimeError(
            "Pure Wayland without XWayland detected. Run inside an X11/XWayland session "
            "(DISPLAY set) until PipeWire + libei portal support is enabled."
        )
    from .desktop import DesktopWM
    return DesktopWM()


def create_clipboard():
    if IS_WINDOWS:
        from .platform_win import WinClipboard
        return WinClipboard()
    from .desktop import Clipboard
    return Clipboard()


def restore_system_cursors() -> bool:
    if IS_WINDOWS:
        from .platform_win import restore_system_cursors as _win_restore
        return _win_restore()
    return True


def create_safety_monitor(
    move_px: int = 55,
    watch_mouse: bool = True,
    watch_esc: bool = True,
    watch_keys: bool = True,
):
    if IS_WINDOWS:
        from .platform_win import WinSafetyMonitor
        return WinSafetyMonitor(
            move_px=move_px,
            watch_mouse=watch_mouse,
            watch_esc=watch_esc,
            watch_keys=watch_keys,
        )
    from .executor import SafetyMonitor
    return SafetyMonitor(move_px=move_px, watch_mouse=watch_mouse, watch_esc=watch_esc)


def create_executor(
    scale: float,
    fence=None,
    allow_keys: bool = True,
    safety=None,
    on_action=None,
    screen_origin: tuple[int, int] = (0, 0),
):
    if IS_WINDOWS:
        from .platform_win import WinExecutor
        return WinExecutor(
            scale=scale,
            fence=fence,
            allow_keys=allow_keys,
            safety=safety,
            on_action=on_action,
            screen_origin=screen_origin,
        )
    from .executor import Executor
    return Executor(
        scale=scale,
        fence=fence,
        allow_keys=allow_keys,
        safety=safety,
        on_action=on_action,
        screen_origin=screen_origin,
    )
