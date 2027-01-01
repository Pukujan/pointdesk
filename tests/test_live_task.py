"""Named Quick tasks. Use an inert desktop and never send Mac input."""
import sys
from pathlib import Path
from unittest import TestCase, mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pointdesk'))

from bridge import DeskError
import live_task as live


class QuickTasks(TestCase):
    def test_questions_do_not_launch_an_app(self):
        desk = mock.Mock()
        request = dict(text="In one sentence, what is my project and how many units do 12 boxes of 8 hold?")
        with mock.patch.object(live, 'prepare') as prepare:
            self.assertEqual(live.process(desk, request, live.Interrupt()), {'ask': True})
            prepare.assert_not_called()
        for text in ("In Dispatch Lab, set Client to Cedar", "In Dispatch Lab press Mark.",
                     "Please in Dispatch Lab: please add the order"):
            self.assertEqual(live.NAMED.fullmatch(text)[1], "Dispatch Lab")

    def test_calculator_and_keys(self):
        self.assertEqual(live.interpret("Open Calculator and add 15,000 plus 5,000.")[0]["numbers"],
                         ["15000", "5000"])
        self.assertEqual(live.interpret("Open a new tab")[0]['key'], 'new_tab')
        self.assertEqual(live.interpret("Press return")[0]['key'], 'enter')
        self.assertEqual(live.interpret('Hold on.')[0]['action'], 'stop')
        self.assertEqual(live.interpret('Type Tea and then do not press enter')[0]['text'],
                         'Tea and then do not press enter')
        with self.assertRaises(DeskError):
            live.interpret("Click Send")

    def setUp(self):
        self.available = [dict(label="Client", role="field"), dict(label="Mark", role="button")]
        self.request = dict(target=dict(app='org.example.lab', window=345),
                            steps=[['set', 'Client', 'Cedar'], ['press', 'Mark'], ['press', 'Mark']])

    def test_validate_every_step_before_the_first_dispatch(self):
        for bad in ([], [['set', 'Client', 'A\nB']], [['press', 'Client']], [['press', 'Save']],
                    [['press', 'Mark']] * 25, [['press', 'Mark', 'extra']]):
            with self.assertRaises(DeskError):
                live.validate_steps(self.available, bad)
        with mock.patch.object(live, 'named_controls', return_value=self.available+[self.available[-1]]), \
                mock.patch.object(live.workspace, 'perform') as send:
            with self.assertRaises(DeskError):
                live.workflow(None, self.request, lambda: None, mock.Mock())
            send.assert_not_called()

    def test_cancellation_stops_remaining_input(self):
        interrupt = live.Interrupt()
        with mock.patch.object(live, 'named_controls', return_value=self.available), \
                mock.patch.object(live.workspace, 'perform') as send:
            with self.assertRaisesRegex(DeskError, 'Interrupted'):
                live.workflow(None, self.request, interrupt.check, lambda *_: interrupt.cancel())
            send.assert_called_once_with(None, dict(**self.request['target'], action='set_text',
                                                   label='Client', role='field', text='Cedar'))

    def test_unknown_result_never_retries(self):
        with mock.patch.object(live, 'named_controls', return_value=self.available), \
                mock.patch.object(live.workspace, 'perform', side_effect=[None, DeskError('unknown')]) as send:
            with self.assertRaisesRegex(DeskError, 'Stopped after 1 of 3'):
                live.workflow(None, self.request, lambda: None, mock.Mock())
            self.assertEqual(send.call_count, 2)

class SimultaneousReplay(TestCase):
    def test_mark_and_motion_cannot_request_new_capture(self):
        desk = mock.Mock()
        for op in ("motion","mark"):
            with mock.patch.object(live.replay,'read',return_value=[
                  {"text":'{"state":"recording","times":[1.2]}'},{"data":"ABC"}]) as read:
                result = live.process(desk,dict(op=op,text="What changed in last 8 seconds?"),live.Interrupt())
                self.assertEqual(result,dict(frames=["ABC"],times=[1.2]))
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
