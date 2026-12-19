"""Unified multi-provider vision & action backends for LiveDesk.

Supports official, sanctioned paths for every major subscription & API:
  - `claude_code`  : Claude Code CLI subscription (warm persistent `claude -p --input-format stream-json`)
  - `codex_sub`    : OpenAI Codex CLI subscription (`codex exec -i <frame> --output-schema ...`)
  - `gemini_sub`   : Google Gemini CLI (`gemini`) or Antigravity CLI (`agy`) subscription
  - `gemini_api`   : Google Gemini REST API (`gemini-2.5-flash` / `gemini-2.5-pro`)
  - `deepseek_api` : DeepSeek API (`deepseek-flash` native vision, `deepseek-chat`, `deepseek-reasoner`)

(Direct OpenAI API uses `SkydiveEngine`'s ultra-fast persistent WebSocket Fast engine.)
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx


@dataclass
class TurnResult:
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    in_tokens: int = 0
    out_tokens: int = 0
    first_action_ms: float = 0.0
    raw_text: str = ""


ACTION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "tool": {"type": "string"},
                    "args_json": {"type": "string"},
                },
                "required": ["tool", "args_json"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["actions"],
    "additionalProperties": False,
}


def build_json_system_prompt(os_name: str, app_hint: str) -> str:
    return (
        f"You are LiveDesk, a precise {os_name} desktop computer-use operator.\n"
        "You MUST reply with ONLY a valid JSON object matching:\n"
        '{"actions": [{"tool": "<name>", "args": {<args>}}]}\n'
        "NO prose, NO markdown fences, ONLY the JSON object.\n\n"
        "Available tools (all coordinates x, y are pixel coordinates inside the PROVIDED image):\n"
        f'- open_app: {{"app": "<cmd>"}}  (apps: {app_hint}; optional "tile": "left"|"right"|"max")\n'
        '- open_url: {"url": "https://..."}\n'
        '- focus_window: {"title": "<substring>"}\n'
        '- tile_window: {"title": "<substring>", "side": "left"|"right"|"max"}\n'
        '- fill: {"x": int, "y": int, "text": str, "enter": bool}\n'
        '- click: {"x": int, "y": int}\n'
        '- dclick: {"x": int, "y": int}\n'
        '- rclick: {"x": int, "y": int}\n'
        '- type: {"text": str, "enter": bool}\n'
        '- paste: {"text": str, "enter": bool}\n'
        '- key: {"keys": "Return"|"ctrl+c"|"ctrl+s"|"ctrl+a"|"Tab"|"Escape"|"BackSpace"|...}\n'
        '- scroll: {"x": int, "y": int, "dy": int}  (positive=down, negative=up, 1..8 ticks)\n'
        '- zoom: {"x": int, "y": int}  (request a 1:1 high-res zoomed crop around a tiny button/control)\n'
        '- clipboard_get: {}\n'
        '- annotate: {"x": int, "y": int, "label": str}\n'
        '- draw_screen: {"kind": "text"|"circle"|"box"|"arrow"|"underline", "x": int, "y": int, "x2": int, "y2": int, "w": int, "h": int, "text": str, "color": "amber"|"coral"|"emerald"|"sky"|"white", "size": int, "duration_s": number}\n'
        '- clear_screen_drawings: {}\n'
        '- done: {"summary": "<concise verified answer>"}\n\n'
        "Rules for 90%+ autonomous accuracy:\n"
        "1. ALWAYS DO THE WORK YOURSELF — NEVER tell the user to click, type, navigate, or finish steps themselves.\n"
        "2. Use draw_screen to write visible text or draw circles/arrows/boxes/underlines directly on top of the screen like Skydive.\n"
        "3. NEVER batch typing/clicking/done in the same turn as open_app or open_url — wait to see the opened window first.\n"
        "4. Batch predictable actions inside an ALREADY-OPEN window (e.g. paste + ctrl+s, or multiple form fields).\n"
        "5. Check the ACTIVE window, CLIPBOARD, and [CHANGED]/[NO_VISUAL_CHANGE] telemetry carefully.\n"
        "6. If a previous click caused [NO_VISUAL_CHANGE], do NOT repeat identical coordinates—use zoom(x,y), adjust target, or use a keyboard shortcut.\n"
        "7. Only call done() AFTER observing every requested outcome on screen or in clipboard."
    )


def parse_action_json(text: str) -> list[tuple[str, dict[str, Any]]]:
    """Robustly extract [{"tool": ..., "args": ...}] from model JSON output."""
    s = (text or "").strip()
    if not s:
        return []
    # Strip markdown fences if model wrapped it
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", s, re.S)
    if m:
        s = m.group(1)
    else:
        i = s.find("{")
        j = s.rfind("}")
        if i >= 0 and j > i:
            s = s[i : j + 1]
    try:
        obj = json.loads(s)
    except Exception:
        return []
    raw_actions = obj.get("actions") if isinstance(obj, dict) else (obj if isinstance(obj, list) else [])
    out: list[tuple[str, dict[str, Any]]] = []
    for item in raw_actions or []:
        if not isinstance(item, dict):
            continue
        tname = str(item.get("tool") or item.get("name") or "").strip()
        args = item.get("args")
        if args is None and "args_json" in item:
            try:
                args = json.loads(item["args_json"] or "{}")
            except Exception:
                args = {}
        if args is None:
            args = {k: v for k, v in item.items() if k not in ("tool", "name", "args_json")}
        if tname and isinstance(args, dict):
            out.append((tname, args))
    return out


class BaseBackend:
    provider_id: str = "base"

    def reset_task(self, sys_prompt: str) -> None:
        pass

    def step(self, prompt_text: str, jpeg: bytes | None, model: str) -> TurnResult:
        raise NotImplementedError

    def describe(self, prompt_text: str, jpeg: bytes, model: str) -> str:
        res = self.step(prompt_text + '\nReply ONLY JSON: {"actions":[{"tool":"done","args":{"summary":"<1-2 sentence description>"}}]}', jpeg, model)
        for name, args in res.calls:
            if name == "done":
                return str(args.get("summary", "")).strip()
        return res.raw_text.strip()

    def close(self) -> None:
        pass


# ---------------------------------------------------------------------------
# 1. Claude Code CLI Subscription (warm persistent stream-json subprocess!)
# ---------------------------------------------------------------------------
class ClaudeCodeBackend(BaseBackend):
    provider_id = "claude_code"

    def __init__(self, model: str = "sonnet", effort: str = "low"):
        self.cli = shutil.which("claude")
        if not self.cli:
            raise RuntimeError("Claude Code CLI (`claude`) not found in PATH.")
        self.model = model or "sonnet"
        self.effort = effort if effort in ("low", "medium", "high") else "low"
        self._proc: subprocess.Popen | None = None
        self._sys_prompt = ""

    def _spawn(self, sys_prompt: str, model: str) -> None:
        self.close()
        self._sys_prompt = sys_prompt
        cmd = [
            self.cli,
            "-p",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--verbose",
            "--tools", "",
            "--no-session-persistence",
            "--disable-slash-commands",
            "--effort", self.effort,
            "--model", model or self.model,
            "--system-prompt", sys_prompt,
        ]
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def reset_task(self, sys_prompt: str) -> None:
        self._spawn(sys_prompt, self.model)

    def step(self, prompt_text: str, jpeg: bytes | None, model: str) -> TurnResult:
        if self._proc is None or self._proc.poll() is not None:
            self._spawn(self._sys_prompt or build_json_system_prompt("Linux", ""), model or self.model)
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None

        t0 = time.perf_counter()
        content: list[dict[str, Any]] = []
        if jpeg:
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": base64.b64encode(jpeg).decode("ascii"),
                },
            })
        content.append({"type": "text", "text": prompt_text})

        msg = {"type": "user", "message": {"role": "user", "content": content}}
        self._proc.stdin.write(json.dumps(msg) + "\n")
        self._proc.stdin.flush()

        raw_result = ""
        in_tok = out_tok = 0
        for line in self._proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "result":
                if ev.get("is_error"):
                    raise RuntimeError(f"Claude Code error: {ev.get('result')}")
                raw_result = str(ev.get("result") or "")
                u = ev.get("usage") or {}
                in_tok = int(u.get("input_tokens", 0) or 0) + int(u.get("cache_read_input_tokens", 0) or 0)
                out_tok = int(u.get("output_tokens", 0) or 0)
                break

        dt = (time.perf_counter() - t0) * 1000.0
        return TurnResult(
            calls=parse_action_json(raw_result),
            in_tokens=in_tok,
            out_tokens=out_tok,
            first_action_ms=dt,
            raw_text=raw_result,
        )

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
                self._proc.wait(timeout=2.0)
            except Exception:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
            self._proc = None


# ---------------------------------------------------------------------------
# 2. OpenAI Codex Subscription CLI (`codex exec -i <frame> --output-schema`)
# ---------------------------------------------------------------------------
class CodexSubBackend(BaseBackend):
    provider_id = "codex_sub"

    def __init__(self, model: str = "gpt-6.1-terra", effort: str = "low"):
        self.cli = shutil.which("codex")
        if not self.cli:
            raise RuntimeError("Codex CLI (`codex`) not found in PATH.")
        self.model = model
        self.effort = effort if effort in ("none", "low", "medium") else "low"
        self._sys_prompt = ""
        self._history: list[str] = []
        self._schema_file = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
        json.dump(ACTION_JSON_SCHEMA, self._schema_file)
        self._schema_file.close()

    def reset_task(self, sys_prompt: str) -> None:
        self._sys_prompt = sys_prompt
        self._history = []

    def step(self, prompt_text: str, jpeg: bytes | None, model: str) -> TurnResult:
        t0 = time.perf_counter()
        tmp_img = None
        try:
            cmd = [
                self.cli, "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "--sandbox", "read-only",
                "--output-schema", self._schema_file.name,
                "-c", f'model_reasoning_effort="{self.effort}"',
                "--json",
            ]
            use_m = model or self.model
            if use_m:
                cmd += ["-m", use_m]
            if jpeg:
                tmp_img = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
                tmp_img.write(jpeg)
                tmp_img.close()
                cmd += ["-i", tmp_img.name]
            cmd.append("-")

            hist_block = ("\nRecent steps:\n" + "\n".join(self._history[-6:])) if self._history else ""
            schema_note = (
                '\nIMPORTANT: Return JSON matching {"actions":[{"tool":"<name>","args_json":"<JSON-encoded args object>"}]}. '
                'Example: {"actions":[{"tool":"open_app","args_json":"{\\"app\\":\\"gnome-text-editor\\",\\"args\\":\\"/tmp/a.txt\\"}"}]}.'
            )
            full_prompt = f"{self._sys_prompt}{schema_note}{hist_block}\n\n{prompt_text}"

            res = subprocess.run(cmd, input=full_prompt, capture_output=True, text=True, timeout=60)
            if res.returncode != 0 and not res.stdout.strip():
                raise RuntimeError(f"Codex CLI error (rc={res.returncode}): {res.stderr[:240]}")

            raw_text = ""
            in_tok = out_tok = 0
            for line in res.stdout.splitlines():
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if ev.get("type") == "item.completed":
                    item = ev.get("item") or {}
                    if item.get("type") == "agent_message":
                        raw_text = str(item.get("text") or "")
                elif ev.get("type") == "turn.completed":
                    u = ev.get("usage") or {}
                    in_tok = int(u.get("input_tokens", 0) or 0)
                    out_tok = int(u.get("output_tokens", 0) or 0)

            calls = parse_action_json(raw_text)
            if calls:
                self._history.append(" -> ".join(f"{n}({a})" for n, a in calls))
            dt = (time.perf_counter() - t0) * 1000.0
            return TurnResult(calls=calls, in_tokens=in_tok, out_tokens=out_tok, first_action_ms=dt, raw_text=raw_text)
        finally:
            if tmp_img and os.path.exists(tmp_img.name):
                try:
                    os.unlink(tmp_img.name)
                except Exception:
                    pass

    def close(self) -> None:
        if os.path.exists(self._schema_file.name):
            try:
                os.unlink(self._schema_file.name)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# 3. Google Gemini Subscription CLI (`gemini` CLI or Antigravity `agy` CLI)
# ---------------------------------------------------------------------------
class GeminiSubBackend(BaseBackend):
    provider_id = "gemini_sub"

    def __init__(self, model: str = ""):
        self.gemini_cli = shutil.which("gemini")
        self.agy_cli = shutil.which("agy")
        if not self.gemini_cli and not self.agy_cli:
            raise RuntimeError("Neither `gemini` CLI nor `agy` CLI found in PATH.")
        self.model = model
        self._sys_prompt = ""
        self._history: list[str] = []
        self._schema_file = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
        json.dump(ACTION_JSON_SCHEMA, self._schema_file)
        self._schema_file.close()

    def reset_task(self, sys_prompt: str) -> None:
        self._sys_prompt = sys_prompt
        self._history = []

    def step(self, prompt_text: str, jpeg: bytes | None, model: str) -> TurnResult:
        t0 = time.perf_counter()
        tmp_img = None
        try:
            img_note = ""
            if jpeg:
                tmp_img = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
                tmp_img.write(jpeg)
                tmp_img.close()
                img_note = f"\nInspect the current screen image saved at: {tmp_img.name}\n"

            hist_block = ("\nRecent steps:\n" + "\n".join(self._history[-6:])) if self._history else ""
            full_prompt = f"{self._sys_prompt}{hist_block}{img_note}\n{prompt_text}"

            if self.gemini_cli:
                cmd = [self.gemini_cli, "-y", "-p", full_prompt, "-o", "json"]
                if model or self.model:
                    cmd += ["-m", model or self.model]
            else:
                cmd = [
                    self.agy_cli,
                    "--dangerously-skip-permissions",
                    "--output-format", "json",
                    "--effort", "none",
                    "--disable-slash-commands",
                    "--json-schema", self._schema_file.name,
                ]
                if model or self.model:
                    cmd += ["--model", model or self.model]
                cmd.append(f"-p={full_prompt}")

            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if res.returncode != 0 and not res.stdout.strip():
                raise RuntimeError(f"Gemini CLI error (rc={res.returncode}): {res.stderr[:240]}")

            raw_text = res.stdout.strip()
            try:
                outer = json.loads(raw_text)
                if isinstance(outer, dict):
                    raw_text = str(outer.get("response") or outer.get("result") or outer.get("text") or raw_text)
            except Exception:
                pass

            calls = parse_action_json(raw_text)
            if calls:
                self._history.append(" -> ".join(f"{n}({a})" for n, a in calls))
            dt = (time.perf_counter() - t0) * 1000.0
            return TurnResult(calls=calls, first_action_ms=dt, raw_text=raw_text)
        finally:
            if tmp_img and os.path.exists(tmp_img.name):
                try:
                    os.unlink(tmp_img.name)
                except Exception:
                    pass

    def close(self) -> None:
        if os.path.exists(self._schema_file.name):
            try:
                os.unlink(self._schema_file.name)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# 4. Google Gemini REST API (`gemini-2.5-flash` / `gemini-2.5-pro`)
# ---------------------------------------------------------------------------
class GeminiApiBackend(BaseBackend):
    provider_id = "gemini_api"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash"):
        if not api_key:
            raise RuntimeError("Missing Gemini API key (set GEMINI_API_KEY or configure in Models & Voice).")
        self.api_key = api_key
        self.model = model or "gemini-2.5-flash"
        self.client = httpx.Client(timeout=45.0)
        self._sys_prompt = ""
        self._contents: list[dict[str, Any]] = []

    def reset_task(self, sys_prompt: str) -> None:
        self._sys_prompt = sys_prompt
        self._contents = []

    def step(self, prompt_text: str, jpeg: bytes | None, model: str) -> TurnResult:
        t0 = time.perf_counter()
        use_m = model or self.model
        parts: list[dict[str, Any]] = []
        if jpeg:
            parts.append({
                "inline_data": {
                    "mime_type": "image/jpeg",
                    "data": base64.b64encode(jpeg).decode("ascii"),
                }
            })
        parts.append({"text": prompt_text})

        # Strip old images from prior turns to keep latency low & avoid token bloat
        trimmed: list[dict[str, Any]] = []
        for turn in self._contents[-8:]:
            tparts = [p for p in turn.get("parts", []) if "inline_data" not in p]
            if tparts:
                trimmed.append({"role": turn["role"], "parts": tparts})
        trimmed.append({"role": "user", "parts": parts})

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{use_m}:generateContent"
        body: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": self._sys_prompt}]},
            "contents": trimmed,
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.1,
            },
        }
        r = self.client.post(url, params={"key": self.api_key}, json=body)
        if r.status_code >= 400:
            raise RuntimeError(f"Gemini API HTTP {r.status_code}: {r.text[:260]}")
        data = r.json()
        cands = data.get("candidates") or []
        raw_text = ""
        if cands:
            cparts = (cands[0].get("content") or {}).get("parts") or []
            raw_text = "".join(str(p.get("text", "")) for p in cparts)
        um = data.get("usageMetadata") or {}
        in_tok = int(um.get("promptTokenCount", 0) or 0)
        out_tok = int(um.get("candidatesTokenCount", 0) or 0)

        self._contents.append({"role": "user", "parts": [{"text": prompt_text}]})
        self._contents.append({"role": "model", "parts": [{"text": raw_text}]})

        dt = (time.perf_counter() - t0) * 1000.0
        return TurnResult(
            calls=parse_action_json(raw_text),
            in_tokens=in_tok,
            out_tokens=out_tok,
            first_action_ms=dt,
            raw_text=raw_text,
        )

    def close(self) -> None:
        self.client.close()


# ---------------------------------------------------------------------------
# 5. DeepSeek API (`deepseek-flash` native vision, `deepseek-chat`, `deepseek-reasoner`)
# ---------------------------------------------------------------------------
class DeepSeekApiBackend(BaseBackend):
    provider_id = "deepseek_api"

    def __init__(self, api_key: str, model: str = "deepseek-flash", base_url: str = "https://api.deepseek.com/v1"):
        if not api_key:
            raise RuntimeError("Missing DeepSeek API key (set DEEPSEEK_API_KEY or configure in Models & Voice).")
        self.api_key = api_key
        self.model = model or "deepseek-flash"
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(timeout=45.0)
        self._sys_prompt = ""
        self._messages: list[dict[str, Any]] = []

    def reset_task(self, sys_prompt: str) -> None:
        self._sys_prompt = sys_prompt
        self._messages = []

    def _supports_vision(self, model: str) -> bool:
        m = model.lower()
        return ("flash" in m) or ("vl" in m) or ("vision" in m)

    def step(self, prompt_text: str, jpeg: bytes | None, model: str) -> TurnResult:
        t0 = time.perf_counter()
        use_m = model or self.model

        # Keep rolling text history compact; attach fresh image only on the latest user turn
        msgs: list[dict[str, Any]] = [{"role": "system", "content": self._sys_prompt}]
        msgs.extend(self._messages[-10:])

        if jpeg and self._supports_vision(use_m):
            b64 = base64.b64encode(jpeg).decode("ascii")
            user_content: Any = [
                {"type": "text", "text": prompt_text},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            ]
        else:
            note = "" if not jpeg else "\n[Note: selected DeepSeek text model has no image input; rely on window titles, clipboard, and OS commands/hotkeys.]"
            user_content = prompt_text + note

        msgs.append({"role": "user", "content": user_content})

        payload: dict[str, Any] = {
            "model": use_m,
            "messages": msgs,
            "temperature": 0.1,
            "max_tokens": 512,
        }
        if "reasoner" not in use_m.lower():
            payload["response_format"] = {"type": "json_object"}

        r = self.client.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json=payload,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"DeepSeek API HTTP {r.status_code}: {r.text[:260]}")
        data = r.json()
        raw_text = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        u = data.get("usage") or {}
        in_tok = int(u.get("prompt_tokens", 0) or 0)
        out_tok = int(u.get("completion_tokens", 0) or 0)

        self._messages.append({"role": "user", "content": prompt_text})
        self._messages.append({"role": "assistant", "content": raw_text})

        dt = (time.perf_counter() - t0) * 1000.0
        return TurnResult(
            calls=parse_action_json(raw_text),
            in_tokens=in_tok,
            out_tokens=out_tok,
            first_action_ms=dt,
            raw_text=raw_text,
        )

    def close(self) -> None:
        self.client.close()


def create_backend(
    provider: str,
    model: str = "",
    effort: str = "low",
    gemini_key: str = "",
    deepseek_key: str = "",
) -> BaseBackend:
    if provider == "claude_code":
        return ClaudeCodeBackend(model=model or "sonnet", effort=effort)
    if provider == "codex_sub":
        return CodexSubBackend(model=model or "gpt-6.1-terra", effort=effort)
    if provider == "gemini_sub":
        return GeminiSubBackend(model=model)
    if provider == "gemini_api":
        return GeminiApiBackend(api_key=gemini_key, model=model or "gemini-2.5-flash")
    if provider == "deepseek_api":
        return DeepSeekApiBackend(api_key=deepseek_key, model=model or "deepseek-flash")
    raise ValueError(f"Unsupported backend provider: {provider}")
