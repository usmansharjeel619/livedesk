"""Native Windows (Win32) desktop backend for LiveDesk — zero third-party C deps.

Uses native Win32 APIs via `ctypes` (`user32.dll`, `kernel32.dll`):
  - Per-Monitor V2 DPI awareness so click coordinates stay exact on 125%/150%/200% displays
  - `WinExecutor`: `SendInput` mouse/wheel/keyboard + `KEYEVENTF_UNICODE` (<1 ms per action)
  - `WinSafetyMonitor`: `GetCursorPos` + `GetAsyncKeyState(VK_ESCAPE)` (mouse move or Esc x2)
  - `WinDesktopWM`: `EnumWindows`, `GetForegroundWindow`, `SetForegroundWindow`, `MoveWindow`
    (respects taskbar via `SPI_GETWORKAREA`), `PostMessageW(WM_CLOSE)`, smart app/URL launcher
  - `WinClipboard`: native Win32 `CF_UNICODETEXT` clipboard (<1 ms get/set)

Safe to import on Linux as well (Win32 calls are only invoked inside class methods on Windows).
"""
from __future__ import annotations

import ctypes
import math
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from typing import Callable

from .desktop import WindowInfo
from .executor import ActionRejected, UserAbort

WIN_APP_ALIASES: dict[str, list[str]] = {
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "gnome-calculator": ["calc.exe"],
    "notepad": ["notepad.exe"],
    "text editor": ["notepad.exe"],
    "editor": ["notepad.exe"],
    "notes": ["notepad.exe"],
    "gnome-text-editor": ["notepad.exe"],
    "files": ["explorer.exe"],
    "file manager": ["explorer.exe"],
    "explorer": ["explorer.exe"],
    "nautilus": ["explorer.exe"],
    "terminal": ["wt.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "gnome-terminal": ["cmd.exe"],
    "chrome": ["chrome.exe", "--new-window"],
    "google-chrome": ["chrome.exe", "--new-window"],
    "browser": ["msedge.exe", "--new-window"],
    "edge": ["msedge.exe", "--new-window"],
    "firefox": ["firefox.exe", "--new-window"],
    "code": ["code", "--new-window"],
    "vscode": ["code", "--new-window"],
}

VK_MAP: dict[str, int] = {
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B,
    "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "page_up": 0x21, "page_down": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "option": 0x12,
    "shift": 0x10, "win": 0x5B, "super": 0x5B, "meta": 0x5B, "cmd": 0x5B,
    "capslock": 0x14, "caps_lock": 0x14,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "+": 0xBB, "=": 0xBB, "-": 0xBD, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}

# Win32 SendInput structures (64-bit safe)
ULONG_PTR = ctypes.c_size_t


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32), ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32), ("dwExtraInfo", ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_uint32), ("wParamL", ctypes.c_uint16), ("wParamH", ctypes.c_uint16)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUT_UNION)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_int32), ("top", ctypes.c_int32), ("right", ctypes.c_int32), ("bottom", ctypes.c_int32)]


def enable_windows_dpi_awareness() -> None:
    """Ensure physical pixel coordinates match screenshots on high-DPI Windows monitors."""
    if sys.platform != "win32":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# --------------------------------------------------------------------------
# Native Win32 Safety Monitor (mouse move or Esc x2)
# --------------------------------------------------------------------------
class WinSafetyMonitor:
    """Watches Windows mouse pointer & Escape key (~0.01 ms per poll)."""

    def __init__(self, move_px: int = 110, watch_mouse: bool = True, watch_esc: bool = True):
        self.move_px = move_px
        self.watch_mouse = watch_mouse
        self.watch_esc = watch_esc
        self.aborted = threading.Event()
        self.reason = ""
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._armed = False
        self._agent_busy = False
        self._grace_until = 0.0
        self._expected_xy: tuple[int, int] | None = None
        self._thread: threading.Thread | None = None

    def arm(self, active: bool) -> None:
        with self._lock:
            self._armed = bool(active)
            self._expected_xy = None
            self._agent_busy = False
            self._grace_until = time.perf_counter() + 0.35 if active else 0.0
            if active:
                self.aborted.clear()
                self.reason = ""

    @staticmethod
    def _cursor() -> tuple[int, int]:
        pt = _POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    def start(self) -> "WinSafetyMonitor":
        enable_windows_dpi_awareness()
        self._expected_xy = None
        self._thread = threading.Thread(target=self._run, name="win-safety", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.5)

    def begin_agent_motion(self) -> None:
        with self._lock:
            self._agent_busy = True

    def end_agent_motion(self, xy: tuple[int, int]) -> None:
        with self._lock:
            self._expected_xy = xy
            self._grace_until = time.perf_counter() + 0.25
            self._agent_busy = False

    def check(self) -> None:
        if self.aborted.is_set():
            raise UserAbort(self.reason or "Stopped by user")

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        prev_esc = False
        esc_times: list[float] = []
        while not self._stop.is_set():
            if self.aborted.is_set():
                self._stop.wait(0.05)
                continue
            now = time.perf_counter()
            if self.watch_esc:
                down = bool(user32.GetAsyncKeyState(0x1B) & 0x8000)
                if down and not prev_esc:
                    esc_times = [t for t in esc_times if now - t <= 0.65]
                    esc_times.append(now)
                    if len(esc_times) >= 2:
                        self.reason = "Double Escape pressed"
                        self.aborted.set()
                        continue
                prev_esc = down

            if self.watch_mouse:
                with self._lock:
                    armed = self._armed
                    busy = self._agent_busy
                    exp = self._expected_xy
                    grace = self._grace_until
                if armed and not busy and exp is not None and now >= grace:
                    px, py = self._cursor()
                    if math.hypot(px - exp[0], py - exp[1]) > self.move_px:
                        self.reason = f"User moved mouse ({px},{py} vs {exp})"
                        self.aborted.set()
                        continue
            self._stop.wait(0.015)


# --------------------------------------------------------------------------
# Native Win32 SendInput Executor (<1 ms clicks & Unicode typing)
# --------------------------------------------------------------------------
@dataclass
class WinExecutor:
    scale: float
    fence: tuple[int, int, int, int] | None = None
    allow_keys: bool = True
    safety: WinSafetyMonitor | None = None
    on_action: Callable[[dict, tuple[int, int] | None], None] | None = None
    log: list = field(default_factory=list)

    def __post_init__(self):
        enable_windows_dpi_awareness()
        self._user32 = ctypes.windll.user32 if sys.platform == "win32" else None

    def close(self) -> None:
        pass

    def _xy(self, x, y) -> tuple[int, int]:
        sx, sy = round(float(x) * self.scale), round(float(y) * self.scale)
        if self.fence:
            fx, fy, fw, fh = self.fence
            if not (fx <= sx < fx + fw and fy <= sy < fy + fh):
                raise ActionRejected(f"({x},{y}) is outside the allowed window")
        return sx, sy

    def cursor_screen(self) -> tuple[int, int]:
        pt = _POINT()
        self._user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    def cursor_model(self) -> tuple[int, int]:
        x, y = self.cursor_screen()
        return round(x / self.scale), round(y / self.scale)

    def _send(self, *inputs: _INPUT) -> None:
        arr = (_INPUT * len(inputs))(*inputs)
        self._user32.SendInput(len(inputs), ctypes.byref(arr), ctypes.sizeof(_INPUT))

    def _norm_abs(self, x: int, y: int) -> tuple[int, int]:
        vx = self._user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        vy = self._user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
        vw = max(1, self._user32.GetSystemMetrics(78) - 1)  # SM_CXVIRTUALSCREEN
        vh = max(1, self._user32.GetSystemMetrics(79) - 1)  # SM_CYVIRTUALSCREEN
        nx = int((x - vx) * 65535 / vw)
        ny = int((y - vy) * 65535 / vh)
        return max(0, min(65535, nx)), max(0, min(65535, ny))

    def _move(self, x: int, y: int) -> None:
        nx, ny = self._norm_abs(x, y)
        # MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        inp = _INPUT(type=0, u=_INPUT_UNION(mi=_MOUSEINPUT(dx=nx, dy=ny, dwFlags=0x0001 | 0x8000 | 0x4000)))
        self._send(inp)

    def _mouse_flag(self, flag: int, data: int = 0) -> None:
        inp = _INPUT(type=0, u=_INPUT_UNION(mi=_MOUSEINPUT(mouseData=data & 0xFFFFFFFF, dwFlags=flag)))
        self._send(inp)

    def _vk_event(self, vk: int, up: bool = False) -> None:
        flags = 0x0002 if up else 0x0000  # KEYEVENTF_KEYUP
        inp = _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=vk, dwFlags=flags)))
        self._send(inp)

    def _resolve_vk(self, name: str) -> int:
        k = name.strip().lower()
        if k in VK_MAP:
            return VK_MAP[k]
        if len(k) == 1:
            c = k.upper()
            if "A" <= c <= "Z" or "0" <= c <= "9":
                return ord(c)
            res = self._user32.VkKeyScanW(ord(name.strip()))
            if res != -1:
                return res & 0xFF
        return 0

    def _type_unicode(self, text: str) -> None:
        for ch in text:
            if ch == "\n":
                self._vk_event(0x0D, False)
                self._vk_event(0x0D, True)
            elif ch == "\t":
                self._vk_event(0x09, False)
                self._vk_event(0x09, True)
            else:
                code = ord(ch)
                dn = _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0, wScan=code, dwFlags=0x0004)))
                up = _INPUT(type=1, u=_INPUT_UNION(ki=_KEYBDINPUT(wVk=0, wScan=code, dwFlags=0x0004 | 0x0002)))
                self._send(dn, up)
            time.sleep(0.001)

    def run(self, a: dict) -> str:
        if self.safety:
            self.safety.check()
        t0 = time.perf_counter()
        kind = a["type"]
        screen_xy: tuple[int, int] | None = None

        def with_motion(xy: tuple[int, int], fn):
            if self.safety:
                self.safety.begin_agent_motion()
            try:
                fn()
            finally:
                if self.safety:
                    self.safety.end_agent_motion(xy)

        if kind in ("click", "double_click", "triple_click", "right_click", "middle_click"):
            x, y = self._xy(a["x"], a["y"])
            screen_xy = (x, y)
            n = {"click": 1, "double_click": 2, "triple_click": 3,
                 "right_click": 1, "middle_click": 1}[kind]
            btn = "right" if kind == "right_click" else "middle" if kind == "middle_click" else a.get("button", "left")
            dn_f, up_f = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}[btn]

            def do_click():
                self._move(x, y)
                for i in range(n):
                    self._mouse_flag(dn_f)
                    time.sleep(0.003)
                    self._mouse_flag(up_f)
                    if i + 1 < n:
                        time.sleep(0.025)

            with_motion((x, y), do_click)
        elif kind == "move":
            x, y = self._xy(a["x"], a["y"])
            screen_xy = (x, y)
            with_motion((x, y), lambda: self._move(x, y))
        elif kind == "drag":
            pts = [self._xy(px, py) for px, py in a["path"]]
            screen_xy = pts[-1]

            def do_drag():
                self._move(*pts[0])
                self._mouse_flag(0x0002)
                time.sleep(0.01)
                for px, py in pts[1:]:
                    self._move(px, py)
                    time.sleep(0.008)
                self._mouse_flag(0x0004)

            with_motion(pts[-1], do_drag)
        elif kind == "scroll":
            if a.get("x") is not None and a.get("y") is not None:
                x, y = self._xy(a["x"], a["y"])
                screen_xy = (x, y)
                with_motion((x, y), lambda: self._move(x, y))
            dy, dx = int(a.get("dy", 0) or 0), int(a.get("dx", 0) or 0)
            if abs(dy) > 20:
                dy = (1 if dy > 0 else -1) * max(1, min(10, round(abs(dy) / 100)))
            else:
                dy = max(-10, min(10, dy))
            if dy:
                # Win32 WHEEL_DELTA=120; positive=up, negative=down (opposite of our +down convention)
                self._mouse_flag(0x0800, -dy * 120)
            if dx:
                self._mouse_flag(0x1000, dx * 120)
        elif kind == "type":
            if not self.allow_keys:
                raise ActionRejected("keyboard input disabled")
            self._type_unicode(a.get("text", ""))
        elif kind == "key":
            if not self.allow_keys:
                raise ActionRejected("keyboard input disabled")
            keys = a.get("keys", a.get("text", []))
            if isinstance(keys, str):
                keys = keys.split("+")
            vks = [v for v in (self._resolve_vk(k) for k in keys) if v]
            for _ in range(int(a.get("repeat", 1))):
                for vk in vks:
                    self._vk_event(vk, False)
                time.sleep(0.005)
                for vk in reversed(vks):
                    self._vk_event(vk, True)
                time.sleep(0.005)
        elif kind == "wait":
            time.sleep(min(float(a.get("seconds", 0.5)), 3.0))
        elif kind in ("screenshot", "zoom", "cursor_position", "done"):
            pass
        else:
            raise ActionRejected(f"unsupported action {kind}")

        if self.on_action:
            try:
                self.on_action(a, screen_xy)
            except Exception:
                pass
        self.log.append((kind, (time.perf_counter() - t0) * 1000))
        return "ok"


# --------------------------------------------------------------------------
# Native Win32 Window Manager & App Launcher
# --------------------------------------------------------------------------
class WinDesktopWM:
    """Direct Win32 window enumeration, activation, tiling, and launching."""

    def __init__(self):
        enable_windows_dpi_awareness()
        self._user32 = ctypes.windll.user32 if sys.platform == "win32" else None
        self.screen_w = self._user32.GetSystemMetrics(0) if self._user32 else 1920
        self.screen_h = self._user32.GetSystemMetrics(1) if self._user32 else 1080
        self.spawned_wids: list[int] = []

    def close(self) -> None:
        pass

    def _work_area(self) -> tuple[int, int, int, int]:
        rc = _RECT()
        # SPI_GETWORKAREA = 0x0030 (excludes Windows taskbar cleanly!)
        if self._user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):
            return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top
        return 0, 0, self.screen_w, self.screen_h - 48

    def _window_info(self, hwnd: int, fg: int) -> WindowInfo | None:
        if not hwnd or not self._user32.IsWindowVisible(hwnd):
            return None
        if self._user32.IsIconic(hwnd):
            return None
        length = self._user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return None
        tbuf = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(hwnd, tbuf, length + 1)
        title = tbuf.value.strip()
        if not title or title in ("Program Manager", "Windows Input Experience"):
            return None
        rc = _RECT()
        if not self._user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return None
        w, h = rc.right - rc.left, rc.bottom - rc.top
        if w < 90 or h < 60:
            return None
        cbuf = ctypes.create_unicode_buffer(128)
        self._user32.GetClassNameW(hwnd, cbuf, 128)
        return WindowInfo(
            wid=int(hwnd), title=title, wm_class=cbuf.value,
            x=rc.left, y=rc.top, w=w, h=h, active=(hwnd == fg),
        )

    def active_wid(self) -> int:
        return int(self._user32.GetForegroundWindow())

    def active_window(self) -> WindowInfo | None:
        fg = self.active_wid()
        return self._window_info(fg, fg)

    def list_windows(self) -> list[WindowInfo]:
        fg = self.active_wid()
        wins: list[WindowInfo] = []
        ENUM_CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def cb(hwnd, _lp):
            wi = self._window_info(int(hwnd), fg)
            if wi is not None:
                wins.append(wi)
            return True

        self._user32.EnumWindows(ENUM_CB(cb), 0)
        return wins

    def activate_wid(self, wid: int, wait_s: float = 0.25) -> bool:
        self._user32.ShowWindow(wid, 9)  # SW_RESTORE
        self._user32.BringWindowToTop(wid)
        self._user32.SetForegroundWindow(wid)
        deadline = time.perf_counter() + wait_s
        while time.perf_counter() < deadline:
            if self.active_wid() == wid:
                return True
            time.sleep(0.01)
        return self.active_wid() == wid

    def focus_window(self, query: str) -> WindowInfo | None:
        q = query.strip().lower()
        if not q:
            return self.active_window()
        wins = self.list_windows()
        scored = []
        for idx, w in enumerate(wins):
            tl, cl = w.title.lower(), w.wm_class.lower()
            if q == tl or q == cl:
                scored.append((0, idx, w))
            elif tl.startswith(q) or cl.startswith(q):
                scored.append((1, idx, w))
            elif q in tl:
                scored.append((2, idx, w))
            elif q in cl:
                scored.append((3, idx, w))
        if not scored:
            return None
        scored.sort(key=lambda item: (item[0], item[1]))
        target = scored[0][2]
        if not self.activate_wid(target.wid):
            return None
        active = self.active_window()
        return active if active and active.wid == target.wid else None

    def tile_window(self, wid: int, side: str) -> bool:
        wx, wy, ww, wh = self._work_area()
        self._user32.ShowWindow(wid, 9)  # SW_RESTORE
        if side == "left":
            x, y, w, h = wx, wy, ww // 2, wh
        elif side == "right":
            x, y, w, h = wx + ww // 2, wy, ww // 2, wh
        elif side == "center":
            w, h = min(1280, int(ww * 0.65)), min(900, int(wh * 0.8))
            x, y = wx + (ww - w) // 2, wy + (wh - h) // 2
        elif side == "full":
            x, y, w, h = wx, wy, ww, wh
        else:
            return False
        self._user32.MoveWindow(wid, x, y, w, h, True)
        time.sleep(0.035)
        return True

    def close_window(self, wid: int) -> None:
        self._user32.PostMessageW(wid, 0x0010, 0, 0)  # WM_CLOSE

    def close_windows_by_query(self, title: str = "", all_matching: bool = False) -> tuple[bool, str]:
        q = (title or "").strip().lower()
        wins = [w for w in self.list_windows() if "livedesk" not in w.title.lower() and "livedesk" not in w.wm_class.lower()]
        if not wins:
            return False, "No open windows to close"
        if not q or q in ("active", "current", "this", "window", "this window"):
            aw = self.active_window()
            targets = [aw] if (aw and "livedesk" not in aw.title.lower()) else [wins[0]]
        else:
            terms = ("chrome", "google chrome") if q in ("chrome", "google chrome") else (q,)
            matched = [w for w in wins if any(t in w.title.lower() or t in w.wm_class.lower() for t in terms)]
            if not matched:
                return False, f"No open window matching '{title}'"
            targets = matched if all_matching else [matched[0]]
        for w in targets:
            self.close_window(w.wid)
        time.sleep(0.25)
        names = ", ".join(f"'{w.title[:32]}'" for w in targets[:4])
        return True, f"closed {len(targets)} window(s): {names}"

    def close_spawned(self) -> None:
        for wid in list(self.spawned_wids):
            self.close_window(wid)
        self.spawned_wids.clear()

    def _find_browser(self) -> str | None:
        for exe in ("chrome.exe", "msedge.exe", "firefox.exe"):
            p = shutil.which(exe)
            if p:
                return p
        for candidate in (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Mozilla Firefox\firefox.exe",
        ):
            if os.path.exists(candidate):
                return candidate
        return None

    def open_app(self, app: str, args: str = "", timeout_s: float = 4.0) -> tuple[bool, str, WindowInfo | None]:
        key = app.strip().lower()
        cmd = list(WIN_APP_ALIASES.get(key, [app.strip()]))
        if cmd[0] in ("chrome.exe", "msedge.exe", "firefox.exe") and not shutil.which(cmd[0]):
            found = self._find_browser()
            if found:
                cmd[0] = found
        if args.strip():
            cmd.extend(shlex.split(args, posix=False))

        before = {w.wid for w in self.list_windows()}
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            try:
                os.startfile(cmd[0])  # type: ignore[attr-defined]
            except Exception as e:
                return False, f"could not launch '{app}': {e}", None

        deadline = time.perf_counter() + timeout_s
        new_win: WindowInfo | None = None
        while time.perf_counter() < deadline:
            added = [w for w in self.list_windows() if w.wid not in before]
            if added:
                new_win = added[0]
                break
            time.sleep(0.03)
        if new_win:
            self.spawned_wids.append(new_win.wid)
            self.activate_wid(new_win.wid, wait_s=0.2)
            time.sleep(0.05)
            refreshed = self.active_window() or new_win
            return True, f"opened '{refreshed.title}' ({refreshed.w}x{refreshed.h})", refreshed
        return True, f"launched {cmd[0]}", self.active_window()

    def open_url(self, url: str, timeout_s: float = 4.5, new_window: bool = False) -> tuple[bool, str, WindowInfo | None]:
        raw = (url or "").strip()
        if not raw or raw.lower() in ("newtab", "new tab", "about:blank", "chrome://newtab"):
            u = "chrome://newtab"
        elif not raw.startswith(("http://", "https://", "file://", "chrome://", "about:")):
            u = "https://" + raw
        else:
            u = raw
        before = {w.wid for w in self.list_windows()}
        browser = self._find_browser()
        if browser:
            cmd = [browser, "--new-window", u] if new_window else [browser, u]
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            webbrowser.open_new(u) if new_window else webbrowser.open_new_tab(u)

        deadline = time.perf_counter() + timeout_s
        new_win: WindowInfo | None = None
        while time.perf_counter() < deadline:
            added = [w for w in self.list_windows() if w.wid not in before]
            if added:
                new_win = added[0]
                break
            time.sleep(0.04)
        if new_win:
            self.spawned_wids.append(new_win.wid)
            self.activate_wid(new_win.wid, wait_s=0.2)
            t_load = time.perf_counter() + 1.2
            refreshed = new_win
            while time.perf_counter() < t_load:
                aw = self.active_window()
                if aw and aw.wid == new_win.wid:
                    refreshed = aw
                    if aw.title and not aw.title.lower().startswith(("untitled", "new tab", "about:blank")):
                        time.sleep(0.08)
                        break
                time.sleep(0.035)
            return True, f"opened URL in '{refreshed.title}'", refreshed
        return True, f"opened URL {u}", self.active_window()


# --------------------------------------------------------------------------
# Native Win32 Clipboard (<1 ms, zero external deps)
# --------------------------------------------------------------------------
class WinClipboard:
    """Thread-safe Win32 CF_UNICODETEXT clipboard."""

    def __init__(self):
        self._lock = threading.Lock()

    def set(self, text: str) -> bool:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.restype = ctypes.c_void_p
        data = text.encode("utf-16-le") + b"\x00\x00"
        with self._lock:
            if not user32.OpenClipboard(0):
                return False
            try:
                user32.EmptyClipboard()
                hmem = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
                ptr = kernel32.GlobalLock(hmem)
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(hmem)
                user32.SetClipboardData(13, hmem)  # CF_UNICODETEXT
                return True
            finally:
                user32.CloseClipboard()

    def get(self) -> str:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalLock.restype = ctypes.c_void_p
        with self._lock:
            if not user32.OpenClipboard(0):
                return ""
            try:
                h = user32.GetClipboardData(13)  # CF_UNICODETEXT
                if not h:
                    return ""
                ptr = kernel32.GlobalLock(h)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(h)
            finally:
                user32.CloseClipboard()

    def close(self) -> None:
        pass
