"""Opt-in Linux comparison on a disposable X11 desktop with a window manager."""
import argparse
import json
import statistics
import time
import threading
from pathlib import Path

from PyQt5.QtWidgets import QApplication, QLabel

from poltermouse.config import CONFIG_PATH, PoltermouseConfig
from poltermouse.skydive import SkydiveEngine


def run(config_path):
    app = QApplication([])
    cfg = PoltermouseConfig.load(config_path)
    engine = SkydiveEngine(key=cfg.resolve_api_key(), full_width=512, use_overlay=False,
                           confirm_cb=lambda _: False)
    windows = []
    runs = []
    try:
        if engine.wm.list_windows():
            raise RuntimeError("Use an empty test display")
        for title in ("Spring Notes", "Autumn Notes"):
            window = QLabel(title)
            window.setWindowTitle(title)
            window.setFixedSize(640, 432)
            window.show()
            for _ in range(12):
                app.processEvents()
                time.sleep(0.015)
            windows.append(window)

        def observe_focus():
            while not finished.is_set():
                if engine.wm.active_wid() == target:
                    observed.append(time.perf_counter())
                    return
                finished.wait(0.001)

        engine.warmup()
        for window in windows * 3:
            target = int(window.winId())
            other = next(w for w in windows if int(w.winId()) != target)
            if not engine.wm.activate_wid(int(other.winId())):
                raise RuntimeError("Could not set up initial focus")
            observed = []
            finished = threading.Event()
            watcher = threading.Thread(target=observe_focus, daemon=True)
            watcher.start()
            start = time.perf_counter()
            try:
                report = engine.run_task("Switch to " + window.windowTitle(), max_steps=3)
            finally:
                finished.set()
                watcher.join()
            end = time.perf_counter()
            ok = engine.wm.active_wid() == target
            reached = observed[0] if observed else end
            runs.append({"verified_ms": round((reached-start)*1000, 1) if ok else None,
                         "return_ms": round((end-start)*1000, 1),
                         "completed": report.completed, "focus_correct": ok,
                         "tokens": report.total_in_tokens + report.total_out_tokens})
            app.processEvents()
            time.sleep(0.15)
    finally:
        engine.close()
    verified = [r["verified_ms"] for r in runs if r["focus_correct"]]
    return {"runs": runs, "median_verified_ms": statistics.median(verified) if verified else None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-display", required=True, action="store_true",
                        help="I am using a disposable desktop. Old versions send its images to the API.")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.config)
    print(result)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
