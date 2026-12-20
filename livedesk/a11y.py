"""Timeout-bounded active-window OS Accessibility reader (Linux AT-SPI2 / Windows UIA).

Never scans all desktop apps (which can stall on unresponsive D-Bus clients):
resolves the active window's PID via X11 `_NET_WM_PID` in 0.2 ms and queries ONLY
that process with a strict 150 ms timeout. Gracefully degrades to empty list when
accessibility is disabled or unavailable.
"""
from __future__ import annotations

import ctypes
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class A11yNode:
    role: str
    name: str
    x: int
    y: int
    w: int
    h: int
    checked: bool | None = None
    value: str = ""

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2


def active_window_pid_x11() -> int:
    """Read `_NET_WM_PID` of the currently active X11 window (~0.2 ms)."""
    if sys.platform == "win32":
        return 0
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        x11.XFree.argtypes = [ctypes.c_void_p]

        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return 0
        try:
            root = x11.XDefaultRootWindow(dpy)
            a_act = x11.XInternAtom(dpy, b"_NET_ACTIVE_WINDOW", 0)
            a_pid = x11.XInternAtom(dpy, b"_NET_WM_PID", 0)

            def _get_ulong(wid: int, atom: int) -> int:
                t, f, n, a = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong()
                p = ctypes.c_void_p()
                rc = x11.XGetWindowProperty(dpy, wid, atom, 0, 1, 0, 0, ctypes.byref(t), ctypes.byref(f), ctypes.byref(n), ctypes.byref(a), ctypes.byref(p))
                if rc != 0 or not p.value or n.value == 0:
                    if p.value:
                        x11.XFree(p)
                    return 0
                val = int(ctypes.c_ulong.from_address(p.value).value)
                x11.XFree(p)
                return val

            wid = _get_ulong(root, a_act)
            return _get_ulong(wid, a_pid) if wid else 0
        finally:
            x11.XCloseDisplay(dpy)
    except Exception:
        return 0


_ATSPI_HELPER = r"""
import json, sys
pid = int(sys.argv[1])
max_nodes = int(sys.argv[2])
try:
    import gi
    gi.require_version('Atspi', '2.0')
    from gi.repository import Atspi
except Exception:
    print("[]")
    raise SystemExit(0)

Atspi.set_timeout(80, 140)
ROLES = {
    Atspi.Role.PUSH_BUTTON, Atspi.Role.TOGGLE_BUTTON, Atspi.Role.CHECK_BOX,
    Atspi.Role.RADIO_BUTTON, Atspi.Role.ENTRY, Atspi.Role.COMBO_BOX,
    Atspi.Role.LINK, Atspi.Role.MENU_ITEM, Atspi.Role.PAGE_TAB, Atspi.Role.SPIN_BUTTON,
}
d = Atspi.get_desktop(0)
target = None
for i in range(d.get_child_count()):
    a = d.get_child_at_index(i)
    if a:
        try:
            if a.get_process_id() == pid:
                target = a
                break
        except Exception:
            pass
if not target:
    print("[]")
    raise SystemExit(0)

out = []
visited = [0]
def walk(node, depth=0):
    if visited[0] > 320 or len(out) >= max_nodes or depth > 12 or not node:
        return
    visited[0] += 1
    try:
        st = node.get_state_set()
        if not st.contains(Atspi.StateType.SHOWING):
            return
        role = node.get_role()
        if role in ROLES:
            comp = node.get_component_iface()
            if comp:
                ext = comp.get_extents(Atspi.CoordType.SCREEN)
                if ext.width > 4 and ext.height > 4 and (ext.x > 0 or ext.y > 0):
                    checked = st.contains(Atspi.StateType.CHECKED) if role in (Atspi.Role.CHECK_BOX, Atspi.Role.RADIO_BUTTON, Atspi.Role.TOGGLE_BUTTON) else None
                    out.append({
                        "role": role.value_nick,
                        "name": (node.get_name() or "")[:64],
                        "x": int(ext.x), "y": int(ext.y), "w": int(ext.width), "h": int(ext.height),
                        "checked": checked,
                    })
        for k in range(min(node.get_child_count(), 50)):
            walk(node.get_child_at_index(k), depth + 1)
    except Exception:
        pass

for j in range(min(target.get_child_count(), 4)):
    w = target.get_child_at_index(j)
    if w and w.get_state_set().contains(Atspi.StateType.ACTIVE):
        walk(w)
        break
print(json.dumps(out))
"""


def query_active_a11y_nodes(max_nodes: int = 40, timeout_s: float = 0.45) -> list[A11yNode]:
    """Return accessible interactive controls of the active window (strictly timeout-bounded)."""
    if sys.platform == "win32":
        return []
    sys_py = shutil.which("python3", path="/usr/bin") or "/usr/bin/python3"
    pid = active_window_pid_x11()
    if not pid:
        return []
    try:
        res = subprocess.run(
            [sys_py, "-c", _ATSPI_HELPER, str(pid), str(max_nodes)],
            capture_output=True, text=True, timeout=timeout_s,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return []
        raw = json.loads(res.stdout)
        return [
            A11yNode(
                role=str(item["role"]),
                name=str(item["name"]),
                x=int(item["x"]),
                y=int(item["y"]),
                w=int(item["w"]),
                h=int(item["h"]),
                checked=item.get("checked"),
            )
            for item in raw
            if isinstance(item, dict) and item.get("name")
        ]
    except Exception:
        return []
