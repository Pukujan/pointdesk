"""Synthetic Live sessions. No ML dependencies, real app actions, captures, or CLI requests."""
import base64
import io
import json
from pathlib import Path
import sys
import tempfile
from unittest import TestCase, mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pointdesk"))
from bridge import Desktop, DeskError
import live
import live_actions
import live_codex
import workspace
from protocol import Server


def view(**kwargs):
    base = dict(app="com.brave.Browser", target="a", display="primary", width=330, height=180,
                x=10, y=15, mime="image/jpeg", data=base64.b64encode(b"\xff\xd8\xff\xff\xd9").decode())
    return dict(base, **kwargs)


class LiveTest(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.calls = []
        self.clock = 0
        self.frame = view()
        def invoke(data):
            self.calls.append(data)
            if data["op"] == "capture":
                return self.frame
            if data["op"] == "locate":
                return dict(x=98, y=124)
            if data.get("action") == "list":
                return dict(apps=[dict(app="com.brave.Browser", name="Brave Browser", running=True, front=False)])
            return dict(ok=True)
        self.desk = Desktop(workspace=True, root=temp.name, invoke=invoke)
        self.send = mock.Mock()
        self.brain = mock.Mock()
        self.brain.infer.return_value = 'click Save'
        self.brain.hear.return_value = 'Scroll down a little.'
        self.brain.speak.return_value = b"RIFF"
        self.worker = live.Live(self.desk, self.brain, self.send, lambda: self.clock)

    def test_passive_until_sample_and_bounded_buffer(self):
        self.assertFalse(self.calls)
        for _ in range(12):
            self.worker.handle({"op": "sample"})
            self.clock += 0.5
        self.assertEqual(len(self.worker.frames), 8)
        self.clock += 3
        self.worker.sample()
        self.assertEqual(len(self.worker.frames), 1)
        self.frame = view(display="second")
        self.worker.sample()
        self.assertEqual(len(self.worker.frames), 1)
        self.worker.handle({"op": "clear"})
        self.assertFalse(self.worker.frames)

    @mock.patch("live.video", return_value="eight frames")
    def test_temporal_question_needs_video(self, render):
        with self.assertRaises(DeskError):
            self.worker.handle(dict(op="turn", text="What just changed?"))
        for _ in range(8):
            self.worker.sample()
            self.clock += 0.5
        self.worker.handle(dict(op="turn", text="Which tab lit up first?"))
        self.assertEqual(self.brain.infer.call_args.kwargs["video"], "eight frames")
        self.assertEqual(len(render.call_args.args[0]), 8)
        self.assertFalse(self.worker.frames)
        self.assertTrue(all(r["op"] == "capture" for r in self.calls))

    @mock.patch("live.image", return_value="image")
    def test_model_replies_are_never_actions(self, _):
        for _ in range(8):
            self.worker.handle(dict(op="turn", text="What do you see?"))
        self.assertEqual(len(self.worker.history), 5)
        self.assertTrue(all(r["op"] == "capture" for r in self.calls))
        self.worker.handle(dict(op="turn", text="Clear conversation."))
        self.assertFalse(self.worker.history)

    def test_speech_direct_path_reuses_no_action_token(self):
        self.worker.handle(dict(op="turn", audio="AAA=", voice="us-f"))
        self.assertEqual(self.calls[-1]["lines"], 2)
        self.assertIsNone(self.desk.pending)
        self.brain.infer.assert_not_called()
        self.send.assert_any_call("speech", audio="UklGRg==")
        self.assertEqual([c["op"] for c in self.calls], ["capture", "capture", "act"])

    def test_preview_transcribes_only_and_is_bound_to_exact_audio(self):
        self.worker.handle(dict(op="preview", audio="AAA="))
        self.assertEqual(self.calls, [])
        self.send.assert_not_called()
        self.worker.handle(dict(op="turn", audio="AAA="))
        self.assertIsNone(self.worker.preview)
        self.assertEqual(self.brain.hear.call_count, 1)
        self.worker.handle(dict(op="preview", audio="AAA="))
        self.worker.handle(dict(op="turn", audio="AQI="))
        self.assertEqual(self.brain.hear.call_count, 3)
        self.assertEqual(sum(c["op"]=="act" for c in self.calls), 2)

    def test_pointing_window_change_after_asr(self):
        self.worker.sample()
        self.frame = view(target="changed")
        with self.assertRaisesRegex(DeskError, "window changed"):
            self.worker.handle(dict(op="turn", text="click here"))
        self.assertIsNone(self.desk.pending)
        self.assertFalse(any(c["op"] == "act" for c in self.calls))

    def test_multistep_rechecks_each_target(self):
        actions = live_actions.plan("Click the Save button, then press Enter, then scroll down.")
        self.assertEqual(len(actions), 3)
        live_actions.execute(self.desk, actions, lambda: None, initial=self.frame, wait=lambda _: None)
        self.assertEqual([c["op"] for c in self.calls],
                         ["capture", "locate", "act", "capture", "act", "capture", "act"])
        self.assertEqual(self.calls[1]["label"], "save")
        self.assertEqual(self.calls[2]["x"], 98)
        self.assertIsNone(self.desk.pending)
        with self.assertRaises(DeskError):
            live_actions.plan("Click OK then do something vague.")

    def test_project_only_on_explicit_handoff(self):
        with mock.patch.object(self.worker.coding, "start") as start:
            self.worker.handle(dict(op="turn", text="Ask Codex to fix this button", project="/example"))
            start.assert_called_once_with("/example", "fix this button", base64.b64decode(self.frame["data"]))
            self.worker.handle(dict(op="turn", text="Codex, run tests", project="/example"))
            start.assert_called_with("/example", "run tests", None)
        self.assertEqual(live_codex.command("/example", "previous", None),
                         ["codex","exec","resume","--json","--skip-git-repo-check","--","previous","-"])
        with self.assertRaisesRegex(DeskError, "project folder"):
            self.worker.coding.start(None, "run tests")

    def test_codex_thread_is_scoped_and_cli_output_is_parsed(self):
        proc = mock.MagicMock()
        proc.stdout = io.StringIO('{"type":"thread.started","thread_id":"123"}\n'
                                 '{"type":"item.completed","item":{"type":"agent_message","text":"Done."}}\n')
        proc.returncode = 0
        job = self.worker.coding
        job.process = proc
        job.finish(proc, tempfile.TemporaryDirectory(), "/chosen", "run tests")
        self.assertEqual(job.threads, {"/chosen": "123"})
        self.send.assert_called_with("coding", text="Done.", busy=False)

    def test_voice_switch(self):
        self.worker.handle(dict(op="turn", text="Show me Brave browser."))
        self.assertEqual(self.calls[-1], dict(op="workspace", action="activate", app="com.brave.Browser"))
        self.assertEqual(live_actions.plan("Press Command L."), [dict(action="shortcut", key="address_bar")])
        self.assertEqual(live_actions.plan("Press L."), [])
        self.assertEqual(live_actions.plan("Type Hello world"), [dict(action="type", text="Hello world")])

    def test_no_input_after_stop(self):
        self.worker.sample()
        self.desk.gate.disabled.touch()
        with self.assertRaisesRegex(DeskError, "turned off"):
            self.worker.handle(dict(op="turn", text="Press Enter"))
        self.assertFalse(any(c["op"] == "act" for c in self.calls))

    def test_antigravity_request_shape(self):
        data = json.loads(workspace.perform(self.desk, dict(action="set_text", app="com.brave.Browser",
            window="test", label="Address and search bar", text="iPhone 15", background=False))[0]["text"])
        self.assertFalse(data["submitted"])
        self.assertNotIn("background", self.calls[-1])

    def test_antigravity_23_second_delay_and_expiry(self):
        with mock.patch("bridge.time.monotonic", return_value=100):
            frame = self.desk.snapshot(dict(mode="current", for_action=True))
        code = json.loads(frame[0]["text"])["frame_id"]
        with mock.patch("bridge.time.monotonic", return_value=123):
            self.desk.action(dict(action="key", key="enter", frame_id=code))
        self.assertEqual(self.calls[-1]["action"], "key")
        with self.assertRaises(DeskError):
            self.desk.action(dict(action="key", key="enter", frame_id=code))

    def test_one_call_search_no_typing_or_click(self):
        with mock.patch.object(workspace, "WRITE", workspace.WRITE + ("search",)):
            schema = Server(self.desk).tools["workspace_action"]
            self.assertIn("search", schema["inputSchema"]["properties"]["action"]["enum"])
            for request in ("Search Brave for iPhone 15.", "Search for iPhone 15 in Brave.",
                            "Search in Brave Browser for iPhone 15"):
                actions = live_actions.plan(request)
                self.assertEqual(len(actions), 1)
                live_actions.execute(self.desk, actions, self.desk.gate.check_enabled)
                self.assertEqual(self.calls.pop(), {"op":"workspace","action":"search","app":"com.brave.Browser",
                                                     "text":"iPhone 15","background":False})
            self.assertFalse(self.calls)
            with self.assertRaises(DeskError):
                workspace.perform(self.desk, dict(action="search", app="com.brave.Browser", text="  "))

    def test_query_only_in_active_brave_and_no_guess_for_wrong_browser(self):
        with mock.patch.object(workspace, "WRITE", workspace.WRITE + ("search",)):
            self.worker.handle(dict(op="turn", text="Search for iPhone 15."))
            self.assertEqual(self.calls[-1]["action"], "search")
            self.frame = view(app="com.example.Editor")
            self.calls.clear()
            for command in ("Search for iPhone 15.", "Search grade for iPhone 15."):
                self.worker.handle(dict(op="turn", text=command))
            self.assertTrue(all(x["op"] == "capture" for x in self.calls))
            self.brain.infer.assert_not_called()

    def test_unsupported_field_is_still_rejected(self):
        with self.assertRaises(DeskError):
            workspace.perform(self.desk, dict(action="activate", app="com.brave.Browser", background=False))
