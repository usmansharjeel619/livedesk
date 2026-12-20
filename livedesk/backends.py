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
        "Available tools (ONLY call dom_* when a CHROME DOM block is shown in the prompt; otherwise NEVER call dom_* — use click/fill/click_text/fill_text):\n"
        '- dom_click: {"id": int}  (100% exact click on Chrome DOM element by id; works on buttons, tabs, checkboxes, radios, links!)\n'
        '- dom_fill: {"id": int, "text": str, "enter": bool}  (set text input value cleanly by DOM id)\n'
        '- dom_select: {"id": int, "option": str}  (select <select> dropdown option by exact/partial label)\n'
        '- dom_read: {"selector": str}  (read exact page or CSS selector text in 2ms; "" for whole page)\n'
        '- click_text: {"target": str, "near": str, "kind": "auto"|"button"|"checkbox"|"icon", "occurrence": int}\n'
        '- fill_text: {"target": str, "text": str, "enter": bool, "near": str}\n'
        f'- open_app: {{"app": "<cmd>", "args": "", "tile": ""|"left"|"right"|"full"}}  (apps: {app_hint})\n'
        '- open_url: {"url": "https://...", "new_window": false}  (opens a new tab in existing Chrome; url="" opens a blank tab; set new_window=true ONLY if asked)\n'
        '- focus_window: {"title": "<substring>"}\n'
        '- close_window: {"title": "<app/title or empty for active>", "all_matching": bool}  (closes window(s) cleanly; use all_matching=true to close all Chrome windows)\n'
        '- tile_window: {"side": "left"|"right"|"center"|"full"}\n'
        '- fill: {"x": int, "y": int, "text": str, "enter": bool}\n'
        '- click: {"x": int, "y": int}\n'
        '- dclick: {"x": int, "y": int}\n'
        '- rclick: {"x": int, "y": int}\n'
        '- type: {"text": str, "enter": bool}\n'
        '- paste: {"text": str, "replace_all": bool}\n'
        '- key: {"keys": "Return"|"ctrl+c"|"ctrl+s"|"ctrl+a"|"Tab"|"Escape"|"BackSpace"|...}\n'
        '- scroll: {"x": int, "y": int, "dy": int}  (positive=down, negative=up, 1..8 ticks)\n'
        '- zoom: {"x": int, "y": int}  (request a 1:1 high-res zoomed crop around a tiny button/control)\n'
        '- clipboard_get: {}\n'
        '- annotate: {"x": int, "y": int, "label": str}\n'
        '- draw_screen: {"kind": "text"|"circle"|"box"|"arrow"|"underline", "x": int, "y": int, "x2": int, "y2": int, "w": int, "h": int, "text": str, "color": "amber"|"coral"|"emerald"|"sky"|"white", "size": int, "duration_s": number}\n'
        '- clear_screen_drawings: {}\n'
        '- done: {"summary": "<concise verified answer>"}\n\n'
        "Rules for 95%+ autonomous accuracy & maximum speed:\n"
        "1. ALWAYS DO THE WORK YOURSELF — NEVER tell the user to click, type, navigate, or finish steps themselves.\n"
        "2. When CHROME DOM elements are provided, ALWAYS use dom_click / dom_fill / dom_select by exact id and BATCH ALL independent DOM actions visible on the current page in ONE parallel turn! If NO CHROME DOM block is shown, NEVER call dom_click/dom_fill/dom_select/dom_read.\n"
        "3. Use draw_screen to write visible text or draw circles/arrows/boxes/underlines directly on top of the screen like Skydive.\n"
        "4. NEVER batch typing/clicking/done in the same turn as open_app or open_url — wait to see the opened window first.\n"
        "5. NEVER repeat an action already marked [CHANGED] in History.\n"
        "6. Check ACTIVE window, CHROME DOM, CLIPBOARD, and [CHANGED]/[NO_VISUAL_CHANGE] telemetry carefully.\n"
        "7. If a previous click caused [NO_VISUAL_CHANGE], do NOT repeat identical coordinates—use zoom(x,y), click_text, or adjust target.\n"
        "8. Only call done() AFTER observing every requested outcome on screen, in CHROME DOM Visible text, or in clipboard."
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
        if "." in tname:
            tname = tname.rsplit(".", 1)[-1].strip()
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
# 2. OpenAI Codex Subscription CLI (warm persistent `codex app-server` + `codex exec` fallback)
# ---------------------------------------------------------------------------
_CODEX_DISABLE_FEATURES = (
    "shell_tool",
    "unified_exec",
    "apps",
    "plugins",
    "hooks",
    "browser_use",
    "browser_use_external",
    "computer_use",
    "view_image",
    "sleep_tool",
    "goals",
    "daemon_auto_start",
)


class CodexSubBackend(BaseBackend):
    provider_id = "codex_sub"

    def __init__(self, model: str = "gpt-6.1-terra", effort: str = "none"):
        self.cli = shutil.which("codex")
        if not self.cli:
            raise RuntimeError("Codex CLI (`codex`) not found in PATH.")
        self.model = model
        self.effort = effort if effort in ("none", "low", "medium") else "none"
        self._sys_prompt = ""
        self._history: list[str] = []
        self._schema_file = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
        json.dump(ACTION_JSON_SCHEMA, self._schema_file)
        self._schema_file.close()
        # Warm persistent `codex app-server` JSON-RPC session (~1.4s warm turns vs ~6s cold CLI!)
        self._srv_proc: subprocess.Popen | None = None
        self._srv_buf: bytearray = bytearray()
        self._srv_disabled = False
        self._rpc_id = 0
        self._thread_id: str = ""
        self._thread_sys_sent = False
        self._prev_in_tok = 0
        self._prev_out_tok = 0

    def _disable_args(self) -> list[str]:
        out: list[str] = []
        for feat in _CODEX_DISABLE_FEATURES:
            out += ["--disable", feat]
        return out

    def _rpc_send(self, obj: dict[str, Any]) -> None:
        assert self._srv_proc is not None and self._srv_proc.stdin is not None
        self._srv_proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
        self._srv_proc.stdin.flush()

    def _rpc_recv_until(self, pred, timeout: float = 45.0) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        assert self._srv_proc is not None and self._srv_proc.stdout is not None
        import select
        t0 = time.perf_counter()
        msgs: list[dict[str, Any]] = []
        fd = self._srv_proc.stdout.fileno()
        while time.perf_counter() - t0 < timeout:
            # First drain any complete lines already buffered in memory (no select race!)
            while b"\n" in self._srv_buf:
                nl = self._srv_buf.index(b"\n")
                raw_line = bytes(self._srv_buf[:nl]).decode("utf-8", errors="replace").strip()
                del self._srv_buf[: nl + 1]
                if not raw_line:
                    continue
                try:
                    m = json.loads(raw_line)
                except Exception:
                    continue
                msgs.append(m)
                if pred(m):
                    return m, msgs
            rem = max(0.05, timeout - (time.perf_counter() - t0))
            r, _, _ = select.select([fd], [], [], min(rem, 0.25))
            if not r:
                if self._srv_proc.poll() is not None:
                    break
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            self._srv_buf.extend(chunk)
        return None, msgs

    def _ensure_server(self) -> bool:
        if self._srv_disabled:
            return False
        if self._srv_proc is not None and self._srv_proc.poll() is None:
            return True
        self._stop_server()
        try:
            cmd = [
                self.cli, "app-server",
                *self._disable_args(),
                "-c", 'service_tier="fast"',
                "-c", f'model_reasoning_effort="{self.effort}"',
            ]
            self._srv_proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            self._srv_buf.clear()
            self._rpc_id += 1
            iid = self._rpc_id
            self._rpc_send({
                "jsonrpc": "2.0", "id": iid, "method": "initialize",
                "params": {"clientInfo": {"name": "livedesk", "version": "2.0"}, "capabilities": {}},
            })
            m, _ = self._rpc_recv_until(lambda x: x.get("id") == iid, timeout=8.0)
            if not m or "result" not in m:
                self._stop_server()
                self._srv_disabled = True
                return False
            self._rpc_send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
            return True
        except Exception:
            self._stop_server()
            self._srv_disabled = True
            return False

    def _start_thread(self, model: str) -> bool:
        if not self._ensure_server():
            return False
        try:
            self._rpc_id += 1
            rid = self._rpc_id
            self._rpc_send({
                "jsonrpc": "2.0", "id": rid, "method": "thread/start",
                "params": {
                    "model": model or self.model,
                    "cwd": tempfile.gettempdir(),
                    "ephemeral": True,
                    "approvalPolicy": "never",
                    "sandbox": "read-only",
                },
            })
            m, _ = self._rpc_recv_until(lambda x: x.get("id") == rid, timeout=8.0)
            tid = str(((m or {}).get("result") or {}).get("thread", {}).get("id") or "")
            if not tid:
                return False
            self._thread_id = tid
            self._thread_sys_sent = False
            self._prev_in_tok = 0
            self._prev_out_tok = 0
            return True
        except Exception:
            self._stop_server()
            return False

    def _stop_server(self) -> None:
        if self._srv_proc is not None:
            try:
                if self._srv_proc.stdin:
                    self._srv_proc.stdin.close()
                self._srv_proc.terminate()
                self._srv_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._srv_proc.kill()
                except Exception:
                    pass
            self._srv_proc = None
        self._thread_id = ""
        self._thread_sys_sent = False

    def reset_task(self, sys_prompt: str) -> None:
        self._sys_prompt = sys_prompt
        self._history = []
        self._thread_id = ""
        self._thread_sys_sent = False
        self._prev_in_tok = 0
        self._prev_out_tok = 0
        # Pre-warm server & thread cleanly (~70ms when warm)
        if not self._srv_disabled:
            self._start_thread(self.model)

    def _step_app_server(self, prompt_text: str, jpeg: bytes | None, model: str) -> TurnResult | None:
        if not self._thread_id:
            if not self._start_thread(model or self.model):
                return None
        t0 = time.perf_counter()
        tmp_img = None
        try:
            schema_note = (
                '\nIMPORTANT: Return ONLY JSON matching {"actions":[{"tool":"<name>","args_json":"<JSON-encoded args object>"}]}. '
                'Do NOT invoke any shell/filesystem/browser built-in tools.'
            )
            if not self._thread_sys_sent:
                text_body = f"{self._sys_prompt}{schema_note}\n\n{prompt_text}"
                self._thread_sys_sent = True
            else:
                text_body = prompt_text

            items: list[dict[str, Any]] = []
            if jpeg:
                tmp_img = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
                tmp_img.write(jpeg)
                tmp_img.close()
                items.append({"type": "localImage", "path": tmp_img.name})
            items.append({"type": "text", "text": text_body})

            self._rpc_id += 1
            rid = self._rpc_id
            self._rpc_send({
                "jsonrpc": "2.0", "id": rid, "method": "turn/start",
                "params": {
                    "threadId": self._thread_id,
                    "model": model or self.model,
                    "effort": self.effort,
                    "outputSchema": ACTION_JSON_SCHEMA,
                    "input": items,
                },
            })
            done_m, all_m = self._rpc_recv_until(
                lambda x: x.get("method") == "turn/completed" or (x.get("id") == rid and "error" in x),
                timeout=45.0,
            )
            if done_m is None or "error" in done_m:
                self._stop_server()
                return None

            raw_text = ""
            for m in all_m:
                if m.get("method") == "item/completed":
                    item = (m.get("params") or {}).get("item") or {}
                    if item.get("type") == "agentMessage":
                        t = str(item.get("text") or "").strip()
                        if t:
                            raw_text = t

            in_tok = out_tok = 0
            for m in reversed(all_m):
                if m.get("method") == "thread/tokenUsage/updated":
                    tu = ((m.get("params") or {}).get("tokenUsage") or {})
                    last = tu.get("last") or {}
                    if last:
                        in_tok = int(last.get("inputTokens", 0) or 0)
                        out_tok = int(last.get("outputTokens", 0) or 0)
                    else:
                        tot = tu.get("total") or {}
                        tot_in = int(tot.get("inputTokens", 0) or 0)
                        tot_out = int(tot.get("outputTokens", 0) or 0)
                        in_tok = max(0, tot_in - self._prev_in_tok)
                        out_tok = max(0, tot_out - self._prev_out_tok)
                        self._prev_in_tok = tot_in
                        self._prev_out_tok = tot_out
                    break

            calls = parse_action_json(raw_text)
            if calls:
                self._history.append(" -> ".join(f"{n}({a})" for n, a in calls))
            dt = (time.perf_counter() - t0) * 1000.0
            return TurnResult(calls=calls, in_tokens=in_tok, out_tokens=out_tok, first_action_ms=dt, raw_text=raw_text)
        except Exception:
            self._stop_server()
            return None
        finally:
            if tmp_img and os.path.exists(tmp_img.name):
                try:
                    os.unlink(tmp_img.name)
                except Exception:
                    pass

    def step(self, prompt_text: str, jpeg: bytes | None, model: str) -> TurnResult:
        # Fast path: warm persistent `codex app-server` (~1.4s warm turns, prompt cached!)
        if not self._srv_disabled:
            res_srv = self._step_app_server(prompt_text, jpeg, model)
            if res_srv is not None:
                return res_srv

        # Fallback: stripped one-shot `codex exec`
        t0 = time.perf_counter()
        tmp_img = None
        try:
            cmd = [
                self.cli, "exec",
                "-C", tempfile.gettempdir(),
                "--ephemeral",
                "--skip-git-repo-check",
                "--no-subagents",
                "--ignore-user-config",
                "--ignore-rules",
                *self._disable_args(),
                "--sandbox", "read-only",
                "--output-schema", self._schema_file.name,
                "-c", 'service_tier="fast"',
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
                        t = str(item.get("text") or "").strip()
                        if t:
                            raw_text = t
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
        self._stop_server()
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
