"""Test update failures against disposable directories. Never stop or launch a real app."""
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import update_mac as updater


class MacUpdate(unittest.TestCase):
    def setUp(self):
        self.status = dict(pid=21, enabled=True, ready=True, paused=False, busy=False)
        self.grants = dict.fromkeys(updater.FLAGS, True)
        self.before = time.time() - 1
        self.report = dict(self.status, time=time.time(), version="0.6.9", grants=self.grants)
        self.current = ("0.6.8", "same-signer")
        self.new = ("0.6.9", "same-signer")

    def test_report_must_belong_to_new_instance(self):
        def check(**overrides):
            return updater.check_report(dict(self.report, **overrides), self.status, "0.6.9", self.before)
        self.assertEqual(check(), self.grants)
        for bad in (dict(pid=22), dict(version="0.6.8"), dict(time=self.before-1),
                    dict(busy=True), dict(enabled=False), dict(grants={"screen":True}),
                    dict(grants=dict(self.grants, accessibility="yes"))):
            with self.subTest(case=bad), self.assertRaises(RuntimeError):
                check(**bad)

    def test_only_new_permission_loss_is_a_regression(self):
        old = dict(self.grants, accessibility=False)
        self.assertFalse(updater.regressions(old, old))
        self.assertFalse(updater.regressions(old, self.grants))
        for key in updater.FLAGS:
            self.assertEqual(updater.regressions(self.grants, dict(self.grants, **{key:False})), [key])

    def test_private_build_reuses_installed_presets(self):
        for value in (b"[]", None):
            with patch.object(updater, "identity"), patch.object(updater, "optional", return_value=value), \
                    patch.object(updater, "run") as run, patch.object(updater,"update") as update:
                updater.from_source(True, ["screen"])
                args = run.call_args.args
                temp = Path(args[args.index("--out")+1])
                self.assertEqual("--presets" in args, value is not None)
                self.assertEqual(updater.APP / updater.PRESETS in args, value is not None)
                update.assert_called_once_with(temp/"PointDesk.app", True, ["screen"])
                self.assertFalse(temp.exists())

    def test_refuse_wrong_signer_or_older_version(self):
        for replacement in (("0.6.9","wrong-signer"), self.current, ("0.6.7","same-signer")):
            with patch.object(updater, "identity", side_effect=[self.current, replacement]), \
                    patch.object(updater, "run") as run, self.assertRaises(RuntimeError):
                updater.update("fake", True, [])
            run.assert_not_called()

    def test_changed_pid_or_busy_stops_before_termination(self):
        with patch.object(updater, "idle", return_value=dict(self.status,pid=45)), \
                patch.object(updater, "run") as run, self.assertRaises(RuntimeError):
            updater.stop("test-monitor", self.status)
        run.assert_not_called()
        with patch.object(updater, "run", return_value='{"ready":true,"busy":true}'), \
                self.assertRaises(RuntimeError):
            updater.idle("test-monitor")

    @unittest.skipUnless(sys.platform == "darwin", "macOS ditto")
    def test_real_private_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)/"PointDesk.app"
            app.mkdir()
            (app/"dummy").write_bytes(b"test app")
            with patch.multiple(updater, DATA=Path(tmp), APP=app), patch("builtins.print"):
                backup = updater.back_up("0.6.8", "0.6.9", b"test prefs")
                self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
                self.assertEqual((backup/"preferences.json").read_bytes(), b"test prefs")
                self.assertEqual((backup/"preferences.json").stat().st_mode & 0o777, 0o600)
                self.assertTrue((backup/"PointDesk-0.6.8.zip").is_file())

    @unittest.skipUnless(sys.platform == "darwin", "renamex_np requires macOS")
    def test_real_exchange_and_recovery(self):
        for result in ("success", "lost-permission", "no-health", "changed-during-stop"):
            with self.subTest(result=result), tempfile.TemporaryDirectory() as tmp:
                app, stage = (Path(tmp) / x for x in ("old","new"))
                for folder, label in ((app,"old"),(stage,"new")):
                    folder.mkdir()
                    (folder/"name").write_text(label)
                def identity(path):
                    return self.new if (path/"name").read_text()=="new" else self.current
                def observe(*args):
                    self.assertEqual(identity(app),self.new)
                    if result == "no-health":
                        raise RuntimeError("Missing fresh report")
                    return dict(self.grants,screen=result!="lost-permission")
                calls = []
                def launch(*args):
                    calls.append(identity(app))
                    return dict(self.status, pid=21+len(calls))
                active = dict(self.status,pid=22)
                if result == "changed-during-stop":
                    active = updater.subprocess.CalledProcessError(2,"mock-monitor")
                with patch.multiple(updater, APP=app, stop=Mock(), launch=launch, observe=observe,
                                    idle=Mock(side_effect=[active]), running_hash=Mock(),
                                    identity=identity, optional=Mock(return_value=b"new" if result=="changed-during-stop" else b"old")), \
                        patch("builtins.print"):
                    def replace():
                        updater.replace("test-monitor",stage,self.current,self.new,self.status,b"old",self.grants)
                    if result == "success":
                        replace()
                        self.assertEqual(calls, [self.new])
                        self.assertEqual(identity(app),self.new)
                    else:
                        with self.assertRaises(RuntimeError):
                            replace()
                        self.assertEqual(calls[-1],self.current)
                        self.assertEqual(identity(app),self.current)
                        self.assertEqual(identity(stage),self.new)
