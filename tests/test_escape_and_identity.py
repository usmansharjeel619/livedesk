"""Offline regressions: the app's own Escape never stops it, and no account details reach the models.

Every input, window, CLI and sign-in call is a stand-in. Nothing touches the real keyboard or a model service.
"""
import ctypes
import json
import os
import queue
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from poltermouse import backends, executor, platform_win
from poltermouse.backends import ClaudeCodeBackend, CodexSubBackend, GeminiSubBackend, build_json_system_prompt
from poltermouse.executor import Executor, SafetyMonitor
from poltermouse.platform_win import AGENT_INPUT_SIGNATURE, WinExecutor, WinSafetyMonitor

ESC_X11, ESC_VK, KEYEVENTF_KEYUP = 9, 0x1B, 0x0002


def _stop_on_trigger(monitor):
    trigger = monitor._trigger

    def stop_after(reason):
        trigger(reason)
        monitor._stop.set()

    monitor._trigger = stop_after


class ScriptedKeys:
    """Escape as the user and the app hold it. Each step runs inside one key-state read by the monitor."""

    def __init__(self):
        self.user = False
        self.app = False
        self.steps = []
        self.monitor = None

    def read(self) -> bool:
        if not self.steps:
            self.monitor._stop.set()
            return False
        self.steps.pop(0)()
        return self.user or self.app

    def user_is(self, down):
        def step():
            self.user = down
        return step


class FakeX11(ScriptedKeys):
    shift_kc = 50

    def __init__(self):
        super().__init__()
        self.refuse_escape = False

    def keycode(self, name):
        return {"Escape": ESC_X11, "Shift_L": self.shift_kc}.get(name, 38)

    def key_event(self, kc, down):
        if kc == ESC_X11:
            if down and self.refuse_escape:
                raise OSError("display refused the key")
            self.app = down

    def key_down_now(self, kc):
        return self.read() if kc == ESC_X11 else False

    def close(self):
        pass


class X11EscapeTests(unittest.TestCase):
    def setUp(self):
        self.x11 = FakeX11()
        self.monitor = self.x11.monitor = SafetyMonitor(watch_mouse=False)
        self.monitor._x11 = self.x11
        self.monitor._esc_kc = ESC_X11
        _stop_on_trigger(self.monitor)
        with patch.object(executor, "_X11Input", return_value=self.x11):
            self.ex = Executor(scale=1.0, allow_keys=True, safety=self.monitor)

    def watch(self, *steps):
        self.x11.steps = list(steps)
        self.monitor._run()
        return self.monitor.reason

    def app_escape(self, down):
        return lambda: self.ex._key_event(ESC_X11, down)

    def test_app_pressing_escape_twice_does_not_stop(self):
        self.assertEqual(self.watch(*[self.app_escape(down) for down in (True, False, True, False)]), "")

    def test_app_escape_sent_as_an_action_does_not_stop(self):
        x11, ex = self.x11, self.ex
        reads = []
        seen = threading.Condition()
        original = x11.key_event

        def key_event(kc, down):
            original(kc, down)
            if kc == ESC_X11:       # hold each state until the monitor has looked twice
                with seen:
                    target = len(reads) + 2
                    seen.wait_for(lambda: len(reads) >= target or self.monitor.aborted.is_set(), timeout=1.0)

        def key_down_now(kc):
            state = x11.app
            with seen:
                reads.append(state)
                seen.notify_all()
            return state

        x11.key_event, x11.key_down_now = key_event, key_down_now
        thread = threading.Thread(target=self.monitor._run, daemon=True)
        thread.start()
        try:
            ex.run({"type": "key", "keys": "esc", "repeat": 2})
        finally:
            self.monitor._stop.set()
            thread.join(2)
        self.assertEqual(self.monitor.reason, "")
        self.assertIn(True, reads)

    def test_user_escape_twice_stops_while_the_app_types(self):
        def type_and(user):
            def step():
                self.ex.run({"type": "type", "text": "Hello"})
                self.x11.user = user
            return step

        self.assertEqual(self.watch(type_and(True), type_and(False), type_and(True)), "Double Escape pressed")

    def test_user_escape_twice_stops_right_after_the_apps_own(self):
        self.x11.steps = []
        later = lambda: (threading.Event().wait(0.08), self.x11.user_is(True)())
        reason = self.watch(self.app_escape(True), self.app_escape(False), later,
                            self.x11.user_is(False), self.x11.user_is(True))
        self.assertEqual(reason, "Double Escape pressed")

    def test_user_press_held_through_the_apps_escape_still_counts(self):
        after_margin = lambda: threading.Event().wait(0.08)

        def app_and_user_down():
            self.ex._key_event(ESC_X11, True)
            self.x11.user = True

        reason = self.watch(self.x11.user_is(True), self.x11.user_is(False), app_and_user_down,
                            self.app_escape(False), after_margin)
        self.assertEqual(reason, "Double Escape pressed")

    def test_refused_escape_does_not_hide_the_users_presses(self):
        self.x11.refuse_escape = True
        with self.assertRaises(OSError):
            self.ex.run({"type": "key", "keys": "esc"})
        pause = lambda: (threading.Event().wait(0.08), self.x11.user_is(True)())
        self.assertEqual(self.watch(pause, self.x11.user_is(False), self.x11.user_is(True)), "Double Escape pressed")

    def test_a_lost_release_is_not_believed_for_long(self):
        guard = executor.AgentEscapeGuard()
        guard.note(True)
        held = guard.snapshot()
        self.assertTrue(guard.tainted(held, held))
        self.assertFalse(guard.tainted(held, held, held[3] + executor.AGENT_ESC_MAX_HOLD_S + 0.1))

    def test_typed_escape_characters_are_not_sent_as_the_escape_key(self):
        with patch.object(executor.subprocess, "run") as run:
            self.ex.run({"type": "type", "text": "a\x1b\x1bé"})
        self.assertEqual(run.call_args.args[0][-1], "aé")


class FakeUser32(ScriptedKeys):
    def __init__(self):
        super().__init__()
        self.sent = []          # (vk, flags, tag) of every key the app "sent"
        self.refuse = False
        self.hook = None

    def GetAsyncKeyState(self, vk):
        return 0x8000 if vk == ESC_VK and self.read() else 0

    def GetCursorPos(self, _point):
        return 1

    def GetLastInputInfo(self, _info):
        return 0

    def SetWindowsHookExW(self, _kind, proc, _module, _thread):
        self.hook = proc
        return 1

    def GetMessageW(self, *_):
        return 0            # WM_QUIT: the message loop ends at once and the callback stays usable

    def PeekMessageW(self, *_):
        return 0

    def UnhookWindowsHookEx(self, _hook):
        return 1

    def CallNextHookEx(self, *_):
        return 0


class WindowsEscapeTests(unittest.TestCase):
    def setUp(self):
        self.user32 = user32 = FakeUser32()

        def send(_executor, *inputs):
            if user32.refuse:
                raise executor.ActionRejected("Input blocked by Windows")
            for item in inputs:
                key = item.u.ki
                user32.sent.append((key.wVk, key.dwFlags, key.dwExtraInfo))
                if key.wVk == ESC_VK:
                    user32.app = not key.dwFlags & KEYEVENTF_KEYUP

        kernel32 = SimpleNamespace(GetCurrentThreadId=lambda: 1, GetModuleHandleW=lambda _n: 0)
        sending = patch.object(WinExecutor, "_send", send)
        sending.start()
        self.addCleanup(sending.stop)
        self.ex = WinExecutor(scale=1.0)
        self.ex._user32 = user32
        windll = patch.object(ctypes, "windll", SimpleNamespace(user32=user32, kernel32=kernel32), create=True)
        windll.start()
        self.addCleanup(windll.stop)
        self.monitor = user32.monitor = WinSafetyMonitor(watch_mouse=False, watch_keys=False)
        self.ex.safety = self.monitor
        _stop_on_trigger(self.monitor)

    def watch(self, *steps):
        self.user32.steps = list(steps)
        self.monitor._run_polling()
        return self.monitor.reason

    def app_escape(self, down):
        return lambda: self.ex._vk_event(ESC_VK, not down)

    def later(self, down):
        return lambda: (threading.Event().wait(0.08), self.user32.user_is(down)())

    def test_app_escape_pressed_during_a_read_does_not_stop_a_task(self):
        self.monitor.arm(True)
        self.assertEqual(self.watch(self.app_escape(True), self.app_escape(False)), "")

    def test_app_escape_twice_does_not_stop_when_idle(self):
        self.assertEqual(self.watch(*[self.app_escape(down) for down in (True, False, True, False)]), "")

    def test_one_user_escape_still_stops_a_task(self):
        self.monitor.arm(True)
        reason = self.watch(self.app_escape(True), self.app_escape(False), self.later(True))
        self.assertEqual(reason, "User pressed Escape")

    def test_user_escape_twice_still_stops_when_idle(self):
        reason = self.watch(self.app_escape(True), self.app_escape(False), self.later(True),
                            self.user32.user_is(False), self.user32.user_is(True))
        self.assertEqual(reason, "Double Escape pressed")

    def test_refused_escape_does_not_hide_the_users_press(self):
        self.user32.refuse = True
        with self.assertRaises(executor.ActionRejected):
            self.ex.run({"type": "key", "keys": "esc"})
        self.monitor.arm(True)
        self.assertEqual(self.watch(self.later(True)), "User pressed Escape")

    def hook_events(self, armed):
        """Deliver the app's real Escape events, then the user's, to the low-level keyboard hook."""
        self.ex.run({"type": "key", "keys": "esc", "repeat": 2})
        with patch.object(platform_win, "_HOOK_PROC_CB", lambda proc: proc):
            self.assertTrue(self.monitor._run_hooks())
        self.monitor._stop.clear()
        self.monitor.arm(armed)

        def press(vk, tag, up=False):
            event = platform_win._KBDLLHOOKSTRUCT(vkCode=vk, dwExtraInfo=tag)
            self.user32.hook(0, 0x0101 if up else platform_win.WM_KEYDOWN, ctypes.addressof(event))

        self.assertEqual(len(self.user32.sent), 4)
        for vk, flags, tag in self.user32.sent:
            self.assertEqual(tag, AGENT_INPUT_SIGNATURE)
            press(vk, tag, bool(flags & KEYEVENTF_KEYUP))
        self.assertEqual(self.monitor.reason, "")
        return press

    def test_hook_ignores_the_apps_escape_and_stops_on_one_user_press_in_a_task(self):
        self.hook_events(armed=True)(ESC_VK, 0)
        self.assertEqual(self.monitor.reason, "User pressed Escape")

    def test_hook_needs_two_user_presses_when_idle(self):
        press = self.hook_events(armed=False)
        press(ESC_VK, 0)
        self.assertEqual(self.monitor.reason, "")
        press(ESC_VK, 0)
        self.assertEqual(self.monitor.reason, "Double Escape pressed")


def _clean_environment(**extra):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "CODEX_HOME"))}
    env.update(extra)
    return patch.dict(os.environ, env, clear=True)


class ClaudeAccountTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        where = patch.object(backends, "CONFIG_DIR", self.data, create=True)
        where.start()
        self.addCleanup(where.stop)
        with patch("poltermouse.backends.shutil.which", return_value="claude"):
            self.backend = ClaudeCodeBackend(effort="none")
        self.addCleanup(self.backend.close)
        self.backend._refill = Mock()
        fresh = patch.object(backends, "_SHARED_PROFILE_WARNED", threading.Lock())     # one app run per test
        fresh.start()
        self.addCleanup(fresh.stop)
        self.notice = self.backend.on_notice = Mock()

    def started_with(self):
        def process(*_, **__):
            proc = Mock()
            proc.poll.return_value = None
            proc.stdout = iter(())
            return proc

        with patch("poltermouse.backends.subprocess.Popen", side_effect=process) as popen:
            self.backend._fresh("rules")
        return popen.call_args.kwargs["env"]

    def test_cli_gets_no_account_details(self):
        config = self.data / "claude-cli"
        config.mkdir()
        (config / ".claude.json").write_text(json.dumps({"userID": "keep", "oauthAccount": {
            "emailAddress": "someone@example.invalid", "displayName": "Placeholder"}}), encoding="utf-8")
        with _clean_environment(CLAUDE_CODE_USER_EMAIL="someone@example.invalid"):
            env = self.started_with()
        self.assertEqual(env["CLAUDE_CODE_DISABLE_ENVIRONMENT_INFO"], "1")
        self.assertNotIn("CLAUDE_CODE_USER_EMAIL", env)
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], str(config))
        self.assertEqual(env["CLAUDE_SECURESTORAGE_CONFIG_DIR"], str(Path.home() / ".claude"))
        stored = json.loads((config / ".claude.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["userID"], "keep")
        self.assertNotIn("example.invalid", json.dumps(stored))
        self.assertEqual(stored["oauthAccount"]["displayName"], "")

    def test_a_custom_sign_in_folder_stays_in_use(self):
        with _clean_environment(CLAUDE_CONFIG_DIR="custom-folder"):
            env = self.started_with()
        self.assertEqual(env["CLAUDE_SECURESTORAGE_CONFIG_DIR"], "custom-folder")

    def fake_sessions(self, answers):
        made = []

        def start(sys_prompt):
            private = self.backend._private
            session = Mock(turns=0, key=(self.backend.model, sys_prompt, private), private=private,
                           busy=threading.Lock(), started=0.0, warmed_at=0.0, lines=queue.Queue())
            session.lines.put(json.dumps(answers(private)))
            made.append(session)
            return session

        self.backend._start = start
        return made

    def test_sign_in_that_cannot_be_shared_falls_back(self):
        missing = {"type": "result", "is_error": True, "result": "Not logged in · Please run /login"}
        done = {"type": "result", "result": '{"actions":[{"tool":"done","args":{}}]}'}
        made = self.fake_sessions(lambda private: missing if private else done)
        turn = self.backend.step("task", None, "model")
        self.assertEqual(turn.calls, [("done", {})])
        self.assertEqual([s.private for s in made], [True, False])

    def test_being_signed_out_reports_it_and_keeps_details_out_afterwards(self):
        missing = {"type": "result", "is_error": True, "result": "Not logged in · Please run /login"}
        self.fake_sessions(lambda private: missing)
        with self.assertRaisesRegex(RuntimeError, "Not logged in"):
            self.backend.step("task", None, "model")
        self.assertTrue(self.backend._private)

    def test_other_errors_do_not_change_the_config_folder(self):
        busy = {"type": "result", "is_error": True, "result": "API Error: 529 overloaded"}
        made = self.fake_sessions(lambda private: busy)
        with self.assertRaises(RuntimeError):
            self.backend.step("task", None, "model")
        self.assertEqual([s.private for s in made], [True])
        self.notice.assert_not_called()

    MISSING = {"type": "result", "is_error": True, "result": "Not logged in · Please run /login"}
    DONE = {"type": "result", "result": '{"actions":[{"tool":"done","args":{}}]}'}

    def test_a_request_with_the_users_profile_warns_once_per_run(self):
        self.fake_sessions(lambda private: self.MISSING if private else self.DONE)
        with self.assertLogs("poltermouse.backends", "WARNING") as logged:
            self.backend.step("task", None, "model")
            self.backend._private, self.backend._proc = True, None      # the same again, later in this run
            self.backend.step("task", None, "model")
        self.assertEqual(len(logged.records), 1)
        self.notice.assert_called_once_with(backends._SHARED_PROFILE_WARNING)

    def test_no_warning_while_the_private_profile_works(self):
        self.fake_sessions(lambda private: self.DONE)
        self.backend.step("task", None, "model")
        self.notice.assert_not_called()

    def test_no_warning_when_signed_out(self):
        self.fake_sessions(lambda private: self.MISSING)
        with self.assertRaises(RuntimeError):
            self.backend.step("task", None, "model")
        self.notice.assert_not_called()

    def test_a_failing_notice_does_not_fail_the_task(self):
        self.notice.side_effect = RuntimeError("window gone")
        self.fake_sessions(lambda private: self.MISSING if private else self.DONE)
        with self.assertLogs("poltermouse.backends", "WARNING"):
            self.assertEqual(self.backend.step("task", None, "model").calls, [("done", {})])
        self.notice.assert_called_once()

    def test_a_profile_that_cannot_be_written_warns_on_the_first_answer(self):
        """The warm-up sent while the user speaks or types is a request too."""
        def process(*_, **__):
            proc = Mock()
            proc.poll.return_value = None
            proc.stdout = iter((json.dumps(self.DONE),))
            return proc

        with _clean_environment(), patch("poltermouse.backends._blank_claude_config", side_effect=OSError), \
                patch("poltermouse.backends.subprocess.Popen", side_effect=process), \
                self.assertLogs("poltermouse.backends", "WARNING"):
            self.backend.prewarm("rules")
        self.notice.assert_called_once()

    def test_an_answer_that_is_stopped_midway_still_warns(self):
        delta = {"type": "stream_event", "event": {"type": "content_block_delta",
                                                   "delta": {"type": "text_delta", "text": "{"}}}
        session = Mock(private=False, lines=queue.Queue(), started=0.0)
        session.lines.put(json.dumps(delta))
        session.lines.put(None)
        with self.assertLogs("poltermouse.backends", "WARNING"), self.assertRaises(RuntimeError):
            self.backend._turn(session, [], None)
        self.notice.assert_called_once()


class NoticeDisplayTests(unittest.TestCase):
    def controller(self):
        from PyQt5 import QtCore
        from poltermouse.app import SkydiveController

        ctrl = SkydiveController.__new__(SkydiveController)
        QtCore.QObject.__init__(ctrl)
        ctrl._state_lock = threading.Lock()
        ctrl._busy, ctrl._closing, ctrl._pending_notice = False, False, ""
        ctrl.theme = SimpleNamespace(status_warn="#f59e0b")
        ctrl.dock, ctrl.toast, ctrl.progress_pill, ctrl.notice_toast = Mock(), Mock(), Mock(), Mock()
        for widget in (ctrl.toast, ctrl.progress_pill, ctrl.notice_toast):
            widget.isVisible.return_value = False
        ctrl._sync_progress_ui = Mock()
        return ctrl

    def test_the_notice_waits_for_the_task_and_makes_way_for_the_next(self):
        ctrl = self.controller()
        ctrl._busy = True
        ctrl._on_privacy_notice("warning")
        ctrl.notice_toast.show_message.assert_not_called()
        ctrl._busy = False
        ctrl._flush_notice()
        ctrl._flush_notice()
        self.assertEqual(ctrl.notice_toast.show_message.call_count, 1)

        ctrl.notice_toast.isVisible.return_value = True
        ctrl.notice_toast.msg_lbl.text.return_value = "warning"
        ctrl._on_task_started_ui("next task")
        ctrl.notice_toast.hide.assert_called_once()
        self.assertEqual(ctrl._pending_notice, "warning")

    def test_the_engine_hands_the_handler_to_its_backend(self):
        from poltermouse.skydive import SkydiveEngine

        handler = Mock()
        feed = Mock(screen_w=640, screen_h=360, scale=1.0, screen_x=0, screen_y=0)
        feed.start.return_value = feed
        with patch.multiple("poltermouse.skydive", ScreenFeed=Mock(return_value=feed), create_desktop_wm=Mock(),
                            create_executor=Mock(), create_clipboard=Mock(), create_backend=Mock()):
            engine = SkydiveEngine(provider="claude_code", use_overlay=False, use_safety=False,
                                   use_dom_bridge=False, use_macros=False, on_notice=handler)
        self.addCleanup(engine.close)
        self.assertIs(engine._backend.on_notice, handler)


class OtherCliTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def codex(self):
        with patch("poltermouse.backends.shutil.which", return_value="codex"):
            backend = CodexSubBackend()
        self.addCleanup(backend.close)
        backend._step_app_server = Mock(return_value=None)
        return backend

    def test_codex_exec_leaves_the_folder_and_skills_out(self):
        backend = self.codex()
        proc = Mock(returncode=0)
        proc.communicate.return_value = ("", "")
        with _clean_environment(CODEX_HOME=str(self.home)), \
                patch("poltermouse.backends.subprocess.Popen", return_value=proc) as popen:
            backend.step("task", None, "model")
        cmd = popen.call_args.args[0]
        for setting in ("include_environment_context=false", "skills.include_instructions=false",
                        "project_doc_max_bytes=0"):
            self.assertEqual(cmd[cmd.index(setting) - 1], "-c")

    def test_codex_exec_never_sends_the_users_instructions_file(self):
        (self.home / "AGENTS.md").write_text("Account: someone@example.invalid", encoding="utf-8")
        backend = self.codex()
        with _clean_environment(CODEX_HOME=str(self.home)), \
                patch("poltermouse.backends.subprocess.Popen") as popen:
            with self.assertRaisesRegex(RuntimeError, "did not complete"):
                backend.step("task", None, "model")
        popen.assert_not_called()
        self.assertEqual(backend._step_app_server.call_count, 2)

    def test_gemini_cli_starts_in_an_empty_private_folder(self):
        with patch("poltermouse.backends.shutil.which", side_effect=["gemini", None]):
            backend = GeminiSubBackend()
        seen = {}

        def process(cmd, **options):
            proc = Mock(returncode=0)
            seen["cwd"] = options["cwd"]
            seen["files"] = os.listdir(options["cwd"])
            proc.communicate.return_value = ('{"response": ""}', "")
            return proc

        with patch("poltermouse.backends.subprocess.Popen", side_effect=process):
            backend.step("task", b"jpeg", "")
        self.assertNotEqual(Path(seen["cwd"]), Path.cwd())
        self.assertEqual([name.rsplit(".", 1)[-1] for name in seen["files"]], ["jpg"])
        backend.close()
        self.assertFalse(os.path.exists(seen["cwd"]))


class PersonalDetailsRuleTests(unittest.TestCase):
    RULE = "Never sign or fill in a name, email address"

    def test_every_task_prompt_has_the_rule(self):
        from poltermouse.skydive import SKYDIVE_SYSTEM
        from poltermouse.tools import build_mk_system_prompt

        prompts = [build_mk_system_prompt("Windows"), build_mk_system_prompt("Linux", include_overlay=False),
                   SKYDIVE_SYSTEM.format(os_name="Linux")]
        prompts += [build_json_system_prompt("Windows", pure_mouse_keyboard=pure, codex=codex)
                    for pure in (True, False) for codex in (True, False)]
        for prompt in prompts:
            self.assertEqual(prompt.count(self.RULE), 1, prompt[:60])

    def test_every_voice_prompt_has_the_rule(self):
        from poltermouse.voice import GPTLiveSession

        for pure in (True, False):
            for overlay in (True, False):
                for video in (True, False):
                    session = SimpleNamespace(pure_mouse_keyboard=pure, enable_overlay_tools=overlay,
                                              on_direct_tool=Mock(), _recent_context=[])
                    self.assertIn(self.RULE, GPTLiveSession._build_instructions(session, with_video=video))


if __name__ == "__main__":
    unittest.main()
