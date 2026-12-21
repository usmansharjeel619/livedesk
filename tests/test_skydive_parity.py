"""Comprehensive offline automated tests for Skydive-parity & Pure M&K features.

Runs deterministically without display, microphone, accounts, network, or real desktop input.
Uses QT_QPA_PLATFORM=offscreen for Qt widget & QPainter tests.
"""
from __future__ import annotations

import asyncio
import ctypes
import inspect
import io
import json
import os
import queue
import select
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from poltermouse import safety_policy, tools
from poltermouse.audio import AudioIO
from poltermouse.backends import (
    BaseBackend,
    ClaudeCodeBackend,
    CodexSubBackend,
    DeepSeekApiBackend,
    GeminiApiBackend,
    GeminiSubBackend,
    TurnResult,
)
from poltermouse.config import (
    PoltermouseConfig, _DPAPI_PREFIX, _protect_secret, _unprotect_secret, migrate_user_data,
)
from poltermouse.desktop import WindowInfo
from poltermouse.dom_bridge import ChromeDOMBridge, _is_loopback_cdp_ws
from poltermouse.executor import ActionRejected
from poltermouse.local_voice import LocalVoiceSession
from poltermouse.macros import MacroCache
from poltermouse.overlay import Overlay, _parse_monitor_rect
from poltermouse.platform_win import (
    AGENT_INPUT_SIGNATURE,
    KEYEVENTF_KEYUP,
    MOUSEEVENTF_LEFTUP,
    WinExecutor,
    _INPUT,
    _split_key_combo,
)
from poltermouse.regions import Region
from poltermouse.screen import ScreenFeed
from poltermouse.skydive import SkydiveEngine, TaskCheckpoint, ViewFrame
from poltermouse.themes import THEMES
from poltermouse.voice import GPTLiveSession, _format_tool_toast


def _make_mock_feed(
    screen_x: int = 0,
    screen_y: int = 0,
    screen_w: int = 1920,
    screen_h: int = 1080,
    scale: float = 2.0,
) -> Mock:
    feed = Mock()
    feed.screen_x = screen_x
    feed.screen_y = screen_y
    feed.screen_w = screen_w
    feed.screen_h = screen_h
    feed.scale = scale
    feed.model_h = round(screen_h / scale)
    feed.start.return_value = feed
    feed.monitor_rect.return_value = (screen_x, screen_y, screen_w, screen_h)
    feed.wait_adaptive.return_value = (0.0, True)
    feed.last_change.return_value = 0.0
    feed.crop_screen_rect.return_value = (np.zeros((100, 100, 4), np.uint8), 1.0)
    feed.crop_native_rect.return_value = (np.zeros((100, 100, 4), np.uint8), 0)
    return feed


def _make_engine(
    *,
    pure_mouse_keyboard: bool = True,
    enable_overlay_tools: bool = True,
    use_overlay: bool = False,
    feed: Mock | None = None,
    wm: Mock | None = None,
    ex: Mock | None = None,
    backend: Mock | None = None,
    provider: str = "codex_sub",
) -> SkydiveEngine:
    f = feed or _make_mock_feed()
    w = wm or Mock()
    if wm is None:
        win = WindowInfo(10, "Editor", "notepad", 0, 0, 1000, 700, True)
        w.list_windows.return_value = [win]
        w.active_window.return_value = win
    e = ex or Mock()
    b = backend or Mock()
    if backend is None:
        b.step.return_value = TurnResult(calls=[("done", {"summary": "ok"})])
    with patch.multiple(
        "poltermouse.skydive",
        ScreenFeed=Mock(return_value=f),
        create_desktop_wm=Mock(return_value=w),
        create_executor=Mock(return_value=e),
        create_clipboard=Mock(),
        create_backend=Mock(return_value=b),
    ):
        eng = SkydiveEngine(
            provider=provider,
            use_overlay=use_overlay,
            use_safety=False,
            use_dom_bridge=True,
            use_macros=True,
            pure_mouse_keyboard=pure_mouse_keyboard,
            enable_overlay_tools=enable_overlay_tools,
        )
    return eng


def _ensure_qapp():
    from PyQt5 import QtWidgets

    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


class _FakeOverlay:
    """In-memory stand-in for Overlay to inspect IPC calls without spawning subprocesses."""

    def __init__(self, monitor_rect=None):
        self._replace_system_cursor = True
        self._monitor_rect = monitor_rect
        self._ann_seq = 0
        self._ann_lock = threading.Lock()
        self.sent: list[dict] = []

    def _send(self, **msg) -> None:
        self.sent.append(msg)

    _next_ann_id = Overlay._next_ann_id
    status = Overlay.status
    cursor_active = Overlay.cursor_active
    cursor_move = Overlay.cursor_move
    ripple = Overlay.ripple
    annotate = Overlay.annotate
    draw = Overlay.draw
    draw_screen = Overlay.draw_screen
    erase = Overlay.erase
    clear_annotations = Overlay.clear_annotations
    set_monitor_rect = Overlay.set_monitor_rect


# ---------------------------------------------------------------------------
# 1. Pure Mouse & Keyboard mode (default ON) & toggle
# ---------------------------------------------------------------------------
class PureMKModeTests(unittest.TestCase):
    def test_config_defaults_pure_mk_overlay_and_confirm(self):
        cfg = PoltermouseConfig()
        self.assertTrue(cfg.pure_mouse_keyboard)
        self.assertTrue(cfg.enable_overlay_tools)
        self.assertTrue(cfg.confirm_risky_actions)

    def test_engine_default_disables_dom_and_macros_and_filters_tools(self):
        eng = _make_engine()
        self.addCleanup(eng.close)
        self.assertTrue(eng.pure_mouse_keyboard)
        self.assertIsNone(eng.dom)
        self.assertIsNone(eng.macros)

        names = {t["name"] for t in tools.select_skydive_tools(pure_mouse_keyboard=True)}
        expected = {
            "click", "dclick", "rclick", "drag", "scroll", "type", "key", "wait", "done",
            "fill", "zoom",
            "draw_screen", "erase_screen_drawing", "clear_screen_drawings", "annotate",
        }
        self.assertEqual(names, expected)
        for forbidden in (
            "open_app", "open_url", "focus_window", "close_window", "tile_window",
            "clipboard_get", "click_text", "fill_text", "paste",
            "dom_snapshot", "dom_click", "dom_fill", "dom_select", "dom_read",
        ):
            self.assertNotIn(forbidden, names)

    def test_exec_tool_and_live_tool_reject_shortcuts_in_pure_mk(self):
        eng = _make_engine(pure_mouse_keyboard=True)
        self.addCleanup(eng.close)
        vf = ViewFrame(b"x", 960, 540, (0, 0), 2.0, "Full", False, 0.0)

        for shortcut, args in (
            ("open_url", {"url": "https://example.com"}),
            ("open_app", {"app": "calc"}),
            ("dom_click", {"id": 1}),
            ("click_text", {"target": "OK"}),
        ):
            with self.assertRaises(ActionRejected) as ctx:
                eng._exec_tool(shortcut, args, vf, 0)
            self.assertIn("Pure Mouse & Keyboard", str(ctx.exception))

            msg = eng.exec_live_video_tool(shortcut, args)
            self.assertIsInstance(msg, str)
            self.assertIn("disabled in Pure Mouse & Keyboard", msg)

    def test_local_start_bypassed_in_pure_mk_except_clear_drawings(self):
        win = WindowInfo(8, "Spring Notes", "qt", 0, 0, 800, 600, True)
        wm = Mock()
        wm.list_windows.return_value = [win]
        wm.active_window.return_value = win
        backend = Mock()
        backend.step.return_value = TurnResult(calls=[("done", {"summary": "via model"})])
        eng = _make_engine(pure_mouse_keyboard=True, wm=wm, backend=backend)
        self.addCleanup(eng.close)
        eng.overlay = _FakeOverlay()

        vf = ViewFrame(b"fake", 960, 540, (0, 0), 2.0, "Full", False, 0.0)
        eng._capture_view = Mock(return_value=(vf, [win], win))

        # Switching window must NOT hit local fast path in Pure M&K mode.
        rep = eng.run_task("Switch to Spring Notes")
        self.assertTrue(rep.completed)
        backend.step.assert_called()
        wm.focus_window.assert_not_called()

        # Clear screen drawings IS allowed as local fast path when overlay tools are enabled.
        eng._overlay_tools_enabled = True
        backend.step.reset_mock()
        rep_clr = eng.run_task("clear screen drawings")
        self.assertTrue(rep_clr.completed)
        self.assertEqual(rep_clr.steps[0].model, "local")
        backend.step.assert_not_called()
        self.assertTrue(any(m.get("cmd") == "clear_annotations" for m in eng.overlay.sent))

    def test_live_session_tool_selection_default_and_toggle(self):
        v_mk = GPTLiveSession("", on_direct_tool=lambda n, a: "ok", enable_mic=False, enable_speaker=False)
        mk_names = {t["name"] for t in v_mk._build_live_session_cfg(True, True)["delegation"]["responses"]["tools"]}
        self.assertTrue(v_mk.pure_mouse_keyboard)
        for req in ("click", "dclick", "rclick", "drag", "scroll", "fill", "type", "key", "wait",
                    "zoom", "draw_screen", "erase_screen_drawing", "clear_screen_drawings",
                    "annotate", "read_screen", "stop_desktop_task"):
            self.assertIn(req, mk_names)
        for forbidden in ("dom_snapshot", "dom_click", "dom_fill", "dom_select", "dom_read",
                          "click_text", "fill_text", "open_app", "open_url", "close_window"):
            self.assertNotIn(forbidden, mk_names)

        v_full = GPTLiveSession("", on_direct_tool=lambda n, a: "ok", enable_mic=False, enable_speaker=False,
                                pure_mouse_keyboard=False)
        full_names = {t["name"] for t in v_full._build_live_session_cfg(True, True)["delegation"]["responses"]["tools"]}
        for expected in ("dom_snapshot", "dom_click", "click_text", "fill_text", "open_app", "open_url", "close_window"):
            self.assertIn(expected, full_names)


# ---------------------------------------------------------------------------
# 2. Multi-action batching, low/no reasoning & zoom/crosshair accuracy fallback
# ---------------------------------------------------------------------------
class BatchingAndBackendsTests(unittest.TestCase):
    def test_multi_action_batch_executes_all_then_halts_on_error(self):
        ex = Mock()
        backend = Mock()
        backend.step.side_effect = [
            TurnResult(calls=[
                ("click", {"x": 100, "y": 100}),
                ("type", {"text": "hello", "enter": False}),
                ("key", {"keys": "Tab"}),
                ("done", {"summary": "batched"}),
            ]),
        ]
        eng = _make_engine(ex=ex, backend=backend)
        self.addCleanup(eng.close)
        win = WindowInfo(10, "Editor", "notepad", 0, 0, 1000, 700, True)
        vf = ViewFrame(b"fake", 960, 540, (0, 0), 2.0, "Full", False, 0.0)
        eng._capture_view = Mock(return_value=(vf, [win], win))

        rep = eng.run_task("Type hello and tab", max_steps=3)
        self.assertTrue(rep.completed)
        kinds = [c.args[0]["type"] for c in ex.run.call_args_list]
        self.assertEqual(kinds, ["click", "type", "key"])

        # Now halt immediately on ActionRejected / disabled shortcut inside a batch
        ex.run.reset_mock()
        backend.step.side_effect = [
            TurnResult(calls=[
                ("click", {"x": 50, "y": 50}),
                ("open_url", {"url": "https://blocked.example"}),
                ("type", {"text": "never"}),
                ("done", {"summary": "nope"}),
            ]),
        ]
        rep2 = eng.run_task("Try blocked batch", max_steps=1)
        self.assertFalse(rep2.completed)
        kinds2 = [c.args[0]["type"] for c in ex.run.call_args_list]
        self.assertEqual(kinds2, ["click"])

    def test_gemini_api_header_key_and_zero_thinking_budget(self):
        fake_resp = Mock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": '{"actions":[{"tool":"done","args":{"summary":"ok"}}]}'}]}}],
            "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 8},
        }
        fake_client = Mock(is_closed=False)
        fake_client.post.return_value = fake_resp

        with patch("poltermouse.backends.httpx.Client", return_value=fake_client):
            be = GeminiApiBackend(api_key="AIzaTestKey123456789012345", model="gemini-2.5-flash", effort="none")
            be.reset_task("sys")
            res = be.step("click it", b"jpeg", "gemini-2.5-flash")

        self.assertEqual(res.calls, [("done", {"summary": "ok"})])
        url = fake_client.post.call_args.args[0]
        kwargs = fake_client.post.call_args.kwargs
        self.assertNotIn("?key=", url)
        self.assertEqual(kwargs["headers"]["x-goog-api-key"], "AIzaTestKey123456789012345")
        self.assertEqual(kwargs["json"]["generationConfig"]["thinkingConfig"]["thinkingBudget"], 0)

    def test_codex_rpc_recv_until_uses_queue_not_select(self):
        with patch("poltermouse.backends.shutil.which", return_value="codex"):
            be = CodexSubBackend(model="gpt-6-luna", effort="none")
        self.addCleanup(be.close)

        proc = Mock()
        proc.poll.return_value = None
        proc.stdout = io.StringIO('{"id": 1, "method": "note"}\n{"id": 2, "result": {"ok": true}}\n')
        be._srv_proc = proc
        be._start_reader(proc)

        with patch.object(select, "select", side_effect=AssertionError("select.select must not be used")):
            matched, all_msgs = be._rpc_recv_until(lambda m: m.get("id") == 2, timeout=2.0)

        self.assertEqual(matched, {"id": 2, "result": {"ok": True}})
        self.assertEqual(len(all_msgs), 2)

    def test_base_and_concrete_backends_cancel_cleanly(self):
        base = BaseBackend()
        self.assertFalse(base._cancelled)
        base.cancel()
        self.assertTrue(base._cancelled)

        fake_client = Mock(is_closed=False)
        with patch("poltermouse.backends.httpx.Client", return_value=fake_client):
            g = GeminiApiBackend(api_key="AIzaTestKey123456789012345")
            g.cancel()
            self.assertTrue(g._cancelled)
            fake_client.close.assert_called()

        fake_client2 = Mock(is_closed=False)
        with patch("poltermouse.backends.httpx.Client", return_value=fake_client2):
            d = DeepSeekApiBackend(api_key="sk-deepseek-test-1234567890")
            d.cancel()
            self.assertTrue(d._cancelled)
            fake_client2.close.assert_called()

        with patch("poltermouse.backends.shutil.which", return_value="claude"):
            c = ClaudeCodeBackend()
            session = Mock()
            c._proc = session
            c.cancel()
            self.assertTrue(c._cancelled)
            session.close.assert_called_once()

        with patch("poltermouse.backends.shutil.which", return_value="codex"):
            cx = CodexSubBackend()
            self.addCleanup(cx.close)
            cx_exec = Mock()
            cx._exec_proc = cx_exec
            cx.cancel()
            self.assertTrue(cx._cancelled)
            cx_exec.terminate.assert_called_once()

        with patch("poltermouse.backends.shutil.which", side_effect=["gemini", None]):
            gs = GeminiSubBackend()
            self.addCleanup(gs.close)
            gs_proc = Mock()
            gs._active_proc = gs_proc
            gs.cancel()
            self.assertTrue(gs._cancelled)
            gs_proc.terminate.assert_called_once()

    def test_zoom_fallback_and_miss_recovery_omits_click_text_in_pure_mk(self):
        feed = _make_mock_feed(screen_w=1920, screen_h=1080, scale=2.0)
        feed.wait_adaptive.return_value = (0.0, False)  # force NO_VISUAL_CHANGE
        ex = Mock()
        seen_prompts: list[str] = []

        def fake_step(prompt_text, jpeg, model):
            seen_prompts.append(prompt_text)
            if len(seen_prompts) == 1:
                return TurnResult(calls=[("click", {"x": 200, "y": 150})])
            if len(seen_prompts) == 2:
                return TurnResult(calls=[("zoom", {"x": 200, "y": 150})])
            return TurnResult(calls=[("done", {"summary": "done"})])

        backend = Mock()
        backend.step.side_effect = fake_step
        eng = _make_engine(pure_mouse_keyboard=True, feed=feed, ex=ex, backend=backend)
        self.addCleanup(eng.close)

        win = WindowInfo(10, "Editor", "notepad", 0, 0, 1000, 700, True)
        vf = ViewFrame(b"fake", 960, 540, (0, 0), 2.0, "Full", False, 0.0)
        eng._capture_view = Mock(return_value=(vf, [win], win))

        # Direct zoom tool works in Pure M&K mode
        desc, kind, _ = eng._exec_tool("zoom", {"x": 200, "y": 150}, vf, 0)
        self.assertEqual(kind, "zoom")
        self.assertIn("1:1 crop queued", desc)
        self.assertEqual(eng._pending_zoom_xy, (400, 300))

        # Run loop miss recovery prompt must suggest zoom(x,y) and NOT click_text
        eng._pending_zoom_xy = None
        rep = eng.run_task("Click tiny icon", max_steps=3)
        self.assertTrue(rep.completed)
        self.assertGreaterEqual(len(seen_prompts), 2)
        self.assertIn("zoom(x,y)", seen_prompts[1])
        self.assertNotIn("click_text", seen_prompts[1])


# ---------------------------------------------------------------------------
# 3. Windows input fidelity, multi-monitor/DPI, pause/resume, abort & close
# ---------------------------------------------------------------------------
class WinInputAndMultiMonitorTests(unittest.TestCase):
    def _make_win_executor(self, *, send_return=None, vx=0, vy=0, cx=1920, cy=1080):
        sent_events: list[_INPUT] = []

        def fake_send_input(count, arr_ptr, cb_size):
            if send_return is not None:
                return send_return
            items = ctypes.cast(arr_ptr, ctypes.POINTER(_INPUT * count)).contents
            for i in range(count):
                copied = _INPUT()
                ctypes.memmove(ctypes.byref(copied), ctypes.byref(items[i]), ctypes.sizeof(_INPUT))
                sent_events.append(copied)
            return count

        def fake_metrics(idx):
            return {76: vx, 77: vy, 78: cx, 79: cy}.get(idx, 0)

        user32 = Mock()
        user32.SendInput.side_effect = fake_send_input
        user32.GetSystemMetrics.side_effect = fake_metrics
        user32.GetAsyncKeyState.return_value = 0
        user32.VkKeyScanW.return_value = -1

        with patch("poltermouse.platform_win.enable_windows_dpi_awareness"):
            ex = WinExecutor(scale=1.0, allow_keys=True)
        ex._user32 = user32
        return ex, user32, sent_events

    def test_split_key_combo_handles_literal_plus(self):
        self.assertEqual(_split_key_combo("ctrl++"), ["ctrl", "+"])
        self.assertEqual(_split_key_combo("+"), ["+"])
        self.assertEqual(_split_key_combo("ctrl+shift+s"), ["ctrl", "shift", "s"])
        self.assertEqual(_split_key_combo(""), [])

    def test_norm_abs_negative_multi_monitor_origin(self):
        # Secondary 1920x1080 monitor left of primary: virtual screen [-1920, 0] size 3840x1080
        ex, _, _ = self._make_win_executor(vx=-1920, vy=0, cx=3840, cy=1080)
        self.assertEqual(ex._norm_abs(-1920, 0), (0, 0))
        self.assertEqual(ex._norm_abs(1919, 1079), (65535, 65535))
        mx, my = ex._norm_abs(0, 540)
        self.assertAlmostEqual(mx, round(1920 * 65535 / 3839), delta=1)
        self.assertAlmostEqual(my, round(540 * 65535 / 1079), delta=1)

    def test_send_input_signature_and_uipi_block(self):
        ex, _, events = self._make_win_executor()
        ex.run({"type": "click", "x": 100, "y": 200})
        self.assertGreaterEqual(len(events), 3)
        for ev in events:
            if ev.type == 0:
                self.assertEqual(ev.u.mi.dwExtraInfo, AGENT_INPUT_SIGNATURE)
            elif ev.type == 1:
                self.assertEqual(ev.u.ki.dwExtraInfo, AGENT_INPUT_SIGNATURE)

        # UIPI block: SendInput returns 0 -> ActionRejected
        ex_blk, _, _ = self._make_win_executor(send_return=0)
        with self.assertRaises(ActionRejected) as ctx:
            ex_blk.run({"type": "click", "x": 10, "y": 10})
        self.assertIn("UIPI", str(ctx.exception))

    def test_held_state_tracking_release_all_and_smooth_drag(self):
        ex, user32, events = self._make_win_executor()
        # Simulate stuck held button + held VK
        ex._held_buttons.add("left")
        ex._held_vks.add((0x11, False))
        ex.release_all()
        self.assertEqual(len(ex._held_buttons), 0)
        self.assertEqual(len(ex._held_vks), 0)
        self.assertTrue(any(e.type == 0 and (e.u.mi.dwFlags & MOUSEEVENTF_LEFTUP) for e in events))
        self.assertTrue(any(e.type == 1 and e.u.ki.wVk == 0x11 and (e.u.ki.dwFlags & KEYEVENTF_KEYUP) for e in events))

        # Smooth multi-step drag produces multiple intermediate move events and releases button
        events.clear()
        with patch("poltermouse.platform_win.time.sleep"):
            ex.run({"type": "drag", "path": [(10, 20), (150, 220)]})
        move_events = [e for e in events if e.type == 0 and (e.u.mi.dwFlags & 0x0001)]
        self.assertGreaterEqual(len(move_events), 15)  # start + 14 intermediate steps
        self.assertEqual(len(ex._held_buttons), 0)
        self.assertTrue(any(e.type == 0 and (e.u.mi.dwFlags & MOUSEEVENTF_LEFTUP) for e in events))

    def test_multi_monitor_negative_origin_roundtrip_and_clamp(self):
        mon = (-1920, 0, 1920, 1080)
        self.assertEqual(Region.clamp((-2000, -50, 500, 300), mon), (-1920, 0, 420, 250))
        self.assertEqual(Region.clamp((-100, 900, 400, 400), mon), (-100, 900, 100, 180))

        feed = ScreenFeed(960, start_active=False)
        feed.screen_x, feed.screen_y = -1920, 0
        feed.screen_w, feed.screen_h = 1920, 1080
        feed.scale = 2.0
        sx, sy = feed.to_screen(200, 150)
        self.assertEqual((sx, sy), (-1520, 300))
        self.assertEqual(feed.from_screen(sx, sy), (200, 150))

        eng_feed = _make_mock_feed(screen_x=-1920, screen_y=0, screen_w=1920, screen_h=1080, scale=2.0)
        eng = _make_engine(feed=eng_feed)
        self.addCleanup(eng.close)
        vf = ViewFrame(b"fake", 960, 540, (-1920, 0), 2.0, "Secondary", False, 0.0)
        self.assertEqual(eng._to_screen_xy(100, 50, vf), (-1720, 100))
        self.assertEqual(eng._to_model_xy(100, 50, vf), (100, 50))

    def test_pause_resume_checkpoint_abort_and_close(self):
        feed = _make_mock_feed()
        ex = Mock()
        backend = Mock()
        backend.step.return_value = TurnResult(calls=[("done", {"summary": "resumed ok"})])
        eng = _make_engine(feed=feed, ex=ex, backend=backend)
        eng.overlay = _FakeOverlay()

        eng._live_task_ctx = {
            "task": "Finish form",
            "step": 2,
            "max_steps": 10,
            "last_actions": ["click(10,20)"],
            "history": ["s1: click(10,20) [CHANGED]"],
        }

        with patch("poltermouse.skydive.restore_system_cursors") as mock_restore:
            eng.pause_task("User pressed pause")
            self.assertTrue(eng.is_paused)
            self.assertFalse(eng._pause_event.is_set())
            ex.release_all.assert_called()
            mock_restore.assert_called()
            self.assertIsNotNone(eng.last_checkpoint)
            self.assertEqual(eng.last_checkpoint.task, "Finish form")
            self.assertEqual(eng.last_checkpoint.step, 2)

        # Resume clears indefinite pause
        eng.resume_task()
        self.assertFalse(eng.is_paused)
        self.assertTrue(eng._pause_event.is_set())

        # resume_from_checkpoint seeds prior history & note
        seen_prompts: list[str] = []

        def cap_step(txt, jpeg, model):
            seen_prompts.append(txt)
            return TurnResult(calls=[("done", {"summary": "resumed"})])

        backend.step.side_effect = cap_step
        win = WindowInfo(10, "Editor", "notepad", 0, 0, 1000, 700, True)
        vf = ViewFrame(b"fake", 960, 540, (0, 0), 2.0, "Full", False, 0.0)
        eng._capture_view = Mock(return_value=(vf, [win], win))
        rep = eng.resume_from_checkpoint(extra_instruction="Now press Save", max_steps=3)
        self.assertTrue(rep.completed)
        self.assertTrue(any("s1: click(10,20)" in p for p in seen_prompts))
        self.assertTrue(any("Now press Save" in p for p in seen_prompts))

        # abort calls ex.release_all() and backend.cancel()
        ex.release_all.reset_mock()
        backend.cancel.reset_mock()
        eng.abort("Stop test")
        ex.release_all.assert_called()
        backend.cancel.assert_called()

        # close stops ScreenFeed capture
        eng.close()
        self.assertTrue(feed.close.called or feed.stop.called)


# ---------------------------------------------------------------------------
# 4. On-screen annotations (cursor_art.py + overlay.py)
# ---------------------------------------------------------------------------
class AnnotationAndOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_qpainter_renders_all_kinds_across_all_themes(self):
        from PyQt5 import QtGui
        from poltermouse.cursor_art import CalloutAnnotation, draw_annotations

        now = 100.0
        anns = [
            CalloutAnnotation(x=60, y=80, label="Note text", born=now - 1, kind="text", color="amber", size=18, id="a1"),
            CalloutAnnotation(x=100, y=140, born=now - 1, kind="pen", color="coral", size=4,
                              points=[(100, 140), (140, 160), (180, 145)], id="a2"),
            CalloutAnnotation(x=100, y=190, born=now - 1, kind="freehand", color="violet", size=3,
                              points=[(100, 190), (130, 210), (170, 200)], id="a3"),
            CalloutAnnotation(x=80, y=240, x2=240, y2=240, born=now - 1, kind="marker", color="yellow", size=20, id="a4"),
            CalloutAnnotation(x=300, y=80, w=200, h=110, born=now - 1, kind="background", color="ink", opacity=0.45, id="a5"),
            CalloutAnnotation(x=380, y=260, label="Target", born=now - 1, kind="circle", color="emerald", size=30, id="a6"),
            CalloutAnnotation(x=460, y=100, x2=600, y2=180, label="Box", born=now - 1, kind="box", color="sky", id="a7"),
            CalloutAnnotation(x=520, y=280, x2=640, y2=320, label="Here", born=now - 1, kind="arrow", color="red", id="a8"),
            CalloutAnnotation(x=100, y=320, x2=280, y2=320, born=now - 1, kind="underline", color="white", id="a9"),
        ]

        for tid, theme in THEMES.items():
            img = QtGui.QImage(800, 500, QtGui.QImage.Format_ARGB32_Premultiplied)
            img.fill(0)
            painter = QtGui.QPainter(img)
            try:
                draw_annotations(painter, anns, now, theme)
            finally:
                painter.end()
            # Ensure something was actually rendered into the image
            bits = img.bits()
            bits.setsize(img.byteCount())
            arr = np.frombuffer(bits, dtype=np.uint8)
            self.assertGreater(int(arr.max()), 0, f"Theme {tid} produced blank render")

    def test_bounds_intersects_rect_and_overlay_eraser_ipc(self):
        from poltermouse.cursor_art import CalloutAnnotation, annotation_bounds, annotation_intersects_rect

        pen = CalloutAnnotation(x=100, y=100, kind="pen", points=[(100, 100), (200, 200)], size=4, id="p1")
        bx, by, bw, bh = annotation_bounds(pen)
        self.assertLessEqual(bx, 100)
        self.assertLessEqual(by, 100)
        self.assertGreaterEqual(bx + bw, 200)
        self.assertGreaterEqual(by + bh, 200)
        self.assertTrue(annotation_intersects_rect(pen, 140, 140, 20, 20))
        self.assertFalse(annotation_intersects_rect(pen, 400, 400, 30, 30))

        box = CalloutAnnotation(x=300, y=300, w=80, h=50, kind="box", id="b1")
        self.assertTrue(annotation_intersects_rect(box, 350, 320, 20, 20))
        self.assertFalse(annotation_intersects_rect(box, 10, 10, 40, 40))

        ov = _FakeOverlay()
        aid = ov.draw_screen("box", 10, 20, w=100, h=60, text="Hi", ann_id="custom-1")
        self.assertEqual(aid, "custom-1")
        ov.erase(ann_id="custom-1")
        ov.erase(x=10, y=20, w=50, h=50)
        ov.erase(undo_last=True)
        ov.clear_annotations()

        cmds = [m["cmd"] for m in ov.sent]
        self.assertEqual(cmds, ["draw", "erase", "erase", "erase", "clear_annotations"])
        self.assertEqual(ov.sent[1]["id"], "custom-1")
        self.assertEqual((ov.sent[2]["x"], ov.sent[2]["y"], ov.sent[2]["w"], ov.sent[2]["h"]), (10, 20, 50, 50))
        self.assertTrue(ov.sent[3]["undo_last"])

    def test_overlay_draw_and_erase_pointer_independent_and_outside_lock(self):
        eng = _make_engine(use_overlay=False, enable_overlay_tools=True)
        self.addCleanup(eng.close)
        eng._overlay_tools_enabled = True
        ov = _FakeOverlay()
        eng.overlay = ov

        # Hold _live_exec_lock on main thread — overlay tools MUST NOT deadlock or block!
        acquired = eng._live_exec_lock.acquire(blocking=False)
        self.assertTrue(acquired)
        try:
            res_holder: list = []

            def worker():
                res_holder.append(eng.exec_live_video_tool("draw_screen", {
                    "kind": "text", "x": 100, "y": 100, "x2": 0, "y2": 0, "w": 0, "h": 0,
                    "text": "Hello", "color": "amber", "size": 18, "duration_s": 5.0,
                    "id": "d1", "points": "", "opacity": 1.0,
                }))
                res_holder.append(eng.exec_live_video_tool("erase_screen_drawing", {
                    "id": "d1", "x": 0, "y": 0, "w": 0, "h": 0, "undo_last": False,
                }))

            t = threading.Thread(target=worker)
            t.start()
            t.join(timeout=2.0)
            self.assertFalse(t.is_alive(), "Overlay tool deadlocked on _live_exec_lock")
            self.assertEqual(len(res_holder), 2)
        finally:
            eng._live_exec_lock.release()

        # Pointer must never be activated by draw/erase
        self.assertFalse(any(m.get("cmd") == "cursor_active" for m in ov.sent))

    def test_parse_monitor_rect_and_dpi_local_mapping(self):
        self.assertEqual(_parse_monitor_rect("-1920,0,1920,1080"), (-1920, 0, 1920, 1080))
        self.assertEqual(_parse_monitor_rect(" 0, 0, 2560, 1440 "), (0, 0, 2560, 1440))
        self.assertIsNone(_parse_monitor_rect("bad"))
        self.assertIsNone(_parse_monitor_rect("0,0,0,1080"))
        self.assertIsNone(_parse_monitor_rect(None))

        # Verify Overlay stores & forwards monitor_rect cleanly
        ov = _FakeOverlay(monitor_rect=(-1920, 0, 1920, 1080))
        ov.set_monitor_rect(-1920, 0, 1920, 1080)
        self.assertEqual(ov._monitor_rect, (-1920, 0, 1920, 1080))
        self.assertEqual(ov.sent[-1], {"cmd": "config", "monitor_rect": [-1920, 0, 1920, 1080]})


# ---------------------------------------------------------------------------
# 5. Voice & session cleanup (voice.py + local_voice.py + audio.py)
# ---------------------------------------------------------------------------
class VoiceAndSessionCleanupTests(unittest.IsolatedAsyncioTestCase):
    async def test_echo_gate_blocks_interrupt_while_speaking_but_clears_playback(self):
        interrupts = []
        v = GPTLiveSession(
            "",
            on_speech_interrupt=lambda: interrupts.append(1),
            enable_mic=False,
            enable_speaker=False,
        )
        v._task_active = True
        v.audio._speaking_until = time.perf_counter() + 2.0
        self.assertTrue(v.audio.is_speaking)

        v._handle_server_event({"type": "session.input_audio.speech_started"}, 0)
        # Playback MUST be cleared, yet echo gate must suppress on_speech_interrupt
        self.assertFalse(v.audio.is_speaking)
        self.assertEqual(interrupts, [])

        # Now that speaker is quiet, a real speech_started DOES interrupt
        v._handle_server_event({"type": "session.input_audio.speech_started"}, 0)
        self.assertEqual(interrupts, [1])

    async def test_direct_mode_barge_in_and_resume_timer_cancellation(self):
        paused, resumed, stopped = [], [], []
        v = GPTLiveSession(
            "",
            on_pause_task=lambda: paused.append(1),
            on_resume_task=lambda: resumed.append(1),
            on_stop_task=lambda: stopped.append(1),
            enable_mic=False,
            enable_speaker=False,
        )
        v._loop = asyncio.get_running_loop()
        v._direct_task_active = True
        self.assertTrue(v.is_task_active)

        v._handle_server_event({"type": "session.input_audio.speech_started"}, 0)
        self.assertEqual(paused, [1])

        # Schedule delayed resume on speech_stopped, then cancel via speech_started
        v._handle_server_event({"type": "session.input_audio.speech_stopped"}, 0)
        self.assertIsNotNone(v._resume_handle)
        v._handle_server_event({"type": "session.input_audio.speech_started"}, 0)
        self.assertIsNone(v._resume_handle)

        # Schedule again and cancel via stop_actions()
        v._handle_server_event({"type": "session.input_audio.speech_stopped"}, 0)
        self.assertIsNotNone(v._resume_handle)
        v.stop_actions()
        await asyncio.sleep(0)
        self.assertIsNone(v._resume_handle)
        self.assertEqual(stopped, [1])

    async def test_stop_actions_keeps_session_and_stop_sends_session_close(self):
        stopped = []
        v = GPTLiveSession("", on_stop_task=lambda: stopped.append(1), enable_mic=False, enable_speaker=False)
        v._loop = asyncio.get_running_loop()
        v._send_q = asyncio.Queue()
        v._connected.set()

        # stop_actions locks direct calls without closing session; new response.created unlocks
        v.stop_actions()
        self.assertTrue(v._live_locked)
        self.assertFalse(v._stop_evt.is_set())
        v._handle_server_event({
            "type": "response.event",
            "delegation_id": "D1",
            "event": {"type": "response.created", "response": {"id": "r1"}},
        }, 0)
        self.assertFalse(v._live_locked)

        # stop() enqueues session.close BEFORE setting _stop_evt
        seen_stop_when_close_queued = []
        orig_enq = v._enqueue_nowait

        def spy_enq(item):
            if isinstance(item, dict) and item.get("type") == "session.close":
                seen_stop_when_close_queued.append(v._stop_evt.is_set())
            orig_enq(item)

        v._enqueue_nowait = spy_enq
        v._stop_evt.clear()
        v._closing = False
        # Run stop() on worker thread so event loop can process call_soon_threadsafe
        t = threading.Thread(target=v.stop)
        t.start()
        await asyncio.sleep(0.05)
        v._close_flushed.set()
        t.join(timeout=2.0)

        self.assertEqual(seen_stop_when_close_queued, [False])
        self.assertTrue(v._stop_evt.is_set())

    def test_local_voice_commands_provider_label_and_tts_interrupt_skips_tail(self):
        ran, paused, resumed, stopped, ended = [], [], [], [], []
        lv = LocalVoiceSession(
            on_run_task=lambda t: (ran.append(t), "done")[1],
            on_pause_task=lambda: (paused.append(1), "Paused")[1],
            on_resume_task=lambda: (resumed.append(1), "Resumed")[1],
            on_stop_task=lambda: (stopped.append(1), "Stopped")[1],
            on_end_session=lambda: ended.append(1),
            speak_replies=True,
            provider_label="Codex Sub",
        )
        self.assertEqual(lv.provider_label, "Codex Sub")
        lv._dispatch_utterance("pause")
        lv._dispatch_utterance("resume")
        lv._dispatch_utterance("stop")
        lv._dispatch_utterance("end session")
        self.assertEqual(paused, [1])
        self.assertEqual(resumed, [1])
        self.assertEqual(stopped, [1])
        self.assertEqual(ended, [1])

        # Interrupted TTS must NOT add the 350 ms echo tail
        mock_proc = Mock()
        mock_proc.wait.side_effect = lambda timeout=12.0: (lv._stop_tts(), 0)[1]
        with patch("poltermouse.local_voice.shutil.which", return_value="fake_tts"), \
             patch("poltermouse.local_voice.subprocess.Popen", return_value=mock_proc):
            lv._speak("Hello world")
        self.assertEqual(lv._tts_end_t, 0.0)
        self.assertFalse(lv.is_speaking)

    def test_tool_toast_redacts_typed_and_filled_text(self):
        t_type = _format_tool_toast("type", {"text": "super-secret-password", "enter": True})
        self.assertNotIn("super-secret-password", t_type)
        self.assertIn("<21 chars>", t_type)

        t_fill = _format_tool_toast("fill", {"x": 10, "y": 20, "text": "sk-1234567890abcdef123456", "enter": False})
        self.assertNotIn("sk-1234567890abcdef123456", t_fill)
        self.assertIn("<25 chars>", t_fill)

        t_other = _format_tool_toast("key", {"keys": "Bearer secret_token_value"})
        self.assertNotIn("secret_token_value", t_other)
        self.assertIn("[REDACTED]", t_other)


# ---------------------------------------------------------------------------
# 6. Security, Config DPAPI, DOM Bridge, Macros & Offscreen Qt UI
# ---------------------------------------------------------------------------
class SecurityConfigDomMacroTests(unittest.TestCase):
    def test_safety_policy_canonicalize_risk_redact_and_sensitive(self):
        self.assertEqual(safety_policy.canonicalize_key_combo("Control+Alt+Delete"), "ctrl+alt+delete")
        self.assertEqual(safety_policy.canonicalize_key_combo("ctrl++"), "ctrl++")
        self.assertEqual(safety_policy.canonicalize_key_combo("Shift+Control+S"), "ctrl+shift+s")

        # Risky keys
        self.assertTrue(safety_policy.assess_action_risk("key", {"keys": "Alt+F4"})[0])
        self.assertTrue(safety_policy.assess_action_risk("key", {"keys": "Ctrl+Shift+Delete"})[0])
        self.assertFalse(safety_policy.assess_action_risk("key", {"keys": "ctrl+l"})[0])

        # Risky POSIX & Windows commands
        for cmd in ("rm -rf /tmp/foo", "del /s /q C:\\temp", "Remove-Item foo -Recurse", "taskkill /f /im app.exe"):
            self.assertTrue(safety_policy.assess_action_risk("type", {"text": cmd})[0], f"Missed risky text: {cmd}")
        self.assertFalse(safety_policy.assess_action_risk("type", {"text": "hello world"})[0])
        self.assertTrue(safety_policy.assess_action_risk("type", {"text": "format c: /q"})[0])
        self.assertFalse(safety_policy.assess_action_risk(
            "type", {"text": "The report format covers the shutdown of the old model."})[0])

        # Destructive click labels flagged; benign ones allowed
        for lbl in ("Delete Account", "Pay now", "Confirm Order", "Empty Trash", "Buy now | Add to cart"):
            self.assertTrue(safety_policy.assess_action_risk("click", {}, target_label=lbl)[0], f"Missed label: {lbl}")
        for lbl in ("Settings", "Remove Filter", "Cancel", "Send", "Delete", "Format", "Insert | Format",
                    "Insert table", "Publish", "Share | Buy now"):
            self.assertFalse(safety_policy.assess_action_risk("click", {}, target_label=lbl)[0], f"False positive: {lbl}")

        # Secret redaction & detection
        raw = "key=sk-abcdefghijklmnop Bearer tok_1234567890 password=hunter2"
        red = safety_policy.redact_secrets(raw)
        self.assertNotIn("sk-abcdefghijklmnop", red)
        self.assertNotIn("tok_1234567890", red)
        self.assertNotIn("hunter2", red)
        self.assertTrue(safety_policy.contains_secret_or_sensitive_input("Your OTP code is 123456"))
        self.assertTrue(safety_policy.contains_secret_or_sensitive_input("hello", active_window="1Password Vault"))
        self.assertFalse(safety_policy.contains_secret_or_sensitive_input("Open Chrome", active_window="Desktop"))

    def test_config_dpapi_roundtrip_legacy_plaintext_and_history_filter(self):
        secret = "sk-test-dpapi-roundtrip-123456"
        if sys.platform == "win32":
            enc = _protect_secret(secret)
            self.assertTrue(enc.startswith(_DPAPI_PREFIX))
            self.assertEqual(_unprotect_secret(enc), secret)

        with tempfile.TemporaryDirectory() as d:
            cfg_path = Path(d) / "config.json"
            cfg = PoltermouseConfig(
                openai_api_key=secret,
                command_history=["Open Notepad", "type password=mysecretvalue"],
            )
            cfg.save(cfg_path)
            raw_json = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(raw_json["command_history"], ["Open Notepad"])
            if sys.platform == "win32":
                self.assertTrue(raw_json["openai_api_key"].startswith(_DPAPI_PREFIX))
            loaded = PoltermouseConfig.load(cfg_path)
            self.assertEqual(loaded.openai_api_key, secret)

            # Legacy plaintext file loads cleanly
            legacy = {"openai_api_key": "sk-legacy-plaintext-123456", "pure_mouse_keyboard": True}
            cfg_path.write_text(json.dumps(legacy), encoding="utf-8")
            loaded_legacy = PoltermouseConfig.load(cfg_path)
            self.assertEqual(loaded_legacy.openai_api_key, "sk-legacy-plaintext-123456")

    def test_dom_bridge_rejects_missing_origin_and_non_loopback_cdp(self):
        self.assertTrue(_is_loopback_cdp_ws("ws://127.0.0.1:9222/devtools/page/1"))
        self.assertTrue(_is_loopback_cdp_ws("ws://[::1]:9222/devtools/page/1"))
        self.assertFalse(_is_loopback_cdp_ws("ws://evil.example:9222/devtools/page/1"))
        self.assertFalse(_is_loopback_cdp_ws("ws://192.168.1.5:9222/devtools/page/1"))

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        bridge = ChromeDOMBridge(port=port, cdp_port=0).start()
        self.addCleanup(bridge.stop)

        # Send raw HTTP WebSocket upgrade with NO Origin header -> expect 403
        with socket.create_connection(("127.0.0.1", port), timeout=2.0) as sock:
            req = (
                f"GET / HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                f"Sec-WebSocket-Version: 13\r\n\r\n"
            )
            sock.sendall(req.encode("ascii"))
            resp = sock.recv(512).decode("latin-1", errors="replace")
        self.assertIn("403", resp.splitlines()[0])

    def test_macro_cache_refuses_secrets_and_destructive_actions(self):
        with tempfile.TemporaryDirectory() as d:
            mc = MacroCache(Path(d) / "macros.json")
            self.assertFalse(mc.record("Login with password=hunter2", [("open_app", {"app": "chrome"})]))
            self.assertFalse(mc.record("Clear logs", [("open_app", {"app": "cmd"}), ("type", {"text": "del /s /q foo"})]))
            self.assertFalse(mc.record("Save key", [("open_app", {"app": "notepad"}), ("type", {"text": "sk-abcdefghijkl123456"})]))
            self.assertEqual(mc.count(), 0)


class OffscreenQtUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_dock_state_transitions(self):
        from poltermouse.app import SkydiveDock

        dock = SkydiveDock(THEMES["graphite"])
        self.addCleanup(dock.close)
        for st in ("idle", "listening", "working", "paused", "error"):
            dock.set_dock_state(st, f"state={st}")
            self.assertEqual(dock.dock_state, st)
            self.assertEqual(dock.frame.property("state"), st)
            if st in ("working", "paused"):
                self.assertFalse(dock.btn_pause.isHidden())
                self.assertFalse(dock.btn_queue.isHidden())
            else:
                self.assertTrue(dock.btn_pause.isHidden())
                self.assertTrue(dock.btn_queue.isHidden())

    def test_settings_dialog_pure_mk_disables_dom_and_isolated_eye_toggle(self):
        from PyQt5 import QtWidgets
        from poltermouse.app import SettingsDialog

        cfg = PoltermouseConfig()
        with patch("poltermouse.app.list_input_devices", return_value=[]), \
             patch("poltermouse.app.check_mic_health", return_value=""):
            dlg = SettingsDialog(cfg, THEMES["graphite"])
        self.addCleanup(dlg.close)

        # Default Pure M&K is ON and disables DOM bridge switch
        self.assertTrue(dlg.sw_pure_mk.isChecked())
        self.assertFalse(dlg.sw_dom.isEnabled())
        self.assertFalse(dlg.sw_dom.isChecked())
        self.assertFalse(dlg.dom_pure_note.isHidden())

        # Toggling Pure M&K OFF re-enables DOM bridge
        dlg.sw_pure_mk.setChecked(False)
        self.assertTrue(dlg.sw_dom.isEnabled())
        self.assertTrue(dlg.dom_pure_note.isHidden())

        # Isolated per-field eye toggle
        self.assertEqual(dlg.in_key.echoMode(), QtWidgets.QLineEdit.Password)
        self.assertEqual(dlg.in_gemini_key.echoMode(), QtWidgets.QLineEdit.Password)
        self.assertEqual(dlg.in_deepseek_key.echoMode(), QtWidgets.QLineEdit.Password)
        dlg._toggle_show_key("gemini")
        self.assertEqual(dlg.in_key.echoMode(), QtWidgets.QLineEdit.Password)
        self.assertEqual(dlg.in_gemini_key.echoMode(), QtWidgets.QLineEdit.Normal)
        self.assertEqual(dlg.in_deepseek_key.echoMode(), QtWidgets.QLineEdit.Password)

    def test_approval_dialog_deny_default_and_redaction(self):
        from PyQt5 import QtWidgets
        from poltermouse.app import ApprovalDialog

        dlg = ApprovalDialog("Run command with sk-1234567890abcdefghij", THEMES["graphite"], extra_secrets=["MY_CUSTOM_SEC"])
        self.addCleanup(dlg.close)
        self.assertTrue(dlg.btn_deny.isDefault())
        labels = " ".join(lbl.text() for lbl in dlg.findChildren(QtWidgets.QLabel))
        self.assertNotIn("sk-1234567890abcdefghij", labels)
        self.assertIn("[REDACTED]", labels)

    def test_confirm_risky_sync_unblocks_on_abort_without_deadlock(self):
        from PyQt5 import QtCore
        from poltermouse.app import SkydiveController, _UiBridge

        ctrl = SkydiveController.__new__(SkydiveController)
        QtCore.QObject.__init__(ctrl)
        ctrl._closing = False
        ctrl._state_lock = threading.Lock()
        ctrl.engine = Mock(_cancel_flag=False, safety=None)
        ctrl.bridge = _UiBridge()
        ctrl._redact = lambda s: s

        out: list[bool] = []
        t = threading.Thread(target=lambda: out.append(ctrl._confirm_risky_sync("Risky action")))
        t.start()
        time.sleep(0.05)
        ctrl.engine._cancel_flag = True
        t.join(timeout=2.0)
        self.assertFalse(t.is_alive(), "_confirm_risky_sync deadlocked on abort")
        self.assertEqual(out, [False])

    def test_queue_enqueue_remove_and_idempotent_shutdown(self):
        from PyQt5 import QtCore
        from poltermouse.app import SkydiveController

        ctrl = SkydiveController.__new__(SkydiveController)
        QtCore.QObject.__init__(ctrl)
        ctrl.theme = THEMES["graphite"]
        ctrl._state_lock = threading.Lock()
        ctrl._busy = True
        ctrl._paused = False
        ctrl._closing = False
        ctrl._shutdown_done = False
        ctrl._voice_connect_cancel = threading.Event()
        ctrl._task_queue = []
        ctrl._save_history_if_safe = Mock()
        ctrl._show_toast = Mock()
        ctrl._sync_progress_ui = Mock()
        ctrl._launch_task = Mock()
        ctrl._vu_timer = Mock()
        ctrl._save_pos_timer = Mock()
        ctrl._save_pos_timer.isActive.return_value = False
        ctrl._cancel_active_confirm_ui = Mock()
        ctrl.hotkeys = Mock()
        ctrl._cleanup_demo_overlay = Mock()
        ctrl.engine = Mock()
        ctrl.voice = Mock()
        ctrl._app = Mock()

        ctrl._enqueue_command("Task A")
        ctrl._enqueue_command("Task B")
        self.assertEqual(ctrl._task_queue, ["Task A", "Task B"])
        ctrl._remove_queued_task(0)
        self.assertEqual(ctrl._task_queue, ["Task B"])

        with patch("poltermouse.app.restore_system_cursors") as mock_restore:
            ctrl._shutdown_once()
            ctrl._shutdown_once()  # idempotent second call
            self.assertEqual(mock_restore.call_count, 1)


class UserDataMigrationTests(unittest.TestCase):
    """Every case runs in a temporary home, never the real one."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.old = self.home / ".livedesk"
        self.new = self.home / ".poltermouse"

    def _old_data(self):
        self.old.mkdir()
        (self.old / "config.json").write_text('{"theme": "paper"}', encoding="utf-8")
        (self.old / "macros.json").write_text("[]", encoding="utf-8")

    def test_copies_once_and_keeps_old_folder(self):
        self._old_data()
        self.assertTrue(migrate_user_data(self.home))
        self.assertEqual(PoltermouseConfig.load(self.new / "config.json").theme, "paper")
        self.assertTrue((self.new / "macros.json").exists())
        self.assertTrue((self.old / "config.json").exists())
        # Removing the new settings later (a fresh-config check) must not bring the old ones back.
        (self.new / "config.json").unlink()
        self.assertFalse(migrate_user_data(self.home))
        self.assertFalse((self.new / "config.json").exists())
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), [".livedesk", ".poltermouse"])

    def test_never_overwrites_existing_settings(self):
        self._old_data()
        self.new.mkdir()
        (self.new / "config.json").write_text('{"theme": "midnight"}', encoding="utf-8")
        self.assertFalse(migrate_user_data(self.home))
        self.assertEqual(PoltermouseConfig.load(self.new / "config.json").theme, "midnight")
        self.assertFalse((self.new / "macros.json").exists())

    def test_fills_a_folder_that_holds_only_logs(self):
        self._old_data()
        (self.old / "live.log").write_text("old", encoding="utf-8")
        self.new.mkdir()
        (self.new / "live.log").write_text("new", encoding="utf-8")
        self.assertTrue(migrate_user_data(self.home))
        self.assertEqual((self.new / "live.log").read_text(encoding="utf-8"), "new")
        self.assertEqual(PoltermouseConfig.load(self.new / "config.json").theme, "paper")

    def test_nothing_to_migrate(self):
        self.assertFalse(migrate_user_data(self.home))
        self.assertFalse(self.new.exists())

    def test_failure_keeps_old_data_and_leaves_nothing_behind(self):
        self._old_data()
        with patch("poltermouse.config.shutil.copytree", side_effect=OSError("disk full")), \
             patch("sys.stderr"):
            self.assertFalse(migrate_user_data(self.home))
        self.assertTrue((self.old / "config.json").exists())
        self.assertEqual([p.name for p in self.home.iterdir()], [".livedesk"])


if __name__ == "__main__":
    unittest.main()
