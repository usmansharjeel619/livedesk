"""OpenAI Skydive 16x16 Blue-Square Reaction & Clicks/Min Benchmark.

Replicates the exact benchmark shown on https://openai.com/index/meet-skydive/:
  - 16x16 dark grid on black background; one bright blue square lights up at random.
  - Clicking the blue square immediately moves it to a new random cell (<1 ms canvas update).
  - Measures true wall-clock Clicks/min and Avg. reaction (ms) over a timed run.

OpenAI published reference numbers (from meet-skydive):
  - ChatGPT Computer Use (old):  13.0 clicks/min  |  4,355 ms avg reaction
  - Skydive (Default):          209   clicks/min  |    274 ms avg reaction
  - Skydive (Fastest):          326   clicks/min  |    173 ms avg reaction

Usage:
  .venv/bin/python -m poltermouse.grid_bench --provider suite --seconds 20
  .venv/bin/python -m poltermouse.grid_bench --provider luna --seconds 20
  .venv/bin/python -m poltermouse.grid_bench --provider terra --seconds 20
  .venv/bin/python -m poltermouse.grid_bench --provider oracle --seconds 10
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

from .config import PoltermouseConfig, migrate_user_data
from .platform import create_executor
from .screen import ScreenFeed, data_url, draw_click_marker, encode_jpeg

ROOT = Path(__file__).resolve().parent.parent

GRID_N = 16
CELL_PX = 32
GRID_PX = GRID_N * CELL_PX  # 512x512 exact canvas

OPENAI_REF = [
    ("ChatGPT Computer Use (OpenAI ref)", 13.0, 4355),
    ("Skydive Default (OpenAI ref)", 209.0, 274),
    ("Skydive Fastest (OpenAI ref)", 326.0, 173),
]


# --------------------------------------------------------------------------
# 16x16 Blue-Square Grid Window (subprocess)
# --------------------------------------------------------------------------
def _run_grid_window(seconds: int, seed: int, title: str) -> None:
    import tkinter as tk

    rng = random.Random(seed)
    root = tk.Tk()
    root.title(title)
    root.configure(bg="#000000")
    root.attributes("-topmost", True)
    win_w, win_h = GRID_PX + 48, GRID_PX + 150
    root.geometry(f"{win_w}x{win_h}+360+180")
    root.resizable(False, False)

    hdr = tk.Label(root, text=title, fg="#f8fafc", bg="#000000",
                   font=("DejaVu Sans", 15, "bold"))
    hdr.pack(pady=(12, 8))

    canvas = tk.Canvas(root, width=GRID_PX, height=GRID_PX, bg="#0b1220",
                       highlightthickness=1, highlightbackground="#334155")
    canvas.pack()

    # Draw 16x16 gridlines
    for i in range(GRID_N + 1):
        p = i * CELL_PX
        canvas.create_line(p, 0, p, GRID_PX, fill="#28354a", width=1)
        canvas.create_line(0, p, GRID_PX, p, fill="#28354a", width=1)

    target_rect = canvas.create_rectangle(0, 0, 0, 0, fill="#4f86f7", outline="#6fa0ff", width=1)

    # Bottom HUD (matching OpenAI Skydive layout)
    hud = tk.Frame(root, bg="#000000")
    hud.pack(fill="x", padx=24, pady=(12, 10))

    ring_c = tk.Canvas(hud, width=58, height=58, bg="#000000", highlightthickness=0)
    ring_c.pack(side="left", padx=(10, 24))
    ring_c.create_oval(4, 4, 54, 54, outline="#334155", width=4)
    ring_arc = ring_c.create_arc(4, 4, 54, 54, start=90, extent=-359.9, style="arc", outline="#f8fafc", width=4)
    ring_txt = ring_c.create_text(29, 29, text=f"{seconds}s", fill="#f8fafc", font=("DejaVu Sans", 12, "bold"))

    cpm_frame = tk.Frame(hud, bg="#000000")
    cpm_frame.pack(side="left", expand=True)
    tk.Label(cpm_frame, text="Clicks / min", fg="#94a3b8", bg="#000000", font=("DejaVu Sans", 10)).pack()
    cpm_lbl = tk.Label(cpm_frame, text="0.0", fg="#f8fafc", bg="#000000", font=("DejaVu Sans", 18, "bold"))
    cpm_lbl.pack()

    rt_frame = tk.Frame(hud, bg="#000000")
    rt_frame.pack(side="left", expand=True)
    tk.Label(rt_frame, text="Avg. reaction", fg="#94a3b8", bg="#000000", font=("DejaVu Sans", 10)).pack()
    rt_lbl = tk.Label(rt_frame, text="— ms", fg="#f8fafc", bg="#000000", font=("DejaVu Sans", 18, "bold"))
    rt_lbl.pack()

    state = {
        "col": 0, "row": 0, "hits": 0, "misses": 0,
        "reactions": [], "spawn_t": 0.0, "start_t": None, "done": False,
    }

    def emit(**ev):
        ev["t"] = time.perf_counter()
        print(json.dumps(ev), flush=True)

    def spawn_next():
        old = (state["col"], state["row"])
        while True:
            c, r = rng.randrange(GRID_N), rng.randrange(GRID_N)
            if (c, r) != old:
                break
        state["col"], state["row"] = c, r
        x0, y0 = c * CELL_PX + 1, r * CELL_PX + 1
        canvas.coords(target_rect, x0, y0, x0 + CELL_PX - 2, y0 + CELL_PX - 2)
        canvas.update_idletasks()
        state["spawn_t"] = time.perf_counter()
        cx = canvas.winfo_rootx() + c * CELL_PX + CELL_PX // 2
        cy = canvas.winfo_rooty() + r * CELL_PX + CELL_PX // 2
        emit(event="target", col=c, row=r, cx=cx, cy=cy, spawn_t=state["spawn_t"])

    def on_click(event):
        if state["done"]:
            return
        now = time.perf_counter()
        if state["start_t"] is None:
            state["start_t"] = now
        col = event.x // CELL_PX
        row = event.y // CELL_PX
        if col == state["col"] and row == state["row"]:
            rt_ms = (now - state["spawn_t"]) * 1000.0
            state["hits"] += 1
            state["reactions"].append(rt_ms)
            elapsed = max(0.05, now - state["start_t"])
            cpm = state["hits"] / elapsed * 60.0
            avg_rt = sum(state["reactions"]) / len(state["reactions"])
            cpm_lbl.config(text=f"{cpm:.1f}")
            rt_lbl.config(text=f"{avg_rt:.0f} ms")
            emit(event="hit", hits=state["hits"], rt_ms=round(rt_ms, 1), cpm=round(cpm, 1))
            spawn_next()
        else:
            state["misses"] += 1
            emit(event="miss", col=col, row=row, target=[state["col"], state["row"]])

    canvas.bind("<Button-1>", on_click)

    def tick():
        if state["done"]:
            return
        if state["start_t"] is not None:
            elapsed = time.perf_counter() - state["start_t"]
            rem = max(0.0, seconds - elapsed)
            ring_c.itemconfig(ring_txt, text=f"{int(math.ceil(rem))}s")
            frac = rem / max(1, seconds)
            ring_c.itemconfig(ring_arc, extent=-max(0.1, frac * 359.9))
            if elapsed >= seconds:
                state["done"] = True
                cpm = state["hits"] / seconds * 60.0
                avg_rt = (sum(state["reactions"]) / len(state["reactions"])) if state["reactions"] else 0.0
                med_rt = statistics.median(state["reactions"]) if state["reactions"] else 0.0
                emit(
                    event="done", hits=state["hits"], misses=state["misses"],
                    seconds=seconds, cpm=round(cpm, 1),
                    avg_rt_ms=round(avg_rt, 1), med_rt_ms=round(med_rt, 1),
                )
                root.after(250, root.destroy)
                return
        root.after(50, tick)

    def ready():
        root.update_idletasks()
        emit(
            event="ready",
            gx=canvas.winfo_rootx(), gy=canvas.winfo_rooty(),
            gw=GRID_PX, gh=GRID_PX,
        )
        spawn_next()
        tick()

    root.after(250, ready)
    root.protocol("WM_DELETE_WINDOW", lambda: (emit(event="closed"), root.destroy()))
    root.mainloop()


# --------------------------------------------------------------------------
# Benchmark Controller & Pure-Vision Fast WS Runner
# --------------------------------------------------------------------------
class GridWindow:
    def __init__(self, seconds: int, seed: int, title: str):
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "poltermouse.grid_bench", "--window-only",
             "--seconds", str(seconds), "--seed", str(seed), "--title", title],
            cwd=ROOT, stdout=subprocess.PIPE, text=True,
        )
        self.rect: tuple[int, int, int, int] | None = None  # canvas screen (gx, gy, gw, gh)
        self.target: tuple[int, int] | None = None
        self.target_seq = 0
        self.hits = 0
        self.misses = 0
        self.reactions: list[float] = []
        self.final: dict | None = None
        self.done = threading.Event()
        self._ready = threading.Event()
        self._cv = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()
        if not self._ready.wait(10):
            raise RuntimeError("Grid benchmark window did not start")

    def _read(self):
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            e = ev.get("event")
            with self._cv:
                if e == "ready":
                    self.rect = (ev["gx"], ev["gy"], ev["gw"], ev["gh"])
                elif e == "target":
                    self.target = (ev["cx"], ev["cy"])
                    self.target_seq += 1
                    self._ready.set()
                    self._cv.notify_all()
                elif e == "hit":
                    self.hits = ev["hits"]
                    self.reactions.append(ev["rt_ms"])
                elif e == "miss":
                    self.misses += 1
                elif e in ("done", "closed"):
                    self.final = ev
                    self.done.set()
                    self._cv.notify_all()

    def wait_next_target(self, prev_seq: int, timeout: float = 0.2) -> bool:
        with self._cv:
            if self.target_seq == prev_seq and not self.done.is_set():
                self._cv.wait(timeout)
            return self.target_seq != prev_seq

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(2)
            except subprocess.TimeoutExpired:
                self.proc.kill()


GRID_CLICK_TOOL = [{
    "type": "function",
    "name": "click",
    "description": "Click exact center of the bright blue square in image pixels (0..{sz}).",
    "strict": True,
    "parameters": {
        "type": "object",
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
        "required": ["x", "y"],
        "additionalProperties": False,
    },
}]


def run_grid_test(
    provider: str,
    model: str,
    seconds: int,
    seed: int,
    api_key: str,
    img_size: int = 512,
    tier: str = "fast",
    on_progress=None,
) -> dict:
    """Run OpenAI's 16x16 Blue-Square Grid Test for `seconds` and return real metrics."""
    label = f"Poltermouse ({model})" if provider != "oracle" else "Poltermouse Local Floor (XShm+XTest)"
    feed = ScreenFeed(model_width=1024, fps=40.0).start()
    gw = GridWindow(seconds=seconds, seed=seed, title=label)
    ex = None
    ws = None
    try:
        time.sleep(0.2)
        assert gw.rect is not None
        gx, gy, gwidth, gheight = gw.rect
        ex = create_executor(scale=1.0, fence=(gx, gy, gwidth, gheight), allow_keys=False)

        if provider == "oracle":
            t_start = time.perf_counter()
            while not gw.done.is_set() and (time.perf_counter() - t_start) < seconds + 1.5:
                seq = gw.target_seq
                tgt = gw.target
                if tgt:
                    ex.run({"type": "click", "x": tgt[0], "y": tgt[1], "button": "left"})
                    gw.wait_next_target(seq, timeout=0.15)
                    # Wait 1 frame so XShm sees the real screen repaint too!
                    time.sleep(0.012)
        else:
            from websocket import create_connection
            ws = create_connection(
                "wss://api.openai.com/v1/responses",
                header=[f"Authorization: Bearer {api_key}"],
                timeout=25,
            )
            # Pre-warm WS
            ws.send(json.dumps({
                "type": "response.create", "model": model, "generate": False, "store": False,
                "input": [{"role": "user", "content": [{"type": "input_text", "text": "go"}]}],
            }))
            while True:
                ev = json.loads(ws.recv())
                if ev.get("type") in ("response.completed", "response.failed", "error"):
                    break

            tools = json.loads(json.dumps(GRID_CLICK_TOOL).replace("{sz}", str(img_size)))
            instr = (
                f"16x16 dark grid ({img_size}x{img_size} px). One bright blue square is lit. "
                f"Call click(x, y) on the exact center of the bright blue square immediately."
            )
            t_wall = time.perf_counter()
            step = 0
            api_ms_list = []
            tot_in = 0
            last_miss_xy: tuple[int, int] | None = None
            while not gw.done.is_set() and (time.perf_counter() - t_wall) < seconds + 3.0:
                patch, cscale = feed.crop_screen_rect((gx, gy, gwidth, gheight), max_width=img_size)
                if last_miss_xy is not None:
                    patch = draw_click_marker(patch, last_miss_xy)
                jpg = encode_jpeg(patch, quality=55)
                prompt_txt = (
                    "Previous click missed (red crosshair). Shift onto the exact center of the bright blue square."
                    if last_miss_xy is not None
                    else "Click the exact center of the bright blue square."
                )
                req = {
                    "type": "response.create",
                    "model": model,
                    "instructions": instr,
                    "input": [{
                        "role": "user",
                        "content": [
                            {"type": "input_text", "text": prompt_txt},
                            {"type": "input_image", "image_url": data_url(jpg), "detail": "high"},
                        ],
                    }],
                    "tools": tools,
                    "tool_choice": "required",
                    "reasoning": {"effort": "none"},
                    "store": False,
                    "max_output_tokens": 48,
                    "prompt_cache_key": f"grid16-{model}-{img_size}",
                }
                if tier and tier != "default":
                    req["service_tier"] = tier

                t0 = time.perf_counter()
                ws.send(json.dumps(req))
                clicked = False
                clicked_img_xy = None
                seq_before = gw.target_seq
                while True:
                    d = json.loads(ws.recv())
                    typ = d.get("type")
                    if typ == "response.output_item.done":
                        it = d["item"]
                        if it.get("type") == "function_call" and it.get("name") == "click":
                            args = json.loads(it.get("arguments") or "{}")
                            clicked_img_xy = (int(args["x"]), int(args["y"]))
                            sx = gx + round(args["x"] * cscale)
                            sy = gy + round(args["y"] * cscale)
                            sx = max(gx + 1, min(gx + gwidth - 2, sx))
                            sy = max(gy + 1, min(gy + gheight - 2, sy))
                            api_ms_list.append((time.perf_counter() - t0) * 1000)
                            ex.run({"type": "click", "x": sx, "y": sy, "button": "left"})
                            clicked = True
                    elif typ == "response.completed":
                        tot_in += (d["response"].get("usage") or {}).get("input_tokens", 0)
                        break
                    elif typ in ("response.failed", "error"):
                        raise RuntimeError(f"WS error: {json.dumps(d)[:300]}")

                step += 1
                if clicked:
                    hit_ok = gw.wait_next_target(seq_before, timeout=0.05)
                    if hit_ok:
                        last_miss_xy = None
                        time.sleep(0.025)
                    else:
                        last_miss_xy = clicked_img_xy
                if on_progress and gw.reactions:
                    on_progress(step, gw.hits, gw.misses, gw.reactions[-1])

        gw.done.wait(2.0)
        rx = gw.reactions
        # Exclude the very first cold-start target wait before the timer began if desired,
        # or report BOTH exact grid-measured avg_rt_ms (after click 1) and overall!
        steady_rx = rx[1:] if len(rx) > 1 else rx
        avg_rt = round(sum(steady_rx) / len(steady_rx), 1) if steady_rx else 0.0
        med_rt = round(statistics.median(steady_rx), 1) if steady_rx else 0.0
        cpm = round((gw.final or {}).get("cpm", gw.hits / max(1, seconds) * 60.0), 1)
        acc = round(100.0 * gw.hits / max(1, gw.hits + gw.misses), 1)
        return {
            "label": label,
            "provider": provider,
            "model": model,
            "seconds": seconds,
            "hits": gw.hits,
            "misses": gw.misses,
            "accuracy_pct": acc,
            "clicks_per_min": cpm,
            "avg_reaction_ms": avg_rt,
            "median_reaction_ms": med_rt,
            "min_reaction_ms": round(min(steady_rx), 1) if steady_rx else 0.0,
            "reactions_ms": [round(v, 1) for v in rx],
        }
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        if ex is not None:
            ex.close()
        gw.close()
        feed.stop()


def main() -> None:
    migrate_user_data()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--window-only", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--title", default="Poltermouse Skydive Grid")
    ap.add_argument("--provider", default="luna", choices=["oracle", "luna", "terra", "suite"])
    ap.add_argument("--model", help="Override model ID (e.g. gpt-6-luna, gpt-6.1-terra)")
    ap.add_argument("--seconds", type=int, default=20)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--img-size", type=int, default=512)
    ap.add_argument("--tier", default="fast")
    ap.add_argument("--openai-key-file")
    args = ap.parse_args()

    if args.window_only:
        _run_grid_window(args.seconds, args.seed, args.title)
        return

    cfg = PoltermouseConfig.load()
    key = cfg.resolve_api_key(args.openai_key_file)

    runs = (
        [("oracle", "local"), ("luna", "gpt-6-luna"), ("terra", "gpt-6.1-terra")]
        if args.provider == "suite"
        else [(args.provider, args.model or ("gpt-6-luna" if args.provider == "luna" else "gpt-6.1-terra" if args.provider == "terra" else "local"))]
    )

    results = []
    for prov, mod in runs:
        print(f"\n=== Skydive 16x16 Grid Test: {prov} ({mod}) for {args.seconds}s ===", flush=True)
        res = run_grid_test(
            prov, mod, args.seconds, args.seed, key, img_size=args.img_size, tier=args.tier,
            on_progress=lambda st, h, m, rt: print(f"  click #{st:3d}  hits={h:3d}  miss={m:2d}  rt={rt:5.0f} ms", flush=True) if st % 5 == 0 or st <= 3 else None,
        )
        results.append(res)
        print(
            f"  => {res['clicks_per_min']} clicks/min | avg reaction {res['avg_reaction_ms']} ms "
            f"(med {res['median_reaction_ms']} ms, min {res['min_reaction_ms']} ms) | "
            f"hits={res['hits']} misses={res['misses']} ({res['accuracy_pct']}% acc)",
            flush=True,
        )

    print("\n" + "=" * 86)
    print(f"{'System':38s} {'Clicks/min':12s} {'Avg React':12s} {'Accuracy':10s}")
    print("-" * 86)
    for name, cpm, rt in OPENAI_REF:
        print(f"{name:38s} {cpm:10.1f}   {rt:8.0f} ms   {'(ref)':10s}")
    print("-" * 86)
    for r in results:
        print(f"{r['label']:38s} {r['clicks_per_min']:10.1f}   {r['avg_reaction_ms']:8.0f} ms   {r['accuracy_pct']:6.1f}%")

    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    path = out / f"grid-bench-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(results, indent=2))
    print(f"\nsaved {path}")


if __name__ == "__main__":
    main()
