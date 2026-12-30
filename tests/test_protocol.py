"""No test calls a desktop API. Only the synthetic native fixture runs outside mocks."""
import base64
import io
import os
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase, mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pointdesk"))
from bridge import Desktop, DeskError, Gate, TTL, app_name, native
from protocol import Server, serve
from setup_clients import register_json

BINARY = ROOT / os.environ.get("POINTDESK_TEST_BUILD", "dist") / "pointdesk.pyz"
RESERVE = {"mode": "current", "for_action": True}


def frame(**extra):
    return dict({"app": "example.Window", "target": "current", "display": "left",
                 "width": 100, "height": 80, "x": 45, "y": 25, "mime": "image/jpeg",
                 "data": base64.b64encode(b"\xff\xd8\xff\xff\xd9").decode()}, **extra)


def meta(parts):
    return json.loads(parts[0]["text"])


def rpc(i, method, **params):
    return {"jsonrpc": "2.0", "id": i, "method": method, "params": params}


class Safety(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.calls = []

        def fake(payload):
            self.calls.append(payload)
            if payload["op"] in ("capture", "test"):
                return frame()
            return {"ok": True}
        self.fake = fake
        self.desk = Desktop(["example.Window"], root=self.temp.name, invoke=fake)
        self.other = Desktop(["example.Window"], root=self.temp.name, invoke=fake)

    def reserve(self):
        return meta(self.desk.snapshot(RESERVE))["frame_id"]

    @mock.patch("bridge.sys.platform", "darwin")
    @mock.patch("bridge.Path.is_file", return_value=True)
    @mock.patch("bridge.subprocess.run")
    def test_capture_timeout_discards_old_action_and_never_retries(self, run, _):
        previous = self.reserve()
        self.desk.invoke = native
        run.side_effect = subprocess.TimeoutExpired("sample", 4, output=b"@source\n@frame\n")
        with self.assertRaisesRegex(DeskError, "timed out during frame"):
            self.reserve()
        self.assertIsNone(self.desk.pending)
        self.assertEqual(run.call_args.kwargs["timeout"], 4)
        with self.assertRaises(DeskError):
            self.desk.action({"action": "click", "frame_id": previous})
        run.assert_called_once()
        self.assertTrue(self.other.snapshot(RESERVE))

    @mock.patch("bridge.sys.platform", "darwin")
    @mock.patch("bridge.Path.is_file", return_value=True)
    @mock.patch("bridge.subprocess.run")
    def test_capture_progress_is_private_and_bounded(self, run, _):
        run.return_value.stdout = b'@source\n@frame\n@encode\n{"ok":true}\n'
        self.assertEqual(native({"op": "capture"}), {"ok": True})
        self.assertTrue(json.loads(run.call_args.kwargs["input"])["captureProgress"])
        run.return_value.stdout = b'@untrusted\n{"ok":true}\n'
        with self.assertRaisesRegex(DeskError, "Invalid capture progress"):
            native({"op": "capture"})
        run.return_value.stdout = b'{"ok":true}\n'
        native({"op": "workspace"})
        self.assertNotIn("captureProgress", json.loads(run.call_args.kwargs["input"]))
        self.assertEqual(run.call_args.kwargs["timeout"], 12)

    def test_view_only(self):
        desk = Desktop(invoke=self.fake)
        server = Server(desk)
        self.assertEqual(set(server.tools), {"screen_snapshot"})
        self.assertNotIn("for_action", server.tools["screen_snapshot"]["inputSchema"]["properties"])
        with self.assertRaises(DeskError):
            desk.snapshot(RESERVE)
        with self.assertRaises(DeskError):
            desk.action({"action": "click"})
        self.assertEqual(self.calls, [])
        self.assertNotIn("frame_id", meta(desk.snapshot({"mode": "current"})))

    def test_one_use_pointer(self):
        req = {"frame_id": self.reserve(), "action": "click"}
        self.assertTrue(meta(self.desk.action(req))["input_sent"])
        self.assertEqual((self.calls[-1]["x"], self.calls[-1]["y"]), (45, 25))
        with self.assertRaises(DeskError):
            self.desk.action(req)
        self.assertEqual(len(self.calls), 2)

    def test_foreground_opt_in_retains_target(self):
        desk = Desktop(foreground=True, root=self.temp.name, invoke=self.fake)
        self.assertTrue(desk.allows("any.other.bundle"))
        self.assertFalse(desk.allows("unknown"))
        self.assertFalse(desk.allows("unavailable"))
        token = meta(desk.snapshot(RESERVE))["frame_id"]
        desk.action({"action": "click", "frame_id": token})
        self.assertEqual(self.calls[-1]["app"], "example.Window")
        self.assertEqual(self.calls[-1]["target"], "current")
        with self.assertRaises(DeskError):
            Desktop(foreground=True, demo=True)
        with self.assertRaises(DeskError):
            Desktop(["example.Window"], foreground=True)

    def test_accepted_actions(self):
        for args in [{"action": "scroll", "lines": -20, "x": 0, "y": 79},
                     {"action": "type", "text": "Καλημέρα नमस्ते 😀"},
                     {"action": "key", "key": "down"},
                     {"action": "click", "button": "right", "x": 50, "y": 50}]:
            res = self.desk.action(dict(args, frame_id=self.reserve()))
            self.assertTrue(meta(res)["input_sent"])

    def test_incorrect_fields_rejected(self):
        for args in [{"action": "scroll", "lines": True}, {"action": "scroll", "lines": 21},
                     {"action": "key", "key": "cmd+r"}, {"action": "type", "text": "\n"},
                     {"action": "type", "text": "\ud800"}, {"action": "type", "text": "x" * 513},
                     {"action": "click", "x": 1}, {"action": "click", "x": 100, "y": 0},
                     {"action": "click", "x": 0, "y": True}, {"action": "click", "target": "override"},
                     {"action": "shell", "text": "no"}, {"action": None}]:
            with self.subTest(args=args), self.assertRaises(DeskError):
                self.desk.action(dict(args, frame_id=self.reserve()))
        self.assertTrue(all(p["op"] == "capture" for p in self.calls))

    def test_pause_revokes_other_instances(self):
        token = self.reserve()
        self.other.gate.enable(False)
        with self.assertRaises(DeskError):
            self.desk.snapshot(RESERVE)
        self.other.gate.enable(True)
        with self.assertRaises(DeskError):
            self.desk.action({"frame_id": token, "action": "click"})

    def test_same_lock_and_exclusive_owner(self):
        token = self.reserve()
        with self.assertRaises(DeskError):
            self.other.snapshot(RESERVE)
        with self.assertRaises(DeskError):
            self.other.action({"frame_id": token, "action": "click"})
        with self.desk.gate.locked():
            with self.assertRaises(DeskError):
                self.other.snapshot(RESERVE)
        self.desk.release()
        self.assertIn("frame_id", meta(self.other.snapshot(RESERVE)))

    def test_expiry(self):
        with mock.patch("bridge.time.monotonic", return_value=5):
            token = self.reserve()
        with mock.patch("bridge.time.monotonic", return_value=5 + TTL):
            with self.assertRaises(DeskError):
                self.desk.action({"action": "click", "frame_id": token})
            self.assertIn("frame_id", meta(self.other.snapshot(RESERVE)))

    def test_scope_and_target_checks(self):
        for name in ("", "*", "path/to/app.exe", "?", "Name.*"):
            with self.assertRaises(DeskError):
                app_name(name)
        for change in ({"app": "other.exe"}, {"target": "unavailable"}, {"display": "synthetic"}):
            d = Desktop(["example.Window"], root=self.temp.name, invoke=lambda _: frame(**change))
            with self.assertRaises(DeskError):
                d.snapshot(RESERVE)

    def test_demo_cannot_dispatch(self):
        desk = Desktop(demo=True, root=self.temp.name, invoke=self.fake)
        token = meta(desk.snapshot(RESERVE))["frame_id"]
        self.assertFalse(meta(desk.action({"action": "click", "frame_id": token}))["input_sent"])
        self.assertEqual(self.calls, [{"op": "test"}])

    def test_session_must_initialize(self):
        server = Server(self.desk)
        self.assertIn("error", server.handle(rpc(1, "tools/call", name="screen_snapshot", arguments=RESERVE)))
        self.assertFalse(self.calls)
        server.handle(rpc(2, "initialize"))
        for args in ({}, {"mode": "current", "path": "/tmp"}, {"mode": True}, {"mode": "stream"}):
            self.assertTrue(server.handle(rpc(3, "tools/call", name="screen_snapshot", arguments=args))["result"]["isError"])
        self.assertFalse(self.calls)

    def test_recover_after_bad_input(self):
        source = io.BytesIO(b'{\n' + b'x' * 68000 + b'\n' + json.dumps(rpc(1, "ping")).encode() + b'\n')
        sink = io.BytesIO()
        serve(self.desk, source, sink)
        responses = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual(len(responses), 3)
        self.assertEqual(responses[2]["result"], {})

    def test_registration_preserves_neighbors_and_refuses_collisions(self):
        path = Path(self.temp.name) / "client.json"
        before = b'{"mcpServers":{"other":{"command":"example"}},"theme":"dark"}'
        path.write_bytes(before)
        spec = {"command": "python", "args": ["pointdesk.pyz"]}
        register_json(path, spec)
        self.assertEqual(path.with_name("client.json.before-pointdesk").read_bytes(), before)
        configured = json.loads(path.read_text())
        self.assertEqual(configured["theme"], "dark")
        self.assertIn("other", configured["mcpServers"])
        self.assertEqual(configured["mcpServers"]["pointdesk"], spec)
        register_json(path, spec)
        with self.assertRaises(DeskError):
            register_json(path, {"command": "different"})


class Portable(TestCase):
    def test_native_fixture_and_simulated_click_over_stdio(self):
        args = [sys.executable, "-I", str(BINARY), "--demo"]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as p:
            def call(message):
                p.stdin.write(json.dumps(message) + "\n")
                p.stdin.flush()
                response = json.loads(p.stdout.readline())
                self.assertEqual(response["id"], message["id"])
                return response["result"]
            try:
                init = call(rpc(1, "initialize", protocolVersion="2025-06-18"))
                self.assertEqual(init["protocolVersion"], "2025-06-18")
                tools = call(rpc(2, "tools/list"))["tools"]
                self.assertEqual({t["name"] for t in tools}, {"screen_snapshot", "desktop_action",
                                                             "workspace_inspect", "workspace_action"})
                reply = call(rpc(3, "tools/call", name="screen_snapshot", arguments=RESERVE))
                self.assertFalse(reply["isError"], str(reply["content"][0])[:180])
                details = meta(reply["content"])
                img = base64.b64decode(reply["content"][1]["data"], validate=True)
                self.assertTrue(img.startswith(b"\xff\xd8\xff") and img.endswith(b"\xff\xd9"))
                self.assertEqual((details["width"], details["height"]), (960, 540))
                self.assertEqual(details["app"], "pointdesk.test")
                self.assertTrue(details["synthetic"])
                args = {"frame_id": details["frame_id"], "action": "click"}
                result = call(rpc(4, "tools/call", name="desktop_action", arguments=args))
                self.assertTrue(meta(result["content"])["simulated"])
                self.assertFalse(meta(result["content"])["input_sent"])
                self.assertTrue(call(rpc(5, "tools/call", name="desktop_action", arguments=args))["isError"])
            finally:
                p.stdin.close()
                p.wait(timeout=8)
            self.assertEqual(p.returncode, 0, p.stderr.read()[:150])

    def test_registration_preview(self):
        opts = [sys.executable, "-I", str(BINARY), "config"]
        result = json.loads(subprocess.check_output(opts))
        self.assertEqual(result["mcpServers"]["pointdesk"]["args"], ["-I", str(BINARY)])
