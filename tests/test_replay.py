"""No desktop or microphone access. Validate bounded, read-only replay requests."""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pointdesk"))
import replay
from bridge import DeskError, Desktop
from protocol import Server

JPEG = base64.b64encode(b"\xff\xd8\xff\xff\xd9").decode()


class ReplayTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.desk = Desktop(root=self.root, invoke=lambda _: self.fail("Unexpected desktop call"))

    def test_only_on_mac_and_outside_demo(self):
        for platform, demo, expected in (("win32", False, False), ("darwin", False, True), ("darwin", True, False)):
            with patch("protocol.sys.platform", platform):
                server = Server(Desktop(root=self.root, demo=demo))
                self.assertEqual("screen_replay" in server.tools, expected)
                reply = server.handle({"id": 1, "jsonrpc": "2.0", "method": "initialize"})
                self.assertEqual("screen_replay" in reply["result"].get("instructions", ""), expected)
                if server.desktop.session:
                    server.desktop.session.close()

    def test_only_read_requests_with_bounded_arguments(self):
        for args in [
            {}, {"mode": "start"}, {"mode": "off"}, {"mode": "mark", "back": 32},
            {"mode": "status", "audio": True}, {"mode": "clip", "seconds": 30.1},
            {"mode": "clip", "seconds": 0}, {"mode": "mark", "back": False},
            {"mode": "motion", "count": 9}, {"mode": "still", "count": 3},
            {"mode": "motion", "audio": True}, {"mode": "motion", "count": 3.1},
            {"mode": "clip", "anchor": "speech", "end": 6}, {"mode": "still", "ago": -1},
            {"mode": "still", "back": 1}, {"mode": "still", "ago": 1, "end": 1},
            {"mode": "still", "for_action": True}, {"mode": "clip", "audio": 1},
            {"mode": "motion", "seconds": float("nan")}, {"mode": "still", "end": float("inf")},
        ]:
            with self.subTest(args=args), self.assertRaises(DeskError):
                replay.validate(args)
        replay.validate(dict(mode="motion", seconds=30, count=8, back=2, anchor="speech", ago=0.3))
        replay.validate(dict(mode="clip", audio=True, end=33, seconds=1.5))
        replay.validate(dict(mode="mark", back=31))

    def test_release_on_replay_and_check_access_twice(self):
        self.desk.pending = ("reservation", {})
        with patch("replay.exchange", return_value={"historical": True, "images": [JPEG], "times": [2]}):
            reply = replay.read(self.desk, {"mode": "mark"})
            self.assertIsNone(self.desk.pending)
            self.assertNotIn("frame_id", json.loads(reply[0]["text"]))
            self.assertEqual(reply[1]["data"], JPEG)

        def disable(*_):
            self.desk.gate.disabled.touch()
            return {"historical": True, "images": [JPEG], "times": [2]}
        with patch("replay.exchange", side_effect=disable) as call:
            for _ in range(2):
                with self.assertRaises(DeskError):
                    replay.read(self.desk, {"mode": "mark"})
            call.assert_called_once()

    def test_no_actions_no_unrequested_media(self):
        for args, bad in [
            (dict(mode="mark"), dict(images=[JPEG], times=[1], frame_id="secret")),
            (dict(mode="still"), dict(images=[JPEG, JPEG], times=[1, 2])),
            (dict(mode="status"), dict(images=[JPEG])),
            (dict(mode="clip"), dict(clip="../movie.mp4", audio=False)),
            (dict(mode="clip"), dict(clip="00000000-0000-0000-0000-000000000000.mp4", audio=True)),
            (dict(mode="mark"), dict(images=["abc!"], times=[1])),
        ]:
            with self.subTest(args=args), self.assertRaises(DeskError):
                replay.parts(self.root, args, dict(bad, historical=True))

    @unittest.skipUnless(os.name == "posix", "Unix socket helper")
    def test_no_linked_or_public_movies(self):
        name = "00000000-0000-0000-0000-000000000000.mp4"
        path = self.root / name
        other = self.root / "unrelated"
        other.touch(mode=0o600)
        path.symlink_to(other)
        for _ in range(2):
            with self.assertRaises(DeskError):
                replay.parts(self.root, {"mode": "clip"}, dict(historical=True, clip=name, audio=False))
            path.unlink()
            path.touch()
            path.chmod(0o644)
