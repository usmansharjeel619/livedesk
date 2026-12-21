"""Speed test: how fast can a model see the screen, decide and act?

Opens a test window ("Arena") whose header names a word button to click; every
correct click shuffles the buttons, so the agent has to look again each step.
Actions are fenced to the Arena window and keyboard input is disabled.

Examples
  python -m poltermouse.bench --provider oracle                        # pipeline floor (XShm + XTest)
  python -m poltermouse.bench --provider luna --mode full              # gpt-6-luna WS Fast (<1s!)
  python -m poltermouse.bench --provider terra-fast --mode full        # gpt-6.1-terra WS Fast (<1s!)
  python -m poltermouse.bench --provider luna-computer --mode full     # gpt-6-luna built-in computer tool WS Fast
  python -m poltermouse.bench --provider fast-suite --mode full        # compare oracle, luna, terra-fast, luna-computer
  python -m poltermouse.bench --provider openai --mode full            # legacy HTTP SSE Terra baseline

Keys: OPENAI_API_KEY / ANTHROPIC_API_KEY, or --openai-key-file / --anthropic-key-file.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

from .executor import Executor
from .providers import (
    Claude,
    Observation,
    OpenAIFastWS,
    OpenAIRealtimeWS,
    OpenAITerra,
    Oracle,
)
from .screen import ScreenFeed, active_window_rect, compute_delta, encode_jpeg

ROOT = Path(__file__).resolve().parent.parent
TASK = ("A window titled 'Poltermouse Arena' is open. Its header says 'Click: <word>'. Click the "
        "button with that word. After each correct click the buttons shuffle and a new word "
        "appears; keep going until the header says 'ALL DONE', then call done. Only "
        "interact with the Arena window. Be as fast as possible.")


# --------------------------------------------------------------------------
class Arena:
    """Runs the test window as a subprocess and follows its progress events."""

    def __init__(self, rounds: int, seed: int):
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "poltermouse.arena", "--rounds", str(rounds), "--seed", str(seed)],
            cwd=ROOT, stdout=subprocess.PIPE, text=True)
        self.events: queue.Queue = queue.Queue()
        self.rect = None
        self.target = None          # screen-space (cx, cy) of the current target
        self.round_num = 0
        self.hits = self.misses = 0
        self.done = threading.Event()
        self.done_t = None
        self._ready = threading.Event()
        self._round_cv = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()
        if not self._ready.wait(10):
            raise RuntimeError("Arena window did not start")

    def _read(self):
        for line in self.proc.stdout:
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            e = ev["event"]
            with self._round_cv:
                if e == "ready":
                    self.rect = (ev["x"], ev["y"], ev["w"], ev["h"])
                elif e == "round":
                    self.round_num = ev["round"]
                    self.target = (ev["cx"], ev["cy"])
                    self._ready.set()
                    self._round_cv.notify_all()
                elif e == "hit":
                    self.hits += 1
                    self.target = None
                elif e == "miss":
                    self.misses += 1
                elif e in ("done", "closed"):
                    self.target = None
                    self.done_t = time.perf_counter()
                    self.done.set()
                    self._round_cv.notify_all()

    def wait_target(self, timeout: float = 0.5) -> tuple[int, int] | None:
        with self._round_cv:
            if self.target is None and not self.done.is_set():
                self._round_cv.wait(timeout)
            return None if self.done.is_set() else self.target

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()


# --------------------------------------------------------------------------
def active_window_title() -> str:
    try:
        return subprocess.run(["xdotool", "getactivewindow", "getwindowname"], capture_output=True,
                              text=True, timeout=0.5).stdout.strip()
    except Exception:
        return ""


class Observer:
    """Builds what the model sees after each step: full screen, active window, or delta."""

    def __init__(self, feed: ScreenFeed, mode: str, quality: int = 75, focus_window: bool = False,
                 window_width: int = 768):
        self.feed, self.mode, self.quality = feed, mode, quality
        self.focus_window, self.window_width = focus_window, window_width
        self.last_sent = None
        self.kinds = []

    def _window_obs(self) -> Observation | None:
        title, rect = active_window_rect()
        if not rect:
            return None
        patch, cscale = self.feed.crop_screen_rect(rect, max_width=self.window_width)
        ph, pw = patch.shape[:2]
        self.kinds.append("window")
        return Observation(
            "window",
            full_jpeg=encode_jpeg(patch, self.quality),
            note=f"Active window '{title}' ({pw}x{ph}).",
            img_size=(pw, ph),
            offset_screen=(rect[0], rect[1]),
            img_scale=cscale,
        )

    def full(self) -> Observation:
        if self.focus_window:
            wo = self._window_obs()
            if wo is not None:
                self.last_sent = self.feed.latest().small_bgra
                return wo
        f = self.feed.latest()
        self.last_sent = f.small_bgra
        self.kinds.append("full")
        return Observation("full", full_jpeg=encode_jpeg(f.small_bgra, self.quality))

    def next(self) -> Observation:
        if self.focus_window:
            wo = self._window_obs()
            if wo is not None:
                self.last_sent = self.feed.latest().small_bgra
                return wo
        if self.mode == "full" or self.last_sent is None:
            return self.full()
        f = self.feed.latest()
        d = compute_delta(self.last_sent, f.small_bgra)
        if d.kind == "keyframe":
            return self.full()
        title = active_window_title()
        self.last_sent = f.small_bgra
        self.kinds.append(d.kind)
        low_full = encode_jpeg(f.small_bgra, quality=65)
        if d.kind == "none":
            return Observation("none", full_jpeg=low_full, full_detail="original",
                               note=f"No visible change since your last view. Active window: '{title}'.")
        x0, y0, x1, y1 = d.box
        crop = self.feed.crop_full_res_live(d.box)
        zoom = crop.shape[1] / max(1, (x1 - x0))
        note = (f"Partial update: only the region x={x0}..{x1}, y={y0}..{y1} (full-screenshot "
                f"coordinates) changed; the image shows that region at {zoom:.1f}x zoom. Everything "
                f"else is unchanged. Active window: '{title}'.")
        note2 = (f"Partial update: only the region x={x0}..{x1}, y={y0}..{y1} changed since your "
                 f"last view. Active window: '{title}'.")
        return Observation("region", full_jpeg=low_full, full_detail="original",
                           crop_jpeg=encode_jpeg(crop, self.quality), note=note, note_no_crop=note2)


# --------------------------------------------------------------------------
def make_agent(name, args, execute, feed, arena):
    size = (feed.model_width, feed.model_h)
    if name == "oracle":
        def target():
            tgt = arena.wait_target(0.3)
            if tgt is None:
                return None
            return tgt[0] / feed.scale, tgt[1] / feed.scale
        return Oracle(execute, target)
    if name == "luna":
        return OpenAIFastWS(
            load_key(args.openai_key_file, "OPENAI_API_KEY"),
            model=args.luna_model,
            effort=args.effort,
            execute=execute,
            screen_size=size,
            feed_scale=feed.scale,
            service_tier=args.tier,
            protocol="fast_act",
            detail="high",
            escalate_model=args.openai_model if args.auto_escalate else None,
        )
    if name == "terra-fast":
        return OpenAIFastWS(
            load_key(args.openai_key_file, "OPENAI_API_KEY"),
            model=args.openai_model,
            effort=args.effort,
            execute=execute,
            screen_size=size,
            feed_scale=feed.scale,
            service_tier=args.tier,
            protocol="fast_act",
            detail="high",
        )
    if name == "luna-computer":
        return OpenAIFastWS(
            load_key(args.openai_key_file, "OPENAI_API_KEY"),
            model=args.luna_model,
            effort=args.effort,
            execute=execute,
            screen_size=size,
            feed_scale=feed.scale,
            service_tier=args.tier,
            protocol="computer",
        )
    if name == "terra-computer":
        return OpenAIFastWS(
            load_key(args.openai_key_file, "OPENAI_API_KEY"),
            model=args.openai_model,
            effort=args.effort,
            execute=execute,
            screen_size=size,
            feed_scale=feed.scale,
            service_tier=args.tier,
            protocol="computer",
        )
    if name == "realtime":
        return OpenAIRealtimeWS(
            load_key(args.openai_key_file, "OPENAI_API_KEY"),
            model=args.realtime_model,
            execute=execute,
            screen_size=size,
            feed_scale=feed.scale,
        )
    if name == "openai":
        return OpenAITerra(
            load_key(args.openai_key_file, "OPENAI_API_KEY"),
            args.openai_model,
            args.effort,
            execute,
            size,
            service_tier=args.tier if args.tier != "default" else None,
        )
    if name == "claude":
        def zoom(region):
            return encode_jpeg(feed.crop_full_res_live(tuple(int(v) for v in region)))

        def cursor():
            return execute.__self__.cursor_model()
        return Claude(load_key(args.anthropic_key_file, "ANTHROPIC_API_KEY"), args.claude_model,
                      execute, size, zoom, cursor)
    raise ValueError(name)


def load_key(path, env):
    if path:
        return Path(path).read_text().strip()
    k = os.environ.get(env)
    if not k:
        sys.exit(f"Missing {env} (or pass --{env.split('_')[0].lower()}-key-file)")
    return k


def run_one(provider: str, mode: str, args, feed: ScreenFeed) -> dict:
    print(f"\n=== {provider} / {mode} (width={feed.model_width}, tier={args.tier}, effort={args.effort}) ===", flush=True)
    arena = Arena(args.rounds, args.seed)
    ex = None
    agent = None
    try:
        time.sleep(0.35)
        if args.focus_window:
            # Ensure the test window is actually the focused X11 window before cropping to it.
            subprocess.run(["xdotool", "search", "--name", "Poltermouse Arena", "windowactivate"],
                           capture_output=True, timeout=1)
            time.sleep(0.1)
        feed.wait_settled(time.perf_counter() - 1, quiet_ms=100, timeout_s=1.5)
        ex = Executor(scale=feed.scale, fence=arena.rect, allow_keys=False)
        agent = make_agent(provider, args, ex.run, feed, arena)
        obs = Observer(feed, mode, quality=args.quality, focus_window=args.focus_window,
                       window_width=args.window_width)
        steps = []
        t0 = time.perf_counter()
        o = obs.full()
        tr = agent.start(TASK, o)
        for i in range(args.max_steps):
            rec = {"step": i, "obs": obs.kinds[-1], "actions": tr.n_actions,
                   "ttfb_ms": tr.ttfb_ms, "first_action_ms": tr.first_action_ms,
                   "request_ms": tr.request_ms, "exec_ms": tr.exec_ms, "upload_kb": tr.upload_kb,
                   "in_tok": tr.in_tokens, "cached_tok": tr.cached_tokens, "out_tok": tr.out_tokens,
                   "model": tr.model_used, "tier": tr.service_tier, "errors": tr.errors}
            if tr.done or arena.done.is_set():
                rec["settle_ms"] = rec["obs_ms"] = 0
                steps.append(rec)
                fa = f"{tr.first_action_ms:6.0f}" if tr.first_action_ms is not None else "     -"
                print(f"  step {i:2d}  DONE   first-action {fa} ms  request {tr.request_ms:5.0f} ms  "
                      f"exec {tr.exec_ms:4.1f} ms  tier={tr.service_tier or '-'}  hits {arena.hits}/{args.rounds}", flush=True)
                break
            since = tr.last_action_end or time.perf_counter()
            rec["settle_ms"] = feed.wait_settled(since, quiet_ms=args.quiet_ms)
            tb = time.perf_counter()
            o = obs.next()
            rec["obs_ms"] = (time.perf_counter() - tb) * 1000
            rec["next_obs"] = o.kind
            rec["next_obs_kb"] = round(len(o.full_jpeg or b"") / 1024, 1)
            steps.append(rec)
            fa = f"{tr.first_action_ms:6.0f}" if tr.first_action_ms is not None else "     -"
            tot_step = tr.request_ms + rec["settle_ms"] + rec["obs_ms"]
            print(f"  step {i:2d}  obs={rec['obs']:6s} total {tot_step:5.0f} ms "
                  f"(fa {fa} | req {tr.request_ms:5.0f} | exec {tr.exec_ms:4.1f} | settle {rec['settle_ms']:3.0f} | enc {rec['obs_ms']:2.0f})  "
                  f"up {tr.upload_kb:5.1f} KB  tier={tr.service_tier or '-'}  hits {arena.hits}/{args.rounds}", flush=True)
            if arena.done.is_set():
                break
            tr = agent.respond(o)
        arena.done.wait(1.0)
        total = ((arena.done_t or time.perf_counter()) - t0)
        return summarize(provider, mode, steps, arena, total, args.rounds)
    finally:
        if agent is not None:
            agent.close()
        if ex is not None:
            ex.close()
        arena.close()


def summarize(provider, mode, steps, arena, total_s, rounds) -> dict:
    def med(key):
        v = [s[key] for s in steps if s.get(key) is not None and s.get("actions")]
        return round(statistics.median(v)) if v else None
    act = [s for s in steps if s.get("actions")]
    per_step = [s["request_ms"] + s.get("settle_ms", 0) + s.get("obs_ms", 0) for s in act]
    return {
        "provider": provider, "mode": mode, "completed": arena.hits >= rounds,
        "hits": arena.hits, "misses": arena.misses, "rounds": rounds, "steps": len(steps),
        "total_s": round(total_s, 2),
        "per_round_s": round(total_s / max(1, arena.hits), 2),
        "median_step_ms": round(statistics.median(per_step)) if per_step else None,
        "median_first_action_ms": med("first_action_ms"),
        "median_request_ms": med("request_ms"),
        "median_exec_ms": round(statistics.median([s["exec_ms"] for s in act]), 1) if act else None,
        "median_settle_ms": med("settle_ms"),
        "median_upload_kb": round(statistics.median([s["upload_kb"] for s in steps]), 1),
        "total_in_tokens": sum(s["in_tok"] for s in steps),
        "total_cached_tokens": sum(s["cached_tok"] for s in steps),
        "total_out_tokens": sum(s["out_tok"] for s in steps),
        "steps_detail": steps,
    }


def print_table(results):
    cols = [("provider", 14), ("mode", 5), ("ok", 5), ("hits", 4), ("miss", 4),
            ("total_s", 7), ("s/click", 7), ("med_step", 8),
            ("med_fa", 6), ("exec", 5), ("settle", 6), ("up_kb", 6),
            ("in_tok", 7)]
    print("\n" + "  ".join(n.ljust(w) for n, w in cols))
    for r in results:
        row = {
            "provider": r.get("provider"), "mode": r.get("mode"),
            "ok": "YES" if r.get("completed") else "NO",
            "hits": r.get("hits"), "miss": r.get("misses"),
            "total_s": r.get("total_s"), "s/click": r.get("per_round_s"),
            "med_step": r.get("median_step_ms"), "med_fa": r.get("median_first_action_ms"),
            "exec": r.get("median_exec_ms"), "settle": r.get("median_settle_ms"),
            "up_kb": r.get("median_upload_kb"), "in_tok": r.get("total_in_tokens"),
        }
        print("  ".join(str(row.get(n)).ljust(w) for n, w in cols))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", default="luna",
                    choices=["oracle", "luna", "terra-fast", "luna-computer", "terra-computer",
                             "realtime", "openai", "claude", "fast-suite", "all"])
    ap.add_argument("--mode", default="full", choices=["full", "delta", "both"])
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--max-steps", type=int, default=25)
    ap.add_argument("--model-width", type=int, default=1024, help="screenshot width sent to the model")
    ap.add_argument("--quality", type=int, default=65, help="JPEG quality (50-90)")
    ap.add_argument("--quiet-ms", type=float, default=110.0, help="screen quiet ms to consider settled")
    ap.add_argument("--focus-window", action="store_true", help="Crop to active window for higher speed & sharpness")
    ap.add_argument("--window-width", type=int, default=768, help="Max width when --focus-window is set")
    ap.add_argument("--luna-model", default="gpt-6-luna")
    ap.add_argument("--openai-model", default="gpt-6.1-terra")
    ap.add_argument("--realtime-model", default="gpt-realtime-2.1-mini")
    ap.add_argument("--tier", default="fast", help="OpenAI service_tier: fast|priority|default")
    ap.add_argument("--effort", default="none", help="OpenAI reasoning effort: none|low|medium|...")
    ap.add_argument("--auto-escalate", action="store_true", default=True, help="Escalate Luna -> Terra on errors/stalls (default on)")
    ap.add_argument("--no-auto-escalate", action="store_false", dest="auto_escalate")
    ap.add_argument("--claude-model", default="claude-opus-5-5")
    ap.add_argument("--openai-key-file")
    ap.add_argument("--anthropic-key-file")
    args = ap.parse_args()

    if args.provider == "fast-suite":
        providers = ["oracle", "luna", "terra-fast", "luna-computer"]
    elif args.provider == "all":
        providers = ["luna", "terra-fast", "openai", "claude"]
    else:
        providers = [args.provider]
    modes = ["full", "delta"] if args.mode == "both" else [args.mode]

    feed = ScreenFeed(model_width=args.model_width).start()
    f0 = feed.latest()
    print(f"screen {feed.screen_w}x{feed.screen_h} -> model {feed.model_width}x{feed.model_h} "
          f"(backend={feed.backend}, grab+resize ~{f0.grab_ms:.1f} ms/frame)")
    results = []
    try:
        for p in providers:
            for m in modes:
                try:
                    results.append(run_one(p, m, args, feed))
                except Exception as e:
                    print(f"  !! {p}/{m} failed: {e}", flush=True)
                    results.append({"provider": p, "mode": m, "error": str(e)})
    finally:
        feed.stop()
    print_table([r for r in results if "error" not in r])
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    path = out / f"bench-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(results, indent=2))
    print(f"\nsaved {path}")


if __name__ == "__main__":
    main()
