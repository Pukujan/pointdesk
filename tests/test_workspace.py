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
            if request.get("action") == "page_target":
                return {"window": request["window"], "guard": "doc"}
            if request.get("action") == "controls" and request.get("scope") == "web":
                return {"controls": [{"label": "Learn more", "role": "link"}]}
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

    def test_mac_native_link_and_toolbar_targets(self):
        if sys.platform != "darwin":
            self.skipTest("Mac-only native controls")
        target = dict(app="com.brave.Browser", window=WINDOW)
        server = Server(self.desk)
        server.handle(dict(jsonrpc="2.0", id=1, method="initialize"))
        for name, action in [("workspace_inspect", "controls"), ("workspace_action", "press")]:
            props = server.tools[name]["inputSchema"]["properties"]
            self.assertIn("scope", props)
            self.assertIn("link", props["role"]["enum"])
            args = dict(target, action=action, role="link", scope="web", label="Learn more")
            reply = server.handle(dict(jsonrpc="2.0", id=2, method="tools/call",
                                       params=dict(name=name, arguments=args)))
            self.assertFalse(reply["result"]["isError"])
            self.assertEqual(self.calls[-1], dict(args, op="workspace", pageGuard="doc"))
        for action, label, extra in [("press", "New Tab", {}), ("press", "New tab", {"role": "button"}),
                                     ("set_text", "Address and search bar", {"text": "sample", "role": "field"})]:
            args = dict(target, action=action, label=label, **extra)
            workspace.perform(self.desk, args)
            self.assertEqual(self.calls[-1], dict(args, op="workspace", scope="toolbar"))
        self.assertEqual(sum(r["action"] != "page_target" for r in self.calls), 5)

    def test_filter_boundaries(self):
        target = dict(app="com.brave.Browser", window=WINDOW)
        press = dict(target, action="press", label="New Tab")
        for bad in ({"scope": "web"}, {"scope": "typo"}, {"role": "field"}, {"role": None},
                    {"action": "set_text", "text": "sample", "role": "link"},
                    {"action": "set_text", "text": "sample", "label": "Address and search bar", "scope": "web"},
                    {"action": "activate", "scope": "toolbar"}, {"app": BLOCKED, "role": "link"}):
            with self.subTest(bad=bad), self.assertRaises(DeskError):
                workspace.perform(self.desk, dict(press, **bad))
        for bad in ({"role": "textbox"}, {"scope": []}, {"label": "  "}, {"label": "A\nB"}):
            with self.subTest(bad=bad), self.assertRaises(DeskError):
                workspace.inspect(self.desk, dict(target, action="controls", **bad))
        self.assertFalse(self.calls)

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
