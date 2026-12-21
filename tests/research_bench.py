"""Time one research request end to end: real engine, real provider, real Chrome.

Everything runs on a throwaway X display with its own Chrome profile and local stand-in
pages for Docs, a search page and three sources. It never opens a Google account and
never touches the display or browser in use. Each run spends provider usage.

    Xvfb must be installed, or pass its path:  --xvfb /path/to/Xvfb
    python -m tests.research_bench --isolated-display --provider codex_sub --model gpt-6-luna --runs 3
    python -m tests.research_bench --isolated-display --provider claude_code --model sonnet --runs 3
"""
import argparse
import html
import http.server
import json
import os
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

REQUEST = ("Open the Google Word document then open the new tab and search AI news and research on "
           "ExampleLab's upcoming model. And write the report in the document.")
FACTS = ("plum", "2027", "12 languages", "examplelab")
_CSS = ("<style>body{font:16px Arial,sans-serif;margin:0;color:#202124}a{color:#1a0dab}"
        ".bar{background:#f1f3f4;padding:10px 18px;border-bottom:1px solid #dadce0}"
        ".r{margin:22px 60px;max-width:820px}.r h3{margin:0 0 4px;font-size:21px;font-weight:400}"
        ".u{color:#4d5156;font-size:13px}</style>")
_PAGES = {
    "/search": ("{q} - Google Search",
                "<div class=bar><b>Google</b> &nbsp; <input size=60 value=\"{q}\"></div>"
                "<div class=r><div class=u>https://examplelab.test › press</div><h3><a href=/press>ExampleLab announces "
                "its next model, Plum — official press release</a></h3>16 Dec 2026 — ExampleLab today announced Plum, "
                "its upcoming AI model, with a preview planned for February 2027.</div>"
                "<div class=r><div class=u>https://technews.test › ai</div><h3><a href=/news>What we know about "
                "ExampleLab's Plum so far</a></h3>18 Dec 2026 — Reporting on pricing rumours and benchmark claims.</div>"
                "<div class=r><div class=u>https://forum.test › threads</div><h3><a href=/forum>Plum leak megathread "
                "(unverified)</a></h3>Anonymous posts speculate about release dates.</div>"),
    "/press": ("ExampleLab announces Plum - Press release",
               "<div class=bar>ExampleLab newsroom · examplelab.test/press</div><div class=r><h1>ExampleLab announces "
               "Plum</h1><p class=u>Official press release · 16 December 2026</p><p>ExampleLab today announced "
               "<b>Plum</b>, its upcoming AI model. A limited preview is planned for <b>February 2027</b>.</p>"
               "<p>At preview, Plum will support <b>12 languages</b> and a 400,000-token context window. The company "
               "said a general release date has <b>not been decided</b>.</p><p>ExampleLab's head of research said "
               "internal tests showed fewer factual errors than the current model, and that independent evaluations "
               "will be published before general release.</p><p>End of release.</p></div>"),
    "/news": ("What we know about ExampleLab's Plum - TechNews",
              "<div class=bar>TechNews · technews.test/ai</div><div class=r><h1>What we know about ExampleLab's Plum "
              "so far</h1><p class=u>18 December 2026 · analysis</p><p>Two people familiar with the plans said pricing "
              "may match the current model, but ExampleLab has not confirmed this.</p></div>"),
    "/forum": ("Plum leak megathread - Forum", "<div class=r><h1>Plum leak megathread (unverified)</h1></div>"),
    "/document/": ("Google Docs",
                   "<div class=bar><b>Docs</b> &nbsp; <input size=50 placeholder=Search></div><div class=r>"
                   "<p>Start a new document</p><a href=/document/d/new/edit style=\"display:inline-block;width:150px;"
                   "height:190px;border:1px solid #dadce0;text-align:center;line-height:190px;font-size:60px;"
                   "text-decoration:none;color:#ea4335\">+</a><p>Blank document</p><p class=u>Recent documents</p>"
                   "<p>Budget notes · opened 12 Dec</p></div>"),
    "/document/d/new/edit": ("Untitled document - Google Docs",
                             "<div class=bar><b>Untitled document</b> &nbsp; File &nbsp; Edit &nbsp; View &nbsp; Insert "
                             "&nbsp; Format &nbsp; Tools &nbsp; Help</div><div id=doc contenteditable=true style=\""
                             "margin:20px auto;width:820px;min-height:620px;padding:60px 70px;border:1px solid #dadce0;"
                             "outline:none;white-space:pre-wrap;font-size:15px\"></div><script>const d=document."
                             "getElementById('doc');d.focus();let t;d.addEventListener('input',()=>{clearTimeout(t);"
                             "t=setTimeout(()=>fetch('/saved',{method:'POST',body:d.innerText}),120)});</script>"),
}


def serve(saved):
    class Pages(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            page = _PAGES.get(url.path)
            if not page:
                self.send_response(404)
                self.end_headers()
                return
            query = html.escape(urllib.parse.parse_qs(url.query).get("q", [""])[0])
            body = (f"<!doctype html><meta charset=utf-8><title>{page[0]}</title>{_CSS}{page[1]}"
                    .replace("{q}", query).encode())
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            saved["text"] = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", "replace")
            self.send_response(204)
            self.end_headers()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--isolated-display", action="store_true", required=True)
    parser.add_argument("--display", default=":77")
    parser.add_argument("--xvfb", default="Xvfb")
    parser.add_argument("--provider", default="codex_sub")
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--max-steps", type=int, default=14)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    chrome = shutil.which("google-chrome")
    if args.display == os.environ.get("DISPLAY") or not chrome or not shutil.which(args.xvfb):
        raise SystemExit("Needs google-chrome, Xvfb and a display number that is not in use.")

    work = Path(tempfile.mkdtemp(prefix="poltermouse-research-"))
    profile = work / "profile"
    (work / "bin").mkdir()
    # The engine starts "google-chrome <url>". This wrapper keeps every launch in the throwaway profile.
    wrapper = work / "bin" / "google-chrome"
    wrapper.write_text(f"#!/bin/sh\nexec {chrome} --user-data-dir={profile} --no-first-run --no-default-browser-check "
                       "--password-store=basic --disable-sync --window-size=1500,860 --window-position=40,20 \"$@\"\n")
    wrapper.chmod(0o755)
    os.environ.update(DISPLAY=args.display, PATH=f"{work / 'bin'}:{os.environ['PATH']}")
    os.environ.pop("XAUTHORITY", None)
    saved = {"text": ""}
    base = serve(saved)
    started = []

    def start(cmd):
        started.append(subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    def close_browser():
        subprocess.run(["pkill", "-f", "--", f"--user-data-dir={profile}"], check=False)

    runs = []
    try:
        start([args.xvfb, args.display, "-screen", "0", "1600x900x24", "-nolisten", "tcp", "-ac"])
        for _ in range(50):
            if subprocess.run(["xdpyinfo"], capture_output=True).returncode == 0:
                break
            time.sleep(0.1)
        else:
            raise SystemExit("The test display did not start.")
        if shutil.which("xfwm4"):
            start(["xfwm4", "--compositor=off"])
            time.sleep(0.8)

        import poltermouse.skydive as sky
        from poltermouse.commands import DocumentSearch
        plan_real = sky.document_search

        def plan_local(text):
            plan = plan_real(text)
            if plan is None:
                return None
            doc = "/document/d/new/edit" if plan.document_url.endswith("create") else "/document/"
            return DocumentSearch(base + doc, f"{base}/search?{urllib.parse.urlparse(plan.search_url).query}")

        sky.document_search = plan_local
        for number in range(args.runs):
            start(["google-chrome", "about:blank"])
            engine = sky.SkydiveEngine(
                provider=args.provider, luna_model=args.model, terra_model=args.model, reasoning_effort="none",
                full_width=960, window_width=800, quality=60, use_overlay=False, confirm_cb=lambda _: True,
                use_dom_bridge=False, use_macros=False, pure_mouse_keyboard=False, replace_system_cursor=False,
            )
            try:
                for _ in range(100):
                    if any("chrome" in (w.wm_class + w.title).lower() for w in engine.wm.list_windows()):
                        break
                    time.sleep(0.1)
                engine.warmup()   # as the app does at start
                time.sleep(4.0)   # then the user types or speaks
                saved["text"] = ""
                began = time.perf_counter()
                report = engine.run_task(REQUEST, max_steps=args.max_steps)
                wall = time.perf_counter() - began
                time.sleep(0.4)
                text = saved["text"].strip().lower()
                rounds = [s for s in report.steps if s.model != "local"]
                row = {
                    "completed": report.completed, "seconds": round(wall, 2),
                    "model_seconds": round(sum(s.model_ms for s in rounds) / 1000, 2),
                    "model_rounds": len(rounds), "first_round_ms": round(rounds[0].first_action_ms) if rounds else None,
                    "round_ms": [round(s.model_ms) for s in rounds], "input_tokens": report.total_in_tokens,
                    "report_chars": len(text), "facts_found": [f for f in FACTS if f in text],
                    "actions": [" ; ".join(a.split("(")[0] for a in s.actions) for s in report.steps],
                }
                runs.append(row)
                print(json.dumps(row), flush=True)
            finally:
                engine.close()
                close_browser()
                time.sleep(1.0)
    finally:
        close_browser()
        for proc in reversed(started):
            proc.terminate()
        shutil.rmtree(work, ignore_errors=True)
    good = [r for r in runs if r["completed"] and len(r["facts_found"]) == len(FACTS)]
    summary = {"provider": args.provider, "model": args.model, "runs": len(runs), "correct_reports": len(good),
               "median_seconds": round(statistics.median(r["seconds"] for r in runs), 2) if runs else None,
               "median_round_ms": round(statistics.median(ms for r in runs for ms in r["round_ms"])) if runs else None}
    print(summary)
    if args.out:
        args.out.write_text(json.dumps({**summary, "request": REQUEST, "details": runs}, indent=2) + "\n")


if __name__ == "__main__":
    main()
