"""Fast OS-native Linux/X11 desktop awareness, window control, app launch, and clipboard.

All X11 queries run directly via ctypes `libX11.so.6` (~0.5-1 ms, zero subprocess lag):
  - `DesktopWM.list_windows()`     -> all real visible windows (id, title, class, rect, active)
  - `DesktopWM.active_window()`    -> exact root-relative geometry of active window
  - `DesktopWM.focus_window(q)`    -> instant EWMH `_NET_ACTIVE_WINDOW` switch
  - `DesktopWM.tile_window(...)`   -> instant EWMH `_NET_MOVERESIZE_WINDOW` snap/resize
  - `DesktopWM.open_app(app, ...)` -> smart alias-resolved launch + wait until window maps
  - `DesktopWM.open_url(url)`      -> open URL cleanly in a new browser window
  - `Clipboard`                    -> persistent hidden-Tk X11 CLIPBOARD owner (<5 ms get/set)
"""
from __future__ import annotations

import ctypes
import queue
import shlex
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass

APP_ALIASES: dict[str, list[str]] = {
    "calculator": ["gnome-calculator"],
    "calc": ["gnome-calculator"],
    "gnome-calculator": ["gnome-calculator"],
    "text editor": ["gnome-text-editor", "--new-window"],
    "editor": ["gnome-text-editor", "--new-window"],
    "notepad": ["gnome-text-editor", "--new-window"],
    "notes": ["gnome-text-editor", "--new-window"],
    "gedit": ["gnome-text-editor", "--new-window"],
    "gnome-text-editor": ["gnome-text-editor", "--new-window"],
    "files": ["nautilus", "--new-window"],
    "file manager": ["nautilus", "--new-window"],
    "nautilus": ["nautilus", "--new-window"],
    "terminal": ["gnome-terminal"],
    "gnome-terminal": ["gnome-terminal"],
    "firefox": ["firefox", "--new-window"],
    "chrome": ["google-chrome", "--new-window"],
    "google-chrome": ["google-chrome", "--new-window"],
    "browser": ["google-chrome", "--new-window"],
    "code": ["code", "--new-window"],
    "vscode": ["code", "--new-window"],
    "libreoffice": ["libreoffice"],
}

IGNORED_TITLES = {"mutter guard window", "@!0,0;BDHF", "gnome-shell", "Desktop"}


@dataclass
class WindowInfo:
    wid: int
    title: str
    wm_class: str
    x: int
    y: int
    w: int
    h: int
    active: bool = False

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)

    def brief(self) -> str:
        mark = "*" if self.active else " "
        t = self.title[:48]
        return f"{mark}[{self.wm_class or 'win'}] \"{t}\" ({self.x},{self.y} {self.w}x{self.h})"


# X11 ClientMessage event struct (XEvent is 24 longs = 192 bytes on 64-bit)
class _XClientMessageData(ctypes.Union):
    _fields_ = [("b", ctypes.c_char * 20), ("s", ctypes.c_short * 10), ("l", ctypes.c_long * 5)]


class _XClientMessageEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int),
        ("data", _XClientMessageData),
        ("_pad", ctypes.c_long * 12),
    ]


class _XWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int), ("y", ctypes.c_int),
        ("width", ctypes.c_int), ("height", ctypes.c_int),
        ("border_width", ctypes.c_int), ("depth", ctypes.c_int),
        ("visual", ctypes.c_void_p), ("root", ctypes.c_ulong),
        ("c_class", ctypes.c_int), ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong), ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
        ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int),
        ("all_event_masks", ctypes.c_long), ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long), ("override_redirect", ctypes.c_int),
        ("screen", ctypes.c_void_p),
    ]


# --------------------------------------------------------------------------
# Direct libX11 Window Manager Controller
# --------------------------------------------------------------------------
class DesktopWM:
    """Fast direct-X11 window awareness, activation, tiling, and smart app launching."""

    def __init__(self):
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.x11.XFlush.argtypes = [ctypes.c_void_p]
        self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
        self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
        self.x11.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XInternAtom.restype = ctypes.c_ulong
        self.x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        self.x11.XGetWindowProperty.restype = ctypes.c_int
        self.x11.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self.x11.XGetWindowAttributes.restype = ctypes.c_int
        self.x11.XGetWindowAttributes.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XWindowAttributes),
        ]
        self.x11.XTranslateCoordinates.restype = ctypes.c_int
        self.x11.XTranslateCoordinates.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong),
        ]
        self.x11.XSendEvent.restype = ctypes.c_int
        self.x11.XSendEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p,
        ]
        self.x11.XRaiseWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x11.XFree.argtypes = [ctypes.c_void_p]

        # Install non-fatal X11 error handler so vanished windows never crash Python
        _ERR_CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        self._err_cb = _ERR_CB(lambda dpy, ev: 0)
        self.x11.XSetErrorHandler.argtypes = [_ERR_CB]
        self.x11.XSetErrorHandler(self._err_cb)

        self.dpy = self.x11.XOpenDisplay(None)
        if not self.dpy:
            raise RuntimeError("XOpenDisplay failed")
        self.root = self.x11.XDefaultRootWindow(self.dpy)
        scr = self.x11.XDefaultScreen(self.dpy)
        self.screen_w = self.x11.XDisplayWidth(self.dpy, scr)
        self.screen_h = self.x11.XDisplayHeight(self.dpy, scr)

        self.atom_clients = self.x11.XInternAtom(self.dpy, b"_NET_CLIENT_LIST_STACKING", 0)
        self.atom_client_list = self.x11.XInternAtom(self.dpy, b"_NET_CLIENT_LIST", 0)
        self.atom_active = self.x11.XInternAtom(self.dpy, b"_NET_ACTIVE_WINDOW", 0)
        self.atom_wm_name = self.x11.XInternAtom(self.dpy, b"_NET_WM_NAME", 0)
        self.atom_legacy_name = self.x11.XInternAtom(self.dpy, b"WM_NAME", 0)
        self.atom_wm_class = self.x11.XInternAtom(self.dpy, b"WM_CLASS", 0)
        self.atom_wm_state = self.x11.XInternAtom(self.dpy, b"_NET_WM_STATE", 0)
        self.atom_state_hidden = self.x11.XInternAtom(self.dpy, b"_NET_WM_STATE_HIDDEN", 0)
        self.atom_state_max_h = self.x11.XInternAtom(self.dpy, b"_NET_WM_STATE_MAXIMIZED_HORZ", 0)
        self.atom_state_max_v = self.x11.XInternAtom(self.dpy, b"_NET_WM_STATE_MAXIMIZED_VERT", 0)
        self.atom_pid = self.x11.XInternAtom(self.dpy, b"_NET_WM_PID", 0)
        self.atom_moveresize = self.x11.XInternAtom(self.dpy, b"_NET_MOVERESIZE_WINDOW", 0)
        self.atom_close = self.x11.XInternAtom(self.dpy, b"_NET_CLOSE_WINDOW", 0)
        self._lock = threading.Lock()
        self.spawned_wids: list[int] = []

    def close(self) -> None:
        with self._lock:
            if self.dpy:
                self.x11.XCloseDisplay(self.dpy)
                self.dpy = None

    # ---- low-level X11 property helpers ----------------------------------
    def _get_prop(self, wid: int, atom: int, max_longs: int = 256):
        atype = ctypes.c_ulong()
        afmt = ctypes.c_int()
        nitems = ctypes.c_ulong()
        after = ctypes.c_ulong()
        prop = ctypes.c_void_p()
        rc = self.x11.XGetWindowProperty(
            self.dpy, wid, atom, 0, max_longs, 0, 0,
            ctypes.byref(atype), ctypes.byref(afmt), ctypes.byref(nitems),
            ctypes.byref(after), ctypes.byref(prop),
        )
        if rc != 0 or not prop.value or nitems.value == 0:
            if prop.value:
                self.x11.XFree(prop)
            return None, 0, 0
        return prop, int(afmt.value), int(nitems.value)

    def _get_ulongs(self, wid: int, atom: int, max_longs: int = 256) -> list[int]:
        prop, fmt, n = self._get_prop(wid, atom, max_longs)
        if not prop:
            return []
        try:
            if fmt == 32:
                arr = (ctypes.c_ulong * n).from_address(prop.value)
                return [int(arr[i]) for i in range(n)]
            return []
        finally:
            self.x11.XFree(prop)

    def _get_str(self, wid: int, atom: int) -> str:
        prop, fmt, n = self._get_prop(wid, atom, 128)
        if not prop:
            return ""
        try:
            if fmt == 8:
                return ctypes.string_at(prop.value, n).decode("utf-8", "ignore")
            return ""
        finally:
            self.x11.XFree(prop)

    def _inspect_window_unlocked(self, wid: int, active_wid: int) -> WindowInfo | None:
        attrs = _XWindowAttributes()
        if not self.x11.XGetWindowAttributes(self.dpy, wid, ctypes.byref(attrs)):
            return None
        # IsViewable == 2
        if attrs.map_state != 2 or attrs.width < 90 or attrs.height < 60:
            return None
        states = self._get_ulongs(wid, self.atom_wm_state, 32)
        if self.atom_state_hidden in states:
            return None
        title = self._get_str(wid, self.atom_wm_name) or self._get_str(wid, self.atom_legacy_name)
        title = title.strip()
        if not title or title in IGNORED_TITLES:
            return None
        raw_cls = self._get_str(wid, self.atom_wm_class)
        parts = [p for p in raw_cls.split("\x00") if p]
        wm_class = parts[-1] if parts else ""
        rx, ry = ctypes.c_int(), ctypes.c_int()
        child = ctypes.c_ulong()
        if not self.x11.XTranslateCoordinates(
            self.dpy, wid, self.root, 0, 0, ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(child),
        ):
            return None
        return WindowInfo(
            wid=wid, title=title, wm_class=wm_class,
            x=rx.value, y=ry.value, w=attrs.width, h=attrs.height,
            active=(wid == active_wid),
        )

    # ---- public window queries & actions ---------------------------------
    def active_wid(self) -> int:
        with self._lock:
            vals = self._get_ulongs(self.root, self.atom_active, 2)
            return vals[0] if vals else 0

    def list_windows(self) -> list[WindowInfo]:
        """List visible desktop windows in top-to-bottom Z-order (~0.7 ms)."""
        with self._lock:
            active_w = self._get_ulongs(self.root, self.atom_active, 2)
            aw = active_w[0] if active_w else 0
            wids = self._get_ulongs(self.root, self.atom_clients, 256)
            # Some X11 WMs publish stacking order only after a second window maps.
            if not wids:
                wids = self._get_ulongs(self.root, self.atom_client_list, 256)
            out = []
            for wid in reversed(wids):  # top-most first
                wi = self._inspect_window_unlocked(wid, aw)
                if wi is not None:
                    out.append(wi)
            return out

    def active_window(self) -> WindowInfo | None:
        with self._lock:
            active_w = self._get_ulongs(self.root, self.atom_active, 2)
            if not active_w or not active_w[0]:
                return None
            return self._inspect_window_unlocked(active_w[0], active_w[0])

    def foreground_ready(self, expected_wid: int | None = None) -> tuple[bool, WindowInfo | None]:
        """Check whether the foreground window matches expectations and is available."""
        aw = self.active_window()
        if aw is None:
            return False, None
        if expected_wid is not None and int(aw.wid) != int(expected_wid):
            return False, aw
        return True, aw

    def activate_wid(self, wid: int, wait_s: float = 0.25) -> bool:
        ev = _XClientMessageEvent()
        ev.type = 33  # ClientMessage
        ev.send_event = 1
        ev.display = self.dpy
        ev.window = wid
        ev.message_type = self.atom_active
        ev.format = 32
        ev.data.l[0] = 2  # pager/active client request
        ev.data.l[1] = 0
        with self._lock:
            # SubstructureRedirectMask | SubstructureNotifyMask = (1<<20)|(1<<19)
            self.x11.XSendEvent(self.dpy, self.root, 0, (1 << 20) | (1 << 19), ctypes.byref(ev))
            self.x11.XRaiseWindow(self.dpy, wid)
            self.x11.XFlush(self.dpy)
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
        # Prefer exact/prefix title match, then substring title match, then wm_class match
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
        """Snap a window to 'left', 'right', 'center', or 'full' cleanly via EWMH."""
        top_bar = 40
        avail_h = self.screen_h - top_bar - 24
        if side == "left":
            x, y, w, h = 16, top_bar + 12, self.screen_w // 2 - 24, avail_h
        elif side == "right":
            x, y, w, h = self.screen_w // 2 + 8, top_bar + 12, self.screen_w // 2 - 24, avail_h
        elif side == "center":
            w, h = min(1280, int(self.screen_w * 0.65)), min(900, int(avail_h * 0.8))
            x, y = (self.screen_w - w) // 2, top_bar + (avail_h - h) // 2
        elif side == "full":
            x, y, w, h = 16, top_bar + 8, self.screen_w - 32, avail_h
        else:
            return False

        # First unmaximize horizontally & vertically so move/resize always takes effect
        unmax = _XClientMessageEvent()
        unmax.type = 33
        unmax.send_event = 1
        unmax.display = self.dpy
        unmax.window = wid
        unmax.message_type = self.atom_wm_state
        unmax.format = 32
        unmax.data.l[0] = 0  # _NET_WM_STATE_REMOVE
        unmax.data.l[1] = self.atom_state_max_h
        unmax.data.l[2] = self.atom_state_max_v

        mr = _XClientMessageEvent()
        mr.type = 33
        mr.send_event = 1
        mr.display = self.dpy
        mr.window = wid
        mr.message_type = self.atom_moveresize
        mr.format = 32
        # NorthWestGravity(1) | flags x(1<<8) y(1<<9) w(1<<10) h(1<<11) | source=pager(2<<12)
        mr.data.l[0] = 1 | (1 << 8) | (1 << 9) | (1 << 10) | (1 << 11) | (2 << 12)
        mr.data.l[1] = x
        mr.data.l[2] = y
        mr.data.l[3] = w
        mr.data.l[4] = h
        with self._lock:
            mask = (1 << 20) | (1 << 19)
            self.x11.XSendEvent(self.dpy, self.root, 0, mask, ctypes.byref(unmax))
            self.x11.XSendEvent(self.dpy, self.root, 0, mask, ctypes.byref(mr))
            self.x11.XFlush(self.dpy)
        time.sleep(0.035)
        return True

    def _window_pid(self, wid: int) -> int:
        with self._lock:
            vals = self._get_ulongs(wid, self.atom_pid, 2)
            return int(vals[0]) if vals else 0

    def _is_self_window(self, w: WindowInfo) -> bool:
        import os
        tl, cl = w.title.lower(), w.wm_class.lower()
        if "poltermouse" in tl or "poltermouse" in cl:
            return True
        try:
            pid = self._window_pid(w.wid)
            if pid and pid == os.getpid():
                return True
        except Exception:
            pass
        return False

    def close_window(self, wid: int) -> None:
        ev = _XClientMessageEvent()
        ev.type = 33
        ev.send_event = 1
        ev.display = self.dpy
        ev.window = wid
        ev.message_type = self.atom_close
        ev.format = 32
        ev.data.l[0] = 0
        ev.data.l[1] = 2
        with self._lock:
            self.x11.XSendEvent(self.dpy, self.root, 0, (1 << 20) | (1 << 19), ctypes.byref(ev))
            self.x11.XFlush(self.dpy)

    def close_windows_by_query(self, title: str = "", all_matching: bool = False) -> tuple[bool, str]:
        """Gracefully close matching window(s) via EWMH _NET_CLOSE_WINDOW (never closes Poltermouse)."""
        q = (title or "").strip().lower()
        wins = [w for w in self.list_windows() if not self._is_self_window(w)]
        if not wins:
            return False, "No open windows to close"

        if not q or q in ("active", "current", "this", "window", "this window", "active window", "current window"):
            aw = self.active_window()
            if aw and not self._is_self_window(aw):
                targets = [aw]
            else:
                targets = [wins[0]]
        else:
            alias_terms: dict[str, tuple[str, ...]] = {
                "chrome": ("google-chrome", "chrome", "chromium"),
                "google chrome": ("google-chrome", "chrome", "chromium"),
                "browser": ("google-chrome", "chrome", "chromium", "firefox", "brave", "msedge"),
                "firefox": ("firefox",),
                "calculator": ("gnome-calculator", "calculator"),
                "calc": ("gnome-calculator", "calculator"),
                "editor": ("texteditor", "text-editor", "gedit", "code"),
                "text editor": ("texteditor", "text-editor", "gedit"),
                "terminal": ("terminal", "gnome-terminal", "konsole", "alacritty", "kitty"),
                "files": ("nautilus", "files"),
                "vscode": ("code", "visual studio code"),
                "vs code": ("code", "visual studio code"),
            }
            terms = alias_terms.get(q, (q,))
            matched = [
                w for w in wins
                if any(t in w.title.lower() or t in w.wm_class.lower() for t in terms)
            ]
            if not matched:
                return False, f"No open window matching '{title}'"
            targets = matched if all_matching else [matched[0]]

        target_wids = [w.wid for w in targets]
        for w in targets:
            self.close_window(w.wid)

        # Wait up to 0.7s for targeted windows to disappear; retry once with activation if stubborn
        deadline = time.perf_counter() + 0.55
        remaining = set(target_wids)
        while remaining and time.perf_counter() < deadline:
            cur_wids = {w.wid for w in self.list_windows()}
            remaining &= cur_wids
            if not remaining:
                break
            time.sleep(0.03)

        if remaining:
            for wid in list(remaining):
                self.activate_wid(wid, wait_s=0.12)
                self.close_window(wid)
            deadline2 = time.perf_counter() + 0.45
            while remaining and time.perf_counter() < deadline2:
                cur_wids = {w.wid for w in self.list_windows()}
                remaining &= cur_wids
                if not remaining:
                    break
                time.sleep(0.03)

        closed = [w for w in targets if w.wid not in remaining]
        self.spawned_wids = [wid for wid in self.spawned_wids if wid not in (set(target_wids) - remaining)]
        if not closed:
            return False, f"Window(s) did not close (may have an unsaved-changes prompt)"
        names = ", ".join(f"'{w.title[:32]}'" for w in closed[:4])
        extra = f" (+{len(remaining)} still open)" if remaining else ""
        return True, f"closed {len(closed)} window(s): {names}{extra}"

    def close_spawned(self) -> None:
        for wid in list(self.spawned_wids):
            self.close_window(wid)
        self.spawned_wids.clear()

    def _find_browser_windows(self, exe: str) -> list[WindowInfo]:
        e = exe.lower()
        if "chrome" in e or "chromium" in e:
            keys = ("google-chrome", "chrome", "chromium")
        elif "firefox" in e:
            keys = ("firefox",)
        else:
            keys = (e,)
        return [
            w for w in self.list_windows()
            if not self._is_self_window(w)
            and any(k in w.wm_class.lower() or k in w.title.lower() for k in keys)
        ]

    # ---- smart app & URL launching ---------------------------------------
    def open_app(self, app: str, args: str = "", timeout_s: float = 4.0) -> tuple[bool, str, WindowInfo | None]:
        """Launch an app (or resolve common alias) and wait until its X11 window maps."""
        key = app.strip().lower()
        cmd = list(APP_ALIASES.get(key, [app.strip()]))
        if args.strip():
            cmd.extend(shlex.split(args))
        if not shutil.which(cmd[0]):
            return False, f"app '{cmd[0]}' not installed", None

        # If a browser is already open and caller didn't request --new-window or specific args,
        # focus the existing window instead of spawning duplicate browser windows.
        if cmd[0] in ("google-chrome", "chromium", "firefox") and not args.strip():
            existing = self._find_browser_windows(cmd[0])
            if existing:
                win = existing[0]
                self.activate_wid(win.wid, wait_s=0.2)
                refreshed = self.active_window() or win
                return True, f"focused existing '{refreshed.title}'", refreshed

        before = {w.wid for w in self.list_windows()}
        subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        deadline = time.perf_counter() + timeout_s
        new_win: WindowInfo | None = None
        while time.perf_counter() < deadline:
            now_wins = self.list_windows()
            added = [w for w in now_wins if w.wid not in before]
            if added:
                new_win = added[0]
                break
            time.sleep(0.015)

        if new_win:
            self.spawned_wids.append(new_win.wid)
            self.activate_wid(new_win.wid, wait_s=0.18)
            time.sleep(0.025)
            refreshed = self.active_window() or new_win
            return True, f"opened '{refreshed.title}' ({refreshed.w}x{refreshed.h})", refreshed

        # Single-instance app may have raised an existing window instead of creating a new WID
        aw = self.active_window()
        if aw:
            return True, f"focused '{aw.title}'", aw
        return True, f"launched {cmd[0]}", None

    def open_url(
        self,
        url: str,
        browser: str = "google-chrome",
        timeout_s: float = 4.5,
        new_window: bool = False,
    ) -> tuple[bool, str, WindowInfo | None]:
        """Open URL as a new tab in the existing browser window (or a new window only if requested)."""
        import os
        from pathlib import Path
        raw = (url or "").strip()
        if not raw or raw.lower() in ("newtab", "new tab", "about:blank", "chrome://newtab"):
            u = "chrome://newtab" if "chrome" in browser.lower() else "about:blank"
        elif not raw.startswith(("http://", "https://", "file://", "chrome://", "about:")):
            u = "https://" + raw
        else:
            u = raw
        exe = browser if shutil.which(browser) else ("firefox" if shutil.which("firefox") else "xdg-open")
        extra_flags: list[str] = []
        if exe in ("google-chrome", "chromium") and os.environ.get("POLTERMOUSE_LOAD_CHROME_EXT") == "1":
            ext_dir = Path(__file__).resolve().parent.parent / "chrome_extension"
            if (ext_dir / "manifest.json").is_file():
                extra_flags.extend([
                    f"--disable-extensions-except={ext_dir}",
                    f"--load-extension={ext_dir}",
                ])

        existing = self._find_browser_windows(exe) if exe in ("google-chrome", "firefox", "chromium") else []

        # Default behavior: open as a NEW TAB inside the existing browser window (NOT a new window!)
        if existing and not new_window and exe in ("google-chrome", "firefox", "chromium"):
            target_win = existing[0]
            prev_title = target_win.title
            self.activate_wid(target_win.wid, wait_s=0.18)
            cmd = [exe, *extra_flags, u]
            subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
            t_load = time.perf_counter() + 1.2
            refreshed = target_win
            while time.perf_counter() < t_load:
                aw = self.active_window()
                if aw and aw.wid == target_win.wid:
                    refreshed = aw
                    if aw.title and aw.title != prev_title and not aw.title.lower().startswith("untitled"):
                        time.sleep(0.10)
                        break
                time.sleep(0.025)
            return True, f"opened new tab in '{refreshed.title}'", refreshed

        # No existing browser window yet (or caller explicitly asked for a new window)
        win_flags = ["--new-window"] if (new_window and exe in ("google-chrome", "firefox", "chromium")) else []
        cmd = [exe, *win_flags, *extra_flags, u] if exe in ("google-chrome", "firefox", "chromium") else [exe, u]
        before = {w.wid for w in self.list_windows()}
        subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        deadline = time.perf_counter() + timeout_s
        new_win: WindowInfo | None = None
        while time.perf_counter() < deadline:
            now_wins = self.list_windows()
            added = [w for w in now_wins if w.wid not in before]
            if added:
                new_win = added[0]
                break
            time.sleep(0.015)
        if new_win:
            self.spawned_wids.append(new_win.wid)
            self.activate_wid(new_win.wid, wait_s=0.18)
            t_load = time.perf_counter() + 1.0
            refreshed = new_win
            while time.perf_counter() < t_load:
                aw = self.active_window()
                if aw and aw.wid == new_win.wid:
                    refreshed = aw
                    tl = aw.title.lower()
                    if tl and not tl.startswith(("untitled", "new tab", "about:blank")):
                        time.sleep(0.11)
                        break
                time.sleep(0.015)
            return True, f"opened URL in '{refreshed.title}'", refreshed
        return True, f"opened URL {u}", self.active_window()


# --------------------------------------------------------------------------
# Persistent X11 Clipboard Service (subprocess-isolated, <3 ms get/set)
# --------------------------------------------------------------------------
class Clipboard:
    """Crash-proof X11 CLIPBOARD get/set backed by a lightweight Tkinter subprocess."""

    def __init__(self):
        import json
        import sys
        from pathlib import Path
        self._json = json
        self._lock = threading.Lock()
        root_dir = Path(__file__).resolve().parent.parent
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "poltermouse.desktop", "--clipboard-server"],
            cwd=root_dir,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        line = self.proc.stdout.readline() if self.proc.stdout else ""
        if not line.strip():
            raise RuntimeError("clipboard helper failed to start")

    def _call(self, **msg) -> dict:
        with self._lock:
            if self.proc.poll() is not None or not self.proc.stdin or not self.proc.stdout:
                return {"ok": False, "text": ""}
            self.proc.stdin.write(self._json.dumps(msg) + "\n")
            self.proc.stdin.flush()
            raw = self.proc.stdout.readline()
            return self._json.loads(raw) if raw else {"ok": False, "text": ""}

    def set(self, text: str) -> bool:
        return bool(self._call(op="set", text=text).get("ok"))

    def get(self) -> str:
        return str(self._call(op="get").get("text", ""))

    def close(self) -> None:
        try:
            self._call(op="quit")
        except Exception:
            pass
        if self.proc.poll() is None:
            try:
                self.proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                self.proc.terminate()


def _run_clipboard_server() -> None:
    import json
    import sys
    import tkinter as tk

    q: queue.Queue = queue.Queue()

    def reader():
        for line in sys.stdin:
            line = line.strip()
            if line:
                try:
                    q.put(json.loads(line))
                except Exception:
                    pass
        q.put({"op": "quit"})

    threading.Thread(target=reader, daemon=True).start()
    root = tk.Tk()
    root.withdraw()
    print(json.dumps({"ready": True}), flush=True)

    def poll():
        while True:
            try:
                msg = q.get_nowait()
            except queue.Empty:
                break
            op = msg.get("op")
            if op == "quit":
                print(json.dumps({"ok": True}), flush=True)
                root.destroy()
                return
            if op == "set":
                try:
                    root.clipboard_clear()
                    root.clipboard_append(msg.get("text", ""))
                    root.update()
                    print(json.dumps({"ok": True}), flush=True)
                except Exception as e:
                    print(json.dumps({"ok": False, "err": str(e)}), flush=True)
            elif op == "get":
                try:
                    txt = root.clipboard_get()
                    print(json.dumps({"ok": True, "text": txt}), flush=True)
                except Exception:
                    print(json.dumps({"ok": True, "text": ""}), flush=True)
        root.after(2, poll)

    root.after(2, poll)
    root.mainloop()


if __name__ == "__main__":
    import sys
    if "--clipboard-server" in sys.argv:
        _run_clipboard_server()
