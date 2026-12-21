"""Read-only accessibility scan. Runs in an isolated process with a parent deadline."""
import json
import sys


def linux_nodes(pid, limit):
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi, GLib

    # Drain focus and tree updates between requests on this long-lived connection.
    context = GLib.MainContext.default()
    while context.pending():
        context.iteration(False)

    Atspi.set_timeout(70, 120)
    roles = {
        Atspi.Role.PUSH_BUTTON, Atspi.Role.TOGGLE_BUTTON, Atspi.Role.CHECK_BOX,
        Atspi.Role.RADIO_BUTTON, Atspi.Role.ENTRY, Atspi.Role.COMBO_BOX,
        Atspi.Role.LINK, Atspi.Role.MENU_ITEM, Atspi.Role.PAGE_TAB, Atspi.Role.SPIN_BUTTON,
    }
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app and app.get_process_id() == pid:
            break
    else:
        return []
    app.clear_cache()
    windows = [app.get_child_at_index(i) for i in range(app.get_child_count())]
    active = [w for w in windows if w and w.get_state_set().contains(Atspi.StateType.ACTIVE)]
    if len(active) != 1:
        return []
    queue = list(active)
    nodes = []
    for index, node in enumerate(queue):
        # An incomplete scan cannot establish that a label is unique.
        if index >= 400 or len(nodes) > limit:
            return []
        if not node:
            continue
        node.clear_cache()
        state = node.get_state_set()
        if not state.contains(Atspi.StateType.SHOWING):
            continue
        role = node.get_role()
        if role == Atspi.Role.PASSWORD_TEXT:
            continue
        if role in roles and state.contains(Atspi.StateType.ENABLED):
            comp = node.get_component_iface()
            if comp:
                r = comp.get_extents(Atspi.CoordType.SCREEN)
                checked = None
                if role in (Atspi.Role.CHECK_BOX, Atspi.Role.RADIO_BUTTON, Atspi.Role.TOGGLE_BUTTON):
                    checked = state.contains(Atspi.StateType.CHECKED)
                nodes.append(dict(role=role.value_nick, name=node.get_name() or "", x=r.x, y=r.y,
                                  w=r.width, h=r.height, checked=checked))
        count = node.get_child_count()
        if count + len(queue) > 400:
            return []
        queue.extend(node.get_child_at_index(i) for i in range(count))
    return nodes if len(nodes) <= limit else []


def windows_nodes(hwnd, limit):
    import ctypes
    from comtypes.client import CreateObject, GetModule

    user = ctypes.windll.user32
    user.GetForegroundWindow.restype = ctypes.c_void_p
    if user.GetForegroundWindow() != hwnd:
        return []
    try:
        user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        user.SetProcessDPIAware()
    uia = GetModule("UIAutomationCore.dll")
    client = CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
    root = client.ElementFromHandle(hwnd)
    roles = {50000: "button", 50002: "check-box", 50003: "combo-box", 50004: "entry",
             50005: "link", 50011: "menu-item", 50013: "radio-button", 50019: "page-tab",
             50031: "split-button"}
    cache = client.CreateCacheRequest()
    # UIAutomationClient.h constants are absent from some generated type libraries.
    # ControlType, Name, BoundingRectangle, IsPassword, IsEnabled, IsOffscreen.
    for prop in (30003, 30005, 30001, 30019, 30010, 30022):
        cache.AddProperty(prop)
    items = root.FindAllBuildCache(uia.TreeScope_Descendants, client.ControlViewCondition, cache)
    if items.Length > 600:
        return []
    nodes = []
    for i in range(items.Length):
        e = items.GetElement(i)
        role = roles.get(e.CachedControlType)
        if role and not e.CachedIsPassword and not e.CachedIsOffscreen and e.CachedIsEnabled:
            r = e.CachedBoundingRectangle
            nodes.append(dict(role=role, name=e.CachedName or "", x=r.left, y=r.top,
                              w=r.right-r.left, h=r.bottom-r.top))
            if len(nodes) > limit:
                return []
    return nodes if user.GetForegroundWindow() == hwnd else []


if __name__ == "__main__":
    scan = windows_nodes if sys.platform == "win32" else linux_nodes
    for request in sys.stdin:
        try:
            target, limit = json.loads(request)
            rows = scan(target, limit)
        except Exception:
            rows = []
        print(json.dumps(rows), flush=True)
        del rows
