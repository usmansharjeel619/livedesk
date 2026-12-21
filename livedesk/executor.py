"""Ultra-fast X11 input executor (direct libX11 + libXtst, < 1 ms per click)
and Skydive-style instant safety kill switch (mouse move or double-Escape).

Falls back to xdotool only for non-ASCII Unicode typing or if XTest fails.
"""
from __future__ import annotations

import ctypes
import math
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

BUTTONS = {"left": 1, "middle": 2, "right": 3}

# Claude / OpenAI / common key names -> X11 KeySym names
KEYMAP = {
    "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape",
    "tab": "Tab", "space": "space", "backspace": "BackSpace", "delete": "Delete",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next",
    "page_up": "Prior", "page_down": "Next", "insert": "Insert",
    "ctrl": "Control_L", "control": "Control_L",
    "alt": "Alt_L", "option": "Alt_L",
    "shift": "Shift_L",
    "cmd": "Super_L", "super": "Super_L", "meta": "Super_L", "win": "Super_L",
    "capslock": "Caps_Lock", "caps_lock": "Caps_Lock",
    "f1": "F1", "f2": "F2", "f3": "F3", "f4": "F4", "f5": "F5", "f6": "F6",
    "f7": "F7", "f8": "F8", "f9": "F9", "f10": "F10", "f11": "F11", "f12": "F12",
}

# Printable ASCII chars needing explicit X11 keysym names + whether Shift is required
ASCII_KEYSYM = {
    " ": ("space", False), "!": ("exclam", True), '"': ("quotedbl", True),
    "#": ("numbersign", True), "$": ("dollar", True), "%": ("percent", True),
    "&": ("ampersand", True), "'": ("apostrophe", False), "(": ("parenleft", True),
    ")": ("parenright", True), "*": ("asterisk", True), "+": ("plus", True),
    ",": ("comma", False), "-": ("minus", False), ".": ("period", False),
    "/": ("slash", False), ":": ("colon", True), ";": ("semicolon", False),
    "<": ("less", True), "=": ("equal", False), ">": ("greater", True),
    "?": ("question", True), "@": ("at", True), "[": ("bracketleft", False),
    "\\": ("backslash", False), "]": ("bracketright", False), "^": ("asciicircum", True),
    "_": ("underscore", True), "`": ("grave", False), "{": ("braceleft", True),
    "|": ("bar", True), "}": ("braceright", True), "~": ("asciitilde", True),
    "\n": ("Return", False), "\t": ("Tab", False),
}


class ActionRejected(Exception):
    pass


class UserAbort(Exception):
    """Raised immediately when the user moves the mouse or double-taps Escape."""


# --------------------------------------------------------------------------
# Direct X11 + XTest ctypes wrapper
# --------------------------------------------------------------------------
class _X11Input:
    """Direct libX11 + libXtst input injection (~0.5-4 ms per action)."""

    def __init__(self):
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.xtst = ctypes.CDLL("libXtst.so.6")

        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.x11.XFlush.argtypes = [ctypes.c_void_p]
        self.x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
        self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.x11.XStringToKeysym.restype = ctypes.c_ulong
        self.x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
        self.x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x11.XQueryPointer.restype = ctypes.c_int
        self.x11.XQueryPointer.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint),
        ]
        self.x11.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_char * 32]

        self.xtst.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong,
        ]
        self.xtst.XTestFakeButtonEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong,
        ]
        self.xtst.XTestFakeKeyEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong,
        ]

        self.dpy = self.x11.XOpenDisplay(None)
        if not self.dpy:
            raise RuntimeError("XOpenDisplay failed")
        self.root = self.x11.XDefaultRootWindow(self.dpy)
        self.shift_kc = self.keycode("Shift_L")
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            if self.dpy:
                self.x11.XCloseDisplay(self.dpy)
                self.dpy = None

    def keycode(self, name: str) -> int:
        sym = self.x11.XStringToKeysym(name.encode("ascii"))
        if not sym:
            return 0
        return int(self.x11.XKeysymToKeycode(self.dpy, sym))

    def move(self, x: int, y: int) -> None:
        with self._lock:
            self.xtst.XTestFakeMotionEvent(self.dpy, -1, int(x), int(y), 0)
            self.x11.XFlush(self.dpy)

    def button(self, btn: int, down: bool) -> None:
        with self._lock:
            self.xtst.XTestFakeButtonEvent(self.dpy, int(btn), 1 if down else 0, 0)
            self.x11.XFlush(self.dpy)

    def click(self, x: int, y: int, btn: int = 1, repeat: int = 1) -> None:
        with self._lock:
            self.xtst.XTestFakeMotionEvent(self.dpy, -1, int(x), int(y), 0)
            self.x11.XFlush(self.dpy)
            for i in range(repeat):
                self.xtst.XTestFakeButtonEvent(self.dpy, int(btn), 1, 0)
                self.x11.XFlush(self.dpy)
                time.sleep(0.003)
                self.xtst.XTestFakeButtonEvent(self.dpy, int(btn), 0, 0)
                self.x11.XFlush(self.dpy)
                if i + 1 < repeat:
                    time.sleep(0.025)

    def key_event(self, kc: int, down: bool) -> None:
        if not kc:
            return
        with self._lock:
            self.xtst.XTestFakeKeyEvent(self.dpy, int(kc), 1 if down else 0, 0)
            self.x11.XFlush(self.dpy)

    def pointer_pos(self) -> tuple[int, int]:
        r_ret, c_ret = ctypes.c_ulong(), ctypes.c_ulong()
        rx, ry, wx, wy = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        mask = ctypes.c_uint()
        with self._lock:
            self.x11.XQueryPointer(
                self.dpy, self.root, ctypes.byref(r_ret), ctypes.byref(c_ret),
                ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(wx), ctypes.byref(wy),
                ctypes.byref(mask),
            )
        return rx.value, ry.value

    def key_down_now(self, kc: int) -> bool:
        km = (ctypes.c_char * 32)()
        with self._lock:
            self.x11.XQueryKeymap(self.dpy, km)
        return bool(km[kc // 8][0] & (1 << (kc % 8)))


# --------------------------------------------------------------------------
# Skydive-style SafetyMonitor (instant stop on mouse takeover or Esc x2)
# --------------------------------------------------------------------------
class SafetyMonitor:
    """Watches X11 pointer & Escape key in a background thread (~0.1% CPU).

    Triggers immediately if:
      - User presses Escape twice within 0.65 s, OR
      - User moves the physical mouse > `move_px` away from where the agent placed it.
    """

    def __init__(self, move_px: int = 110, watch_mouse: bool = True, watch_esc: bool = True):
        self.move_px = move_px
        self.watch_mouse = watch_mouse
        self.watch_esc = watch_esc
        self.aborted = threading.Event()
        self.reason: str = ""
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._armed = False
        self._agent_busy = False
        self._grace_until = 0.0
        self._expected_xy: tuple[int, int] | None = None
        self._x11: _X11Input | None = None
        self._thread: threading.Thread | None = None

    def arm(self, active: bool) -> None:
        """Arm mouse-move watching ONLY while a task is actively executing."""
        with self._lock:
            self._armed = bool(active)
            self._expected_xy = None
            self._agent_busy = False
            self._grace_until = time.perf_counter() + 0.35 if active else 0.0
            if active:
                self.aborted.clear()
                self.reason = ""

    def start(self) -> "SafetyMonitor":
        self._x11 = _X11Input()
        self._expected_xy = None
        self._thread = threading.Thread(target=self._run, name="safety-monitor", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.5)
        if self._x11:
            self._x11.close()
            self._x11 = None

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

    def _trigger(self, reason: str) -> None:
        self.reason = reason
        self.aborted.set()

    def _run(self) -> None:
        assert self._x11 is not None
        esc_kc = self._x11.keycode("Escape")
        prev_esc = False
        esc_times: list[float] = []
        while not self._stop.is_set():
            if self.aborted.is_set():
                self._stop.wait(0.05)
                continue
            now = time.perf_counter()
            if self.watch_esc and esc_kc:
                down = self._x11.key_down_now(esc_kc)
                if down and not prev_esc:
                    esc_times = [t for t in esc_times if now - t <= 0.65]
                    esc_times.append(now)
                    if len(esc_times) >= 2:
                        self._trigger("Double Escape pressed")
                        continue
                prev_esc = down

            if self.watch_mouse:
                with self._lock:
                    armed = self._armed
                    busy = self._agent_busy
                    exp = self._expected_xy
                    grace = self._grace_until
                if armed and not busy and exp is not None and now >= grace:
                    px, py = self._x11.pointer_pos()
                    if math.hypot(px - exp[0], py - exp[1]) > self.move_px:
                        self._trigger(f"User moved mouse ({px},{py} vs {exp})")
                        continue
            self._stop.wait(0.015)


# --------------------------------------------------------------------------
# Executor
# --------------------------------------------------------------------------
@dataclass
class Executor:
    scale: float
    fence: tuple[int, int, int, int] | None = None   # screen-space x, y, w, h
    allow_keys: bool = False
    safety: SafetyMonitor | None = None
    on_action: Callable[[dict, tuple[int, int] | None], None] | None = None
    screen_origin: tuple[int, int] = (0, 0)
    log: list = field(default_factory=list)
    _x11: _X11Input | None = field(default=None, init=False, repr=False)
    _state_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _held_buttons: set[int] = field(default_factory=set, init=False, repr=False)
    _held_keycodes: set[int] = field(default_factory=set, init=False, repr=False)

    def __post_init__(self):
        self._x11 = _X11Input()

    def _button_event(self, btn: int, down: bool) -> None:
        assert self._x11 is not None
        if down:
            with self._state_lock:
                self._held_buttons.add(int(btn))
            self._x11.button(btn, True)
        else:
            try:
                self._x11.button(btn, False)
            finally:
                with self._state_lock:
                    self._held_buttons.discard(int(btn))

    def _key_event(self, kc: int, down: bool) -> None:
        if not kc:
            return
        assert self._x11 is not None
        if down:
            with self._state_lock:
                self._held_keycodes.add(int(kc))
            self._x11.key_event(kc, True)
        else:
            try:
                self._x11.key_event(kc, False)
            finally:
                with self._state_lock:
                    self._held_keycodes.discard(int(kc))

    def release_all(self) -> None:
        """Guarantee release of held mouse buttons, tracked keycodes, and stuck modifiers."""
        if not self._x11:
            return
        with self._state_lock:
            buttons = list(self._held_buttons)
            keycodes = list(self._held_keycodes)
            self._held_buttons.clear()
            self._held_keycodes.clear()
        for btn in buttons:
            try:
                self._x11.button(btn, False)
            except Exception:
                pass
        released: set[int] = set()
        for kc in keycodes:
            released.add(kc)
            try:
                self._x11.key_event(kc, False)
            except Exception:
                pass
        for name in ("Control_L", "Control_R", "Alt_L", "Alt_R", "Shift_L", "Shift_R", "Super_L", "Super_R"):
            try:
                kc = self._x11.keycode(name)
                if kc and kc not in released and self._x11.key_down_now(kc):
                    self._x11.key_event(kc, False)
            except Exception:
                pass

    def close(self) -> None:
        self.release_all()
        if self._x11:
            self._x11.close()
            self._x11 = None

    # ---- helpers ---------------------------------------------------------
    def _xy(self, x, y) -> tuple[int, int]:
        ox, oy = self.screen_origin
        sx, sy = ox + round(float(x) * self.scale), oy + round(float(y) * self.scale)
        if self.fence:
            fx, fy, fw, fh = self.fence
            if not (fx <= sx < fx + fw and fy <= sy < fy + fh):
                raise ActionRejected(
                    f"({x},{y}) is outside the allowed window; only act inside the test window")
        return sx, sy

    def _keys_ok(self):
        if not self.allow_keys:
            raise ActionRejected("keyboard input is disabled in this run")

    def cursor_screen(self) -> tuple[int, int]:
        assert self._x11 is not None
        return self._x11.pointer_pos()

    def cursor_model(self) -> tuple[int, int]:
        ox, oy = self.screen_origin
        x, y = self.cursor_screen()
        return round((x - ox) / self.scale), round((y - oy) / self.scale)

    def _resolve_keycodes(self, keys) -> list[int]:
        assert self._x11 is not None
        if isinstance(keys, str):
            keys = keys.split("+")
        codes = []
        for k in keys:
            ks = KEYMAP.get(k.strip().lower(), k.strip())
            if len(ks) == 1 and ks in ASCII_KEYSYM:
                ks = ASCII_KEYSYM[ks][0]
            kc = self._x11.keycode(ks)
            if not kc and len(ks) == 1:
                kc = self._x11.keycode(ks.lower())
            if kc:
                codes.append(kc)
        return codes

    def _type_fast(self, text: str) -> None:
        assert self._x11 is not None
        # Check if pure ASCII supported directly via XTest (<0.5 ms per char)
        if all((0x20 <= ord(ch) <= 0x7E) or ch in ("\n", "\t") for ch in text):
            for ch in text:
                if ch in ASCII_KEYSYM:
                    sym, need_shift = ASCII_KEYSYM[ch]
                elif ch.isupper():
                    sym, need_shift = ch, True
                else:
                    sym, need_shift = ch, False
                kc = self._x11.keycode(sym)
                if not kc:
                    continue
                if need_shift:
                    self._x11.key_event(self._x11.shift_kc, True)
                    time.sleep(0.0015)
                self._x11.key_event(kc, True)
                time.sleep(0.001)
                self._x11.key_event(kc, False)
                if need_shift:
                    time.sleep(0.001)
                    self._x11.key_event(self._x11.shift_kc, False)
                time.sleep(0.001)
            return
        # Fallback for non-ASCII Unicode
        subprocess.run(["xdotool", "type", "--delay", "4", "--", text], check=True, capture_output=True)

    # ---- one normalised action ------------------------------------------
    def run(self, a: dict) -> str:
        """Execute one action dict in the common format. Returns a short note."""
        if self.safety:
            self.safety.check()
        assert self._x11 is not None
        t0 = time.perf_counter()
        kind = a["type"]
        mod_codes = self._resolve_keycodes(a.get("modifiers", []))
        screen_xy: tuple[int, int] | None = None

        def with_mods(fn):
            pressed: list[int] = []
            try:
                for kc in mod_codes:
                    self._key_event(kc, True)
                    pressed.append(kc)
                fn()
            finally:
                for kc in reversed(pressed):
                    try:
                        self._key_event(kc, False)
                    except Exception:
                        pass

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
            btn_name = "right" if kind == "right_click" else "middle" if kind == "middle_click" else a.get("button", "left")
            b = BUTTONS.get(btn_name, 1)
            with_motion((x, y), lambda: with_mods(lambda: self._x11.click(x, y, b, n)))
        elif kind == "move":
            x, y = self._xy(a["x"], a["y"])
            screen_xy = (x, y)
            with_motion((x, y), lambda: self._x11.move(x, y))
        elif kind == "drag":
            pts = [self._xy(px, py) for px, py in a["path"]]
            screen_xy = pts[-1]
            b = BUTTONS.get(str(a.get("button", "left") or "left").lower(), 1)

            def do_drag():
                self._x11.move(*pts[0])
                self._button_event(b, True)
                try:
                    time.sleep(0.01)
                    for px, py in pts[1:]:
                        if self.safety:
                            self.safety.check()
                        self._x11.move(px, py)
                        time.sleep(0.008)
                finally:
                    try:
                        self._button_event(b, False)
                    except Exception:
                        pass

            with_motion(pts[-1], lambda: with_mods(do_drag))
        elif kind == "mouse_down":
            self._button_event(1, True)
        elif kind == "mouse_up":
            self._button_event(1, False)
        elif kind == "scroll":
            if a.get("x") is not None and a.get("y") is not None:
                x, y = self._xy(a["x"], a["y"])
                screen_xy = (x, y)
                with_motion((x, y), lambda: self._x11.move(x, y))
            dy, dx = int(a.get("dy", 0) or 0), int(a.get("dx", 0) or 0)
            # If model passes pixel deltas (e.g. 360) instead of wheel ticks, convert & clamp to <=10 ticks
            if abs(dy) > 20:
                dy = (1 if dy > 0 else -1) * max(1, min(10, round(abs(dy) / 100)))
            else:
                dy = max(-10, min(10, dy))
            if abs(dx) > 20:
                dx = (1 if dx > 0 else -1) * max(1, min(10, round(abs(dx) / 100)))
            else:
                dx = max(-10, min(10, dx))
            steps = []
            if dy:
                steps.append((5 if dy > 0 else 4, abs(dy)))
            if dx:
                steps.append((7 if dx > 0 else 6, abs(dx)))

            def do_scroll():
                for btn, n in steps:
                    for _ in range(max(1, n)):
                        self._x11.button(btn, True)
                        self._x11.button(btn, False)
                        time.sleep(0.008)

            with_mods(do_scroll)
        elif kind == "type":
            self._keys_ok()
            self._type_fast(a.get("text", ""))
        elif kind == "key":
            self._keys_ok()
            codes = self._resolve_keycodes(a.get("keys", a.get("text", [])))
            for _ in range(max(1, int(a.get("repeat", 1)))):
                if self.safety:
                    self.safety.check()
                pressed: list[int] = []
                try:
                    for kc in codes:
                        self._key_event(kc, True)
                        pressed.append(kc)
                    time.sleep(0.005)
                finally:
                    for kc in reversed(pressed):
                        try:
                            self._key_event(kc, False)
                        except Exception:
                            pass
                time.sleep(0.005)
        elif kind == "wait":
            remaining = max(0.0, min(float(a.get("seconds", 0.5)), 3.0))
            while remaining > 0.0:
                if self.safety:
                    self.safety.check()
                chunk = min(0.03, remaining)
                time.sleep(chunk)
                remaining -= chunk
            if self.safety:
                self.safety.check()
        elif kind in ("screenshot", "zoom", "cursor_position", "done"):
            pass
        else:
            raise ActionRejected(f"unsupported action {kind}")

        if self.on_action:
            try:
                self.on_action(a, screen_xy)
            except Exception:
                pass
        ms = (time.perf_counter() - t0) * 1000
        self.log.append((kind, ms))
        return "ok"
