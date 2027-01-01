"""Exercise local diagnostics using only synthetic inputs, results and failures."""
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from unittest import TestCase, mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pointdesk"))
from bridge import Desktop, DeskError
from mac_transport import MacTransport
from protocol import serve
import timings


def rpc(method, **params):
    return dict(jsonrpc="2.0", id="secret-id", method=method, params=params)


def call(name, **args):
    return rpc("tools/call", name=name, arguments=args)


def run_server(desk, *requests, client="codex-mcp-client", sink=None):
    start = rpc("initialize", clientInfo={"name": client, "version": "secret-version"})
    stream = b"".join(json.dumps(r).encode() + b"\n" for r in (start, *requests))
    output = sink or io.BytesIO()
    serve(desk, io.BytesIO(stream), output)
    return [json.loads(line) for line in output.getvalue().splitlines()]


class Timings(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = timings.TimingLog(self.root)
        self.file = self.log.folder / "actions.jsonl"
        self.desk = Desktop(root=self.root, workspace=True, invoke=mock.Mock(return_value={"ok": True}))
        self.fill = call("workspace_action", action="set_text", app="secret.app", window="secret-window",
                         label="secret-label", text="secret-typed")

    def records(self):
        data = self.file.read_text()
        self.assertNotIn("secret", data)
        return [json.loads(line) for line in data.splitlines()]

    def test_clear_includes_recorder_diagnostics(self):
        self.log.configure("on")
        paths = [self.log.folder / name for name in ("recording.jsonl", "recording.jsonl.1")]
        for path in paths:
            path.write_text("{}\n")
        self.log.configure("clear")
        self.assertTrue(self.log.configure("status"))
        self.assertFalse(any(path.exists() for path in paths))

    def test_opt_in_and_switch_changes_apply_to_existing_sessions(self):
        run_server(self.desk, self.fill)
        self.assertFalse(self.log.folder.exists())
        self.log.configure("on")
        log = self.log

        class Switch(io.BytesIO):
            def flush(self):
                if len(self.getvalue().splitlines()) == 2:
                    log.configure("off")

        run_server(self.desk, self.fill, self.fill, sink=Switch())
        # Disabling diagnostics also discards the in-flight event.
        self.assertEqual([r["operation"] for r in self.records()], ["initialize"])
        self.assertEqual(self.desk.invoke.call_count, 3)
        self.assertFalse(self.log.configure("status"))
        self.log.configure("clear")
        self.assertFalse(self.file.exists())

    def test_only_known_fields_and_values_are_logged(self):
        self.log.configure("on")
        self.desk.invoke.side_effect = [{"ok": True, "app": "secret-app", "secret": "secret-result"},
                                        DeskError("secret-error")]
        answers = run_server(self.desk, rpc("tools/list"), self.fill,
                             call("workspace_inspect", action="list", query="secret-query"),
                             call("desktop_action", action="key", key="secret-key", frame_id="secret-frame"),
                             call("screen_snapshot", mode="secret-mode"),
                             call("secret-tool", action="secret-action"),
                             call("workspace_action", action=["secret"], app="secret.app"), client="secret-client")
        self.assertFalse(answers[2]["result"]["isError"])
        self.assertTrue(answers[3]["result"]["isError"])
        rows = self.records()
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(r["client"] == "other" and r["total_ms"] >= r["reply_ms"] for r in rows))
        self.assertEqual(len({r["session"] for r in rows}), 1)
        self.assertEqual(rows[2]["operation"], "workspace_action.set_text")
        self.assertNotIn("gap_ms", rows[2])
        self.assertGreaterEqual(rows[3]["gap_ms"], 0)
        self.assertEqual(rows[4]["operation"], "desktop_action.key")
        self.assertEqual(rows[5]["operation"], "screen_snapshot.invalid")
        self.assertEqual(rows[6]["outcome"], "invalid")
        self.assertEqual(rows[7]["operation"], "workspace_action.invalid")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.log.folder.stat().st_mode), 0o700)

    def test_bound_rotation_clear_and_unwritable_file(self):
        self.log.configure("on")
        with mock.patch("timings.LIMIT", 900):
            run_server(self.desk, *[self.fill] * 48)
        self.assertEqual(len(list(self.log.folder.glob("*.jsonl"))), 2)
        for path in self.log.folder.glob("*.jsonl"):
            self.assertLessEqual(path.stat().st_size, 900)
            for line in path.read_text().splitlines():
                self.assertEqual(json.loads(line)["outcome"], "ok")
        self.assertTrue(self.log.configure("clear"))
        self.assertFalse(list(self.log.folder.glob("*.jsonl")))
        self.file.mkdir()
        self.assertFalse(run_server(self.desk, self.fill)[-1]["result"]["isError"])
        self.assertEqual(self.desk.invoke.call_count, 49)

    @mock.patch("protocol.replay.exchange", return_value={"historical": True, "state": "secret-state"})
    def test_replay_and_disabled(self, exchange):
        if sys.platform != "darwin":
            self.skipTest("Replay is Mac-only")
        self.log.configure("on")
        run_server(self.desk, call("screen_replay", mode="status"), client="antigravity-client")
        row = self.records()[-1]
        self.assertEqual(row["client"], "antigravity")
        self.assertGreaterEqual(row["replay_ms"], 0)
        self.desk.gate.disabled.touch()
        run_server(self.desk, self.fill)
        self.desk.invoke.assert_not_called()
        self.assertEqual(self.records()[-1]["outcome"], "error")
        self.assertTrue(self.desk.gate.disabled.exists())

    def test_reserved_frames_and_input_do_not_leak(self):
        self.log.configure("on")
        fake = dict(app="secret.app", target="secret-target", display="secret-display", width=100,
                    height=100, x=10, y=12, mime="image/jpeg", data="/9j//9k=")
        self.desk.invoke.side_effect = [fake, {"ok": True}]
        with mock.patch("bridge.secrets.token_hex", side_effect=lambda n: "opaque" if n == 4 else "secret-reservation"):
            output = run_server(self.desk, call("screen_snapshot", mode="current", for_action=True),
                                call("desktop_action", action="type", frame_id="secret-reservation", text="secret-typed"))
        self.assertFalse(output[-1]["result"]["isError"])
        self.assertEqual(self.records()[-1]["operation"], "desktop_action.type")
        self.assertNotIn(fake["data"], self.file.read_text())
        self.assertNotIn("frame_id", self.file.read_text())

    def test_failed_log_never_changes_or_repeats_an_action(self):
        self.log.configure("on")
        with mock.patch.object(timings.TimingLog, "append", side_effect=PermissionError):
            self.assertFalse(run_server(self.desk, self.fill)[1]["result"]["isError"])
        self.desk.invoke.assert_called_once()

    def test_synthetic_helper_reuse_and_partial_result(self):
        if os.name == "nt":
            self.skipTest("Unix stdio helper")
        self.log.configure("on")
        executable = self.root / "fake"
        executable.write_text("#!" + sys.executable + "\n" + """
import json, sys
for index, line in enumerate(sys.stdin):
    assert json.loads(line)["timings"]
    result = {"ok": True} if index == 0 else {"error": "secret-helper-error"}
    result["_timings"] = {"lookup_ms": 6, "verify_ms": "secret-invalid", "dispatch_ms": False,
                          "execute_ms": 10, "pressed": index, "label": "secret-label",
                          "control_scan": "ambiguous" if index else "secret-label"}
    print(json.dumps(result), flush=True)
""")
        executable.chmod(0o700)
        with contextlib.closing(MacTransport(executable)) as helper:
            self.desk.invoke = helper
            replies = run_server(self.desk, self.fill, self.fill)
        rows = self.records()
        self.assertNotIn("_timings", str(replies))
        self.assertFalse(replies[1]["result"]["isError"])
        self.assertTrue(replies[2]["result"]["isError"])
        self.assertEqual([r["helper"] for r in rows[1:]], ["cold", "warm"])
        self.assertEqual(rows[-1]["outcome"], "partial")
        self.assertEqual(rows[-1]["pressed"], 1)
        self.assertEqual(rows[-1]["lookup_ms"], 6)
        self.assertEqual(rows[-1]["control_scan"], "ambiguous")
        self.assertNotIn("control_scan", rows[-2])
        self.assertNotIn("dispatch_ms", rows[-1])
        self.assertNotIn("verify_ms", rows[-1])
        self.assertGreater(rows[-1]["native_ms"], 0)
        self.assertGreaterEqual(rows[-1]["prepare_ms"], 0)

    def test_disconnected_and_timed_out_input_never_retries(self):
        if os.name == "nt":
            self.skipTest("Unix stdio helper")
        self.log.configure("on")
        for status, code in [("disconnected", "print('bad')"), ("timeout", "time.sleep(1)")]:
            with self.subTest(status=status):
                marker = self.root / status
                executable = self.root / "fake"
                executable.write_text("#!" + sys.executable + "\nimport sys, time\nsys.stdin.readline()\n"
                                      + "print('{}', flush=True)\nsys.stdin.readline()\n"
                                      + "with open(" + repr(str(marker)) + ", 'a') as f: f.write('x')\n"
                                      + code + "\n")
                executable.chmod(0o700)
                with contextlib.closing(MacTransport(executable)) as helper:
                    # Allow a slow interpreter startup. Time only the stalled operation.
                    self.assertEqual(helper({"op": "ready"}), {})
                    helper.timeout = 0.25
                    self.desk.invoke = helper
                    reply = run_server(self.desk, self.fill)[1]
                    self.assertTrue(reply["result"]["isError"])
                    self.assertIsNone(helper.process)
                self.assertEqual(marker.read_text(), "x")
                self.assertEqual(self.records()[-1]["transport"], status)

    def test_capture_progress_does_not_escape_into_mcp_or_replies(self):
        if os.name == "nt":
            self.skipTest("Unix stdio helper")
        self.log.configure("on")
        executable = self.root / "frames"
        executable.write_text("#!" + sys.executable + "\n" + """
import json, sys, time
for line in sys.stdin:
    request = json.loads(line)
    if request["op"] != "capture":
        assert "captureProgress" not in request
        print('{"ok":true}', flush=True)
        continue
    assert request["captureProgress"] is True
    print("@source\\n@fra", end="", flush=True)
    time.sleep(0.02)
    frame = dict(app="sample.app", target="selected", display="screen", width=60, height=50,
                 x=3, y=4, mime="image/jpeg", data="/9j//9k=",
                 _timings=dict(source_ms=10, frame_ms=50, encode_ms=5, other="secret"))
    print("me\\n@encode\\n" + json.dumps(frame), flush=True)
""")
        executable.chmod(0o700)
        with contextlib.closing(MacTransport(executable)) as helper:
            self.desk.invoke = helper
            replies = run_server(self.desk, call("screen_snapshot", mode="current"), self.fill)
        self.assertNotIn("@source", str(replies))
        self.assertNotIn("_timings", str(replies))
        self.assertFalse(replies[1]["result"]["isError"])
        self.assertFalse(replies[2]["result"]["isError"])
        record = self.records()[1]
        self.assertEqual([record[k] for k in ("source_ms", "frame_ms", "encode_ms")], [10, 50, 5])

    def test_interrupted_frame_does_not_reserve_or_retry(self):
        if os.name == "nt":
            self.skipTest("Unix stdio helper")
        self.log.configure("on")
        for stage, error, code in [
            ("frame", "timeout", "print('@source\\n@frame', flush=True); time.sleep(5)"),
            ("source", "disconnected", "print('@source\\n@secret', flush=True)"),
            ("encode", "disconnected", "print('@source\\n@frame\\n@encode', flush=True)"),
        ]:
            with self.subTest(stage=stage):
                marker = self.root / (stage + "-called")
                executable = self.root / "stalled"
                executable.write_text("#!" + sys.executable + "\nimport sys, time\nsys.stdin.readline()\n"
                                      "print('{}', flush=True)\nsys.stdin.readline()\n"
                                      + "with open(" + repr(str(marker)) + ", 'a') as f: f.write('x')\n"
                                      + code + "\n")
                executable.chmod(0o700)
                with contextlib.closing(MacTransport(executable)) as helper:
                    self.assertEqual(helper({"op": "ready"}), {})
                    self.desk.invoke = helper
                    with mock.patch("mac_transport.CAPTURE_TIMEOUT", 0.25):
                        packet = call("screen_snapshot", mode="current", for_action=True)
                        reply = run_server(self.desk, packet)[1]["result"]
                    self.assertTrue(reply["isError"])
                    self.assertNotIn("secret", str(reply))
                    self.assertNotIn("frame_id", str(reply))
                    self.assertIn("No input sent", str(reply))
                    self.assertIn("during " + stage, str(reply))
                    self.assertIsNone(helper.process)
                    self.assertIsNone(self.desk.pending)
                    with self.desk.gate.locked() as lock:
                        self.assertIsNone(self.desk.gate.read(lock))
                self.assertEqual(marker.read_text(), "x")
                row = self.records()[-1]
                self.assertEqual(row["transport"], error)
                self.assertEqual(row["capture_stage"], stage)
