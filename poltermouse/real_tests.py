"""Real-world Skydive-style user command test suite on live Ubuntu desktop apps.

Runs 4 realistic user commands end-to-end using SkydiveEngine:
  1. Multi-app math + file save (gnome-calculator -> gnome-text-editor -> disk verify)
  2. Live web search & reading (Google Chrome -> Wikipedia -> Alan Turing birth year)
  3. Workspace tiling + Skydive visual annotation (snap Calculator left, Editor right, annotate '=')
  4. Interactive web form + dropdown + checkbox + submit (real Chrome on local Invoice app)

Non-destructive: only launches fresh windows and closes its own spawned windows afterwards.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

from .skydive import SkydiveEngine, StepLog

ROOT = Path(__file__).resolve().parent.parent

INVOICE_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Poltermouse Invoice Portal</title>
<style>
  body { font-family: system-ui, sans-serif; background: #0f172a; color: #f8fafc;
         display: flex; justify-content: center; padding: 40px; }
  .card { background: #1e293b; border: 1px solid #334155; border-radius: 14px;
          padding: 28px 32px; width: 520px; box-shadow: 0 20px 50px rgba(0,0,0,.4); }
  h1 { font-size: 22px; margin: 0 0 18px; color: #38bdf8; }
  label { display: block; margin-top: 14px; font-size: 14px; color: #cbd5e1; font-weight: 600; }
  input[type=text], input[type=number], select {
    width: 100%; box-sizing: border-box; margin-top: 6px; padding: 10px 12px;
    border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #f8fafc;
    font-size: 15px;
  }
  .row { display: flex; gap: 14px; }
  .row > div { flex: 1; }
  .chk { display: flex; align-items: center; gap: 10px; margin-top: 16px; font-size: 15px; cursor: pointer; }
  .chk input { width: 20px; height: 20px; }
  button {
    margin-top: 22px; width: 100%; padding: 13px; border: none; border-radius: 10px;
    background: #10b981; color: #052e16; font-size: 16px; font-weight: 700; cursor: pointer;
  }
  button:hover { background: #34d399; }
  #result {
    margin-top: 20px; padding: 14px; border-radius: 10px; background: #064e3b;
    border: 1px solid #10b981; display: none; font-size: 16px; line-height: 1.5;
  }
</style>
</head>
<body>
<div class="card">
  <h1>Quick Invoice Builder</h1>
  <label for="client">Client Name</label>
  <input id="client" type="text" placeholder="Enter client name...">
  <label for="priority">Priority</label>
  <select id="priority">
    <option value="Standard">Standard</option>
    <option value="Urgent">Urgent</option>
    <option value="Low">Low</option>
  </select>
  <div class="row">
    <div>
      <label for="qty">Quantity</label>
      <input id="qty" type="number" value="1">
    </div>
    <div>
      <label for="price">Unit Price ($)</label>
      <input id="price" type="number" value="100">
    </div>
  </div>
  <label class="chk">
    <input id="express" type="checkbox"> Include Express Shipping (+$50)
  </label>
  <button id="submitBtn" onclick="submitForm()">Calculate &amp; Submit Invoice</button>
  <div id="result"></div>
</div>
<script>
function submitForm() {
  const client = document.getElementById('client').value.trim();
  const priority = document.getElementById('priority').value;
  const qty = parseInt(document.getElementById('qty').value || '0', 10);
  const price = parseInt(document.getElementById('price').value || '0', 10);
  const express = document.getElementById('express').checked;
  const total = qty * price + (express ? 50 : 0);
  const el = document.getElementById('result');
  el.style.display = 'block';
  el.innerHTML = `<strong>SUBMITTED!</strong><br>Invoice ID: <b>#INV-4821</b><br>Client: ${client} (${priority})<br>Total: <b>$${total.toLocaleString()}</b>`;
  document.title = `SUBMITTED #INV-4821 $${total}`;
}
</script>
</body>
</html>
"""


def print_step(s: StepLog) -> None:
    short_m = "terra" if "terra" in s.model else "luna"
    acts = " -> ".join(s.actions)
    print(
        f"    s{s.step:2d}  {s.total_ms:5.0f} ms "
        f"(fa {s.first_action_ms:4.0f} | model {s.model_ms:4.0f} | exec {s.exec_ms:4.0f} | settle {s.settle_ms:3.0f} | enc {s.encode_ms:2.0f})  "
        f"[{short_m}/{s.view}/{s.upload_kb:.0f}KB]  {acts}",
        flush=True,
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brain", default="smart", choices=["smart", "hybrid", "terra", "luna"])
    ap.add_argument("--openai-key-file", default=None, help="File holding the OpenAI key (default: config / OPENAI_API_KEY)")
    ap.add_argument("--only", help="Comma-separated test IDs to run (e.g. 1,2,3,4)")
    ap.add_argument("--no-overlay", action="store_true")
    args = ap.parse_args()

    from .config import PoltermouseConfig, migrate_user_data

    migrate_user_data()
    key = Path(args.openai_key_file).read_text().strip() if args.openai_key_file else PoltermouseConfig.load().resolve_api_key()

    # Prepare clean scratch files
    budget_file = Path("/tmp/poltermouse_budget.txt")
    budget_file.write_text("")
    invoice_file = Path("/tmp/poltermouse_invoice.html")
    invoice_file.write_text(INVOICE_HTML)

    tests = [
        {
            "id": "1",
            "name": "Multi-app calc + save file",
            "task": (
                "Open gnome-calculator, compute 482 * 19 + 137, copy the exact result, "
                "then open gnome-text-editor with '/tmp/poltermouse_budget.txt', write "
                "'Total budget: $<result>' (replacing <result> with the exact number), "
                "and save the file using Ctrl+S. Then call done."
            ),
            "verify": lambda rep, eng: (
                "9295" in budget_file.read_text() or "9,295" in budget_file.read_text(),
                f"file={budget_file.read_text().strip()!r}",
            ),
        },
        {
            "id": "2",
            "name": "Chrome Wikipedia search & read",
            "task": (
                "Open https://en.wikipedia.org in a new browser window, search for 'Alan Turing', "
                "open the Alan Turing article, scroll down once, and finish by telling me the year "
                "Alan Turing was born in your done summary."
            ),
            "verify": lambda rep, eng: (
                "1912" in rep.summary,
                f"summary={rep.summary[:100]!r}",
            ),
        },
        {
            "id": "3",
            "name": "Workspace tiling + Skydive annotate",
            "task": (
                "Open gnome-calculator and tile it to the left half of the screen. "
                "Then open a new gnome-text-editor window and tile it to the right half. "
                "Finally, focus Calculator again and use annotate() to highlight the '=' button "
                "with the label 'Equals', then call done."
            ),
            "verify": lambda rep, eng: (
                any("annotate(" in a for s in rep.steps for a in s.actions)
                and any(("tile_window(left)" in a or "[tiled left]" in a) for s in rep.steps for a in s.actions)
                and any(("tile_window(right)" in a or "[tiled right]" in a) for s in rep.steps for a in s.actions),
                f"annotated={any('annotate(' in a for s in rep.steps for a in s.actions)}",
            ),
        },
        {
            "id": "4",
            "name": "Interactive Chrome invoice form",
            "task": (
                "Open file:///tmp/poltermouse_invoice.html in a new browser window. "
                "Fill in Client Name as 'Acme Labs', change Priority to 'Urgent', "
                "set Quantity to '4', set Unit Price to '250', check 'Include Express Shipping', "
                "and click 'Calculate & Submit Invoice'. Read the submitted Invoice ID and Total "
                "and include both in your done summary."
            ),
            "verify": lambda rep, eng: (
                ("INV-4821" in rep.summary and ("1,050" in rep.summary or "1050" in rep.summary)),
                f"summary={rep.summary[:120]!r}",
            ),
        },
    ]

    wanted = set(args.only.split(",")) if args.only else {t["id"] for t in tests}
    engine = SkydiveEngine(
        key=key,
        brain=args.brain,
        use_overlay=not args.no_overlay,
        use_safety=False,
        confirm_risky=False,
        on_step=print_step,
    )

    # Pre-warm WS just like a live running Skydive daemon
    warm_ms = engine.warmup()
    print(f"WebSocket pre-warmed in {warm_ms:.0f} ms", flush=True)

    # Save user's clipboard to restore afterwards
    orig_clip = engine.clip.get()
    results = []
    try:
        for t in tests:
            if t["id"] not in wanted:
                continue
            print(f"\n=== TEST {t['id']}: {t['name']} ===", flush=True)
            print(f"  Prompt: {t['task']}", flush=True)
            rep = engine.run_task(t["task"], max_steps=14)
            ok, detail = t["verify"](rep, engine)
            step_ms = [s.total_ms for s in rep.steps if s.settle_ms > 0] or [s.total_ms for s in rep.steps]
            fa_ms = [s.first_action_ms for s in rep.steps]
            rec = {
                "id": t["id"],
                "name": t["name"],
                "passed": bool(ok and rep.completed),
                "completed": rep.completed,
                "verify_ok": bool(ok),
                "verify_detail": detail,
                "total_s": rep.total_s,
                "steps": len(rep.steps),
                "median_step_ms": round(statistics.median(step_ms)) if step_ms else 0,
                "median_fa_ms": round(statistics.median(fa_ms)) if fa_ms else 0,
                "in_tokens": rep.total_in_tokens,
                "out_tokens": rep.total_out_tokens,
                "summary": rep.summary,
            }
            results.append(rec)
            print(
                f"  => {'PASS' if rec['passed'] else 'FAIL'} | {rep.total_s:.2f}s ({len(rep.steps)} steps, "
                f"med step {rec['median_step_ms']} ms, med fa {rec['median_fa_ms']} ms) | {detail}",
                flush=True,
            )
            # Close newly launched windows between tests so each test starts clean!
            engine.wm.close_spawned()
            time.sleep(0.35)
    finally:
        engine.clip.set(orig_clip)
        engine.close(close_spawned=True)

    print("\n" + "=" * 92)
    print(f"{'ID':3s} {'Test':36s} {'Pass':5s} {'Total':6s} {'Steps':5s} {'MedStep':8s} {'MedFA':7s} {'Tokens':7s}")
    print("-" * 92)
    for r in results:
        print(
            f"{r['id']:3s} {r['name']:36s} {'PASS' if r['passed'] else 'FAIL':5s} "
            f"{r['total_s']:5.2f}s {r['steps']:5d} {r['median_step_ms']:6d}ms {r['median_fa_ms']:5d}ms {r['in_tokens']:7d}"
        )
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    path = out / f"real-tests-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(results, indent=2))
    print(f"\nsaved {path}")


if __name__ == "__main__":
    main()
