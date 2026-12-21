"""Offline speed regressions. Feed only artificial audio and provider events."""
import io
import json
import os
import queue
import sys
from types import SimpleNamespace
import subprocess
import threading
import time
import unittest
from unittest.mock import Mock, call, patch

import numpy as np

from poltermouse.a11y import A11yNode, ControlReader
from poltermouse.a11y_worker import windows_nodes
from poltermouse.backends import ActionStream, ClaudeCodeBackend, CodexSubBackend, TurnResult, parse_action_json
from poltermouse.commands import document_search, plan_command, site_request
from poltermouse.executor import ActionRejected, UserAbort
from poltermouse.grounding import TargetReader
from poltermouse.local_voice import LocalVoiceSession
from poltermouse.overlay import supports_click_through
from poltermouse.skydive import ViewFrame
from tests.test_skydive_parity import _make_engine, _make_mock_feed


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.eng = _make_engine()
        self.eng_backend = self.eng._backend
        self.addCleanup(self.eng.close)
        self.eng.control_reader.scan = Mock(return_value=[])
        self.eng._capture_view = Mock(return_value=(
            ViewFrame(b"jpeg", 960, 540, (0, 0), 2, "Full", False, 0),
            self.eng.wm.list_windows(), self.eng.wm.active_window(),
        ))

    def test_local_commands_need_neither_capture_nor_backend(self):
        for text, key in [("Next tab.", "ctrl+tab"), ("Please zoom in!", "ctrl+="),
                          ("press control shift tab", "ctrl+shift+tab"), ("Page down", "pagedown")]:
            result = self.eng.run_task(text)
            self.assertTrue(result.completed)
            self.assertEqual(result.steps[0].model, "local")
            self.eng.ex.run.assert_called_with({"type": "key", "keys": key})
        self.eng.ex.cursor_screen.return_value = (250, 160)
        result = self.eng.run_task("scroll up a little")
        self.eng.ex.run.assert_called_with({"type": "scroll", "x": 125, "y": 80, "dy": -1, "dx": 0})
        self.assertEqual(result.total_in_tokens + result.total_out_tokens, 0)
        self.eng.feed.grab_now.assert_not_called()
        self.eng._capture_view.assert_not_called()
        self.eng._backend.reset_task.assert_not_called()
        self.eng._backend.step.assert_not_called()
        self.eng.control_reader.scan.assert_not_called()

    def test_finished_task_drops_an_older_paused_checkpoint(self):
        from poltermouse.skydive import TaskCheckpoint
        self.eng.last_checkpoint = TaskCheckpoint(
            task="Make a table", step=1, max_steps=40, last_actions=[], active_window="Doc",
            reason="Declined", timestamp=time.time(), history=[])
        self.assertTrue(self.eng.run_task("Next tab.").completed)
        self.assertIsNone(self.eng.last_checkpoint)

    def test_next_request_knows_the_previous_one(self):
        self.assertTrue(self.eng.run_task("Next tab.").completed)
        earlier = self.eng._earlier_context()
        self.assertIn('User: "Next tab."', earlier)
        self.assertIn("done:", earlier)
        self.eng._recent_tasks[-1]["t"] -= 3600
        self.assertEqual(self.eng._earlier_context(), "")
        for i in range(6):
            self.eng.run_task("Page down")
        self.assertEqual(len(self.eng._recent_tasks), 4)
        self.eng._recent_tasks.clear()
        self.eng.run_task("the table in this doc is broken")
        self.eng.run_task("delete it")
        prompt = self.eng._backend.step.call_args.args[0]
        self.assertIn('User: "the table in this doc is broken"', prompt)
        self.assertIn("Task: delete it", prompt)

    def test_compound_or_unlisted_commands_never_execute_prefix(self):
        for text in ("next tab and send", "scroll down until settings", "click Save then exit",
                     "type hello", "press ctrl+q", "press enter", "press alt+f4", "delete", "scroll down 99"):
            self.assertIsNone(plan_command(text), text)
        self.eng.prepare_command("scroll down")
        self.eng.ex.run.assert_not_called()
        self.eng.run_task("scroll down and read the page")
        self.eng.ex.run.assert_not_called()
        self.eng._backend.step.assert_called_once()

    def test_short_quoted_text_preserves_case_spacing_and_approval(self):
        self.assertTrue(self.eng.run_task('Type "Ab  Cd".').completed)
        self.eng.ex.run.assert_called_once_with({"type": "type", "text": "Ab  Cd"})
        self.eng.confirm_cb = Mock(return_value=False)
        self.assertFalse(self.eng.run_task('type "rm -rf /"').completed)
        self.eng.confirm_cb.assert_called_once()
        self.assertEqual(self.eng.ex.run.call_count, 1)
        self.eng._backend.step.assert_not_called()
        self.assertIsNone(plan_command('type "abc" and submit'))

    def test_recovery_image_is_temporary_on_subscription(self):
        self.eng._backend.step.side_effect = [
            TurnResult(calls=[]), TurnResult(calls=[("key", {"keys": "Tab"})]),
            TurnResult(calls=[("done", {"summary": "ok"})], cached_tokens=1500),
        ]
        report = self.eng.run_task("Move to the next item")
        self.assertEqual([c.kwargs["hi_res"] for c in self.eng._capture_view.call_args_list],
                         [False, True, False])
        self.assertEqual(report.steps[-1].cached_tokens, 1500)

    def test_slow_ocr_cannot_queue_work_or_click_after_timeout(self):
        reader = TargetReader()
        self.addCleanup(reader.close)
        gate = threading.Event()
        self.addCleanup(gate.set)
        reader._reader.find_target = Mock(side_effect=lambda *a, **kw: gate.wait(2))
        with self.assertRaises(TimeoutError):
            reader.find(None, "label", deadline=time.monotonic() + 0.03)
        with self.assertRaises(TimeoutError):
            reader.find(None, "again", deadline=time.monotonic() + 1)
        reader._reader.find_target.assert_called_once()
        self.eng.target_reader.find = Mock(side_effect=TimeoutError)
        vf = self.eng._capture_view.return_value[0]
        with self.assertRaisesRegex(ActionRejected, "timed out"):
            self.eng._ground_view_target(vf, "label")
        self.eng.ex.run.assert_not_called()

    def test_pure_mode_never_dispatches_url(self):
        self.eng.run_task(ResearchTests.request)
        self.eng.wm.open_url.assert_not_called()
        self.eng._backend.step.assert_called_once()

    def test_predictive_cli_setup_submits_only_the_final_text(self):
        started = threading.Event()
        self.eng._backend.prewarm.side_effect = lambda prompt: started.set()
        self.eng.prepare_command("read my calendar", warm_cli=True)
        self.assertTrue(started.wait(1))
        self.assertNotIn("calendar", self.eng._backend.prewarm.call_args.args[0])
        self.eng._backend.step.assert_not_called()
        self.eng.ex.run.assert_not_called()
        self.eng.run_task("read my email instead")
        self.eng._backend.reset_task.assert_called_once()
        prompt = self.eng._backend.step.call_args.args[0]
        self.assertNotIn("calendar", prompt)
        self.assertIn("email instead", prompt)

    def test_session_is_prepared_again_after_each_task(self):
        ready = threading.Semaphore(0)
        self.eng._backend.prewarm.side_effect = lambda prompt: ready.release()
        self.eng.run_task("read my email")
        self.assertTrue(ready.acquire(timeout=1))
        self.eng.run_task("Page down")
        self.assertTrue(ready.acquire(timeout=1))
        self.eng.close()
        calls = self.eng_backend.prewarm.call_count
        self.eng.prewarm()
        self.assertEqual(self.eng_backend.prewarm.call_count, calls)

    def test_typed_request_is_about_the_application_behind_the_dock(self):
        app = self.eng.wm.active_window()
        dock = SimpleNamespace(wid=99, title="Poltermouse", wm_class="app.py.Poltermouse", x=460, y=816, w=680, h=60,
                               active=True)
        self.eng.wm.active_window.return_value = dock
        self.eng.wm.list_windows.return_value = [dock, app]
        self.eng.run_task("read my email", max_steps=1)
        self.eng.wm.activate_wid.assert_called_once_with(app.wid, wait_s=0.12)
        self.eng.wm.activate_wid.reset_mock()
        self.eng.wm.active_window.return_value = app
        self.eng.run_task("read my email", max_steps=1)
        self.eng.wm.activate_wid.assert_not_called()

    def test_prepared_click_must_resolve_again(self):
        self.eng.control_reader.scan.side_effect = [[A11yNode("button", "Save", 30, 40, 100, 20)],
                                                     [A11yNode("button", "Delete", 30, 40, 100, 20)]]
        self.eng.prepare_command("Click Save")
        self.eng.run_task("Click Save")
        self.eng.ex.run.assert_not_called()
        self.eng._capture_view.assert_called_once()

    def test_local_command_without_foreground_fails_closed(self):
        self.eng.wm.active_window.return_value = None
        self.assertFalse(self.eng.run_task("scroll down").completed)
        self.eng.ex.run.assert_not_called()
        self.eng._backend.step.assert_not_called()

    def test_control_map_rejects_invented_coordinates(self):
        self.eng.control_reader.scan.return_value = [A11yNode("button", "Save", 0, 0, 100, 30)]
        self.eng._backend.step.side_effect = [
            TurnResult(calls=[("click", {"x": 12, "y": 30})]),
            TurnResult(calls=[("done", {"summary": "inspected"})]),
        ]
        self.eng.run_task("Choose the Save button")
        self.eng.ex.run.assert_not_called()
        self.eng._capture_view.assert_called_once()

    def test_windows_reader_excludes_protected_offscreen_and_disabled_elements(self):
        user, com = Mock(), Mock()
        user.GetForegroundWindow.return_value = 17
        com.GetModule.return_value.TreeScope_Descendants = 4
        client = com.CreateObject.return_value
        elements = client.ElementFromHandle.return_value.FindAllBuildCache.return_value
        base = dict(CachedControlType=50000, CachedName="Save", CachedIsPassword=False, CachedIsOffscreen=False,
                    CachedIsEnabled=True, CachedBoundingRectangle=SimpleNamespace(left=-50, right=40, top=10, bottom=30))
        elements.Length = 4
        elements.GetElement.side_effect = [SimpleNamespace(**{**base, **overrides}) for overrides in (
            {}, {"CachedIsEnabled": False}, {"CachedIsOffscreen": True}, {"CachedIsPassword": True})]
        with patch.dict(sys.modules, {"comtypes": Mock(), "comtypes.client": com}), \
                patch("ctypes.windll", SimpleNamespace(user32=user), create=True):
            self.assertEqual(windows_nodes(17, 64), [dict(role="button", name="Save", x=-50, y=10, w=90, h=20)])
            self.assertEqual(windows_nodes(18, 64), [])

    def test_safety_abort_before_local_input(self):
        self.eng.safety = Mock()
        self.eng.safety.check.side_effect = UserAbort("takeover")
        self.assertTrue(self.eng.run_task("page down").aborted)
        self.eng.ex.run.assert_not_called()
        self.eng.safety.arm.assert_called_with(False)

    def test_named_control_uses_native_input_and_negative_origin(self):
        self.eng.feed = _make_mock_feed(screen_x=-1920)
        win = self.eng.wm.active_window()
        win.x = -1800
        self.eng.control_reader.scan.return_value = [A11yNode("button", "Apricot", -1750, 70, 40, 20)]
        result = self.eng.run_task("Click Apricot")
        self.assertTrue(result.completed)
        self.assertEqual(result.steps[0].view, "controls/0px")
        self.eng.ex.run.assert_called_once_with({"type": "click", "button": "left", "x": 95, "y": 40})
        self.eng._backend.step.assert_not_called()

    def test_approval_declined_never_retries(self):
        self.eng.control_reader.scan.return_value = [A11yNode("button", "Buy now", 100, 60, 80, 30)]
        self.eng.confirm_cb = Mock(return_value=False)
        result = self.eng.run_task("click buy now")
        self.assertFalse(result.completed)
        self.eng.confirm_cb.assert_called_once()
        self.eng.ex.run.assert_not_called()
        self.eng._backend.step.assert_not_called()

    def test_disappeared_during_approval(self):
        self.eng.control_reader.scan.side_effect = [[A11yNode("button", "Delete account", 100, 60, 80, 30)], []]
        self.eng.confirm_cb = Mock(return_value=True)
        self.assertFalse(self.eng.run_task("click delete account").completed)
        self.eng.ex.run.assert_not_called()

    def test_ambiguous_or_disabled_uses_image(self):
        self.eng.control_reader.scan.return_value = [A11yNode("button", "Save", x, 20, 80, 30) for x in (30, 120)]
        self.eng.run_task("click Save")
        self.eng.use_accessibility = False
        self.eng.run_task("click Save")
        self.assertEqual(self.eng._capture_view.call_count, 2)
        self.eng.control_reader.scan.assert_called_once()
        self.eng.ex.run.assert_not_called()

    def test_control_map_first_then_image_for_verification(self):
        self.eng.control_reader.scan.return_value = [A11yNode("button", "Settings", 80, 60, 40, 40),
                                                    A11yNode("entry", "token=private", 70, 10, 40, 22)]
        self.eng._backend.step.side_effect = [
            TurnResult(calls=[("click", {"x": 100, "y": 80}), ("done", {"summary": "premature"})]),
            TurnResult(calls=[("done", {"summary": "verified"})]),
        ]
        result = self.eng.run_task("click Settings and inspect the panel")
        self.assertEqual(result.summary, "verified")
        first, second = self.eng._backend.step.call_args_list
        self.assertIsNone(first.args[1])
        self.assertIn("Settings", first.args[0])
        self.assertNotIn("private", first.args[0])
        self.assertEqual(second.args[1], b"jpeg")
        self.eng.ex.run.assert_called_once()

    def test_stream_executes_once_and_obeys_decline(self):
        be = self.eng._backend
        be.supports_streaming = True
        self.eng.confirm_cb = Mock(return_value=False)

        def respond(prompt, jpeg, model, *, stream):
            calls = [("key", {"keys": "tab"}), ("key", {"keys": "alt+f4"}), ("key", {"keys": "tab"})]
            stream.feed(json.dumps({"actions": [dict(tool=n, args=a) for n, a in calls]}))
            self.eng.ex.run.assert_called_once()
            return TurnResult(calls=calls)

        be.step.side_effect = respond
        rep = self.eng.run_task("Do a task", max_steps=1)
        self.assertFalse(rep.completed)
        self.eng.confirm_cb.assert_called_once()
        self.eng.ex.run.assert_called_once()

    def test_old_x11_shape_cannot_make_an_input_transparent_hud(self):
        x11, ext = Mock(), Mock()
        with patch("poltermouse.overlay.sys.platform", "linux"), \
                patch("poltermouse.overlay.ctypes.CDLL", side_effect=[x11, ext, x11, ext]):
            for version in (0, 1):
                def query(display, major, minor):
                    major._obj.value = 1
                    minor._obj.value = version
                    return True
                ext.XShapeQueryVersion.side_effect = query
                self.assertEqual(supports_click_through(), version == 1)
            self.assertEqual(x11.XCloseDisplay.call_count, 2)

    def test_scan_timeout_kills_child_and_falls_back(self):
        reader = ControlReader()
        self.addCleanup(reader.close)
        proc = Mock()
        proc.stdout = io.BytesIO(b"")
        with patch("poltermouse.a11y.active_window_pid_x11", return_value=1), \
                patch("poltermouse.a11y.subprocess.Popen", return_value=proc):
            self.assertEqual(reader.scan(10, timeout_s=0.01), [])
        proc.kill.assert_called_once()


class ResearchTests(unittest.TestCase):
    request = ("Open the Google Word document then open the new tab and search AI news "
               "and research on Gemini's upcoming model. And write the report in the document.")

    def setUp(self):
        with patch("poltermouse.skydive.ChromeDOMBridge"), patch("poltermouse.skydive.MacroCache"):
            self.eng = _make_engine(pure_mouse_keyboard=False)
        self.addCleanup(self.eng.close)
        self.eng.dom.connected = False
        self.eng.macros.lookup.return_value = None
        self.win = self.eng.wm.active_window()
        self.win.wm_class = "google-chrome"
        self.win.title = "Google Docs - Google Chrome"
        self.eng.wm.open_url.return_value = (True, "opened", self.win)
        self.eng._capture_view = Mock(return_value=(
            ViewFrame(b"jpeg", 960, 540, (0, 0), 2, "Full", False, 0), [self.win], self.win,
        ))

    def test_explicit_navigation_search_then_fresh_report(self):
        evidence = "Source A, May 1, Example announcement"
        self.eng._backend.step.side_effect = [
            TurnResult(calls=[("click", {"x": 200, "y": 120})], notes="Search snippet only"),
            TurnResult(calls=[("key", {"keys": "ctrl+shift+tab"})], notes=evidence),
            TurnResult(calls=[("paste", {"text": "Example report.", "replace_all": False})]),
            TurnResult(calls=[("done", {"summary": "Report verified"})]),
        ]
        result = self.eng.run_task(self.request)
        self.assertTrue(result.completed)
        self.assertEqual(self.eng.wm.open_url.call_args_list, [
            call("https://docs.google.com/document/"),
            call("https://www.google.com/search?q=AI%20news%20Gemini%27s%20upcoming%20model"),
        ])
        self.assertEqual([s.model for s in result.steps[:2]], ["local", "local"])
        self.assertEqual(self.eng._capture_view.call_count, 4)
        prompts = [c.args[0] for c in self.eng._backend.step.call_args_list]
        self.assertIn("Google Docs was opened", prompts[0])
        self.assertIn("Search snippets alone are insufficient", prompts[0])
        self.assertIn(evidence, prompts[2])
        # A result page was not read yet, so what its snippet said is not kept as evidence.
        self.assertNotIn("Search snippet only", prompts[2])
        self.eng.clip.set.assert_called_once_with("Example report.")
        self.eng.macros.lookup.assert_not_called()
        self.eng.macros.record.assert_not_called()
        self.eng._backend.step.side_effect = [TurnResult(calls=[("done", {"summary": "ok"})])]
        self.eng.run_task("Research another topic")
        self.assertNotIn(evidence, self.eng._backend.step.call_args.args[0])

    def test_no_automatic_search_after_failed_launch_or_steering(self):
        self.win.title = "Sign in - Google Accounts"
        self.eng.run_task(self.request)
        self.eng.wm.open_url.assert_called_once()
        self.win.title = "Google Docs"
        self.eng.wm.open_url.reset_mock()
        self.eng.on_step = lambda step: self.eng.steer("Stop searching") if not step.step else None
        self.eng.run_task(self.request)
        self.eng.wm.open_url.assert_called_once()
        self.assertIn("Stop searching", self.eng._backend.step.call_args.args[0])

    def test_navigation_is_conservative(self):
        self.assertEqual(site_request("Open Google Word."), ("https://docs.google.com/document/", True))
        self.assertEqual(site_request("Open a new Google Doc"), ("https://docs.google.com/document/create", True))
        self.assertEqual(site_request("Search YouTube for A+B"), ("https://www.youtube.com/results?search_query=A%2BB", True))
        self.assertTrue(self.eng.run_task("Please open Google Drive.").completed)
        self.eng._backend.step.assert_not_called()
        self.eng._capture_view.assert_not_called()
        for text in ("open foo; bar", "open Google Docs if signed in", "search Google for clipboard",
                     "open foo.com or bar.com", "search YouTube for music and play it"):
            self.assertIsNone(site_request(text), text)
        for topic in ("my clipboard", "secret token", "someone@example.org", "news and send an email",
                      "news if safe", "this page"):
            text = self.request.replace("AI news and research on Gemini's upcoming model", topic)
            self.assertIsNone(document_search(text), text)


class StreamingTests(unittest.TestCase):
    def test_incremental_parser_nested_escapes_and_deferred_done(self):
        sent = []
        stream = ActionStream(lambda fn, args: sent.append((fn, args)))
        body = json.dumps({"actions": [
            {"tool": "type", "args": {"text": 'escaped " }] } [ ☁', "enter": False}},
            {"tool": "key", "args_json": '{"keys":"tab"}'},
            {"tool": "done", "args": {"summary": "ok"}},
        ]})
        for char in body:
            stream.feed(char)
        calls = parse_action_json(body)
        self.assertEqual(sent, calls[:2])
        self.assertEqual(stream.remaining(calls), calls[2:])
        with self.assertRaises(RuntimeError):
            stream.remaining(calls[1:])

    def test_truncated_or_invalid_input_is_never_dispatched_early(self):
        callback = Mock()
        for body in ('{"actions":[{"tool":"key","args":{"keys":"ctrl+a"}',
                     '{"actions":[{"tool":"key","args":{"keys":123}}]}',
                     '{"actions":[{"tool":"click","args_json":"{"}]}',
                     'Example: {"actions":[{"tool":"key","args":{"keys":"x"}}]}'):
            ActionStream(callback).feed(body)
        callback.assert_not_called()

    def claude(self, lines=()):
        """A backend whose CLI is a stand-in: `lines` are what it prints, `written` what it was sent."""
        def process(*_, **__):
            proc = Mock()
            proc.poll.return_value = None
            proc.stdout = iter(())
            return proc

        patcher = patch("poltermouse.backends.subprocess.Popen", side_effect=process)
        started = patcher.start()
        self.addCleanup(patcher.stop)
        with patch("poltermouse.backends.shutil.which", return_value="claude"):
            backend = ClaudeCodeBackend(effort="none")
        self.addCleanup(backend.close)
        session = backend._fresh("rules")
        written = session.proc.stdin.write
        backend._refill = Mock()
        self.assertIsNone(session.lines.get(timeout=1))   # the stand-in prints nothing by itself
        for line in lines:
            session.lines.put(json.dumps(line))
        return backend, session, started, written

    def test_claude_session_has_no_tools_settings_or_thinking(self):
        _, _, started, _ = self.claude()
        cmd, options = started.call_args.args[0], started.call_args.kwargs
        for flags in (["--tools", ""], ["--setting-sources", ""], ["--system-prompt", "rules"]):
            self.assertEqual(cmd[cmd.index(flags[0]) + 1], flags[1])
        self.assertIn("--strict-mcp-config", cmd)
        self.assertNotIn("--effort", cmd)
        self.assertEqual(options["env"]["MAX_THINKING_TOKENS"], "0")
        self.assertNotEqual(options["cwd"], os.getcwd())

    def test_claude_partial_before_result(self):
        raw = '{"actions":[{"tool":"key","args":{"keys":"Tab"}}]}'
        delta = lambda text: {"type": "stream_event", "event": {"type": "content_block_delta",
                                                                "delta": {"type": "text_delta", "text": text}}}
        backend, session, _, _ = self.claude([delta(raw[:14]), delta(raw[14:])])
        result = {"type": "result", "result": raw, "usage": {"output_tokens": 18, "cache_read_input_tokens": 900}}
        sent = Mock(side_effect=lambda *_: session.lines.put(json.dumps(result)))
        stream = ActionStream(sent)
        turn = backend.step("task", None, "model", stream=stream)
        sent.assert_called_once_with("key", {"keys": "Tab"})
        self.assertEqual((turn.out_tokens, turn.cached_tokens), (18, 900))
        self.assertEqual(stream.remaining(turn.calls), [])

    def test_claude_task_starts_clean_and_reuses_an_unused_session(self):
        done = {"type": "result", "result": '{"actions":[{"tool":"done","args":{}}]}'}
        backend, session, started, _ = self.claude([done])
        backend.reset_task("rules")
        self.assertIs(backend._proc, session)          # nothing was sent yet
        backend.step("first task", None, "model")
        backend.reset_task("rules")
        self.assertIsNot(backend._proc, session)       # the next task never sees the first
        self.assertEqual(started.call_count, 2)
        session.proc.terminate.assert_called()

    def test_claude_silence_is_retried_only_before_input(self):
        backend, session, _, _ = self.claude()
        replacement = Mock(turns=0, key=session.key, busy=threading.Lock(), started=0.0, lines=queue.Queue())
        replacement.lines.put(json.dumps({"type": "result", "result": '{"actions":[]}'}))
        backend._spare = replacement
        with patch.object(ClaudeCodeBackend, "_FIRST_S", 0.05):
            session.started = replacement.started = -10.0
            backend.step("task", None, "model")
            replacement.send.assert_called_once()
            session.proc.terminate.assert_called()
            backend._slow_until = 0.0
            sent = ActionStream(Mock())
            sent.sent.append(("key", {"keys": "Tab"}))
            backend._proc = stuck = Mock(turns=0, key=session.key, busy=threading.Lock(), started=-10.0,
                                         lines=queue.Queue())
            with self.assertRaises(RuntimeError):
                backend.step("task", None, "model", stream=sent)
            stuck.send.assert_called_once()

    def codex_stream(self):
        with patch("poltermouse.backends.shutil.which", return_value="codex"):
            backend = CodexSubBackend()
        self.addCleanup(backend.close)
        backend._srv_proc = Mock()
        backend._thread_id = "current"
        raw = json.dumps({"actions": [{"tool": "key", "args_json": '{"keys":"Tab"}'}]})
        for msg in [{"id": 1, "result": {"turn": {"id": "active"}}},
                    *[{"method": "item/agentMessage/delta", "params": {
                        "threadId": thread, "turnId": turn, "itemId": "m", "delta": raw}}
                      for thread, turn in [("old", "active"), ("current", "old"), ("current", "active")]]]:
            backend._srv_q.put(json.dumps(msg))
        return backend, raw

    def test_codex_filters_old_events_and_streams_once(self):
        backend, raw = self.codex_stream()
        sent = Mock()
        stream = ActionStream(sent)
        for msg in [{"method": "item/completed", "params": {"threadId": "current", "turnId": "active",
                     "item": {"type": "agentMessage", "id": "m", "text": raw}}},
                    {"method": "turn/completed", "params": {"threadId": "current",
                     "turn": {"id": "active", "status": "completed"}}}]:
            backend._srv_q.put(json.dumps(msg))
        turn = backend.step("task", None, "model", stream=stream)
        sent.assert_called_once_with("key", {"keys": "Tab"})
        self.assertEqual(stream.remaining(turn.calls), [])

    def codex_server(self, silent=()):
        """A stand-in app-server. Turns whose number is in `silent` never answer."""
        with patch("poltermouse.backends.shutil.which", return_value="codex"):
            backend = CodexSubBackend()
        self.addCleanup(backend.close)
        backend._srv_proc = Mock()
        backend._srv_proc.poll.return_value = None
        messages = []

        def rpc(msg):
            messages.append(msg)
            rid, method = msg["id"], msg["method"]
            if method == "thread/start":
                backend._srv_q.put(json.dumps({"id": rid, "result": {"thread": {"id": str(rid)}}}))
            if method == "turn/start":
                tid = msg["params"]["threadId"]
                number = sum(m["method"] == "turn/start" for m in messages)
                backend._srv_q.put(json.dumps({"id": rid, "result": {"turn": {"id": f"t{rid}"}}}))
                if number in silent:
                    return
                raw = json.dumps({"actions": [{"tool": "done", "args_json": "{}"}], "notes": "Source A"})
                for event in [
                    {"method": "item/completed", "params": {"threadId": tid, "turnId": f"t{rid}",
                     "item": {"type": "agentMessage", "text": raw}}},
                    {"method": "thread/tokenUsage/updated", "params": {"threadId": tid, "tokenUsage": {
                        "last": {"inputTokens": 1200, "cachedInputTokens": 1024}}}},
                    {"method": "turn/completed", "params": {"threadId": tid,
                     "turn": {"id": f"t{rid}", "status": "completed"}}},
                ]:
                    backend._srv_q.put(json.dumps(event))

        backend._rpc_send = rpc
        return backend, messages

    def test_codex_task_keeps_its_thread_and_the_next_task_starts_clean(self):
        backend, messages = self.codex_server()
        backend.reset_task("system instructions")
        for view in ("first", "second"):
            result = backend.step(view, b"fake", "model")
            self.assertEqual((result.notes, result.in_tokens, result.cached_tokens), ("Source A", 1200, 1024))
        backend.reset_task("system instructions")
        backend.step("third", b"fake", "model")
        self.assertEqual([m["method"] for m in messages], [
            "thread/start", "turn/start", "turn/start", "thread/unsubscribe", "thread/start", "turn/start"])
        start, one, two, end, again, three = messages
        self.assertTrue(start["params"]["isolatedDynamicTools"])
        self.assertEqual(start["params"]["baseInstructions"], "system instructions")
        self.assertEqual({one["params"]["threadId"], two["params"]["threadId"]}, {end["params"]["threadId"]})
        self.assertNotEqual(three["params"]["threadId"], one["params"]["threadId"])
        for turn in (one, two, three):
            self.assertEqual([i["type"] for i in turn["params"]["input"]], ["localImage", "text"])

    def test_codex_long_task_moves_to_a_new_thread(self):
        backend, messages = self.codex_server()
        backend.reset_task("rules")
        for _ in range(backend._MAX_TURNS + 1):
            backend.step("view", None, "model")
        threads = [m["params"]["threadId"] for m in messages if m["method"] == "turn/start"]
        self.assertEqual(len(set(threads[:-1])), 1)
        self.assertNotEqual(threads[-1], threads[0])

    def test_codex_warm_thread_is_kept_for_the_task_and_yields_to_it(self):
        backend, messages = self.codex_server()
        backend.prewarm("rules")
        backend.prewarm("rules")                       # already warm: nothing more is sent
        backend.reset_task("rules")
        backend.step("view", None, "model")
        self.assertEqual([m["method"] for m in messages], ["thread/start", "turn/start", "turn/start"])
        self.assertIn("not a task", messages[1]["params"]["input"][0]["text"])
        self.assertEqual(messages[1]["params"]["threadId"], messages[2]["params"]["threadId"])
        backend, messages = self.codex_server(silent={1})
        warming = threading.Thread(target=backend.prewarm, args=("rules",))
        warming.start()
        while len(messages) < 2:
            time.sleep(0.01)
        began = time.perf_counter()
        backend.reset_task("rules")
        result = backend.step("view", None, "model")
        warming.join(1)
        self.assertLess(time.perf_counter() - began, 2)
        self.assertEqual(result.notes, "Source A")
        self.assertNotEqual(messages[-1]["params"]["threadId"], messages[1]["params"]["threadId"])

    def test_codex_silent_turn_is_interrupted_and_retried_once(self):
        backend, messages = self.codex_server(silent={1})
        backend.reset_task("rules")
        with patch.object(CodexSubBackend, "_FIRST_S", 0.05), patch.object(subprocess, "Popen") as fallback:
            result = backend.step("view", None, "model")
        fallback.assert_not_called()
        self.assertEqual(result.notes, "Source A")
        self.assertEqual([m["method"] for m in messages], [
            "thread/start", "turn/start", "turn/interrupt", "thread/unsubscribe", "thread/start", "turn/start"])
        self.assertEqual(messages[2]["params"], {"threadId": messages[1]["params"]["threadId"], "turnId": "t2"})

    def test_codex_disconnect_after_dispatch_never_replays(self):
        backend, _ = self.codex_stream()
        backend._srv_q.put(None)
        sent = Mock()
        with patch.object(subprocess, "Popen") as fallback, self.assertRaises(RuntimeError):
            backend.step("task", None, "model", stream=ActionStream(sent))
        fallback.assert_not_called()
        sent.assert_called_once()


class VoiceTests(unittest.TestCase):
    def session(self):
        lv = LocalVoiceSession(on_run_task=Mock(), on_early_transcript=Mock(), on_error=Mock(), speak_replies=False)
        lv.audio.start = Mock()
        lv.audio.stop = Mock()
        lv._load_whisper = Mock()
        self.assertEqual(lv.audio.chunk_samples, 480)
        return lv

    def test_whisper_falls_back_when_gpu_probe_fails(self):
        lv = LocalVoiceSession(on_run_task=Mock())
        whisper, ct = Mock(), Mock()
        ct.get_cuda_device_count.return_value = 1
        with patch.dict(os.environ, POLTERMOUSE_WHISPER_DEVICE="auto"), \
                patch.dict(sys.modules, {"ctranslate2": ct, "faster_whisper": whisper}), \
                patch.object(lv, "_cuda_works", side_effect=subprocess.TimeoutExpired("probe", 10)):
            lv._load_whisper()
        self.assertEqual(whisper.WhisperModel.call_args.kwargs["device"], "cpu")

    def test_short_command_and_continuation(self):
        for continuation in (False, True):
            lv = self.session()
            prepared = threading.Event()
            lv.on_early_transcript.side_effect = lambda text: prepared.set()
            lv._transcribe = Mock(side_effect=["next tab", "next tab and scroll down"])
            result = []
            loud = np.full(480, 8000, dtype=np.int16).tobytes()
            silence = bytes(960)
            samples = [loud]*12 + [silence]*10
            if continuation:
                samples += [loud]*12 + [silence]*32
            else:
                samples += [silence]*10

            def receive(timeout):
                if len(samples) == (44 if continuation else 10):
                    prepared.wait(1)
                if not samples:
                    lv._stop_evt.set()
                    return b""
                return samples.pop(0)

            lv._mic_q.get = receive
            lv._enqueue_dispatch = result.append
            lv._run()
            lv.on_error.assert_not_called()
            self.assertEqual(result, ["next tab and scroll down" if continuation else "next tab"])
            self.assertEqual(lv._transcribe.call_count, 2 if continuation else 1)

    def test_draft_never_acts_until_end_of_speech(self):
        lv = self.session()
        lv._transcribe = Mock(return_value="next tab")
        self.assertEqual(lv._decode_ahead(b"audio"), "next tab")
        lv.on_early_transcript.assert_called_once_with("next tab")
        lv.on_run_task.assert_not_called()

    def test_stop_bypasses_busy_dispatcher(self):
        lv = self.session()
        lv._is_task_busy = lambda: True
        lv.on_stop_task = Mock()
        lv._enqueue_dispatch("stop")
        lv.on_stop_task.assert_called_once()
        lv.on_run_task.assert_not_called()


class SilentRepliesTest(unittest.TestCase):
    def test_replies_are_written_not_spoken_by_default(self):
        from poltermouse.config import PoltermouseConfig
        from poltermouse.voice import GPTLiveSession

        self.assertFalse(PoltermouseConfig().speak_replies)
        captions = []
        lv = LocalVoiceSession(on_run_task=lambda t: "Report written.",
                               on_transcript=lambda who, text: captions.append((who, text)))
        with patch("poltermouse.local_voice.subprocess.Popen") as popen, \
             patch("poltermouse.local_voice.threading.Thread") as thread:
            lv._dispatch_utterance("write the report")
        self.assertIn(("Poltermouse", "Report written."), captions)
        popen.assert_not_called()
        thread.assert_not_called()

        session = GPTLiveSession.__new__(GPTLiveSession)
        session.enable_speaker = False
        session.audio = Mock()
        session._conn_gen = 1
        session._stop_evt = threading.Event()
        session._handle_server_event({"type": "response.output_audio.delta", "delta": "AAAA"}, 1)
        session.audio.play_pcm.assert_not_called()
