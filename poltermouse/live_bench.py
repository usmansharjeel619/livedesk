"""Opt-in, billable WebRTC benchmark. Only generated frames, no mic, speakers or desktop input."""
from __future__ import annotations

import argparse
import json
import queue
import statistics
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from .config import PoltermouseConfig, migrate_user_data
from .skydive import SkydiveEngine
from .voice import GPTLiveSession


class Cards:
    screen_w, screen_h = 1920, 1080

    def __init__(self):
        self.pixels = np.full((1080, 1920, 4), 255, np.uint8)

    def show(self, text: str):
        self.pixels.fill(255)
        cv2.putText(self.pixels, text, (810, 552), cv2.FONT_HERSHEY_SIMPLEX,
                    0.74, (10, 10, 10, 255), 1, cv2.LINE_AA)

    def grab_now(self, **kwargs):
        pass

    def crop_screen_rect(self, rect, max_width):
        x, y, w, h = rect
        return self.pixels[y:y+h, x:x+w].copy(), 1.0


def run(backend_model="gpt-6.1-terra"):
    key = PoltermouseConfig.load().resolve_api_key()
    if not key:
        raise RuntimeError("An OpenAI API key is required.")
    # Do not initialize any native input, capture or clipboard backends.
    engine = object.__new__(SkydiveEngine)
    engine.feed = cards = Cards()
    engine.key = key
    engine.provider, engine.service_tier = "openai_api", "fast"
    engine.terra_model = "gpt-6.1-terra"
    engine.luna_model = "gpt-6-luna"
    engine._ws_lock = threading.Lock()
    engine._ws = None
    engine._previous_region = None
    engine._last_region_answer = None
    engine._cancel_flag = False
    engine.safety = None
    engine._pause_event = threading.Event()
    engine._pause_event.set()
    engine._steer_queue = queue.Queue()
    messages = queue.Queue()
    reads = []
    completed = []

    def read(name, args):
        if name != "read_screen" or len(reads) >= 6:
            return "No other tools available. Stop."
        start = time.perf_counter()
        # Hold the read region fixed so only the reader changes between versions.
        box = dict(x=400, y=450, x2=600, y2=550)
        if hasattr(engine, "live_region"):
            result = engine.live_region(question="Read the exact text.", **box)
        else:
            result = engine.read_screen(question="Read the exact text.", **box)
        reads.append(round((time.perf_counter() - start) * 1000, 1))
        return result

    class Session(GPTLiveSession):
        def _build_live_session_cfg(self, **kwargs):
            cfg = super()._build_live_session_cfg(**kwargs)
            backend = cfg["delegation"]["responses"]
            backend["tools"] = [tool for tool in backend["tools"] if tool["name"] == "read_screen"]
            backend["instructions"] = (
                "For each new card call read_screen exactly once, then output just its text. "
                "The tool returns the current center crop or the text on it."
            )
            return cfg

        def _handle_server_event(self, d, conn_gen):
            inner = d.get("event") or {}
            if inner.get("type") == "response.output_item.done":
                item = inner.get("item", {})
                if item.get("type") == "message":
                    messages.put("".join(c.get("text", "") for c in item.get("content", [])))
            if inner.get("type") == "response.completed":
                completed.append(inner["response"]["usage"]["total_tokens"])
            super()._handle_server_event(d, conn_gen)

    session = Session(key, backend_model=backend_model, enable_mic=False, enable_speaker=False,
                      get_screen_frame=lambda: cv2.resize(cards.pixels, (1024, 576)),
                      on_direct_tool=read, on_error=lambda msg: print("Session error", msg[:150]))
    results = []
    try:
        if not session.start() or not session.video_active:
            raise RuntimeError("WebRTC video connection required")
        for index, label in enumerate(("Delta 517", "Total $4,625", "INV-904", "Order AC-78", "April 24")):
            cards.show(label)
            time.sleep(0.45)
            start = time.perf_counter()
            session.send_text(f"Card {index+1}. Read the center region with read_screen and repeat its exact text.")
            reply = messages.get(timeout=15)
            results.append({"correct": label == reply.strip(), "ms": round((time.perf_counter()-start)*1000)})
            if len(reads) >= 6:
                break
        time.sleep(0.3)
    finally:
        session.stop()
        if engine._ws:
            engine._ws.close()
    return {"cards": results, "tool_ms": reads, "median_tool_ms": statistics.median(reads) if reads else None,
            "median_reply_ms": statistics.median(x["ms"] for x in results), "backend_tokens": sum(completed),
            "backend_responses": len(completed)}


if __name__ == "__main__":
    migrate_user_data()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--use-api", action="store_true", required=True, help="Allow paid GPT-Live requests")
    parser.add_argument("--backend", default="gpt-6.1-terra")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = json.dumps(run(args.backend), indent=2)
    print(report)
    if args.out:
        args.out.write_text(report + "\n")
