"""Poltermouse CLI: run SkydiveEngine on real Linux desktop commands.

Usage:
  .venv/bin/python -m poltermouse.agent "Open Calculator, compute 482 * 19, and tell me the result"
  .venv/bin/python -m poltermouse.agent                      # interactive warm WebSocket REPL
  .venv/bin/python -m poltermouse.agent --brain terra "..."  # force GPT-6.1 Terra Fast every step
  .venv/bin/python -m poltermouse.agent --brain luna "..."   # force GPT-6 Luna Fast every step
"""
from __future__ import annotations

import argparse
import sys

from . import safety_policy
from .commands import plan_command
from .config import PROVIDER_IDS, PoltermouseConfig, migrate_user_data
from .skydive import SkydiveEngine, StepLog


def load_key(path: str | None) -> str:
    return PoltermouseConfig.load().resolve_api_key(path)


def print_step(s: StepLog, secrets: list[str] | None = None) -> None:
    short_m = s.model
    acts = " -> ".join(safety_policy.redact_secrets(a, secrets) for a in s.actions)
    print(
        f"  s{s.step:2d}  {s.total_ms:5.0f} ms "
        f"(fa {s.first_action_ms:4.0f} | model {s.model_ms:4.0f} | exec {s.exec_ms:4.0f} | settle {s.settle_ms:3.0f} | enc {s.encode_ms:2.0f})  "
        f"[{short_m}/{s.view}/{s.upload_kb:.0f}KB]  {acts}",
        flush=True,
    )


def main() -> None:
    migrate_user_data()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", nargs="?", help="Task to execute (omit for warm interactive session)")
    ap.add_argument("--provider", default="openai_api", choices=PROVIDER_IDS,
                    help="Backend: openai_api | codex_sub | claude_code | gemini_sub | gemini_api | deepseek_api")
    ap.add_argument("--model", default="", help="Override primary model for the chosen provider")
    ap.add_argument("--brain", default="smart", choices=["smart", "terra", "luna"],
                    help="Model routing: smart (sub-1s Luna + Terra crosshair recovery), terra, or luna")
    ap.add_argument("--tier", default="fast", help="OpenAI service_tier: fast|default")
    ap.add_argument("--full-width", type=int, default=960, help="Full-screen model image width")
    ap.add_argument("--window-width", type=int, default=800, help="Active-window crop max width")
    ap.add_argument("--quality", type=int, default=62, help="JPEG quality")
    ap.add_argument("--max-steps", type=int, default=20)
    ap.add_argument("--token-budget", type=int, help="Stop before another step after this many reported tokens (0 disables)")
    ap.add_argument("--no-accessibility", action="store_true", help="Skip read-only control lookup")
    ap.add_argument("--no-focus-window", action="store_true", help="Always send full desktop")
    ap.add_argument("--no-overlay", action="store_true", help="Disable click-through HUD & ripples")
    ap.add_argument("--no-safety", action="store_true", help="Disable mouse-move / double-Esc kill switch")
    ap.add_argument("--no-confirm", action="store_true", help="Skip confirmation prompt on risky actions")
    mode_grp = ap.add_mutually_exclusive_group()
    mode_grp.add_argument("--pure-mk", dest="pure_mk", action="store_true", default=None,
                          help="Force Pure Mouse & Keyboard mode (disable DOM/shell/shortcut tools)")
    mode_grp.add_argument("--allow-shortcuts", dest="pure_mk", action="store_false",
                          help="Allow shortcut/DOM/OCR tools alongside mouse & keyboard")
    ap.add_argument("--close-spawned", action="store_true", help="Close newly launched windows when exiting")
    ap.add_argument("--openai-key-file", help="Path to file containing OpenAI API key")
    args = ap.parse_args()

    cfg = PoltermouseConfig.load()
    key = load_key(args.openai_key_file)

    secrets = cfg.configured_secrets()
    if key and key not in secrets:
        secrets.append(key)
    pure_mk = cfg.pure_mouse_keyboard if args.pure_mk is None else args.pure_mk

    engine = SkydiveEngine(
        key=key,
        provider=args.provider,
        gemini_key=cfg.resolve_gemini_key(),
        deepseek_key=cfg.resolve_deepseek_key(),
        brain=args.brain,
        luna_model=args.model or cfg.primary_model,
        service_tier=args.tier,
        full_width=args.full_width,
        window_width=args.window_width,
        quality=args.quality,
        use_overlay=not args.no_overlay,
        use_safety=not args.no_safety,
        confirm_risky=not args.no_confirm,
        auto_focus_window=not args.no_focus_window,
        use_accessibility=cfg.use_accessibility and not args.no_accessibility,
        on_step=lambda s: print_step(s, secrets),
        token_budget=cfg.token_budget if args.token_budget is None else max(0, args.token_budget),
        pure_mouse_keyboard=pure_mk,
        enable_overlay_tools=cfg.enable_overlay_tools,
    )

    if not args.task or not plan_command(args.task):
        engine.warmup()
    print(
        f"Poltermouse Skydive ready: {engine.feed.screen_w}x{engine.feed.screen_h} ({engine.feed.backend}), "
        f"brain={args.brain}, tier={args.tier}, pure_mk={pure_mk}, auto_window={not args.no_focus_window}"
    )
    if engine.safety:
        print("Safety kill switch ON: move your mouse or press Esc twice to stop immediately.")

    try:
        if args.task:
            rep = engine.run_task(args.task, max_steps=args.max_steps)
            status = "DONE" if rep.completed else ("ABORTED" if rep.aborted else "INCOMPLETE")
            safe_summary = safety_policy.redact_secrets(rep.summary, secrets)
            print(
                f"\n[{status}] {rep.total_s:.2f}s | {len(rep.steps)} steps | "
                f"{rep.total_in_tokens} in / {rep.total_out_tokens} out tok\n  Summary: {safe_summary}"
            )
        else:
            print("Interactive mode (WebSocket stays warm). Type a command or 'quit'.")
            while True:
                engine.reset_safety()
                try:
                    cmd = input("\nskydive> ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if not cmd or cmd.lower() in ("quit", "exit"):
                    break
                rep = engine.run_task(cmd, max_steps=args.max_steps)
                status = "DONE" if rep.completed else ("ABORTED" if rep.aborted else "INCOMPLETE")
                safe_summary = safety_policy.redact_secrets(rep.summary, secrets)
                print(f"[{status}] {rep.total_s:.2f}s ({len(rep.steps)} steps) — {safe_summary}")
    except RuntimeError as error:
        sys.exit(safety_policy.redact_secrets(str(error), secrets))
    finally:
        engine.close(close_spawned=args.close_spawned)


if __name__ == "__main__":
    main()
