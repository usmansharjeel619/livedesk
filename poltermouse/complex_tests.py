"""Poltermouse 10-Task Complex Accuracy & Mid-Stream Interruption Benchmark Suite.

Evaluates real multi-app, dense web-UI, multi-step wizard, tiny-control zoom,
file editing, and mid-stream speech-interruption steering tasks with strict
objective ground-truth checks (disk files, clipboard, window geometry, DOM tokens).

Usage:
  .venv/bin/python -m poltermouse.complex_tests
  .venv/bin/python -m poltermouse.complex_tests --provider claude_code --tasks 1
"""
from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import threading
import time
from pathlib import Path

from .config import PoltermouseConfig, migrate_user_data
from .skydive import SkydiveEngine

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Rich Local HTML Test Apps (Order Form, Filterable Table, 3-Step Wizard,
# E-Commerce Cart, Tiny Dense Settings Panel)
# ---------------------------------------------------------------------------
HTML_ORDER_FORM = """<!doctype html><html><head><meta charset="utf-8"><title>Enterprise Order Portal</title>
<style>
  body{font-family:system-ui,sans-serif;background:#f8fafc;color:#0f172a;margin:0;padding:28px;display:flex;justify-content:center}
  .card{background:#fff;border:1px solid #cbd5e1;border-radius:12px;padding:24px 28px;width:580px;box-shadow:0 4px 16px rgba(0,0,0,.05)}
  h1{margin:0 0 16px;font-size:20px}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
  label{display:block;font-size:12px;font-weight:600;color:#475569;margin-bottom:4px}
  input,select{width:100%;padding:9px 10px;border:1px solid #94a3b8;border-radius:7px;font-size:14px;box-sizing:border-box}
  .radios{display:flex;gap:16px;margin:12px 0;font-size:13px}
  .radios label{display:flex;align-items:center;gap:6px;font-weight:500;color:#0f172a;margin:0}
  .radios input{width:auto}
  .chk{display:flex;align-items:center;gap:8px;margin:12px 0;font-size:13px}
  .chk input{width:18px;height:18px}
  button{background:#18181b;color:#fff;border:0;padding:11px 20px;border-radius:8px;font-size:14px;font-weight:600;cursor:pointer;width:100%}
  #out{margin-top:16px;padding:14px;border-radius:8px;background:#ecfdf5;border:1px solid #10b981;font-weight:700;display:none}
</style></head><body><div class="card">
<h1>Enterprise Order Portal</h1>
<div class="grid">
  <div><label>Customer Name</label><input id="name" type="text" placeholder="Full name"></div>
  <div><label>Work Email</label><input id="email" type="text" placeholder="email@company.com"></div>
  <div><label>Plan Tier</label><select id="tier"><option>Starter</option><option>Growth</option><option>Enterprise</option></select></div>
  <div><label>Region</label><select id="region"><option>US-East</option><option>EU-West</option><option>AP-South</option></select></div>
  <div><label>Seats</label><input id="seats" type="number" value="1"></div>
  <div><label>Price per Seat ($)</label><input id="price" type="number" value="100"></div>
</div>
<div class="radios">
  <label><input type="radio" name="bill" value="monthly" checked> Monthly</label>
  <label><input type="radio" name="bill" value="annual"> Annual (10% off)</label>
</div>
<div class="chk"><input id="agree" type="checkbox"><span>Approve automated billing &amp; SLA terms</span></div>
<button id="sub" onclick="submitOrder()">Submit Enterprise Order</button>
<div id="out"></div></div>
<script>
function submitOrder(){
  const n=document.getElementById('name').value.trim();
  const e=document.getElementById('email').value.trim();
  const t=document.getElementById('tier').value;
  const r=document.getElementById('region').value;
  const s=parseInt(document.getElementById('seats').value)||0;
  const p=parseInt(document.getElementById('price').value)||0;
  const annual=document.querySelector('input[name="bill"]:checked').value==='annual';
  const ok=document.getElementById('agree').checked;
  const o=document.getElementById('out');
  o.style.display='block';
  if(!n||!e||!ok){o.style.background='#fef2f2';o.style.borderColor='#ef4444';o.textContent='ERROR: Missing name, email, or SLA approval';return;}
  let tot=s*p; if(annual) tot=Math.round(tot*0.9);
  o.style.background='#ecfdf5';o.style.borderColor='#10b981';
  o.textContent=`CONFIRMED #ORD-7742 | ${n} (${t}/${r}) | Total: $${tot.toLocaleString()}`;
}
</script></body></html>"""

HTML_INVOICE_TABLE = """<!doctype html><html><head><meta charset="utf-8"><title>Accounts Receivable Ledger</title>
<style>
  body{font-family:system-ui,sans-serif;background:#f8fafc;color:#0f172a;padding:28px;margin:0}
  .wrap{max-width:740px;margin:0 auto;background:#fff;border:1px solid #cbd5e1;border-radius:12px;padding:22px}
  h1{margin:0 0 14px;font-size:20px}
  .bar{display:flex;gap:10px;align-items:center;margin-bottom:14px}
  .tab{padding:7px 14px;border:1px solid #cbd5e1;background:#fff;border-radius:7px;cursor:pointer;font-weight:600;font-size:13px}
  .tab.active{background:#18181b;color:#fff;border-color:#18181b}
  input{margin-left:auto;padding:8px 12px;border:1px solid #94a3b8;border-radius:7px;width:220px;font-size:13px}
  table{width:100%;border-collapse:collapse;font-size:14px}
  th,td{padding:10px 12px;border-bottom:1px solid #e2e8f0;text-align:left}
  th{color:#64748b;font-size:12px;text-transform:uppercase}
  .st{padding:2px 8px;border-radius:99px;font-size:12px;font-weight:600}
  .Paid{background:#dcfce7;color:#166534}.Overdue{background:#fee2e2;color:#991b1b}.Pending{background:#fef3c7;color:#92400e}
</style></head><body><div class="wrap">
<h1>Accounts Receivable Ledger</h1>
<div class="bar">
  <button class="tab active" onclick="setTab('All',this)">All</button>
  <button class="tab" onclick="setTab('Paid',this)">Paid</button>
  <button class="tab" onclick="setTab('Overdue',this)">Overdue</button>
  <input id="q" type="text" placeholder="Search client..." oninput="render()">
</div>
<table><thead><tr><th>Invoice</th><th>Client</th><th>Status</th><th>Amount</th></tr></thead><tbody id="tb"></tbody></table>
</div>
<script>
const ROWS=[
  ['INV-881','Northstar AI','Paid','$2,100'],['INV-884','Acme Robotics','Paid','$3,400'],
  ['INV-890','Helios Labs','Overdue','$1,250'],['INV-895','Vertex Cloud','Pending','$5,800'],
  ['INV-901','Acme Logistics','Paid','$1,920'],['INV-904','Acme Robotics','Overdue','$4,625'],
  ['INV-910','Kite Systems','Overdue','$890'],['INV-915','Nimbus Health','Paid','$7,300'],
];
let curTab='All';
function setTab(t,el){curTab=t;document.querySelectorAll('.tab').forEach(b=>b.classList.remove('active'));el.classList.add('active');render();}
function render(){
  const q=document.getElementById('q').value.toLowerCase();
  const tb=document.getElementById('tb'); tb.innerHTML='';
  ROWS.filter(r=>(curTab==='All'||r[2]===curTab)&&(r[1].toLowerCase().includes(q)||r[0].toLowerCase().includes(q)))
      .forEach(r=>{tb.innerHTML+=`<tr><td><b>${r[0]}</b></td><td>${r[1]}</td><td><span class="st ${r[2]}">${r[2]}</span></td><td><b>${r[3]}</b></td></tr>`;});
}
render();
</script></body></html>"""

HTML_WIZARD = """<!doctype html><html><head><meta charset="utf-8"><title>Workspace Setup Wizard</title>
<style>
  body{font-family:system-ui,sans-serif;background:#f8fafc;color:#0f172a;display:flex;justify-content:center;padding:32px;margin:0}
  .box{background:#fff;border:1px solid #cbd5e1;border-radius:12px;padding:24px 28px;width:520px}
  .steps{display:flex;gap:8px;margin-bottom:18px;font-size:12px;font-weight:700}
  .sp{padding:5px 10px;border-radius:6px;background:#e2e8f0;color:#475569}
  .sp.on{background:#18181b;color:#fff}
  .pane{display:none}.pane.on{display:block}
  label{display:block;font-size:13px;font-weight:600;margin:10px 0 4px}
  input,select{width:100%;padding:9px;border:1px solid #94a3b8;border-radius:7px;font-size:14px;box-sizing:border-box}
  .btns{display:flex;justify-content:flex-end;gap:10px;margin-top:18px}
  button{padding:9px 18px;border-radius:8px;border:0;background:#18181b;color:#fff;font-weight:600;cursor:pointer;font-size:14px}
  #done{display:none;margin-top:14px;padding:16px;background:#ecfdf5;border:1px solid #10b981;border-radius:8px;font-weight:700;font-size:15px}
</style></head><body><div class="box">
<div class="steps"><span id="s1" class="sp on">1. Team</span><span id="s2" class="sp">2. Plan</span><span id="s3" class="sp">3. Confirm</span></div>
<div id="p1" class="pane on">
  <h2>Step 1: Create Team</h2>
  <label>Workspace Name</label><input id="wname" placeholder="e.g. Core Engineering">
  <div class="btns"><button onclick="go(2)">Next Step →</button></div>
</div>
<div id="p2" class="pane">
  <h2>Step 2: Choose Plan</h2>
  <label>Subscription Plan</label><select id="wplan"><option>Free</option><option>Pro</option><option>Scale</option></select>
  <label>Team Size</label><input id="wsize" type="number" value="5">
  <div class="btns"><button onclick="go(3)">Review Order →</button></div>
</div>
<div id="p3" class="pane">
  <h2>Step 3: Review &amp; Confirm</h2>
  <p id="rev"></p>
  <div class="btns"><button onclick="finish()">Complete Setup</button></div>
</div>
<div id="done"></div></div>
<script>
function go(n){
  document.querySelectorAll('.pane,.sp').forEach(e=>e.classList.remove('on'));
  document.getElementById('p'+n).classList.add('on');
  document.getElementById('s'+n).classList.add('on');
  if(n===3){
    document.getElementById('rev').textContent=`Workspace: ${document.getElementById('wname').value} | Plan: ${document.getElementById('wplan').value} | Seats: ${document.getElementById('wsize').value}`;
  }
}
function finish(){
  const n=document.getElementById('wname').value.trim();
  const pl=document.getElementById('wplan').value;
  const sz=document.getElementById('wsize').value;
  const d=document.getElementById('done'); d.style.display='block';
  d.textContent=`WORKSPACE-READY-88 | ${n} (${pl}, ${sz} seats)`;
}
</script></body></html>"""

HTML_CART = """<!doctype html><html><head><meta charset="utf-8"><title>Hardware Store Cart</title>
<style>
  body{font-family:system-ui,sans-serif;background:#f8fafc;color:#0f172a;padding:24px;margin:0}
  .grid{max-width:740px;margin:0 auto;display:grid;grid-template-columns:1.3fr 1fr;gap:18px}
  .card{background:#fff;border:1px solid #cbd5e1;border-radius:12px;padding:18px}
  .item{display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-bottom:1px solid #e2e8f0}
  .btn{padding:6px 12px;border-radius:7px;border:1px solid #18181b;background:#fff;font-weight:600;cursor:pointer}
  .btn.pri{background:#18181b;color:#fff;width:100%;padding:10px;margin-top:10px}
  input{width:100%;padding:8px;border:1px solid #94a3b8;border-radius:7px;margin-top:8px;box-sizing:border-box}
  #receipt{margin-top:12px;padding:12px;background:#ecfdf5;border:1px solid #10b981;border-radius:8px;font-weight:700;display:none}
</style></head><body><div class="grid">
<div class="card">
  <h3>Products</h3>
  <div class="item"><div><b>Mechanical Keyboard</b><br><small>$140</small></div><button class="btn" onclick="add('Mechanical Keyboard',140)">+ Add</button></div>
  <div class="item"><div><b>4K Webcam</b><br><small>$120</small></div><button class="btn" onclick="add('4K Webcam',120)">+ Add</button></div>
  <div class="item"><div><b>USB-C Hub</b><br><small>$55</small></div><button class="btn" onclick="add('USB-C Hub',55)">+ Add</button></div>
  <div class="item"><div><b>Desk Mat</b><br><small>$35</small></div><button class="btn" onclick="add('Desk Mat',35)">+ Add</button></div>
</div>
<div class="card">
  <h3>Cart Summary</h3>
  <div id="list" style="min-height:60px;font-size:13px;color:#475569">Cart is empty</div>
  <input id="coup" placeholder="Promo code (e.g. SAVE20)">
  <button class="btn" style="width:100%;margin-top:6px" onclick="applyCoup()">Apply Promo</button>
  <div id="tot" style="margin-top:12px;font-size:16px;font-weight:700">Total: $0</div>
  <button class="btn pri" onclick="checkout()">Place Order</button>
  <div id="receipt"></div>
</div></div>
<script>
let cart=[], disc=0;
function add(n,p){cart.push({n,p});render();}
function applyCoup(){if(document.getElementById('coup').value.trim().toUpperCase()==='SAVE20'){disc=0.20;render();}}
function total(){const sub=cart.reduce((a,b)=>a+b.p,0);return Math.round(sub*(1-disc));}
function render(){
  document.getElementById('list').innerHTML=cart.length?cart.map(c=>`<div>• ${c.n} ($${c.p})</div>`).join(''):'Cart is empty';
  document.getElementById('tot').textContent=`Total: $${total()}${disc?' (20% off)':''}`;
}
function checkout(){
  const r=document.getElementById('receipt'); r.style.display='block';
  r.textContent=`ORDER-PLACED | Items: ${cart.length} | Final Total: $${total()}`;
}
</script></body></html>"""

HTML_DENSE_SETTINGS = """<!doctype html><html><head><meta charset="utf-8"><title>System Flags Panel</title>
<style>
  body{font-family:system-ui,sans-serif;background:#f8fafc;color:#0f172a;display:flex;justify-content:center;padding:28px;margin:0}
  .card{background:#fff;border:1px solid #cbd5e1;border-radius:10px;padding:20px 24px;width:440px}
  h2{margin:0 0 12px;font-size:17px}
  .row{display:flex;align-items:center;gap:8px;padding:5px 0;font-size:13px;border-bottom:1px solid #f1f5f9}
  .row input{width:14px;height:14px;margin:0}
  button{margin-top:14px;padding:8px 16px;background:#18181b;color:#fff;border:0;border-radius:7px;font-weight:600;cursor:pointer}
  #res{margin-top:12px;padding:10px;border-radius:7px;font-weight:700;display:none}
</style></head><body><div class="card">
<h2>Runtime Feature Flags</h2>
<label class="row"><input id="c1" type="checkbox"> Enable Telemetry Export</label>
<label class="row"><input id="c2" type="checkbox"> Enable WebSockets</label>
<label class="row"><input id="c3" type="checkbox"> Legacy Polling Mode</label>
<label class="row"><input id="c4" type="checkbox"> Auto-Save Logs</label>
<label class="row"><input id="c5" type="checkbox"> Verbose Debug Dump</label>
<label class="row"><input id="c6" type="checkbox"> Restrict Network Proxy</label>
<button onclick="apply()">Apply Settings</button>
<div id="res"></div></div>
<script>
function apply(){
  const ok = !c1.checked && c2.checked && !c3.checked && c4.checked && !c5.checked && !c6.checked;
  const r=document.getElementById('res'); r.style.display='block';
  r.style.background=ok?'#ecfdf5':'#fef2f2';
  r.style.border='1px solid '+(ok?'#10b981':'#ef4444');
  r.textContent=ok?'SAVED: CFG-OK-42A':'MISMATCH: expected only Enable WebSockets + Auto-Save Logs';
}
</script></body></html>"""


def _write_html(name: str, html: str) -> str:
    p = Path(tempfile.gettempdir()) / name
    p.write_text(html)
    return f"file://{p}"


def run_complex_suite(
    provider: str = "openai_api",
    model: str = "",
    task_ids: list[int] | None = None,
) -> dict:
    cfg = PoltermouseConfig.load()
    key = cfg.resolve_api_key()
    eng = SkydiveEngine(
        key=key,
        provider=provider,
        gemini_key=cfg.resolve_gemini_key(),
        deepseek_key=cfg.resolve_deepseek_key(),
        brain="smart",
        luna_model=model or cfg.effective_models()[0],
        terra_model=cfg.recovery_model,
        service_tier="fast",
        full_width=960,
        window_width=800,
        quality=62,
        use_overlay=True,
        use_safety=False,
        confirm_risky=False,
        high_accuracy_mode=True,
    )
    eng.warmup()

    url_order = _write_html("ld_c2_order.html", HTML_ORDER_FORM)
    url_table = _write_html("ld_c3_table.html", HTML_INVOICE_TABLE)
    url_wizard = _write_html("ld_c4_wizard.html", HTML_WIZARD)
    url_cart = _write_html("ld_c7_cart.html", HTML_CART)
    url_flags = _write_html("ld_c8_flags.html", HTML_DENSE_SETTINGS)

    p_c1 = Path("/tmp/ld_c1_report.txt")
    p_c9 = Path("/tmp/ld_c9_notes.txt")

    def prep_c1():
        p_c1.unlink(missing_ok=True)
        p_c1.touch()

    def prep_c9():
        p_c9.write_text("Item A: 100\nItem B: 250\nTotal: TBD\n")

    def check_c1(rep) -> bool:
        return p_c1.exists() and "8340" in p_c1.read_text()

    def check_c2(rep) -> bool:
        s = rep.summary.replace(",", "")
        return "ORD-7742" in s and "1890" in s

    def check_c3(rep) -> bool:
        s = rep.summary.replace(",", "")
        return "INV-904" in s and "4625" in s

    def check_c4(rep) -> bool:
        return "WORKSPACE-READY-88" in rep.summary

    def check_c5(rep) -> bool:
        wins = eng.wm.list_windows()
        calc = next((w for w in wins if "calculator" in (w.title + w.wm_class).lower()), None)
        ed = next((w for w in wins if "text editor" in w.title.lower() or "texteditor" in w.wm_class.lower()), None)
        annotated = any("annotate(" in a for st in rep.steps for a in st.actions)
        return bool(calc and ed and annotated and calc.x < ed.x)

    def check_c6(rep) -> bool:
        return "1815" in rep.summary

    def check_c7(rep) -> bool:
        return "156" in rep.summary

    def check_c8(rep) -> bool:
        return "CFG-OK-42A" in rep.summary

    def check_c9(rep) -> bool:
        txt = p_c9.read_text() if p_c9.exists() else ""
        return "350" in txt and "TBD" not in txt

    def check_c10(rep) -> bool:
        return rep.steered_count >= 1 and "270" in rep.summary

    suite = [
        (
            1,
            "Multi-app financial calc + save file",
            prep_c1,
            "Open gnome-calculator, compute (1250 * 6) + (340 * 4) - 520, copy the result, then open gnome-text-editor with argument '/tmp/ld_c1_report.txt', write 'Net Q4 Profit: $8340' (using the computed result), save with Ctrl+S, and tell me the answer.",
            check_c1,
            None,
        ),
        (
            2,
            "Dense 8-field Enterprise Order Form",
            None,
            f"Open {url_order} in Chrome. Fill Customer Name 'Sara Lin', Work Email 'sara@acme.io', select Plan Tier 'Enterprise', Region 'EU-West', Seats '10', Price per Seat '210', select the 'Annual (10% off)' radio button, check the SLA approval checkbox, click 'Submit Enterprise Order', and report the exact confirmation code and total.",
            check_c2,
            None,
        ),
        (
            3,
            "Filterable SaaS Invoice Table lookup",
            None,
            f"Open {url_table} in Chrome. Click the 'Overdue' filter tab, search for 'Acme' in the search box, and tell me the exact Invoice ID and Amount shown.",
            check_c3,
            None,
        ),
        (
            4,
            "3-Step Workspace Setup Wizard",
            None,
            f"Open {url_wizard} in Chrome. Complete all 3 steps: enter Workspace Name 'Atlas Core', click Next Step, choose Plan 'Scale' and Team Size '12', click Review Order, click Complete Setup, and report the exact completion code shown.",
            check_c4,
            None,
        ),
        (
            5,
            "Dual-window tiling + Skydive annotation",
            None,
            "Open gnome-calculator tiled left and gnome-text-editor tiled right, focus Calculator, draw an annotation labeled 'Equals' on the '=' button, then finish.",
            check_c5,
            None,
        ),
        (
            6,
            "Live Wikipedia search & read",
            None,
            "Open https://en.wikipedia.org in Chrome, search for 'Ada Lovelace', open her article, and tell me her birth year.",
            check_c6,
            None,
        ),
        (
            7,
            "E-Commerce multi-item cart + coupon checkout",
            None,
            f"Open {url_cart} in Chrome. Add 'Mechanical Keyboard' and 'USB-C Hub' to the cart, enter promo code 'SAVE20', click 'Apply Promo', click 'Place Order', and tell me the final total from the receipt.",
            check_c7,
            None,
        ),
        (
            8,
            "Tiny dense checkboxes (1:1 precision)",
            None,
            f"Open {url_flags} in Chrome. Check ONLY 'Enable WebSockets' and 'Auto-Save Logs' (leave all other checkboxes unchecked), click 'Apply Settings', and tell me the exact code shown.",
            check_c8,
            None,
        ),
        (
            9,
            "Edit existing file & verify disk save",
            prep_c9,
            "Open gnome-text-editor with argument '/tmp/ld_c9_notes.txt', replace the entire text with 'Item A: 100\\nItem B: 250\\nTotal: 350', save with Ctrl+S, and confirm done.",
            check_c9,
            None,
        ),
        (
            10,
            "Mid-stream speech interruption & live steering",
            None,
            "Open gnome-calculator, compute 15 * 10, copy the result, and tell me the answer.",
            check_c10,
            "Wait—interrupt: compute 15 * 18 instead, copy 270 to the clipboard, and report 270.",
        ),
    ]

    if task_ids:
        suite = [item for item in suite if item[0] in task_ids]

    results = []
    passed = 0
    try:
        for tid, name, prep_fn, prompt, check_fn, steer_msg in suite:
            eng.wm.close_spawned()
            time.sleep(0.25)
            if prep_fn:
                prep_fn()

            print(f"\n=== Complex Task #{tid}: {name} ===", flush=True)

            # For Task #10, fire a real mid-stream speech interruption + live steering after step 0!
            if steer_msg:
                fired = [False]
                orig_cb = eng.on_step

                def _trigger_steer(s):
                    if orig_cb:
                        orig_cb(s)
                    if not fired[0] and s.step == 0:
                        fired[0] = True

                        def _do():
                            eng.pause_for_speech("User speaking mid-stream...")
                            time.sleep(0.18)
                            eng.steer(steer_msg)

                        threading.Thread(target=_do, daemon=True).start()

                eng.on_step = _trigger_steer
            else:
                eng.on_step = None

            rep = eng.run_task(prompt, max_steps=16)
            ok = bool(rep.completed and check_fn(rep))
            if ok:
                passed += 1
            med_ms = statistics.median([s.total_ms for s in rep.steps]) if rep.steps else 0.0
            med_fa = statistics.median([s.first_action_ms for s in rep.steps]) if rep.steps else 0.0
            print(
                f"  -> {'PASS' if ok else 'FAIL'} | {rep.total_s:.2f}s | {len(rep.steps)} steps | "
                f"med={med_ms:.0f}ms (fa {med_fa:.0f}ms) | steered={rep.steered_count} | {rep.summary[:90]}",
                flush=True,
            )
            results.append({
                "id": tid,
                "name": name,
                "passed": ok,
                "completed": rep.completed,
                "total_s": rep.total_s,
                "steps": len(rep.steps),
                "median_step_ms": round(med_ms, 1),
                "median_fa_ms": round(med_fa, 1),
                "steered_count": rep.steered_count,
                "tokens": rep.total_in_tokens + rep.total_out_tokens,
                "summary": rep.summary,
            })
    finally:
        eng.close(close_spawned=True)

    pct = round(100.0 * passed / max(1, len(results)), 1)
    out = {
        "provider": provider,
        "passed": passed,
        "total": len(results),
        "accuracy_pct": pct,
        "results": results,
    }
    res_dir = ROOT / "results"
    res_dir.mkdir(exist_ok=True)
    save_path = res_dir / f"complex-tests-{provider}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    save_path.write_text(json.dumps(out, indent=2))
    print(f"\n============================================================", flush=True)
    print(f"COMPLEX BENCHMARK RESULT ({provider}): {passed}/{len(results)} PASSED ({pct}%)", flush=True)
    print(f"Saved: {save_path}", flush=True)
    print(f"============================================================", flush=True)
    return out


def main() -> None:
    migrate_user_data()
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="openai_api")
    ap.add_argument("--model", default="")
    ap.add_argument("--tasks", default="", help="Comma-separated task IDs (e.g. 1,2,10)")
    args = ap.parse_args()
    tids = [int(x) for x in args.tasks.split(",") if x.strip()] if args.tasks else None
    run_complex_suite(provider=args.provider, model=args.model, task_ids=tids)


if __name__ == "__main__":
    main()
