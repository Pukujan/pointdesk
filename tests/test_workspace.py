"""Named workspace actions, target validation and input isolation."""
import base64
import json
from pathlib import Path
import sys
import tempfile
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pointdesk"))
from bridge import DeskError, Desktop, SHORTCUTS
from protocol import Server
from setup_clients import entry
import workspace

APP = "org.pointdesk.sample"
BLOCKED = "org.pointdesk.excluded"
WINDOW = "one-window-id"


def info(content):
    return json.loads(content[0]["text"])


class Workspace(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.calls = []

        def fake(request):
            self.calls.append(request)
            op = request["op"]
            if op == "capture":
                return {"app": APP, "target": "1", "display": "0", "x": 40, "y": 20,
                        "width": 120, "height": 80, "mime": "image/jpeg",
                        "data": base64.b64encode(b"\xff\xd8\xff\xff\xd9").decode("ascii")}
            if op == "workspace" and request["action"] == "list":
                return {"apps": [{"app": name, "name": name, "running": True, "front": False}
                                 for name in [APP, BLOCKED]]}
            return {"ok": True}
        self.desk = Desktop(workspace=True, exclude=[BLOCKED], root=tmp.name, invoke=fake)
        self.other = Desktop(workspace=True, root=tmp.name, invoke=fake)

    def test_legacy_clients_do_not_gain_workspace_access(self):
        for d in (Desktop(), Desktop(foreground=True), Desktop(allowed=[APP])):
            self.assertNotIn("workspace_action", Server(d).tools)
            self.assertNotIn("workspace_inspect", Server(d).tools)
            with self.assertRaises(DeskError):
                workspace.perform(d, {"action": "quit", "app": APP})
        self.assertIn("workspace_action", Server(self.desk).tools)

    def test_named_sequence_is_one_guarded_call(self):
        if sys.platform != "darwin":
            self.skipTest("Mac-specific control")
        args = {"action": "press_sequence", "app": APP, "labels": ["1", "2", "Add", "5", "Equals"]}
        workspace.perform(self.desk, args)
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.calls[-1]["openFirst"])
        workspace.perform(self.desk, dict(args, open_first=True))
        self.assertTrue(self.calls[-1]["openFirst"])
        for invalid in ({"labels": ["A"]*33}, {"labels": []}, {"labels": "58"}, {"labels": [1]},
                        {"labels": [""]}, {"labels": ["x\ny"]}, {"open_first": 1}, {"openFirst": True},
                        {"background": False}, {"text": "test"}, {"app": BLOCKED}):
            with self.subTest(invalid=invalid), self.assertRaises(DeskError):
                workspace.perform(self.desk, {**args, **invalid})
        self.desk.gate.enable(False)
        with self.assertRaises(DeskError):
            workspace.perform(self.desk, args)
        self.assertEqual(len(self.calls), 2)

    def test_no_implicit_activation(self):
        workspace.perform(self.desk, {"action": "launch", "app": APP})
        self.assertTrue(self.calls[-1]["background"])
        workspace.perform(self.desk, {"action": "launch", "app": APP, "background": False})
        self.assertFalse(self.calls[-1]["background"])
        for op in ("activate", "minimize", "restore", "close"):
            workspace.perform(self.desk, {"action": op, "app": APP, "window": WINDOW})
            self.assertEqual(self.calls[-1]["window"], WINDOW)
        workspace.perform(self.desk, {"action": "quit", "app": APP})
        self.assertEqual(self.calls[-1], {"op": "workspace", "action": "quit", "app": APP})

    def test_named_press_and_field_input(self):
        for args in ({"action": "press", "label": "Check sample"},
                     {"action": "set_text", "label": "Title", "text": "Message à écrire"}):
            request = dict(args, app=APP, window=WINDOW)
            workspace.perform(self.desk, request)
            self.assertEqual(self.calls[-1], dict(request, op="workspace"))

    def test_all_mutations_share_the_lease(self):
        token = info(self.desk.snapshot({"mode": "current", "for_action": True}))["frame_id"]
        with self.assertRaises(DeskError):
            workspace.perform(self.other, {"action": "activate", "app": APP})
        workspace.perform(self.desk, {"action": "activate", "app": APP})
        with self.assertRaises(DeskError):
            self.desk.action({"action": "click", "frame_id": token})
        self.desk.gate.enable(False)
        with self.assertRaises(DeskError):
            workspace.perform(self.other, {"action": "quit", "app": APP})

    def test_workspace_has_no_default_browser_or_settings_exclusions(self):
        for app in ("com.brave.Browser", "brave.exe", "com.apple.systempreferences", "SystemSettings.exe"):
            with self.subTest(app=app):
                workspace.inspect(self.other, {"action": "windows", "app": app})
                self.assertEqual(self.calls[-1]["app"], app)
                workspace.perform(self.other, {"action": "activate", "app": app})
                self.assertEqual(self.calls[-1], {"op": "workspace", "action": "activate", "app": app})

    def test_app_exclusions_apply_across_tools(self):
        self.assertFalse(self.desk.allows(BLOCKED.upper()))
        with self.assertRaises(DeskError):
            workspace.inspect(self.desk, {"action": "windows", "app": BLOCKED})
        with self.assertRaises(DeskError):
            workspace.perform(self.desk, {"action": "activate", "app": BLOCKED.upper()})
        self.assertFalse(self.calls)
        self.assertEqual([r["app"] for r in info(workspace.inspect(self.desk, {"action": "list"}))["apps"]], [APP])
        self.assertEqual(info(workspace.inspect(self.desk, {"action": "list", "query": "xyz"}))["apps"], [])
        settings = entry(Path("pointdesk.pyz"), workspace=True, exclude=[BLOCKED])
        self.assertEqual(settings["args"][-3:], ["--workspace", "--exclude-app", BLOCKED])

    def test_invalid_fields_and_targets(self):
        for bad in ({"action": "list"}, {"action": "shell"}, {"action": "launch", "app": "a/b.app"},
                    {"action": "quit", "force": True}, {"action": "launch", "args": ["arg"]},
                    {"action": "launch", "background": 1}, {"action": "minimize"},
                    {"action": "activate", "window": ""}, {"action": "press", "label": "button"},
                    {"action": "set_text", "window": WINDOW, "label": "Name", "text": "A\nB"},
                    {"action": "press", "window": WINDOW, "label": "  "},
                    {"action": "press", "window": WINDOW, "label": "A", "text": "B"}):
            with self.subTest(bad=bad), self.assertRaises(DeskError):
                workspace.perform(self.desk, {"app": APP, **bad})
        with self.assertRaises(DeskError):
            workspace.inspect(self.desk, {"action": "quit", "app": APP})
        self.assertFalse(self.calls)

    def test_shortcut_and_double_click_use_fresh_frames(self):
        for command in SHORTCUTS:
            token = info(self.desk.snapshot({"mode": "current", "for_action": True}))["frame_id"]
            self.desk.action({"action": "shortcut", "key": command, "frame_id": token})
            self.assertEqual(self.calls[-1]["key"], command)
        token = info(self.desk.snapshot({"mode": "current", "for_action": True}))["frame_id"]
        self.desk.action({"action": "click", "count": 2, "frame_id": token})
        self.assertEqual(self.calls[-1]["count"], 2)
        for args in ({"action": "shortcut", "key": "quit"}, {"action": "click", "count": 3},
                     {"action": "click", "count": True}, {"action": "key", "key": "copy"}):
            token = info(self.desk.snapshot({"mode": "current", "for_action": True}))["frame_id"]
            with self.assertRaises(DeskError):
                self.desk.action(dict(args, frame_id=token))

    def test_synthetic_workspace_never_calls_native(self):
        desk = Desktop(demo=True, root=self.desk.gate.root, invoke=lambda _: self.fail("native call"))
        row, = info(workspace.inspect(desk, {"action": "list"}))["apps"]
        win, = info(workspace.inspect(desk, {"action": "windows", "app": row["app"]}))["windows"]
        payload = {"app": row["app"], "window": win["id"]}
        named = info(workspace.inspect(desk, {**payload, "action": "controls"}))["controls"]
        result = info(workspace.perform(desk, {**payload, "action": "press", "label": named[0]["label"]}))
        self.assertTrue(result["simulated"])
        self.assertFalse(result["input_sent"])
