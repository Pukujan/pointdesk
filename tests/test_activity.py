"""Local menu state with a temporary home and stubbed desktop operations only."""
import base64
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from unittest import TestCase, mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pointdesk"))
from bridge import DeskError, Desktop
from protocol import Server, serve
import workspace


def initialize(name="Test client"):
    return {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"clientInfo": {"name": name, "version": "private-version"}}}


def first(content):
    return json.loads(content[0]["text"])


APP = "org.private.app"
RESERVE = {"mode": "current", "for_action": True}


class Activity(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "pointdesk"
        self.path = self.root / "sessions" / f"{os.getpid()}.json"
        self.calls = []
        self.desk = Desktop(root=self.root, workspace=True, invoke=self.fake)
        self.server = Server(self.desk)

    def state(self):
        return json.loads(self.path.read_text())

    def fake(self, request):
        op = request["op"]
        self.calls.append((op, self.state()["activity"] if self.path.exists() else None))
        if op in ("capture", "test"):
            return {"width": 10, "height": 10, "x": 1, "y": 2,
                    "app": APP, "target": "private-target", "display": "private-display",
                    "mime": "image/jpeg", "data": base64.b64encode(b"\xff\xd8\xff\xff\xd9").decode()}
        if op == "status":
            return {"app": APP, "capture": True, "control": True}
        if op == "workspace" and request["action"] == "list":
            return {"apps": []}
        return {"ok": True}

    def tool(self, tool, **args):
        result = self.server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                     "params": {"name": tool, "arguments": args}})["result"]
        self.assertFalse(result["isError"])
        return first(result["content"])

    def test_session_starts_only_on_initialize(self):
        self.assertFalse(self.root.exists())
        self.server.handle(initialize("Codex\n\x00"))
        data = self.state()
        self.assertEqual(set(data), {"pid", "client", "mode", "activity", "updated", "last", "lastAt"})
        self.assertEqual(data["client"], "Codex")
        self.assertEqual(data["pid"], os.getpid())
        self.assertEqual((data["mode"], data["activity"]), ("workspace", "idle"))
        self.assertEqual((data["last"], data["lastAt"]), ("", 0))
        self.assertGreater(data["updated"], 0)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        for mode, options in [("view", {}), ("selected", {"allowed": [APP]}),
                              ("foreground", {"foreground": True})]:
            desk = Desktop(root=self.root, invoke=self.fake, **options)
            Server(desk).handle(initialize(None))
            self.assertEqual(self.state()["mode"], mode)
            self.assertEqual(self.state()["client"], "MCP client")
            desk.session.close()

    def test_real_operations_report_category_only(self):
        self.server.handle(initialize())
        base = self.state()
        self.tool("screen_snapshot", mode="status")
        self.tool("screen_snapshot", mode="test")
        self.assertEqual(self.state(), base)
        self.tool("workspace_inspect", action="list", query="private-query")
        self.assertEqual(self.state()["last"], "inspect")
        token = self.tool("screen_snapshot", **RESERVE)["frame_id"]
        self.assertEqual(self.state()["last"], "capture")
        self.tool("desktop_action", frame_id=token, action="type", text="private-input")
        self.tool("workspace_action", action="press", app=APP,
                  window="private-title", label="private-label")
        self.assertEqual(self.calls, [("status", "idle"), ("test", "idle"),
                                      ("workspace", "inspect"), ("capture", "capture"),
                                      ("act", "control"), ("workspace", "control")])
        state = self.state()
        self.assertEqual((state["activity"], state["last"]), ("idle", "control"))
        self.assertGreaterEqual(state["lastAt"], base["updated"])
        self.assertGreaterEqual(state["updated"], state["lastAt"])
        self.assertNotIn("private", self.path.read_text())
        self.assertNotIn(token, self.path.read_text())
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_disabled_denies_live_reads_and_writes_and_redacts_status(self):
        self.server.handle(initialize())
        self.desk.gate.disabled.touch()
        before = self.state()
        for args in ({"mode": "current"}, RESERVE):
            with self.assertRaisesRegex(DeskError, "turned off"):
                self.desk.snapshot(args)
        for args in ({"action": "list"}, {"action": "windows", "app": APP},
                     {"action": "controls", "app": APP, "window": "one"}):
            with self.assertRaisesRegex(DeskError, "turned off"):
                workspace.inspect(self.desk, args)
        for action in workspace.WRITE:
            args = dict(action=action, app=APP)
            if action in workspace.WINDOW:
                args["window"] = "one"
            if action == "press_sequence":
                args["labels"] = ["Check sample"]
            if action in ("open_extensions", "enter"):
                args["app"] = "com.brave.Browser"
            if action == "enter":
                args["expected_url"] = "https://example.org/"
            if action in workspace.LABELED:
                args["label"] = "Sample"
            if action in ("set_text", "search"):
                args["text"] = "Hi"
            with self.assertRaisesRegex(DeskError, "turned off"):
                workspace.perform(self.desk, args)
        status = self.tool("screen_snapshot", mode="status")
        self.assertTrue(status["disabled"])
        self.assertFalse(status["paused"] or status["app_allowed"] or status["app"])
        self.assertFalse(status["capture"] or status["control"])
        test = self.tool("screen_snapshot", mode="test")
        self.assertTrue(test["synthetic"] and test["disabled"])
        self.assertEqual(self.state(), before)
        self.assertEqual(self.calls, [("test", "idle")])

    def test_disabled_denies_each_foreground_operation_with_an_otherwise_valid_frame(self):
        self.server.handle(initialize())
        for action in ({"action": "click"}, {"action": "type", "text": "private-input"},
                       {"action": "key", "key": "tab"}, {"action": "shortcut", "key": "find"},
                       {"action": "scroll", "lines": 1}):
            with self.subTest(action=action):
                token = self.tool("screen_snapshot", **RESERVE)["frame_id"]
                before = self.state()
                self.desk.gate.disabled.touch()
                with self.assertRaisesRegex(DeskError, "turned off"):
                    self.desk.action(dict(action, frame_id=token))
                self.assertEqual(self.state(), before)
                self.desk.gate.disabled.unlink()
                with self.assertRaises(DeskError):
                    self.desk.action(dict(action, frame_id=token))
        self.assertEqual(self.calls, [("capture", "capture")] * 5)

    def test_switching_off_during_a_read_discards_the_result(self):
        def toggle(request):
            self.desk.gate.disabled.touch()
            return self.fake(request)
        self.server.handle(initialize())
        self.desk.invoke = toggle
        with self.assertRaisesRegex(DeskError, "turned off"):
            self.desk.snapshot({"mode": "current"})
        self.desk.gate.disabled.unlink()
        with self.assertRaisesRegex(DeskError, "turned off"):
            workspace.inspect(self.desk, {"action": "list"})
        self.desk.gate.disabled.unlink()
        status = self.tool("screen_snapshot", mode="status")
        self.assertTrue(status["disabled"])
        self.assertIsNone(status["app"])
        self.assertEqual(self.state()["activity"], "idle")

    def test_menu_toggle_revokes_leases_without_affecting_input_pause(self):
        self.server.handle(initialize())
        gate = self.desk.gate
        token = self.tool("screen_snapshot", **RESERVE)["frame_id"]
        with gate.locked() as lock:
            gate.disabled.touch()
            lock.truncate(0)
        with gate.locked() as lock:
            gate.disabled.unlink()
            lock.truncate(0)
        with self.assertRaises(DeskError):
            self.desk.action({"action": "click", "frame_id": token})
        gate.enable(False)
        self.tool("workspace_inspect", action="list")
        self.tool("screen_snapshot", mode="current")
        with self.assertRaises(DeskError):
            self.desk.snapshot(RESERVE)
        with self.assertRaises(DeskError):
            workspace.perform(self.desk, {"action": "quit", "app": APP})
        gate.disabled.touch()
        gate.enable(True)
        self.assertTrue(gate.disabled.exists())
        with self.assertRaises(DeskError):
            self.desk.snapshot({"mode": "current"})

    def test_demo_creates_no_session(self):
        desk = Desktop(root=self.root, invoke=self.fake, demo=True)
        Server(desk).handle(initialize())
        token = first(desk.snapshot(RESERVE))["frame_id"]
        self.assertTrue(first(desk.action({"action": "click", "frame_id": token}))["simulated"])
        self.assertEqual(self.calls, [("test", None)])
        self.assertFalse(self.path.parent.exists())

    def test_failed_native_call_returns_to_idle(self):
        self.server.handle(initialize())
        self.desk.invoke = mock.Mock(side_effect=DeskError("private-error"))
        with self.assertRaises(DeskError):
            self.desk.snapshot({"mode": "current"})
        self.assertEqual(self.state()["activity"], "idle")
        self.assertNotIn("private", self.path.read_text())

    def test_disconnect_and_broken_pipe_remove_session(self):
        packet = json.dumps(initialize()).encode() + b"\n"
        serve(self.desk, io.BytesIO(packet), io.BytesIO())
        self.assertFalse(self.path.exists())
        broken = mock.Mock()
        broken.write.side_effect = BrokenPipeError
        with self.assertRaises(BrokenPipeError):
            serve(self.desk, io.BytesIO(packet), broken)
        self.assertFalse(self.path.exists())

    def test_unavailable_status_directory_does_not_change_tool_result(self):
        self.server.handle(initialize())
        before = self.state()
        with mock.patch("activity.os.replace", side_effect=PermissionError):
            self.tool("workspace_inspect", action="list")
        self.assertEqual(self.state(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
