"""Named Quick tasks. Use an inert desktop and never send Mac input."""
import sys
from pathlib import Path
from unittest import TestCase, mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pointdesk'))

from bridge import DeskError
import live_task as live


class QuickTasks(TestCase):
    def setUp(self):
        self.desk = mock.Mock(workspace=True, demo=False)
        self.steps = [dict(action="set_text",label="Client",text="Cedar"),
                      dict(action="press",label="Mark"),dict(action="press",label="Send")]
        self.req = dict(op="controls",args=dict(app="Lab",window="fixture",steps=self.steps))
        patch = mock.patch.object(live,"app_named",return_value={"name":"Lab","app":"org.example.lab"})
        patch.start()
        self.addCleanup(patch.stop)

    def test_screen_vision_only_preserves_exclusions_and_cannot_enable_input(self):
        image = dict(app='org.example.lab', target='window', display='sample', x=0, y=0,
                     width=2, height=2, mime='image/jpeg', data='/9j//9k=')
        desk = live.Desktop(workspace=False)
        desk.live = mock.Mock(side_effect=[{'capture':True}, image, {'capture':True}, image])
        with mock.patch.object(desk.gate,'check_enabled'):
            self.assertEqual(live.process(desk,dict(op='screen'),live.Interrupt())['image'],image['data'])
            self.assertFalse(desk.has_input)
            self.assertIsNone(desk.last_frame)
            desk.excluded.add(image['app'])
            with self.assertRaisesRegex(DeskError,'excluded'):
                live.process(desk,dict(op='screen'),live.Interrupt())
            with self.assertRaisesRegex(DeskError,'off'):
                live.process(desk,self.req,live.Interrupt())

    def test_batch_keypad_and_scoped_labels(self):
        with mock.patch.object(live.workspace,'perform',return_value=[{'text':'{"ok":true,"pressed":2}'}]) as perform:
            data=dict(app='Lab',window='fixture',labels=['8','8'])
            r=live.process(self.desk,dict(op='controls',args=data),live.Interrupt())
            self.assertEqual(r['pressed'],2)
            self.assertEqual(perform.call_args.args[1]['action'],'press_sequence')
            with self.assertRaises(DeskError):
                live.process(self.desk,dict(op='controls',args=dict(data,steps=self.steps)),live.Interrupt())
            self.assertEqual(perform.call_count,1)
            self.steps[0]['scope']='web'
            if sys.platform == 'darwin':
                live.process(self.desk,self.req,live.Interrupt())
                self.assertEqual(perform.call_args_list[1].args[1]['scope'],'web')
            else:
                # Do not drop an unsupported Mac scope and press an unrelated control.
                with self.assertRaisesRegex(DeskError,'Unexpected fields'):
                    live.process(self.desk,self.req,live.Interrupt())
                self.assertEqual(perform.call_count,1)

    def test_motion_timestamps_and_mark_history_reach_replay(self):
        parts=[{'text':'{"state":"recording","times":[3]}'},{'data':'jpeg'}]
        with mock.patch.object(live.replay,'read',return_value=parts) as read:
            for op,query in [('motion',dict(seconds=2,count=8,anchor='speech',back=1)),('mark',dict(back=2))]:
                live.process(self.desk,dict(op=op,args=query),live.Interrupt())
                read.assert_called_with(self.desk,dict(mode=op,**query))

    def test_model_selects_background_scope_without_using_the_display(self):
        window = {"app":"org.example.lab","window":"fixture"}
        tab = {"target":"maple","seconds":2}
        for args,expected in [({"app":"Lab","window":"fixture"},window),(tab,tab)]:
            self.desk.last_frame = {"pointer":True}
            req = dict(op="target_view",args=args)
            with mock.patch.object(live.clips, "observe", return_value=[
                    {"text":'{"scope":"fixture"}'},{"data":"sample"}]) as capture:
                output=live.process(self.desk,req,live.Interrupt())
                self.assertEqual(output["frames"],["sample"])
                self.assertEqual(capture.call_args.args[2],expected)
                self.assertIsNone(self.desk.last_frame)
            with mock.patch.object(live.clips,"observe",side_effect=DeskError("gone")):
                with self.assertRaisesRegex(DeskError,"gone"):
                    live.process(self.desk,req,live.Interrupt())
        self.desk.live.assert_not_called()

    def test_prose_is_not_an_executable_request(self):
        for req in [dict(text="Open Calculator"),dict(op="command",text="Open Calculator")]:
            with self.assertRaises(DeskError):
                live.process(self.desk,req,live.Interrupt())
        self.desk.live.assert_not_called()

    def test_controls_follow_structured_calls_without_proposals(self):
        with mock.patch.object(live.workspace,"perform",return_value=[{"text":'{"ok":true}'}]) as send:
            out = live.process(self.desk,self.req,live.Interrupt())
            self.assertEqual(out["accepted"],3)
            self.assertEqual([item["label"] for item in out["receipts"]], [s["label"] for s in self.steps])
            self.assertTrue(all(item["result"]["ok"] for item in out["receipts"]))
            self.assertEqual([c.args[1] for c in send.call_args_list],
                [dict(step,app="org.example.lab",window="fixture") for step in self.steps])

    def test_window_resolution_stops_before_ambiguous_input(self):
        self.req["args"].pop("window")
        with mock.patch.object(live.workspace,"inspect",return_value=[{"text":'{"windows":[{},{}]}'}]), \
                mock.patch.object(live.workspace,"perform") as send:
            with self.assertRaises(live.WindowLookupError):
                live.process(self.desk,self.req,live.Interrupt())
            send.assert_not_called()

    def test_validate_structure_before_dispatch(self):
        self.steps.append(dict(action="unexpected"))
        with mock.patch.object(live.workspace,"perform") as send:
            with self.assertRaises(DeskError):
                live.process(self.desk,self.req,live.Interrupt())
            send.assert_not_called()

    def test_cancellation_stops_remaining_input(self):
        interrupt = live.Interrupt()
        with mock.patch.object(live.workspace,"perform",return_value=[{"text":'{"ok":true}'}]) as send:
            with self.assertRaisesRegex(DeskError,"Interrupted"):
                live.process(self.desk,self.req,interrupt,lambda *_:interrupt.cancel())
            self.assertEqual(send.call_count,1)

    def test_unknown_result_never_retries(self):
        with mock.patch.object(live.workspace,"perform",side_effect=[[{"text":'{"ok":true}'}],DeskError("unknown")]) as send:
            with self.assertRaisesRegex(DeskError,"1 of 3 confirmed"):
                live.process(self.desk,self.req,live.Interrupt())
            self.assertEqual(send.call_count,2)

    def test_named_launch_needs_no_screen_grant(self):
        with mock.patch.object(live.workspace,"perform",return_value=[{"text":'{"ok":true}'}]) as send:
            req=dict(op="open_app",args=dict(app="Lab"))
            self.assertTrue(live.process(self.desk,req,live.Interrupt())["ok"])
            send.assert_called_once_with(self.desk,dict(action="launch",app="org.example.lab",background=False))
        self.desk.live.assert_not_called()

    def test_live_browser_gets_new_ticket_for_every_write(self):
        target = self.desk.router.select.return_value
        target.browser="agent-chrome"
        target.mode="background"
        target.ticket=None
        def inspect(_):
            target.ticket="fresh"
        target.inspect.side_effect=inspect
        self.desk.router.run.return_value=[{"text":'{"ok":true,"ticket":"private"}'}]
        args=dict(action="press",target="owned",label="Store sample")
        echoed=dict(args,browser=target.browser,mode=target.mode)
        out=live.process(self.desk,dict(op="browser",args=echoed),live.Interrupt())
        self.desk.router.run.assert_called_once_with(dict(args,ticket="fresh"))
        self.assertEqual(out,{"ok":True})
        for change in ({"mode":"minimized"},{"browser":"brave"}):
            with self.assertRaisesRegex(DeskError,"disagree"):
                live.process(self.desk,dict(op="browser",args=dict(echoed,**change)),live.Interrupt())
        self.assertEqual(self.desk.router.run.call_count,1)

    def test_recording_shares_still_without_separate_helper_grant(self):
        self.desk.excluded=set()
        self.desk.live.return_value={"capture":False}
        status=[{"text":'{"state":"recording"}'}]
        frame=[{"text":'{"state":"recording","times":[1.0]}'},{"data":"image"}]
        with mock.patch.object(live.replay,"read",side_effect=[status,frame]) as read:
            out=live.process(self.desk,dict(op="screen"),live.Interrupt())
            self.assertTrue(out["historical"])
            self.assertEqual(out["frames"],["image"])
            read.assert_called_with(self.desk,{"mode":"still"})
            self.assertIsNone(self.desk.last_frame)
        self.desk.live.assert_called_once_with("inspect",{"op":"status"})


class SimultaneousReplay(TestCase):
    def test_mark_and_motion_cannot_request_new_capture(self):
        desk = mock.Mock()
        for op in ("motion","mark"):
            with mock.patch.object(live.replay,'read',return_value=[
                  {"text":'{"state":"recording","times":[1.2]}'},{"data":"ABC"}]) as read:
                result = live.process(desk,dict(op=op,args={"seconds":8} if op=="motion" else {}),live.Interrupt())
                self.assertEqual(result,dict(frames=["ABC"],times=[1.2],historical=True))
                read.assert_called_once_with(desk,dict(mode="motion",seconds=8,count=4) if op=="motion" else dict(mode="mark"))
            with mock.patch.object(live.replay,'read',return_value=[{"text":'{"state":"off"}'}]):
                with self.assertRaisesRegex(DeskError,'No recorded moment'):
                    live.process(desk,dict(op=op,text="what changed?"),live.Interrupt())
        desk.live.assert_not_called()

    def test_unresolved_recipient_and_off(self):
        desk=mock.Mock(workspace=False)
        for text in ['Type it in his chat.', 'No, tell it. Type it in his chat.', 'Open Calculator and add 100 plus 5']:
            with self.assertRaises(DeskError):
                live.process(desk,dict(op='command',text=text),live.Interrupt())
        desk.live.assert_not_called()
