"""No browser launch, personal session or network is needed for route checks."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase, mock, skipUnless

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"pointdesk"))
from bridge import Desktop, DeskError
from browser import BRAVE, CHROME, load_config, paired_pid
from protocol import Server, serve
from timings import TimingLog
import workspace

PAGE = "https://sample.invalid/layout"
WEB = dict(app=CHROME, url=PAGE)
CONTROL = dict(action="press", label="Sample", **WEB)
CFG = dict(node="/local/node", playwright="/local/playwright", profile="/local/profile")


class Browser(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.native = mock.Mock(return_value={"ok": True})
        self.desk = Desktop(root=self.root, workspace=True, invoke=self.native, agent_chrome=CFG)

    def test_optional_pairing_and_no_cross_profile_fallback(self):
        for desk in (Desktop(root=self.root, workspace=True, invoke=self.native),
                     Desktop(root=self.root, workspace=True, exclude=[CHROME], agent_chrome=CFG, invoke=self.native)):
            with self.assertRaises(DeskError):
                workspace.perform(desk, CONTROL)
        for bad in ({"app": BRAVE}, {"app":"com.google.chrome"}, {"window":"window"},
                    {"background":False}, {"op":"workspace"}, {"selector":"*"}, {"role":"textbox"},
                    {"action":"search"}, {"expected_url":PAGE}, {"url":None},
                    {"url":"brave://extensions/"}, {"url":"https://name:pass@example.org/"},
                    {"url":"https://example.org:99999/"}, {"url":"file:///tmp/page"},
                    {"url":"https:// "}, {"url":"data:text/html,..."}, {"url":"javascript:alert(1)"}):
            with self.subTest(bad=bad), self.assertRaises(DeskError):
                workspace.perform(self.desk, dict(CONTROL, **bad))
        self.native.assert_not_called()

    def test_descriptions_and_optional_route(self):
        bare = Server(Desktop(root=self.root, workspace=True))
        paired = Server(self.desk)
        for name in ("workspace_inspect","workspace_action"):
            self.assertNotIn("url", bare.tools[name]["inputSchema"]["properties"])
            self.assertIn("url", paired.tools[name]["inputSchema"]["properties"])
            self.assertIn("Playwright", paired.tools[name]["description"])
        self.assertNotIn("workspace_action", Server(Desktop(root=self.root)).tools)

    @skipUnless(sys.platform == "darwin", "Native Mac roles")
    def test_native_brave_filters_work_with_and_without_agent_chrome(self):
        target = dict(app=BRAVE, window="selected")
        for connection in (None, CFG):
            self.desk.agent_chrome = connection
            def test_window(req):
                if req["action"]=="page_target":
                    return {"window":req["window"],"guard":"doc"}
                if req["action"]=="controls":
                    return {"controls":[{"role":"link","label":"Show all experiences"}]}
                return {"ok":True}
            self.native.side_effect=test_window
            server = Server(self.desk)
            server.handle(dict(jsonrpc="2.0", id=1, method="initialize"))
            for name, action in [("workspace_inspect", "controls"), ("workspace_action", "press")]:
                props = server.tools[name]["inputSchema"]["properties"]
                self.assertIn("scope", props)
                self.assertIn("link", props["role"]["enum"])
                args = dict(target, action=action, role="link", scope="web", label="Show all experiences")
                reply = server.handle(dict(jsonrpc="2.0", id=2, method="tools/call",
                                           params=dict(name=name, arguments=args)))
                self.assertFalse(reply["result"]["isError"])
                self.assertEqual(self.native.call_args.args[0], dict(args, op="workspace",pageGuard="doc"))
            for action, label, extra in [("press", "New Tab", {}), ("press", "New tab", {"role": "button"}),
                                         ("set_text", "Address and search bar", {"text": PAGE, "role": "field"})]:
                args = dict(target, action=action, label=label, **extra)
                workspace.perform(self.desk, args)
                self.assertEqual(self.native.call_args.args[0], dict(args, op="workspace", scope="toolbar"))
            self.assertEqual(sum(c.args[0]["action"]!="page_target" for c in self.native.call_args_list),5)
            self.native.reset_mock()

    @skipUnless(sys.platform == "darwin", "Native Mac roles")
    def test_native_filter_boundaries(self):
        target = dict(app=BRAVE, window="selected")
        press = dict(target, action="press", label="New Tab")
        for bad in ({"scope": "web"}, {"scope": "typo"}, {"role": "field"}, {"role": None},
                    {"action": "set_text", "text": "sample", "role": "link"},
                    {"action": "set_text", "text": "sample", "label": "Address and search bar", "scope": "web"},
                    {"action": "set_text", "text": "sample", "role": "textbox"},
                    {"action": "activate", "scope": "toolbar"}, {"app": CHROME, "url": PAGE, "scope": "web"}):
            with self.subTest(bad=bad), self.assertRaises(DeskError):
                workspace.perform(self.desk, dict(press, **bad))
        for bad in ({"role": "textbox"}, {"scope": []}, {"label": "  "}, {"label": "A\nB"},
                    {"app": CHROME, "url": PAGE, "scope": "web"}):
            with self.subTest(bad=bad), self.assertRaises(DeskError):
                workspace.inspect(self.desk, dict(target, action="controls", **bad))
        self.native.assert_not_called()

    @mock.patch("browser.run")
    def test_actions_are_routed_once(self, page):
        page.return_value={"ok":True, "route":"playwright"}
        workspace.inspect(self.desk, {**WEB, "action":"controls"})
        workspace.perform(self.desk, CONTROL)
        workspace.perform(self.desk, dict(CONTROL,action="set_text",text="typed"))
        self.assertEqual([c.args[1]["action"] for c in page.call_args_list],["controls","press","set_text"])
        self.assertEqual(page.call_args.args[1]["role"],"textbox")
        page.side_effect=DeskError("Unconfirmed")
        # A failed browser write must never fall through to a native click.
        with self.assertRaisesRegex(DeskError, "Unconfirmed"):
            workspace.perform(self.desk, CONTROL)
        self.assertEqual(page.call_count,4)
        self.native.assert_not_called()
        workspace.perform(self.desk, dict(app=BRAVE, window="target", action="press",label="Sample"))
        self.native.assert_called_once()
        self.assertEqual(page.call_count,4)

    @mock.patch("browser.run", side_effect=DeskError("Unconfirmed"))
    def test_enter_capability_does_not_leak_native_input(self, page):
        mac = sys.platform == "darwin"
        with self.assertRaisesRegex(DeskError, "Unconfirmed" if mac else "Unsupported workspace operation"):
            workspace.perform(self.desk, dict(CONTROL,action="enter"))
        self.assertEqual(page.call_count, 1 if mac else 0)
        self.native.assert_not_called()

    @mock.patch("browser.run")
    def test_global_stop_pause_and_pending_input(self, page):
        self.desk.gate.disabled.touch()
        with self.assertRaises(DeskError):
            workspace.inspect(self.desk, dict(WEB,action="controls"))
        with self.assertRaises(DeskError):
            workspace.perform(self.desk, CONTROL)
        self.desk.gate.disabled.unlink()
        self.desk.gate.enable(False)
        with self.assertRaises(DeskError):
            workspace.perform(self.desk, CONTROL)
        self.desk.gate.enable(True)
        with self.desk.gate.locked() as lock:
            self.desk.gate.write(lock, "different-session")
        with self.assertRaises(DeskError):
            workspace.perform(self.desk, CONTROL)
        self.native.assert_not_called()
        page.assert_not_called()

    @mock.patch("sys.platform", "darwin")
    @mock.patch("browser.run")
    def test_brave_does_not_enter_playwright(self, page):
        if "open_extensions" not in workspace.WRITE:
            self.skipTest("Mac-only")
        target=dict(app=BRAVE,window="selected")
        workspace.inspect(self.desk, {**target,"action":"extensions"})
        workspace.perform(self.desk, {**target,"action":"open_extensions"})
        workspace.perform(self.desk, {**target,"action":"enter","expected_url":PAGE})
        self.assertEqual(self.native.call_args.args[0]["expectedURL"],PAGE)
        for bad in [{"expected_url":"javascript:alert()"}, {"expected_url":"brave://flags/"},
                    {"expected_url":PAGE,"app":CHROME},{"expectedURL":PAGE}, {"expected_url":PAGE,"text":"x"},
                    {"expected_url":PAGE,"window":""}, {"expected_url":"https://a@sample.invalid/"}]:
            with self.subTest(bad=bad),self.assertRaises(DeskError):
                workspace.perform(self.desk, {**target,"action":"enter",**bad})
        self.assertEqual(self.native.call_count,3)
        page.assert_not_called()

    def test_private_configuration(self):
        file = self.root/"config.json"
        file.write_text(json.dumps(CFG))
        file.chmod(0o600)
        if os.name=="nt":self.skipTest("Mac private file")
        self.assertEqual(load_config(file),CFG)
        file.chmod(0o644)
        with self.assertRaises(DeskError):
            load_config(file)
        file.chmod(0o600)
        file.write_text(json.dumps({**CFG,"command":"other"}))
        with self.assertRaises(DeskError):
            load_config(file)

    @mock.patch("subprocess.check_output")
    def test_profile_ownership(self, output):
        if os.name=="nt":self.skipTest("Mac process check")
        port="p120\nf12\nn127.0.0.1:9222\n"
        ps=f"{os.getuid()} /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --remote-debugging-port=9222 --user-data-dir=/local/profile --remote-debugging-address=127.0.0.1"
        output.side_effect=[port,ps]
        self.assertEqual(paired_pid(CFG["profile"]),120)
        for endpoint,cmd in [(port+port,ps), (port.replace("127.0.0.1","*"),ps),
                             (port,ps.replace("Google Chrome","Other")),
                             (port,ps.replace("/local/profile","/local/profile-backup")),
                             (port,ps+" --user-data-dir=/alternate")]:
            output.side_effect=[endpoint,cmd]
            with self.assertRaises(DeskError):
                paired_pid(CFG["profile"])

    def test_no_unowned_urls_and_no_raw_data_in_logs(self):
        log=TimingLog(self.root)
        log.configure("on")
        start=dict(jsonrpc="2.0",method="initialize",id=1)
        args=dict(CONTROL,action="set_text",label="private-name",text="private-text")
        packet=dict(jsonrpc="2.0",method="tools/call",id=2,params=dict(name="workspace_action",arguments=args))
        out=io.BytesIO()
        with mock.patch("subprocess.run") as run:
            serve(self.desk,io.BytesIO(("".join(json.dumps(x)+"\n" for x in (start,packet))).encode()),out)
            self.assertTrue(json.loads(out.getvalue().splitlines()[-1])["result"]["isError"])
            run.assert_not_called()
        text=(log.folder/"actions.jsonl").read_text()
        for raw in ("private-name","private-text",PAGE):
            self.assertNotIn(raw,text)
