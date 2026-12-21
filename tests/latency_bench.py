"""Measure actual X11 input receipt on an empty disposable display, without a model."""
import argparse
import json
import queue
import statistics
import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import patch

from poltermouse.skydive import SkydiveEngine

# Ubuntu's system Python supplies GTK and exposes the button over AT-SPI.
_RECEIVER = """
import gi, time
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk
def record(command):
    print(command, time.perf_counter(), flush=True)
    return True
def keypress(_, event):
    if event.keyval == Gdk.KEY_Page_Down:
        return record("page down")
    if event.state & Gdk.ModifierType.CONTROL_MASK:
        if event.keyval == Gdk.KEY_Tab:
            return record("next tab")
        if event.keyval == Gdk.KEY_equal:
            return record("zoom in")
def scroll(_, event):
    if event.direction == Gdk.ScrollDirection.DOWN:
        return record("scroll down")
window = Gtk.Window(title="Input timing fixture")
window.set_default_size(720, 480)
window.connect("key-press-event", keypress)
window.add_events(Gdk.EventMask.SCROLL_MASK)
window.connect("scroll-event", scroll)
button = Gtk.Button(label="Apricot")
button.connect("clicked", lambda *_: record("click Apricot"))
window.add(button)
window.show_all()
window.present()
Gtk.main()
"""


def run(repeats, labels, overlay=False):
    results = []
    engine = SkydiveEngine(use_overlay=overlay, use_safety=True, confirm_cb=lambda _: False)
    receiver = None
    try:
        if overlay and engine.overlay is None:
            raise RuntimeError("Test display does not support a click-through overlay")
        if engine.wm.list_windows():
            raise RuntimeError("Use an empty isolated X display")
        receiver = subprocess.Popen(["/usr/bin/python3", "-c", _RECEIVER], stdout=subprocess.PIPE, text=True)
        events = queue.Queue()

        def listen():
            for event in receiver.stdout:
                events.put(event.strip().rsplit(" ", 1))

        threading.Thread(target=listen, daemon=True).start()
        time.sleep(0.6)
        commands = ["next tab", "zoom in", "page down", "scroll down"]
        if labels:
            commands.append("click Apricot")
        for cmd in commands * repeats:
            if overlay and engine.overlay.proc.poll() is not None:
                raise RuntimeError("Overlay exited during the test")
            active = engine.wm.active_window()
            if not active or active.title != "Input timing fixture":
                raise RuntimeError("Test window lost focus")
            engine.reset_safety()
            start = time.perf_counter()
            report = engine.run_task(cmd, max_steps=1)
            end = time.perf_counter()
            if not report.completed or report.steps[0].model != "local" or report.total_in_tokens or report.total_out_tokens:
                raise RuntimeError(f"Expected a local command for {cmd}: {report}")
            observed = [events.get(timeout=1) for _ in range(3 if cmd == "scroll down" else 1)]
            if any(name != cmd or float(ts) < start for name, ts in observed):
                raise RuntimeError(f"Expected {cmd}, received {observed}")
            results.append({"command": cmd, "first_event_ms": round(1000*(float(observed[0][1])-start), 2),
                            "return_ms": round(1000*(end-start), 2)})
    finally:
        if receiver:
            receiver.terminate()
            receiver.wait()
            receiver.stdout.close()
        engine.close()
    first = [row["first_event_ms"] for row in results]
    return {"runs": results, "median_first_event_ms": {
        name: round(statistics.median(row["first_event_ms"] for row in results if row["command"] == name), 2)
        for name in commands}, "median_ms": round(statistics.median(first), 2),
        "p95_ms": round(statistics.quantiles(first, n=20, method="inclusive")[18], 2),
        "median_return_ms": round(statistics.median(row["return_ms"] for row in results), 2)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-display", action="store_true", required=True)
    parser.add_argument("--overlay", action="store_true", help="Require the click-through desktop overlay")
    parser.add_argument("--labels", action="store_true", help="Require AT-SPI on the isolated display")
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    with patch.object(SkydiveEngine, "_open_new_ws", side_effect=AssertionError("planner invoked")):
        data = run(args.repeats, args.labels, args.overlay)
    print({k: v for k, v in data.items() if k != "runs"})
    if args.out:
        args.out.write_text(json.dumps(data, indent=2) + "\n")
