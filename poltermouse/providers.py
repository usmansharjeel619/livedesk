"""Model "brains": each one streams its reply and runs every action the moment it
arrives, instead of waiting for the whole reply.

  OpenAIFastWS     - Persistent WebSocket (wss://api.openai.com/v1/responses) +
                     OpenAI Fast mode (service_tier="fast"). Supports:
                       * protocol="fast_act": ultra-compact flat tools (`click`, `type`,
                         `key`, `scroll`, `drag`, `done`) with parallel tool calls +
                         sliding-window vision (~0.5 s/step on gpt-6-luna, ~0.75 s/step
                         on gpt-6.1-terra), plus optional auto-escalation Luna -> Terra.
                       * protocol="computer": OpenAI built-in `computer` tool over WS.
  OpenAIRealtimeWS - Persistent WebSocket (wss://api.openai.com/v1/realtime) using
                     gpt-realtime-2.1-mini / gpt-realtime-2.1 with input_image + tools.
  OpenAITerra      - Legacy HTTP SSE Responses API (`computer` tool) for baseline comparison.
  Claude           - Anthropic Messages API, `computer_toolset_20260801`.
  Oracle           - No model; clicks the right answer instantly (measures pipeline floor).
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from typing import Callable

import httpx

from .screen import data_url

SYSTEM_PROMPT = """You operate a Linux desktop through screenshots and mouse/keyboard actions.
Speed matters most: act immediately, keep commentary to a minimum, and batch several
actions in one turn when you are confident. After your actions you automatically get an
updated view of the screen, so do not ask for screenshots unless you really need one.
Always give coordinates in full-screenshot coordinates ({w}x{h})."""

FAST_ACT_SYSTEM = """Real-time desktop operator. Image size: {w}x{h} pixels (x: 0..{w}, y: 0..{h}).
Call the exact action tool(s) immediately with zero commentary.
You may emit multiple tool calls in one turn to batch click+type+key.
Click the exact center of the target button/control. Never wait; updated screenshots arrive automatically.
Call done() only when the task is completely finished."""

# Ultra-compact strict tools: ~10 output tokens for click(x, y) -> saves 200-500 ms per step!
FAST_ACT_TOOLS = [
    {
        "type": "function",
        "name": "click",
        "description": "Left-click at pixel (x, y).",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
            "required": ["x", "y"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "dclick",
        "description": "Double-click at pixel (x, y).",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
            "required": ["x", "y"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "rclick",
        "description": "Right-click at pixel (x, y).",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
            "required": ["x", "y"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "type",
        "description": "Type text into the focused field.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "key",
        "description": "Press a key or shortcut (e.g. Return, Escape, ctrl+l, alt+Tab).",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"keys": {"type": "string"}},
            "required": ["keys"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "scroll",
        "description": "Scroll at (x, y) by dy wheel ticks (+down, -up).",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}, "dy": {"type": "integer"}},
            "required": ["x", "y", "dy"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "drag",
        "description": "Drag from (x0, y0) to (x1, y1).",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "x0": {"type": "integer"}, "y0": {"type": "integer"},
                "x1": {"type": "integer"}, "y1": {"type": "integer"},
            },
            "required": ["x0", "y0", "x1", "y1"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "done",
        "description": "Call when the task is completely finished.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    },
]

# Non-strict version for Realtime API compatibility
REALTIME_TOOLS = [{k: v for k, v in t.items() if k != "strict"} for t in FAST_ACT_TOOLS]


@dataclass
class Observation:
    kind: str                       # "full" | "region" | "none" | "window"
    full_jpeg: bytes | None = None  # image sent to model
    full_detail: str = "original"   # OpenAI image detail for built-in computer tool
    crop_jpeg: bytes | None = None
    note: str = ""
    note_no_crop: str = ""
    # Optional coordinate transform from image space -> screen-model space (for window focus)
    img_size: tuple[int, int] | None = None
    offset_screen: tuple[int, int] = (0, 0)
    img_scale: float | None = None  # screen pixels per image pixel


@dataclass
class TurnResult:
    done: bool = False
    text: str = ""
    n_actions: int = 0
    errors: list = field(default_factory=list)
    ttfb_ms: float | None = None
    first_action_ms: float | None = None
    request_ms: float = 0.0
    exec_ms: float = 0.0
    last_action_end: float = 0.0
    upload_kb: float = 0.0
    in_tokens: int = 0
    cached_tokens: int = 0
    out_tokens: int = 0
    model_used: str = ""
    service_tier: str = ""


ExecuteFn = Callable[[dict], str]     # raises ActionRejected / UserAbort


def _sse(resp: httpx.Response):
    event, data = None, []
    for line in resp.iter_lines():
        if line == "":
            if data:
                payload = "\n".join(data)
                if payload != "[DONE]":
                    yield event, json.loads(payload)
            event, data = None, []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())


def _norm_openai_computer(a: dict) -> dict:
    t = a.get("type")
    if t == "click":
        btn = {"wheel": "middle"}.get(a.get("button", "left"), a.get("button", "left"))
        return {"type": "click", "x": a["x"], "y": a["y"], "button": btn}
    if t == "double_click":
        return {"type": "double_click", "x": a["x"], "y": a["y"]}
    if t == "move":
        return {"type": "move", "x": a["x"], "y": a["y"]}
    if t == "drag":
        return {"type": "drag", "path": [(p["x"], p["y"]) for p in a["path"]]}
    if t == "scroll":
        sy, sx = a.get("scroll_y", 0) or 0, a.get("scroll_x", 0) or 0
        clicks = lambda v: 0 if not v else (1 if v > 0 else -1) * max(1, round(abs(v) / 100))
        return {"type": "scroll", "x": a.get("x"), "y": a.get("y"), "dy": clicks(sy), "dx": clicks(sx)}
    if t == "keypress":
        return {"type": "key", "keys": a.get("keys", [])}
    if t == "type":
        return {"type": "type", "text": a.get("text", "")}
    if t == "wait":
        return {"type": "wait", "seconds": (a.get("ms") or 1000) / 1000}
    if t == "screenshot":
        return {"type": "screenshot"}
    return {"type": t or "unknown"}


def _norm_flat_tool(name: str, args: dict) -> dict:
    if name == "click":
        return {"type": "click", "x": args["x"], "y": args["y"], "button": "left"}
    if name == "dclick":
        return {"type": "double_click", "x": args["x"], "y": args["y"]}
    if name == "rclick":
        return {"type": "right_click", "x": args["x"], "y": args["y"]}
    if name == "type":
        return {"type": "type", "text": args["text"]}
    if name == "key":
        return {"type": "key", "keys": args["keys"]}
    if name == "scroll":
        return {"type": "scroll", "x": args["x"], "y": args["y"], "dy": args["dy"], "dx": 0}
    if name == "drag":
        return {"type": "drag", "path": [(args["x0"], args["y0"]), (args["x1"], args["y1"])]}
    if name == "done":
        return {"type": "done"}
    return {"type": name}


def _remap_action(a: dict, obs: Observation, feed_scale: float) -> dict:
    """If obs is a cropped window image, convert image coords -> full-model coords."""
    if obs.img_scale is None:
        return a
    ox, oy = obs.offset_screen
    a = dict(a)
    if "x" in a and a["x"] is not None:
        a["x"] = (ox + a["x"] * obs.img_scale) / feed_scale
    if "y" in a and a["y"] is not None:
        a["y"] = (oy + a["y"] * obs.img_scale) / feed_scale
    if "path" in a and a["path"]:
        a["path"] = [((ox + px * obs.img_scale) / feed_scale, (oy + py * obs.img_scale) / feed_scale)
                     for px, py in a["path"]]
    return a


class _Base:
    def __init__(self, execute: ExecuteFn, screen_size: tuple[int, int]):
        self.execute = execute
        self.w, self.h = screen_size
        self.client = httpx.Client(timeout=httpx.Timeout(120, connect=10))
        self.system = SYSTEM_PROMPT.format(w=self.w, h=self.h)

    def close(self) -> None:
        self.client.close()

    def _run_action(self, a: dict, tr: TurnResult, t_req: float) -> tuple[bool, str]:
        from .executor import ActionRejected, UserAbort
        if tr.first_action_ms is None:
            tr.first_action_ms = (time.perf_counter() - t_req) * 1000
        t0 = time.perf_counter()
        try:
            note = self.execute(a)
            ok = True
        except UserAbort:
            raise
        except ActionRejected as e:
            ok, note = False, str(e)
            tr.errors.append(note)
        except Exception as e:
            ok, note = False, f"action failed: {e}"
            tr.errors.append(note)
        tr.exec_ms += (time.perf_counter() - t0) * 1000
        tr.last_action_end = time.perf_counter()
        tr.n_actions += 1
        return ok, note


# ==========================================================================
# OpenAI Persistent WebSocket + Fast Mode (Sub-second engine!)
# ==========================================================================
class OpenAIFastWS(_Base):
    """Sub-second computer-use brain over wss://api.openai.com/v1/responses.

    - Persistent WebSocket (zero HTTP/TLS + zero SSE tail overhead)
    - OpenAI Fast mode (`service_tier="fast"`)
    - `reasoning.effort = "none"`
    - `protocol="fast_act"`: ultra-compact flat tools (~10 out tokens -> ~0.5 s Luna / ~0.75 s Terra!)
      with automatic escalation from `gpt-6-luna` -> `gpt-6.1-terra` when stuck or repeating clicks.
    - `protocol="computer"`: OpenAI built-in `computer` tool over WebSocket.
    """

    WS_URL = "wss://api.openai.com/v1/responses"

    def __init__(
        self,
        key: str,
        model: str,
        effort: str,
        execute: ExecuteFn,
        screen_size: tuple[int, int],
        feed_scale: float = 1.0,
        service_tier: str = "fast",
        protocol: str = "fast_act",
        detail: str = "high",
        escalate_model: str | None = None,
    ):
        super().__init__(execute, screen_size)
        self.key = key
        self.model = model
        self.effort = effort
        self.feed_scale = feed_scale
        self.service_tier = service_tier
        self.protocol = protocol
        self.detail = detail
        self.escalate_model = escalate_model
        self.task = ""
        self.history: list[str] = []
        self._last_click_xy: tuple[float, float] | None = None
        self._repeat_click_streak = 0
        self._no_change_streak = 0
        self._last_had_error = False
        self._escalate_next = False
        self._ws = None
        self.prev_id: str | None = None
        self.pending: list[tuple[str, list]] = []
        self.rejections: list[str] = []
        self._connect()

    def _connect(self) -> None:
        from websocket import create_connection
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
        self._ws = create_connection(
            self.WS_URL,
            header=[f"Authorization: Bearer {self.key}"],
            timeout=30,
        )

    def close(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None
        super().close()

    def _pick_model(self) -> str:
        if self.escalate_model and (
            self._escalate_next or self._last_had_error
            or self._no_change_streak >= 1 or self._repeat_click_streak >= 1
        ):
            self._escalate_next = False
            return self.escalate_model
        return self.model

    def _send_and_stream(self, req: dict, obs: Observation) -> TurnResult:
        payload = json.dumps(req)
        for attempt in range(2):
            tr = TurnResult(upload_kb=len(payload.encode()) / 1024, model_used=req["model"])
            self.pending, self.rejections = [], []
            done_requested = False

            t_req = time.perf_counter()
            try:
                self._ws.send(payload)
            except Exception:
                self._connect()
                t_req = time.perf_counter()
                self._ws.send(payload)

            retryable_error = False
            while True:
                raw = self._ws.recv()
                if tr.ttfb_ms is None:
                    tr.ttfb_ms = (time.perf_counter() - t_req) * 1000
                d = json.loads(raw)
                typ = d.get("type")

                if typ == "response.created":
                    if self.protocol == "computer":
                        self.prev_id = d["response"]["id"]

                elif typ == "response.output_item.done":
                    item = d["item"]
                    itype = item.get("type")
                    if itype == "function_call":
                        name = item.get("name", "")
                        args = json.loads(item.get("arguments") or "{}")
                        norm = _norm_flat_tool(name, args)
                        if norm["type"] == "done":
                            done_requested = True
                            if tr.first_action_ms is None:
                                tr.first_action_ms = (time.perf_counter() - t_req) * 1000
                            continue
                        # Detect repeated click at nearly the same spot (triggers auto-escalation!)
                        if norm["type"] == "click":
                            xy = (float(norm["x"]), float(norm["y"]))
                            if self._last_click_xy and math.hypot(xy[0] - self._last_click_xy[0], xy[1] - self._last_click_xy[1]) < 18:
                                self._repeat_click_streak += 1
                            else:
                                self._repeat_click_streak = 0
                            self._last_click_xy = xy
                        mapped = _remap_action(norm, obs, self.feed_scale)
                        ok, note = self._run_action(mapped, tr, t_req)
                        desc = f"{name}({','.join(f'{k}={v}' for k, v in args.items())})"
                        if not ok:
                            self.rejections.append(note)
                            self.history.append(f"{desc}->REFUSED:{note}")
                        else:
                            self.history.append(desc)
                    elif itype == "computer_call":
                        actions = item.get("actions") or ([item["action"]] if item.get("action") else [])
                        for a in actions:
                            mapped = _remap_action(_norm_openai_computer(a), obs, self.feed_scale)
                            ok, note = self._run_action(mapped, tr, t_req)
                            if not ok:
                                self.rejections.append(note)
                        self.pending.append((item["call_id"], item.get("pending_safety_checks", [])))
                    elif itype == "message":
                        for c in item.get("content", []):
                            if c.get("type") == "output_text":
                                tr.text += c.get("text", "")

                elif typ == "response.completed":
                    r = d["response"]
                    if self.protocol == "computer":
                        self.prev_id = r["id"]
                    tr.service_tier = r.get("service_tier") or ""
                    u = r.get("usage") or {}
                    tr.in_tokens = u.get("input_tokens", 0)
                    tr.cached_tokens = (u.get("input_tokens_details") or {}).get("cached_tokens", 0)
                    tr.out_tokens = u.get("output_tokens", 0)
                    break

                elif typ in ("response.failed", "error", "response.incomplete"):
                    code = (d.get("error") or {}).get("code")
                    if attempt == 0 and code == "server_error" and tr.n_actions == 0:
                        self._connect()
                        retryable_error = True
                        break
                    raise RuntimeError(f"OpenAI WS error: {json.dumps(d)[:800]}")

            if retryable_error:
                continue

            tr.request_ms = (time.perf_counter() - t_req) * 1000
            if self.protocol == "fast_act":
                tr.done = done_requested or (tr.n_actions == 0 and not self.rejections)
                self._last_had_error = bool(self.rejections)
            else:
                tr.done = not self.pending
            return tr

        raise RuntimeError("OpenAI WS failed after retry")

    def _turn_fast_act(self, obs: Observation) -> TurnResult:
        model = self._pick_model()
        if obs.kind == "none":
            self._no_change_streak += 1
        else:
            self._no_change_streak = 0

        iw, ih = obs.img_size or (self.w, self.h)
        lines = [f"Task: {self.task}"]
        if self.history:
            lines.append("Last: " + "; ".join(self.history[-5:]))
        if obs.note_no_crop or obs.note:
            lines.append(obs.note_no_crop or obs.note)

        content: list[dict] = [
            {"type": "input_text", "text": "\n".join(lines)},
            {"type": "input_image", "image_url": data_url(obs.full_jpeg), "detail": self.detail},
        ]
        req = {
            "type": "response.create",
            "model": model,
            "instructions": FAST_ACT_SYSTEM.format(w=iw, h=ih),
            "input": [{"role": "user", "content": content}],
            "tools": FAST_ACT_TOOLS,
            "tool_choice": "required",
            "parallel_tool_calls": True,
            "reasoning": {"effort": self.effort},
            "store": False,
            "prompt_cache_key": f"poltermouse-flat-{model}-{iw}x{ih}",
        }
        if self.service_tier and self.service_tier != "default":
            req["service_tier"] = self.service_tier
        return self._send_and_stream(req, obs)

    def start(self, task: str, obs: Observation) -> TurnResult:
        self.task = task
        self.history = []
        self._last_click_xy = None
        self._repeat_click_streak = 0
        self._no_change_streak = 0
        self._last_had_error = False
        self._escalate_next = False
        if self.protocol == "fast_act":
            return self._turn_fast_act(obs)
        iw, ih = obs.img_size or (self.w, self.h)
        self.prev_id = None
        content = [
            {"type": "input_text", "text": task},
            {"type": "input_image", "image_url": data_url(obs.full_jpeg), "detail": "original"},
        ]
        req = {
            "type": "response.create",
            "model": self.model,
            "instructions": SYSTEM_PROMPT.format(w=iw, h=ih),
            "input": [{"role": "user", "content": content}],
            "tools": [{"type": "computer"}],
            "reasoning": {"effort": self.effort},
            "store": False,
        }
        if self.service_tier and self.service_tier != "default":
            req["service_tier"] = self.service_tier
        return self._send_and_stream(req, obs)

    def respond(self, obs: Observation) -> TurnResult:
        if self.protocol == "fast_act":
            return self._turn_fast_act(obs)
        iw, ih = obs.img_size or (self.w, self.h)
        shot = {
            "type": "computer_screenshot",
            "image_url": data_url(obs.full_jpeg),
            "detail": obs.full_detail,
        }
        items = []
        for call_id, checks in self.pending:
            item = {"type": "computer_call_output", "call_id": call_id, "output": shot}
            if checks:
                item["acknowledged_safety_checks"] = checks
            items.append(item)
        extra = []
        if self.rejections:
            extra.append({"type": "input_text", "text": "Refused: " + "; ".join(self.rejections)})
        note = obs.note_no_crop or obs.note
        if note:
            extra.append({"type": "input_text", "text": note})
        if extra:
            items.append({"role": "user", "content": extra})
        req = {
            "type": "response.create",
            "model": self.model,
            "instructions": SYSTEM_PROMPT.format(w=iw, h=ih),
            "previous_response_id": self.prev_id,
            "input": items,
            "tools": [{"type": "computer"}],
            "reasoning": {"effort": self.effort},
            "store": False,
        }
        if self.service_tier and self.service_tier != "default":
            req["service_tier"] = self.service_tier
        return self._send_and_stream(req, obs)


# ==========================================================================
# OpenAI Realtime API over WebSocket (gpt-realtime-2.1-mini / 2.1)
# ==========================================================================
class OpenAIRealtimeWS(_Base):
    """Vision + tool calling over wss://api.openai.com/v1/realtime."""

    def __init__(self, key: str, model: str, execute: ExecuteFn, screen_size: tuple[int, int],
                 feed_scale: float = 1.0):
        super().__init__(execute, screen_size)
        from websocket import create_connection
        self.key, self.model, self.feed_scale = key, model, feed_scale
        self.task = ""
        self._ws = create_connection(
            f"wss://api.openai.com/v1/realtime?model={model}",
            header=[f"Authorization: Bearer {key}"],
            timeout=30,
        )
        json.loads(self._ws.recv())
        self._ws.send(json.dumps({
            "type": "session.update",
            "session": {
                "type": "realtime",
                "output_modalities": ["text"],
                "instructions": FAST_ACT_SYSTEM.format(w=self.w, h=self.h),
                "tools": REALTIME_TOOLS,
                "tool_choice": "required",
            },
        }))
        while True:
            ev = json.loads(self._ws.recv())
            if ev.get("type") == "session.updated":
                break
            if ev.get("type") == "error":
                raise RuntimeError(f"Realtime session.update error: {ev}")

    def close(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None
        super().close()

    def _turn(self, text: str, obs: Observation) -> TurnResult:
        item_msg = json.dumps({
            "type": "conversation.item.create",
            "item": {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": text},
                    {"type": "input_image", "image_url": data_url(obs.full_jpeg)},
                ],
            },
        })
        tr = TurnResult(upload_kb=len(item_msg.encode()) / 1024, model_used=self.model)
        t_req = time.perf_counter()
        self._ws.send(item_msg)
        self._ws.send(json.dumps({"type": "response.create"}))
        done_requested = False
        pending_calls: list[tuple[str, str]] = []

        while True:
            ev = json.loads(self._ws.recv())
            if tr.ttfb_ms is None:
                tr.ttfb_ms = (time.perf_counter() - t_req) * 1000
            typ = ev.get("type")
            if typ == "response.function_call_arguments.done":
                name = ev.get("name", "click")
                args = json.loads(ev.get("arguments") or "{}")
                call_id = ev.get("call_id", "")
                norm = _norm_flat_tool(name, args)
                if norm["type"] == "done":
                    done_requested = True
                    if tr.first_action_ms is None:
                        tr.first_action_ms = (time.perf_counter() - t_req) * 1000
                    pending_calls.append((call_id, "done"))
                else:
                    mapped = _remap_action(norm, obs, self.feed_scale)
                    ok, note = self._run_action(mapped, tr, t_req)
                    pending_calls.append((call_id, "ok" if ok else f"refused: {note}"))
            elif typ == "response.done":
                u = (ev.get("response") or {}).get("usage") or {}
                tr.in_tokens = u.get("input_tokens", 0)
                tr.out_tokens = u.get("output_tokens", 0)
                break
            elif typ == "error":
                raise RuntimeError(f"Realtime error: {json.dumps(ev)[:600]}")

        for call_id, out_str in pending_calls:
            if call_id:
                self._ws.send(json.dumps({
                    "type": "conversation.item.create",
                    "item": {"type": "function_call_output", "call_id": call_id, "output": out_str},
                }))
        tr.request_ms = (time.perf_counter() - t_req) * 1000
        tr.done = done_requested or tr.n_actions == 0
        return tr

    def start(self, task: str, obs: Observation) -> TurnResult:
        self.task = task
        return self._turn(f"Task: {task}", obs)

    def respond(self, obs: Observation) -> TurnResult:
        return self._turn("Updated screen. Next action now.", obs)


# ==========================================================================
# OpenAI (Legacy HTTP SSE Responses API, computer tool — kept as baseline)
# ==========================================================================
class OpenAITerra(_Base):
    URL = "https://api.openai.com/v1/responses"

    def __init__(self, key: str, model: str, effort: str, execute: ExecuteFn,
                 screen_size: tuple[int, int], service_tier: str | None = None):
        super().__init__(execute, screen_size)
        self.key, self.model, self.effort = key, model, effort
        self.service_tier = service_tier
        self.prev_id: str | None = None
        self.pending: list[tuple[str, list]] = []
        self.rejections: list[str] = []

    def _stream(self, input_items: list) -> TurnResult:
        body = {"model": self.model, "instructions": self.system, "input": input_items,
                "tools": [{"type": "computer"}], "stream": True,
                "reasoning": {"effort": self.effort}}
        if self.service_tier:
            body["service_tier"] = self.service_tier
        if self.prev_id:
            body["previous_response_id"] = self.prev_id
        payload = json.dumps(body).encode()
        tr = TurnResult(upload_kb=len(payload) / 1024, model_used=self.model)
        self.pending, self.rejections = [], []
        t_req = time.perf_counter()
        headers = {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}
        with self.client.stream("POST", self.URL, content=payload, headers=headers) as resp:
            if resp.status_code != 200:
                raise RuntimeError(f"OpenAI HTTP {resp.status_code}: {resp.read().decode()[:800]}")
            for ev, d in _sse(resp):
                if tr.ttfb_ms is None:
                    tr.ttfb_ms = (time.perf_counter() - t_req) * 1000
                typ = d.get("type", ev)
                if typ == "response.created":
                    self.prev_id = d["response"]["id"]
                elif typ == "response.output_item.done":
                    item = d["item"]
                    if item.get("type") == "computer_call":
                        actions = item.get("actions") or ([item["action"]] if item.get("action") else [])
                        for a in actions:
                            ok, note = self._run_action(_norm_openai_computer(a), tr, t_req)
                            if not ok:
                                self.rejections.append(note)
                        self.pending.append((item["call_id"], item.get("pending_safety_checks", [])))
                    elif item.get("type") == "message":
                        for c in item.get("content", []):
                            if c.get("type") == "output_text":
                                tr.text += c.get("text", "")
                elif typ == "response.completed":
                    r = d["response"]
                    self.prev_id = r["id"]
                    tr.service_tier = r.get("service_tier") or ""
                    u = r.get("usage") or {}
                    tr.in_tokens = u.get("input_tokens", 0)
                    tr.cached_tokens = (u.get("input_tokens_details") or {}).get("cached_tokens", 0)
                    tr.out_tokens = u.get("output_tokens", 0)
                elif typ in ("response.failed", "error", "response.incomplete"):
                    raise RuntimeError(f"OpenAI stream error: {json.dumps(d)[:800]}")
        tr.request_ms = (time.perf_counter() - t_req) * 1000
        tr.done = not self.pending
        return tr

    def start(self, task: str, obs: Observation) -> TurnResult:
        content = [{"type": "input_text", "text": task},
                   {"type": "input_image", "image_url": data_url(obs.full_jpeg), "detail": "original"}]
        return self._stream([{"role": "user", "content": content}])

    def respond(self, obs: Observation) -> TurnResult:
        shot = {"type": "computer_screenshot", "image_url": data_url(obs.full_jpeg),
                "detail": obs.full_detail}
        items = []
        for call_id, checks in self.pending:
            item = {"type": "computer_call_output", "call_id": call_id, "output": shot}
            if checks:
                item["acknowledged_safety_checks"] = checks
            items.append(item)
        extra = []
        if self.rejections:
            extra.append({"type": "input_text", "text": "Some actions were refused: " + "; ".join(self.rejections)})
        note = obs.note_no_crop or obs.note
        if note:
            extra.append({"type": "input_text", "text": note})
        if extra:
            items.append({"role": "user", "content": extra})
        return self._stream(items)


# ==========================================================================
# Anthropic (Messages API, computer toolset)
# ==========================================================================
class Claude(_Base):
    URL = "https://api.anthropic.com/v1/messages"
    VERSION = "2026-10-21"

    def __init__(self, key: str, model: str, execute: ExecuteFn, screen_size: tuple[int, int],
                 zoom: Callable[[list], bytes], cursor: Callable[[], tuple[int, int]]):
        super().__init__(execute, screen_size)
        self.key, self.model = key, model
        self.zoom, self.cursor = zoom, cursor
        self.messages: list[dict] = []
        self.pending: list[tuple[str, str, dict, bool, str]] = []
        self.cur_xy = (self.w // 2, self.h // 2)

    @staticmethod
    def _img(jpeg: bytes) -> dict:
        import base64
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.b64encode(jpeg).decode()}}

    def _norm(self, name: str, inp: dict) -> dict:
        mods = [m for m in (inp.get("text") or "").split("+") if m] if name not in ("type", "key") else []
        xy = inp.get("coordinate")
        if xy:
            self.cur_xy = tuple(xy)
        x, y = self.cur_xy
        if name in ("left_click", "right_click", "middle_click"):
            return {"type": "click", "x": x, "y": y, "button": name.split("_")[0], "modifiers": mods}
        if name in ("double_click", "triple_click"):
            return {"type": name, "x": x, "y": y, "modifiers": mods}
        if name == "left_click_drag":
            s = inp["start_coordinate"]
            return {"type": "drag", "path": [tuple(s), (x, y)], "modifiers": mods}
        if name == "mouse_move":
            return {"type": "move", "x": x, "y": y}
        if name == "left_mouse_down":
            return {"type": "mouse_down"}
        if name == "left_mouse_up":
            return {"type": "mouse_up"}
        if name == "scroll":
            n, d = int(inp.get("scroll_amount", 3)), inp.get("scroll_direction", "down")
            return {"type": "scroll", "x": x if xy else None, "y": y if xy else None,
                    "dy": n if d == "down" else -n if d == "up" else 0,
                    "dx": n if d == "right" else -n if d == "left" else 0, "modifiers": mods}
        if name == "type":
            return {"type": "type", "text": inp.get("text", "")}
        if name == "key":
            return {"type": "key", "keys": inp.get("text", ""), "repeat": inp.get("repeat", 1)}
        if name == "wait":
            return {"type": "wait", "seconds": inp.get("duration", 1)}
        if name in ("screenshot", "zoom", "cursor_position"):
            return {"type": name}
        return {"type": name}

    def _stream(self) -> TurnResult:
        for m in self.messages:
            if isinstance(m["content"], list):
                for b in m["content"]:
                    b.pop("cache_control", None)
        last = self.messages[-1]["content"]
        if isinstance(last, list) and last:
            last[-1]["cache_control"] = {"type": "ephemeral"}
        body = {"model": self.model, "max_tokens": 2048, "stream": True, "system": self.system,
                "tools": [{"type": "computer_toolset_20260801",
                           "configs": {"hold_key": {"enabled": False}},
                           "cache_control": {"type": "ephemeral"}}],
                "messages": self.messages}
        payload = json.dumps(body).encode()
        tr = TurnResult(upload_kb=len(payload) / 1024, model_used=self.model)
        headers = {"x-api-key": self.key, "anthropic-version": self.VERSION,
                   "content-type": "application/json"}
        blocks: dict[int, dict] = {}
        bufs: dict[int, str] = {}
        self.pending = []
        t_req = time.perf_counter()
        with self.client.stream("POST", self.URL, content=payload, headers=headers) as resp:
            if resp.status_code != 200:
                raise RuntimeError(f"Anthropic HTTP {resp.status_code}: {resp.read().decode()[:800]}")
            for ev, d in _sse(resp):
                if tr.ttfb_ms is None:
                    tr.ttfb_ms = (time.perf_counter() - t_req) * 1000
                typ = d.get("type", ev)
                if typ == "message_start":
                    u = d["message"].get("usage", {})
                    tr.in_tokens = (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                                    + u.get("cache_creation_input_tokens", 0))
                    tr.cached_tokens = u.get("cache_read_input_tokens", 0)
                elif typ == "content_block_start":
                    blocks[d["index"]] = dict(d["content_block"])
                    bufs[d["index"]] = ""
                elif typ == "content_block_delta":
                    i, delta = d["index"], d["delta"]
                    dt = delta.get("type")
                    if dt == "input_json_delta":
                        bufs[i] += delta.get("partial_json", "")
                    elif dt == "text_delta":
                        blocks[i]["text"] = blocks[i].get("text", "") + delta["text"]
                    elif dt == "thinking_delta":
                        blocks[i]["thinking"] = blocks[i].get("thinking", "") + delta["thinking"]
                    elif dt == "signature_delta":
                        blocks[i]["signature"] = delta["signature"]
                elif typ == "content_block_stop":
                    b = blocks[d["index"]]
                    if b.get("type") == "tool_use":
                        b["input"] = json.loads(bufs[d["index"]] or "{}")
                        a = self._norm(b["name"], b["input"])
                        ok, note = self._run_action(a, tr, t_req)
                        self.pending.append((b["id"], b["name"], b["input"], ok, note))
                    elif b.get("type") == "text":
                        tr.text += b.get("text", "")
                elif typ == "message_delta":
                    tr.out_tokens = (d.get("usage") or {}).get("output_tokens", 0)
                elif typ == "error":
                    raise RuntimeError(f"Anthropic stream error: {json.dumps(d)[:800]}")
        tr.request_ms = (time.perf_counter() - t_req) * 1000
        self.messages.append({"role": "assistant", "content": [blocks[i] for i in sorted(blocks)]})
        tr.done = not self.pending
        return tr

    def start(self, task: str, obs: Observation) -> TurnResult:
        self.messages = [{"role": "user", "content": [{"type": "text", "text": task},
                                                      self._img(obs.full_jpeg)]}]
        return self._stream()

    def respond(self, obs: Observation) -> TurnResult:
        results = []
        for i, (tid, name, inp, ok, note) in enumerate(self.pending):
            content: list[dict]
            if not ok:
                results.append({"type": "tool_result", "tool_use_id": tid, "is_error": True,
                                "content": [{"type": "text", "text": note}]})
                continue
            if name == "zoom":
                content = [self._img(self.zoom(inp["region"]))]
            elif name == "cursor_position":
                cx, cy = self.cursor()
                content = [{"type": "text", "text": f"X={cx}, Y={cy}"}]
            elif name == "screenshot":
                content = [self._img(obs.full_jpeg)]
            else:
                content = [{"type": "text", "text": "ok"}]
            if i == len(self.pending) - 1 and name != "screenshot":
                if obs.kind == "full":
                    content.append(self._img(obs.full_jpeg))
                else:
                    if obs.note:
                        content.append({"type": "text", "text": obs.note})
                    if obs.crop_jpeg:
                        content.append(self._img(obs.crop_jpeg))
            results.append({"type": "tool_result", "tool_use_id": tid, "content": content})
        self.messages.append({"role": "user", "content": results})
        return self._stream()


# ==========================================================================
# Oracle (no model) - measures our own pipeline's floor
# ==========================================================================
class Oracle:
    def __init__(self, execute: ExecuteFn, target: Callable[[], tuple[float, float] | None]):
        self.execute, self.target = execute, target

    def close(self) -> None:
        pass

    def _turn(self) -> TurnResult:
        tr = TurnResult(model_used="oracle")
        t0 = time.perf_counter()
        tgt = self.target()
        if tgt is None:
            tr.done = True
            return tr
        tr.first_action_ms = (time.perf_counter() - t0) * 1000
        self.execute({"type": "click", "x": tgt[0], "y": tgt[1], "button": "left"})
        tr.n_actions = 1
        tr.last_action_end = time.perf_counter()
        tr.exec_ms = (tr.last_action_end - t0) * 1000
        tr.request_ms = 0.0
        return tr

    def start(self, task: str, obs: Observation) -> TurnResult:
        return self._turn()

    def respond(self, obs: Observation) -> TurnResult:
        return self._turn()
