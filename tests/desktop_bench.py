"""Run the three paid desktop checks in a disposable X11 desktop with a fresh Chrome profile."""
import argparse
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from poltermouse.complex_tests import HTML_DENSE_SETTINGS, HTML_INVOICE_TABLE
from poltermouse.config import CONFIG_PATH, PoltermouseConfig
from poltermouse.skydive import SkydiveEngine


def run(config_path, directory):
    invoice = directory / "invoice.html"
    dense = directory / "dense.html"
    invoice.write_text(HTML_INVOICE_TABLE)
    dense.write_text(HTML_DENSE_SETTINGS)
    tasks = [
        ("calculator", "Open the calculator and compute 128 * 37 and tell me the answer.", "4736"),
        ("invoice", f"Open {invoice.as_uri()} in Chrome. Click the Overdue filter tab, search for Acme "
                    "in the search box, and tell me the exact Invoice ID and Amount shown.", "4625"),
        ("checkboxes", f"Open {dense.as_uri()} in Chrome. Check ONLY Enable WebSockets and Auto-Save Logs "
                       "(leave all other checkboxes unchecked), click Apply Settings, and tell me the exact "
                       "code shown.", "CFG-OK-42A"),
    ]
    config = PoltermouseConfig.load(config_path)
    engine = SkydiveEngine(key=config.resolve_api_key(), full_width=512, window_width=512, quality=55,
                           use_overlay=False, use_safety=True, confirm_cb=lambda _: False)
    results = []
    try:
        if engine.wm.list_windows():
            raise RuntimeError("Use an empty test display")
        engine.warmup()
        for name, task, expected in tasks:
            report = engine.run_task(task, max_steps=10)
            results.append({
                "task": name, "passed": report.completed and expected in report.summary.replace(",", ""),
                "seconds": report.total_s, "input_tokens": report.total_in_tokens,
                "output_tokens": report.total_out_tokens, "steps": len(report.steps),
            })
            engine.wm.close_spawned()
            time.sleep(0.5)
    finally:
        engine.close()
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-display", required=True, action="store_true",
                        help="Allow paid requests and desktop input on a disposable test display")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        print(json.dumps(run(args.config, Path(folder)), indent=2))
