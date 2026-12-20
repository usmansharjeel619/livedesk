"""Offline regression checks. No display, account, microphone or desktop input needed."""
import asyncio
import json
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from livedesk.backends import TurnResult
from livedesk.desktop import WindowInfo
from livedesk.executor import ActionRejected
from livedesk.regions import Region, capture_region, watch_region
from livedesk.screen import ScreenFeed
from livedesk.skydive import SkydiveEngine, ViewFrame
from livedesk.voice import GPTLiveSession, _LiveBatch


class FakeGrabber:
    width, height = 640, 360

    def __init__(self):
        self.pixels = np.zeros((self.height, self.width, 4), np.uint8)

    def grab(self):
        return self.pixels

    def close(self):
        pass


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.source = FakeGrabber()
        self.feed = ScreenFeed(320, start_active=False, idle_fps=0.5)
        self.feed.backend = "xshm"
        self.feed._init_grabber = lambda: self.source
        self.feed.start()
        self.addCleanup(self.feed.stop)

    def test_mask_only_suppresses_settling(self):
        before = self.feed.last_change()
        self.source.pixels[0:48, 300:340, 2] = 255
        frame = self.feed.grab_now(require_fresh=True)
        self.assertEqual(frame.small_bgra[4, 156, 2], 255)
        self.assertEqual(before, self.feed.last_change())

    def test_slow_idle_single_change_is_not_animation(self):
        self.source.pixels[176:256, :56, 0] = 240
        self.feed.grab_now(require_fresh=True)
        self.assertEqual(self.feed.latest().small_bgra[104, 4, 0], 240)
        self.assertEqual(self.feed.animated_fraction, 0)

    def test_owned_pixels_and_region_limits(self):
        region = capture_region(self.feed, 500, 500, 0, 0)
        self.assertEqual(region.image.shape, (180, 320, 4))
        self.assertLess(len(json.dumps(region.inline())), 64000)
        scaled, scale = self.feed.crop_screen_rect((0, 0, 640, 360), 320)
        self.assertEqual(scale, 2)
        self.source.pixels[:] = 255
        self.assertEqual(int(scaled.max()), 0)
        self.assertEqual(int(region.image.max()), 0)
        for box in [(1, 0, 1, 100), (-1, 0, 500, 500), (0, 0, 1, 1)]:
            with self.assertRaises(ValueError):
                capture_region(self.feed, *box)

    def test_local_watch_observes_single_pixel(self):
        box = (40, 100, 900, 900)
        region = capture_region(self.feed, *box)
        check = Mock()
        self.assertIsNone(watch_region(self.feed, box, region, 0.01, check))
        self.source.pixels[211, 302, 2] = 255
        self.assertIsNotNone(watch_region(self.feed, box, region, 1, check))
        self.assertGreater(check.call_count, 1)

    def test_dense_crop_falls_back(self):
        dense = np.random.default_rng(30).integers(256, size=(980, 1320, 4), dtype=np.uint8)
        self.assertIsNone(Region((0, 0, 1000, 1000), dense).inline())

    def test_small_checkbox_counts_as_feedback(self):
        start = time.perf_counter()
        self.source.pixels[230:244, 86:100, 0] = 255
        _, changed = self.feed.wait_settled_ex(start, quiet_ms=12, no_change_ms=80)
        self.assertTrue(changed)
        self.assertLess(self.feed.last_change(), start)

    def test_settle_wakes_idle_feed(self):
        start = time.perf_counter()
        self.source.pixels[200:320, 0:90] = 255
        _, changed = self.feed.wait_settled_ex(start, quiet_ms=30, no_change_ms=300)
        self.assertTrue(changed)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.window = WindowInfo(8, "Spring Notes", "qt", 0, 0, 800, 600, True)
        self.feed = Mock(screen_w=1600, screen_h=900, scale=2, model_h=450)
        self.feed.start.return_value = self.feed
        self.feed.wait_adaptive.return_value = (0, True)
        self.wm = Mock()
        self.wm.list_windows.return_value = [self.window]
        self.wm.focus_window.return_value = self.window
        self.wm.active_window.return_value = self.window
        with patch.multiple("livedesk.skydive", ScreenFeed=Mock(return_value=self.feed),
                            create_desktop_wm=Mock(return_value=self.wm), create_executor=Mock(),
                            create_clipboard=Mock(), create_backend=Mock()):
            self.engine = SkydiveEngine(provider="codex_sub", use_overlay=False, use_safety=False)
        self.addCleanup(self.engine.close)
        self.view = ViewFrame(b"fake", 800, 450, (0, 0), 2, "Test", False, 0)
        self.engine._capture_view = Mock(return_value=(self.view, [self.window], self.window))

    def test_local_switch_verified(self):
        rep = self.engine.run_task("Switch to Spring Notes")
        self.assertTrue(rep.completed)
        self.assertEqual(rep.steps[0].model, "local")
        self.engine._backend.step.assert_not_called()

    def test_no_ambiguous_or_compound_focus(self):
        for cmd in ["focus Spring", "switch to Spring Notes and delete it", "open /tmp/example",
                    "open Chrome with --flag", "focus Spring Notes if allowed"]:
            self.assertIsNone(self.engine._local_start(cmd, [self.window]))
        self.assertIsNone(self.engine._local_start("focus Spring Notes", [self.window, self.window]))
        self.assertFalse(self.engine._local_start("open the calculator and compute 4*6", [])[2])

    def test_wrong_focus_not_done(self):
        self.wm.active_window.return_value = None
        self.assertFalse(self.engine.run_task("Switch to Spring Notes", max_steps=1).completed)

    def test_verification_never_converts_retries_to_success(self):
        self.engine._backend.step.return_value = TurnResult(calls=[("done", {"summary": "Saved"})])
        with patch("pathlib.Path.exists", return_value=False):
            rep = self.engine.run_task("Save /tmp/missing.txt", max_steps=6)
        self.assertFalse(rep.completed)
        self.assertEqual(len(rep.steps), 3)

    def test_token_limit(self):
        self.engine.token_budget = 101
        self.engine._backend.step.return_value = TurnResult(
            calls=[("key", {"keys": "Tab"})], in_tokens=100, out_tokens=1)
        rep = self.engine.run_task("Fill the fields")
        self.assertFalse(rep.completed)
        self.assertIn("token limit", rep.summary)
        self.assertEqual(self.engine._backend.step.call_count, 1)

    def test_drag_and_coordinates(self):
        self.engine._exec_tool("drag", dict(x1=100, y1=75, x2=320, y2=126), self.view, 0)
        self.assertEqual(self.engine.ex.run.call_args.args[0]["path"], [(100, 75), (320, 126)])
        with self.assertRaises(ActionRejected):
            self.engine._exec_tool("click", dict(x=850, y=1), self.view, 0)

    def test_failed_call_stops_batch(self):
        self.wm.open_app.return_value = False, "absent", None
        self.engine._backend.step.return_value = TurnResult(calls=[
            ("open_app", {"app": "absent"}), ("type", {"text": "never"}), ("done", {})])
        rep = self.engine.run_task("Try the app", max_steps=1)
        self.assertFalse(rep.completed)
        self.engine.ex.run.assert_not_called()

    def test_large_region_cache_is_exact_and_scoped(self):
        self.feed.screen_w, self.feed.screen_h = 1100, 840
        pixels = np.random.default_rng(16).integers(256, size=(840, 1100, 4), dtype=np.uint8)
        self.feed.crop_screen_rect.side_effect = lambda *a, **k: (pixels.copy(), 1)
        self.engine._read_region_text = Mock(side_effect=["one", "two", "three", "four"])
        self.assertEqual(self.engine.live_region("Which line?"), "one")
        self.assertEqual(self.engine.live_region("Which line?"), "one")
        self.assertEqual(self.engine.live_region("Which number?"), "two")
        pixels[12, 14, 0] ^= 1
        self.assertEqual(self.engine.live_region("Which number?"), "three")
        self.engine.live_task_state(False)
        self.assertEqual(self.engine.live_region("Which number?"), "four")

    def test_stop_latched_between_live_calls(self):
        self.engine.abort()
        for _ in range(2):
            self.assertIn("Stopped", self.engine.exec_live_video_tool("click", {"x": 25, "y": 75}))
        self.engine.ex.run.assert_not_called()
        self.engine.live_task_state(True)
        self.assertFalse(self.engine._cancel_flag)


class LiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        def direct(name, args):
            self.calls.append(name)
            return [{"type": "input_text", "text": "result"}] if name == "read_screen" else "ok"
        self.voice = GPTLiveSession("", on_direct_tool=direct, enable_mic=False, enable_speaker=False,
                                    standby_s=15, max_live_steps=2)
        self.voice._send_q = asyncio.Queue()
        self.voice.video_active = True
        self.voice._handle_server_event({"type": "session.delegation.created", "delegation_id": "A"}, 0)

    def event(self, kind, **extra):
        self.voice._handle_server_event({"type": "response.event", "delegation_id": "A",
                                         "event": {"type": "response." + kind, **extra}}, 0)

    async def test_one_ordered_continuation_and_usage(self):
        self.event("created", response={"id": "r"})
        for name in ("click", "click", "read_screen"):
            self.event("output_item.done", item={"type": "function_call", "name": name,
                                                  "call_id": name, "arguments": "{}"})
        for _ in range(2):
            self.event("completed", response={"id": "r", "usage": {"input_tokens": 90,
                       "input_tokens_details": {"cached_tokens": 60}, "output_tokens": 5}})
        items = [await asyncio.wait_for(self.voice._send_q.get(), 1) for _ in range(3)]
        self.assertEqual(self.calls, ["click", "read_screen"])
        self.assertIsInstance(items[1]["item"]["output"], list)
        self.assertEqual(items[2]["type"], "response.create")
        self.assertTrue(self.voice._send_q.empty())
        self.assertEqual((self.voice.backend_input, self.voice.backend_cached, self.voice.backend_output), (90, 60, 5))

    async def test_limit_and_stale_call(self):
        batch = _LiveBatch([("click", {}, str(i)) for i in range(4)], "A")
        await self.voice._run_live_batch(batch, -1)
        await self.voice._run_live_batch(_LiveBatch(batch.calls, "old"), 0)
        self.assertEqual(self.calls, [])
        await self.voice._run_live_batch(batch, 0)
        self.assertEqual(self.calls, ["click", "click"])
        self.assertTrue(self.voice._live_locked)

    async def test_stop_drops_queued_input(self):
        self.voice.stop_actions()
        await self.voice._run_live_batch(_LiveBatch([("click", {}, "1")], "A"), 0)
        self.assertFalse(self.calls)

    async def test_incomplete_response(self):
        self.event("created", response={"id": "r"})
        self.event("output_item.done", item={"type": "function_call", "name": "click",
                                             "call_id": "c", "arguments": "{}"})
        self.event("incomplete", response={"id": "r"})
        await asyncio.sleep(0)
        self.assertFalse(self.calls)
        self.assertTrue(self.voice._send_q.empty())

    async def test_time_limit_cancels_worker(self):
        self.voice.live_minutes = 0.0001
        self.voice._main = lambda: asyncio.sleep(1)
        self.voice.on_stop_task = Mock()
        await self.voice._run_limited()
        self.voice.on_stop_task.assert_called_once()

    async def test_voice_seconds_cumulative_and_standby(self):
        for seconds in (15, 30, 30):
            self.voice._handle_server_event({"type": "session.usage.updated", "usage": {"seconds": seconds}}, 0)
        self.assertEqual(self.voice.voice_seconds, 30)
        cfg = self.voice._build_live_session_cfg(True, True)
        self.assertEqual(cfg["idle_timeout_s"], 15)
        self.assertNotIn("idle_timeout_s", self.voice._build_live_session_cfg(False, False))


if __name__ == "__main__":
    unittest.main()
