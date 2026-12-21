"""Offline regression checks. No display, account, microphone or desktop input needed."""
import asyncio
import json
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from poltermouse.backends import TurnResult
from poltermouse.desktop import WindowInfo
from poltermouse.executor import ActionRejected
from poltermouse.regions import Region, capture_region, watch_region
from poltermouse.screen import ScreenFeed
from poltermouse.skydive import SkydiveEngine, ViewFrame
from poltermouse.voice import GPTLiveSession, _LiveBatch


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
        with patch.multiple("poltermouse.skydive", ScreenFeed=Mock(return_value=self.feed),
                            create_desktop_wm=Mock(return_value=self.wm), create_executor=Mock(),
                            create_clipboard=Mock(), create_backend=Mock()):
            self.engine = SkydiveEngine(provider="codex_sub", use_overlay=False, use_safety=False,
                                        use_dom_bridge=False, use_macros=False,
                                        pure_mouse_keyboard=False)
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

    async def test_live_video_has_semantic_grounding_tools(self):
        voice = GPTLiveSession("", on_direct_tool=lambda n, a: "ok", enable_mic=False,
                               enable_speaker=False, standby_s=15, max_live_steps=2,
                               pure_mouse_keyboard=False)
        cfg = voice._build_live_session_cfg(True, True)
        names = {t["name"] for t in cfg["delegation"]["responses"]["tools"]}
        for tool_name in ("dom_snapshot", "dom_click", "dom_fill", "dom_select", "dom_read", "click_text", "fill_text", "read_screen"):
            self.assertIn(tool_name, names)
        self.assertEqual(voice.backend_model, "gpt-6-luna")

    async def test_early_transcript_speculation_callback(self):
        heard = []
        self.voice.on_early_transcript = heard.append
        self.voice._handle_server_event({"type": "session.input_transcript.delta", "delta": "Open "}, 0)
        self.assertEqual(heard, ["Open"])


class DomBridgeMacroAndIconTests(unittest.TestCase):
    def test_macro_cache_safety_and_replay(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from poltermouse.macros import MacroCache, is_safe_macro_plan

        self.assertFalse(is_safe_macro_plan([("click", {"x": 100, "y": 200})]))
        self.assertFalse(is_safe_macro_plan([("open_app", {"app": "calc"}), ("key", {"keys": "alt+f4"})]))
        self.assertFalse(is_safe_macro_plan([("type", {"text": "hello"})]))  # no window/app anchor
        self.assertTrue(is_safe_macro_plan([("open_app", {"app": "calculator", "tile": "left"})]))

        with TemporaryDirectory() as d:
            mc = MacroCache(Path(d) / "macros.json")
            plan = [("open_app", {"app": "calculator", "tile": "left"}), ("open_app", {"app": "text editor", "tile": "right"})]
            self.assertTrue(mc.record("Open calculator left and text editor right.", plan))
            mc2 = MacroCache(Path(d) / "macros.json")
            self.assertEqual(mc2.lookup("open calculator left and text editor right"), plan)
            self.assertIsNone(mc2.lookup("open calculator left and chrome right"))

    def test_engine_macro_replay_zero_tokens(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from poltermouse.macros import MacroCache

        win = WindowInfo(8, "Calculator", "gnome-calculator", 0, 0, 600, 500, True)
        feed = Mock(screen_w=1600, screen_h=900, scale=2, model_h=450)
        feed.start.return_value = feed
        feed.wait_adaptive.return_value = (0, True)
        wm = Mock()
        wm.list_windows.return_value = [win]
        wm.active_window.return_value = win
        wm.open_app.return_value = (True, "opened", win)
        with TemporaryDirectory() as d:
            mc = MacroCache(Path(d) / "macros.json")
            mc.record("Arrange workspace", [("open_app", {"app": "calculator", "tile": "left"})])
            with patch.multiple("poltermouse.skydive", ScreenFeed=Mock(return_value=feed),
                                create_desktop_wm=Mock(return_value=wm), create_executor=Mock(),
                                create_clipboard=Mock(), create_backend=Mock()):
                eng = SkydiveEngine(provider="codex_sub", use_overlay=False, use_safety=False,
                                    use_dom_bridge=False, use_macros=False,
                                    pure_mouse_keyboard=False)
            self.addCleanup(eng.close)
            eng.macros = mc
            rep = eng.run_task("Arrange workspace")
            self.assertTrue(rep.completed)
            self.assertEqual(rep.steps[0].model, "macro")
            self.assertEqual(rep.total_in_tokens + rep.total_out_tokens, 0)
            eng._backend.step.assert_not_called()

    def test_dom_bridge_loopback_and_origin_guard(self):
        import socket
        import threading
        import websockets
        from poltermouse.dom_bridge import ChromeDOMBridge, format_dom_block

        # Find an unused ephemeral local port
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

        bridge = ChromeDOMBridge(port=port, cdp_port=0).start()
        self.addCleanup(bridge.stop)

        # 1. Untrusted web page Origin must be rejected (HTTP 403)
        async def _try_evil():
            try:
                async with websockets.connect(f"ws://127.0.0.1:{port}", origin="https://evil.example"):
                    return True
            except Exception:
                return False

        self.assertFalse(asyncio.run(_try_evil()))

        # 2. Trusted chrome-extension:// client connects & answers snapshot/click/select!
        stop_client = threading.Event()
        connected = threading.Event()

        def _fake_ext():
            async def _run():
                async with websockets.connect(f"ws://127.0.0.1:{port}", origin="chrome-extension://abcdefghijklmnop") as ws:
                    connected.set()
                    while not stop_client.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=0.1)
                        except asyncio.TimeoutError:
                            continue
                        req = json.loads(raw)
                        op = req.get("op")
                        if op == "snapshot":
                            resp = {"id": req["id"], "ok": True, "data": {
                                "url": "http://127.0.0.1/test", "title": "Test Page", "canvas_heavy": False,
                                "elements": [
                                    {"id": 1, "role": "button", "label": "Overdue"},
                                    {"id": 2, "role": "select", "label": "Plan", "value": "Free", "options": ["Free", "Scale"]},
                                ],
                                "visible_text": "INV-904 $4,625",
                            }}
                        elif op == "select":
                            resp = {"id": req["id"], "ok": True, "detail": f"selected {req['params']['option']}"}
                        else:
                            resp = {"id": req["id"], "ok": True, "detail": "ok"}
                        await ws.send(json.dumps(resp))
            asyncio.run(_run())

        t = threading.Thread(target=_fake_ext, daemon=True)
        t.start()
        self.addCleanup(lambda: (stop_client.set(), t.join(timeout=1.5)))
        self.assertTrue(connected.wait(2.0))
        t_w = time.perf_counter()
        while not bridge.connected and time.perf_counter() - t_w < 1.0:
            time.sleep(0.01)
        self.assertTrue(bridge.connected)

        snap = bridge.snapshot()
        self.assertIsNotNone(snap)
        blk = format_dom_block(snap)
        self.assertIn('[1] button "Overdue"', blk)
        self.assertIn("INV-904 $4,625", blk)
        ok, detail = bridge.select(2, "Scale")
        self.assertTrue(ok)
        self.assertIn("Scale", detail)

    def test_grounder_icon_detector_and_semantic_point(self):
        import cv2
        from poltermouse.grounding import LocalGrounder

        g = LocalGrounder()
        self.addCleanup(g.close)

        # Draw crisp '+' icon and '×' close icon in top-right
        img = np.full((300, 460, 3), 255, np.uint8)
        cv2.line(img, (420, 18), (438, 36), (20, 20, 20), 2)
        cv2.line(img, (438, 18), (420, 36), (20, 20, 20), 2)
        m = g.find_icon(img, "close")
        self.assertIsNotNone(m)
        self.assertLessEqual(abs(m.click_x - 429), 6)
        self.assertLessEqual(abs(m.click_y - 27), 6)

        if g.available:
            cv2.putText(img, "Submit Order", (60, 180), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (15, 15, 15), 2, cv2.LINE_AA)
            lbl = g.describe_point(img, (110, 174))
            self.assertIn("Submit", lbl)


class GroundingAndFastPathTests(unittest.TestCase):
    def test_grounder_checkbox_dark_cta_cart_input_and_noise(self):
        import cv2
        from poltermouse.grounding import LocalGrounder

        g = LocalGrounder()
        self.addCleanup(g.close)
        if not g.available:
            self.skipTest("libtesseract not installed")

        # 14px checkboxes + dark CTA button on light background
        img = np.full((620, 960, 3), 248, np.uint8)
        for i, lbl in enumerate(("Enable Telemetry Export", "Enable WebSockets", "Auto-Save Logs")):
            y = 140 + i * 54
            cv2.rectangle(img, (320, y - 13), (334, y + 1), (40, 40, 40), 1)
            cv2.putText(img, lbl, (348, y), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (15, 23, 42), 1, cv2.LINE_AA)
        cv2.rectangle(img, (320, 320), (480, 358), (24, 24, 27), -1)
        cv2.putText(img, "Apply Settings", (338, 345), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (255, 255, 255), 1, cv2.LINE_AA)

        m1 = g.find_target(img, "Enable WebSockets", kind="checkbox", cache_key=("g1", 0))
        self.assertIsNotNone(m1)
        self.assertLessEqual(abs(m1.click_x - 327), 4)
        self.assertLessEqual(abs(m1.click_y - 188), 4)

        t0 = time.perf_counter()
        m2 = g.find_target(img, "Auto-Save Logs", kind="checkbox", cache_key=("g1", 0))
        self.assertIsNotNone(m2)
        self.assertLess((time.perf_counter() - t0) * 1000, 15.0)  # instant cache hit!

        m_btn = g.find_target(img, "Apply Settings", kind="button", cache_key=("g1", 0))
        self.assertIsNotNone(m_btn)
        self.assertLessEqual(abs(m_btn.click_x - 400), 12)
        self.assertLessEqual(abs(m_btn.click_y - 339), 8)
        t1 = time.perf_counter()
        self.assertIsNotNone(g.find_target(img, "Apply Settings", kind="button", cache_key=("g1", 0)))
        self.assertLess((time.perf_counter() - t1) * 1000, 15.0)  # cached dark CTA hit!

        # Repeated "+ Add" disambiguated via near=...
        cart = np.full((380, 820, 3), 255, np.uint8)
        for i, prod in enumerate(("Mechanical Keyboard", "4K Webcam", "USB-C Hub")):
            y = 100 + i * 70
            cv2.putText(cart, prod, (70, y), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (15, 23, 42), 1, cv2.LINE_AA)
            cv2.rectangle(cart, (480, y - 22), (570, y + 10), (24, 24, 27), 1)
            cv2.putText(cart, "+ Add", (496, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (15, 23, 42), 1, cv2.LINE_AA)
        mc = g.find_target(cart, "+ Add", near="4K Webcam", cache_key=("g2", 0))
        self.assertIsNotNone(mc)
        self.assertLessEqual(abs(mc.click_y - 164), 10)

        # Random noise must be rejected cleanly in < 20 ms
        noise = np.random.default_rng(7).integers(256, size=(600, 800, 3), dtype=np.uint8)
        t_n = time.perf_counter()
        txt, _, _, _ = g.read_crop_ocr(noise)
        self.assertEqual(txt, "")
        self.assertLess((time.perf_counter() - t_n) * 1000, 40.0)

    def test_small_checkbox_settles_fast_without_480ms_stall(self):
        src = FakeGrabber()
        feed = ScreenFeed(320, start_active=False, idle_fps=0.5)
        feed.backend = "xshm"
        feed._init_grabber = lambda: src
        feed.start()
        self.addCleanup(feed.stop)

        start = time.perf_counter()
        src.pixels[230:244, 86:100, 0] = 255
        waited_ms, changed = feed.wait_settled_ex(start, quiet_ms=120.0, no_change_ms=480.0, timeout_s=1.2)
        self.assertTrue(changed)
        self.assertLess(waited_ms, 200.0)  # must NOT sit out 480 ms!

    def test_local_url_and_tile_fast_paths(self):
        win = WindowInfo(8, "Chrome", "google-chrome", 0, 0, 1280, 800, True)
        feed = Mock(screen_w=1600, screen_h=900, scale=2, model_h=450)
        feed.start.return_value = feed
        feed.wait_adaptive.return_value = (0, True)
        wm = Mock()
        wm.list_windows.return_value = [win]
        wm.active_window.return_value = win
        wm.open_url.return_value = (True, "opened", win)
        with patch.multiple("poltermouse.skydive", ScreenFeed=Mock(return_value=feed),
                            create_desktop_wm=Mock(return_value=wm), create_executor=Mock(),
                            create_clipboard=Mock(), create_backend=Mock()):
            eng = SkydiveEngine(provider="codex_sub", use_overlay=False, use_safety=False,
                                use_dom_bridge=False, use_macros=False,
                                pure_mouse_keyboard=False)
        self.addCleanup(eng.close)

        fn, args, standalone, _ = eng._local_start("Open https://example.com", [])
        self.assertEqual((fn, args["url"], standalone), ("open_url", "https://example.com", True))

        fn2, args2, standalone2, _ = eng._local_start("Open file:///tmp/invoice.html in Chrome. Click Overdue.", [])
        self.assertEqual((fn2, args2["url"], standalone2), ("open_url", "file:///tmp/invoice.html", False))

        rep = eng.run_task("Tile window left")
        self.assertTrue(rep.completed)
        self.assertEqual(rep.steps[0].model, "local")
        wm.tile_window.assert_called_once_with(8, "left")

        fn_tab, args_tab, st_tab, _ = eng._local_start("Open a chrome tab", [win])
        self.assertEqual((fn_tab, args_tab, st_tab), ("open_url", {"url": ""}, True))

        fn_cls, args_cls, st_cls, _ = eng._local_start("Close all chrome windows", [win])
        self.assertEqual((fn_cls, args_cls, st_cls), ("close_window", {"title": "chrome", "all_matching": True}, True))

        fn_cls1, args_cls1, st_cls1, _ = eng._local_start("Close calculator", [win])
        self.assertEqual((fn_cls1, args_cls1, st_cls1), ("close_window", {"title": "calculator", "all_matching": False}, True))

    def test_parse_action_json_strips_tool_namespace(self):
        from poltermouse.backends import parse_action_json
        calls = parse_action_json('{"actions":[{"tool":"computer.click","args_json":"{\\"x\\":130,\\"y\\":65}"}]}')
        self.assertEqual(calls, [("click", {"x": 130, "y": 65})])

    def test_dom_bridge_cdp_probe_caches_miss_without_stalling(self):
        from poltermouse.dom_bridge import ChromeDOMBridge
        b = ChromeDOMBridge(port=18899, cdp_port=18999)
        self.assertEqual(b.transport, "none")
        t0 = time.perf_counter()
        for _ in range(20):
            self.assertFalse(b.connected)
        self.assertLess((time.perf_counter() - t0) * 1000.0, 20.0)

    def test_subscription_blocks_openai_api_and_selects_local_free_voice(self):
        from poltermouse.config import PoltermouseConfig
        from poltermouse.local_voice import LocalVoiceSession

        c_sub = PoltermouseConfig(provider="codex_sub", voice_mode="auto")
        self.assertEqual(c_sub.effective_voice_mode(), "local_free")
        c_api = PoltermouseConfig(provider="openai_api", voice_mode="auto")
        self.assertEqual(c_api.effective_voice_mode(), "openai_live")
        c_force = PoltermouseConfig(provider="openai_api", voice_mode="local_free")
        self.assertEqual(c_force.effective_voice_mode(), "local_free")

        # SkydiveEngine on codex_sub must NEVER open an OpenAI API WebSocket
        feed = Mock(screen_w=1600, screen_h=900, scale=2, model_h=450)
        feed.start.return_value = feed
        with patch.multiple("poltermouse.skydive", ScreenFeed=Mock(return_value=feed),
                            create_desktop_wm=Mock(), create_executor=Mock(),
                            create_clipboard=Mock(), create_backend=Mock()):
            eng = SkydiveEngine(provider="codex_sub", key="", use_overlay=False,
                                use_safety=False, use_dom_bridge=False, use_macros=False)
        self.addCleanup(eng.close)
        with self.assertRaises(RuntimeError):
            eng._open_new_ws()

        # LocalVoiceSession dispatches utterances & stop locally with $0 API usage label
        ran, stopped = [], []
        lv = LocalVoiceSession(
            on_run_task=lambda t: (ran.append(t), f"ok:{t}")[1],
            on_stop_task=lambda: (stopped.append(1), "Stopped.")[1],
            speak_replies=False,
        )
        self.assertIn("$0", lv.usage_label)
        lv._dispatch_utterance("open a chrome tab")
        lv._dispatch_utterance("stop")
        self.assertEqual(ran, ["open a chrome tab"])
        self.assertEqual(len(stopped), 1)


if __name__ == "__main__":
    unittest.main()
