"""No display access, browser sessions or installs. Use the actual MCP handlers."""
import json
from pathlib import Path
import sys
import tempfile
from unittest import TestCase, mock, skipUnless

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"pointdesk"))
from bridge import Desktop, DeskError
from protocol import Server
from web import APPS
from web_transport import Offline

DOC = dict(url="https://fixture.invalid/",epoch=123)
BUTTON = dict(role="button",label="Review")
TAB = "1"*32
WINDOW = "a"*32
BOUNDS = [20,50,1000,600]


class Page:
    def __init__(self,*args):
        self.mode = args[0]
        self.calls = []
        self.browser = "brave"
        self.window = WINDOW
        self.visible = True
        self.document = DOC
        self.offline = False
        self.response = dict(ok=True,input_sent=True)
        self.closed = False

    def call(self,req):
        self.calls.append(req["action"])
        if self.offline:
            raise Offline()
        if req.get("doc") and req["doc"]!=self.document:
            return {"refused":"changed"}
        if req["action"]=="identity":
            return dict(tab=TAB,window=self.window,browser=self.browser,profile="Default",
                        visible=self.visible,doc=self.document,bounds=BOUNDS)
        if req["action"]=="controls":
            return dict(doc=self.document,controls=[BUTTON])
        if req["action"]=="frame":
            return dict(jpeg="test")
        if self.response=="lost":
            raise Offline()
        return self.response

    def tool(self,name,args):
        self.calls.append(name)

    def close(self):
        self.closed = True


@skipUnless(sys.platform=="darwin","Mac workspace tools")
class BoundTabs(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.calls = []
        self.window = WINDOW
        self.anchor = "original"
        self.minimized = False
        self.bounds = BOUNDS
        self.desk = Desktop(root=temp.name,workspace=True,invoke=self.native)
        self.server = Server(self.desk)
        self.addCleanup(self.server.router.close)
        self.addCleanup(self.server.recordings.close)
        self.addCleanup(lambda:self.desk.session.close())
        self.hello = self.server.handle(dict(id=1,jsonrpc="2.0",method="initialize"))["result"]
        self.pair = Page("pair")
        self.task = mock.patch("web.Task",side_effect=Page)
        self.connection = mock.patch("web.Pair",return_value=self.pair)
        self.tasks = self.task.start()
        self.connection.start()
        self.addCleanup(self.task.stop)
        self.addCleanup(self.connection.stop)

    def native(self,r):
        self.calls.append(r)
        if r["op"]=="status":
            return dict(app=APPS["brave"])
        if r.get("stayMinimized") and not self.minimized:
            raise DeskError("Window visibility changed.")
        if r.get("pageGuard",self.anchor)!=self.anchor and r["action"]!="window_status":
            raise DeskError("Tab changed.")
        action = r["action"]
        if action=="window_status":
            return dict(window=r["window"] or self.window,unique=True,bounds=self.bounds)
        if action=="page_target":
            return {"window":r["window"] or self.window,"guard":self.anchor,"url":DOC["url"]}
        if action=="controls":
            return dict(controls=[BUTTON])
        if action in ("press","set_text"):
            return dict(ok=True)
        raise AssertionError("Unexpected native request "+action)

    def rpc(self,action,*,name="browser_control",error=False,**args):
        reply = self.server.handle(dict(id=2,jsonrpc="2.0",method="tools/call",
                                      params=dict(name=name,arguments=dict(action=action,**args))))["result"]
        row = json.loads(reply["content"][0]["text"])
        self.assertEqual(reply["isError"],error,row)
        return row

    def press(self,tab,error=False):
        return self.rpc("press",target=tab["target"],ticket=tab["ticket"],error=error,**BUTTON)

    def bind(self,**args):
        return self.rpc("controls",browser=self.pair.browser,window=self.pair.window,tab=TAB,**args)

    def writes(self):
        return [r for r in self.calls if r.get("action") in ("press","set_text")]

    def test_cold_discovery_and_modes(self):
        self.assertIn("target_view", self.server.tools)
        self.assertIn("target_view", self.hello["instructions"])
        self.assertIn("signed-in Agent Chrome",self.hello["instructions"])
        self.assertIn("browser_control",self.hello["instructions"])
        self.assertIn("record_target",self.server.tools)
        for d in (Desktop(),Desktop(demo=True),Desktop(foreground=True)):
            self.assertNotIn("browser_control",Server(d).tools)
            self.assertNotIn("record_target",Server(d).tools)

    def test_unspecified_uses_owned_chrome_tasks_and_one_use_tickets(self):
        a = self.rpc("open",url=DOC["url"])
        b = self.rpc("open",url=DOC["url"],mode="minimized")
        self.assertEqual([a["mode"],b["mode"]],["background","minimized"])
        self.assertNotEqual(a["target"],b["target"])
        self.rpc("press",target=b["target"],ticket=a["ticket"],error=True,**BUTTON)
        self.press(a)
        self.press(a,True)
        self.press(b)
        self.rpc("close",target=a["target"])
        self.assertEqual(self.server.router.select(b).driver.calls.count("press"),1)
        self.assertFalse(self.calls)

    def test_selection_never_opens_default_browser(self):
        for opts in (dict(profile="Default"),dict(window=WINDOW),dict(tab=TAB),dict(browser="brave"),
                     dict(browser="current"),dict(mode="foreground")):
            self.rpc("open",url=DOC["url"],error=True,**opts)
        for url in ["file:///local","https://name:pass@fixture.invalid","javascript:alert(1)"]:
            self.rpc("open",url=url,error=True)
        for option in [dict(profile="Personal"),dict(window="x"),dict(tab=TAB),dict(browser="edge"),
                       dict(browser="brave",window=WINDOW,profile="Default")]:
            self.rpc("controls",error=True,**option)
        self.tasks.assert_not_called()

    def test_current_and_each_native_family(self):
        current = self.rpc("controls",browser="current")
        self.assertEqual(current["browser"],"brave")
        self.assertEqual(current["window"],WINDOW)
        for name,app in APPS.items():
            if name=="agent-chrome":
                continue
            state = self.rpc("controls",browser=name,window=WINDOW)
            self.assertEqual(self.press(state)["route"],"accessibility")
            self.assertEqual(self.writes()[-1]["app"],app)
            self.assertEqual(self.writes()[-1]["scope"],"web")
        self.tasks.assert_not_called()

    def test_all_chromium_pair_identities_and_profile(self):
        for browser in ("brave","chrome","edge","chromium"):
            self.pair.browser = browser
            self.assertEqual(self.press(self.bind(profile="Default"))["route"],"playwright")
        self.bind(profile="Personal",error=True)
        self.rpc("controls",browser="brave",window=WINDOW,tab=TAB,error=True)
        self.rpc("controls",browser="safari",window=WINDOW,tab=TAB,error=True)
        self.rpc("controls",browser="chromium",window="b"*32,tab=TAB,error=True)
        self.pair.offline = True
        self.bind(error=True)
        self.assertFalse(self.writes())
        self.tasks.assert_not_called()

    def test_lost_reply_reads_once_never_replays(self):
        state = self.bind()
        self.pair.response = "lost"
        self.assertIn("unknown",self.press(state,True)["error"])
        self.press(state,True)
        self.assertEqual(self.pair.calls[-2:],["press","controls"])
        self.assertEqual(self.pair.calls.count("press"),1)
        self.assertFalse(self.writes())

    def test_known_pre_dispatch_failure_uses_bound_document_only(self):
        state = self.bind()
        self.pair.response = dict(unavailable="missing",dispatched=False)
        self.assertEqual(self.press(state)["route"],"accessibility")
        self.assertEqual(len(self.writes()),1)
        self.assertEqual(self.writes()[0]["pageGuard"],"original")
        self.assertEqual(self.writes()[0]["window"],WINDOW)
        self.assertEqual(self.writes()[0]["app"],APPS["brave"])
        self.assertNotIn("key",self.writes()[0])

    def test_unavailable_before_dispatch_and_tab_switch(self):
        state = self.bind()
        self.pair.offline = True
        self.press(state)
        self.assertEqual(len(self.writes()),1)
        self.pair.offline = False
        state = self.bind()
        self.anchor = "other-tab-same-url"
        self.pair.visible = False
        self.assertEqual(self.server.router.select(state).frame(),"test")
        self.press(state)
        other = self.bind()
        self.pair.offline = True
        self.press(other,True)
        self.assertEqual(len(self.writes()),1)

    def test_two_native_windows_and_changed_tab_block_fallback(self):
        a = self.rpc("controls",browser="brave",window=WINDOW)
        self.minimized = True
        b = self.rpc("controls",browser="brave",window="b"*32,mode="minimized")
        self.press(b)
        self.assertTrue(self.writes()[0]["stayMinimized"])
        self.assertEqual(self.writes()[0]["window"],"b"*32)
        self.anchor = "replaced"
        self.press(a,True)
        c = self.bind()
        self.anchor = "another"
        self.pair.offline = True
        self.press(c,True)
        self.assertEqual(len(self.writes()),1)

    def test_denials_stale_document_and_bounds_never_fall_back(self):
        state = self.bind()
        self.pair.response = dict(refused="policy")
        self.press(state,True)
        state = self.bind()
        self.pair.document = dict(DOC,epoch=456)
        self.press(state,True)
        state = self.bind()
        self.bounds = [0,1,2,3]
        self.press(state,True)
        self.assertFalse(self.writes())

    def test_reservations_exclusions_pause_and_disabled(self):
        state = self.bind()
        self.desk.gate.enable(False)
        self.press(state,True)
        self.desk.gate.enable(True)
        with self.desk.gate.locked() as lock:
            self.desk.gate.write(lock,"another")
        self.press(state,True)
        self.desk.gate.enable(True)
        self.desk.excluded.add(APPS["brave"].casefold())
        self.press(state,True)
        self.desk.gate.disabled.touch()
        self.rpc("open",url=DOC["url"],error=True)
        self.tasks.assert_not_called()
        self.assertFalse(self.writes())
        self.assertNotIn("press",self.pair.calls)

    def test_background_observation_uses_one_pinned_source(self):
        def view(**args):
            request=dict(name="target_view",arguments=args)
            return self.server.handle(dict(id=3,jsonrpc="2.0",method="tools/call",params=request))["result"]
        tab=self.bind()["target"]
        state=self.server.router.targets[tab]
        with mock.patch.object(state,'frame',return_value='/9j/2Q==') as read:
            out=view(target=tab,seconds=0.2)
            self.assertFalse(out["isError"],out)
            self.assertEqual(len(out["content"]),5)
            self.assertEqual(read.call_count,4)
        with mock.patch("clips.Window.frame",return_value='/9j/2Q==') as read:
            out=view(app="org.example",window=WINDOW)
            self.assertEqual(json.loads(out["content"][0]["text"])["scope"],"window")
            self.assertFalse(out["isError"])
            read.assert_called_once()
        for bad in ({},{"target":tab,"window":WINDOW},{"target":"gone"},{"app":"org.example"},
                    {"target":tab,"seconds":0},{"target":tab,"seconds":False}):
            self.assertTrue(view(**bad)["isError"])
        self.pair.offline=True
        self.assertTrue(view(target=tab)["isError"])
        self.assertFalse(self.writes())
        self.assertNotIn("capture",[r["op"] for r in self.calls])

    def test_no_ambiguous_video_scope_or_fallback(self):
        state = self.rpc("controls",browser="brave",window=WINDOW)
        for options in (dict(scope="screen"),dict(scope="tab",target=state["target"]),
                        dict(scope="window",app=APPS["brave"]),dict(scope="window",target=state["target"]),
                        dict(scope="window",window=WINDOW,app=APPS["brave"],seconds=301),
                        dict(scope="window",window=WINDOW,app=APPS["brave"],audio=True)):
            self.rpc("start",name="record_target",error=True,**options)
        self.assertFalse(self.server.recordings.active)
        self.assertNotIn("capture",[row["op"] for row in self.calls])

    def test_two_paired_tabs_one_window_over_real_socket(self):
        import base64
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("Requires Node for local socket test")
        self.connection.stop()
        with tempfile.TemporaryDirectory(dir="/tmp") as temporary:
            self.desk.gate = type(self.desk.gate)(temporary)
            args = [node,str(Path(__file__).with_name("pair_fixture.cjs")),temporary]
            with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as p:
                try:
                    tabs = json.loads(p.stdout.readline())
                    self.assertNotEqual(*tabs)
                    listing=self.rpc("tabs",browser="brave",window=WINDOW)["tabs"]
                    self.assertEqual({(t["title"],t["visible"],t["tab"]) for t in listing},
                                     {("Fixture 0",True,tabs[0]),("Fixture 1",False,tabs[1])})
                    self.assertEqual(self.rpc("tabs",browser="chrome",window=WINDOW)["tabs"],[])
                    self.assertEqual(self.rpc("tabs",browser="brave",window=WINDOW,profile="Other")["tabs"],[])
                    a = self.rpc("controls",browser="brave",window=WINDOW,profile="Default",**BUTTON)
                    self.assertEqual(a["route"],"playwright")
                    p.stdin.write("switch\n")
                    p.stdin.flush()
                    self.assertEqual(json.loads(p.stdout.readline()),[0,0])
                    self.anchor="second"
                    b = self.rpc("controls",browser="brave",window=WINDOW,tab=tabs[1],**BUTTON)
                    self.assertNotEqual(a["target"],b["target"])
                    for i,state in enumerate((a,b)):
                        content = self.server.router.select(state).frame()
                        self.assertEqual(base64.b64decode(content).decode(),"fixture-"+str(i))
                        self.assertEqual(self.press(state)["route"],"playwright")
                        p.stdin.write("status\n")
                        p.stdin.flush()
                        self.assertEqual(json.loads(p.stdout.readline()),[1,i])
                    self.assertFalse(self.writes())
                finally:
                    p.stdin.close()
                    p.wait(timeout=4)
