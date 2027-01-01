"""Session hints must never operate the user's screen or mirror their prompt."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'integrations' / 'antigravity'))
import pointdesk_hint as hint


@unittest.skipUnless(os.name == 'posix', 'Antigravity hook for Mac')
class Hint(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.cache = self.home / '.pointdesk/antigravity-reminders/recent.json'
        self.event = {'hookEventName': 'SessionStart', 'conversationId': 'private-id'}
        self.schema = self.home / '.gemini/antigravity/mcp/pointdesk/screen_snapshot.json'

    def at(self, now, **fields):
        return hint.reminder({**self.event, **fields}, self.home, now)

    def test_start_without_screen_request(self):
        self.schema.parent.mkdir(parents=True)
        self.schema.write_text('{"note":"untrusted text"}')
        result = self.at(10)
        self.assertEqual(set(result), {'injectSteps'})
        self.assertEqual(len(result['injectSteps']), 1)
        message = result['injectSteps'][0]['systemMessage']['systemMessage']
        self.assertIn('listed', message)
        self.assertIn('mcp_pointdesk_screen_snapshot', message)
        self.assertIn('mcp_pointdesk_screen_replay', message)
        self.assertIn('mode=status', message)
        self.assertNotIn('untrusted text', message)
        self.assertNotIn('private-id', self.cache.read_text())
        self.assertEqual(self.cache.stat().st_mode & 0o077, 0)

    def test_old_conversation_first_voice_handoff_and_refresh(self):
        cue = {'hookEventName':'PreInvocation', 'invocationNum': 7,
               'lastUserInput':'<voice_instructions>private text</voice_instructions>'
                               '<talker_agent_context>Can you see my screen?</talker_agent_context>'}
        result = self.at(1, **cue)
        self.assertIn('discover', str(result))
        self.assertNotIn('private text', str(result) + self.cache.read_text())
        self.assertEqual(self.at(2, **cue), {})
        self.assertEqual(self.at(900, **cue), {})
        self.assertTrue(self.at(901, **cue))
        self.assertTrue(self.at(902, conversationId='fresh', **cue))

    def test_ordinary_work_and_subagents_do_not_write_state(self):
        for event in ('PostInvocation', 'PreToolUse', 'Stop', 'PreInvocation'):
            self.assertEqual(self.at(0, hookEventName=event, lastUserInput='Run tests'), {})
        self.assertEqual(self.at(0, rootConversationId='parent'), {})
        self.assertFalse(self.cache.exists())

    def test_no_timer_or_duplicate_followup(self):
        self.assertTrue(self.at(1))
        cue = dict(hookEventName='PreInvocation', lastUserInput='Look here')
        self.assertEqual(self.at(1, **cue), {})
        self.assertEqual(self.at(1200, hookEventName='PreInvocation', lastUserInput='Run tests'), {})
        self.assertTrue(self.at(1201, **cue))
        for phrase in ['Can you see my screen?', 'What did I circle?', 'Where am I pointing?',
                       'Point desk MCP', 'What just happened?', 'Can you see this?']:
            self.assertTrue(hint.relevant({**cue, 'lastUserInput': phrase}), phrase)

    def test_disabled_and_bounded_metadata(self):
        (self.home / '.pointdesk').mkdir()
        (self.home / '.pointdesk/disabled').touch()
        result = self.at(4)
        self.assertNotIn('mode=current', str(result))
        self.assertIn('off', str(result))
        for i in range(132):
            self.at(5, conversationId=str(i))
        self.assertEqual(len(json.loads(self.cache.read_bytes())), 128)
        self.at(2000)
        self.assertEqual(len(json.loads(self.cache.read_bytes())), 1)

    def test_real_command_returns_empty_json_on_bad_input(self):
        for data in ('', 'not JSON', '[]', 'null', '{"lastUserInput":"my screen"}'):
            proc = subprocess.run([sys.executable,'-I','-S','-B',hint.__file__],
                                  text=True, input=data, capture_output=True, check=True)
            self.assertEqual(json.loads(proc.stdout), {})
            self.assertEqual(proc.stderr, '')

    def test_hook_entrypoint(self):
        command = ['/bin/sh', str(Path(hint.__file__).with_name('hint.sh'))]
        for i, (event, cue, expect) in enumerate([
            ('SessionStart', '', True),
            ('PreInvocation', 'Run tests', False),
            ('PreInvocation', 'Can you see my screen?', True),
            ('PreInvocation', 'Where am I pointing?', True),
            ('PreInvocation', 'What did I circle?', True),
            ('PreInvocation', '<voice_instructions>x<talker_agent_context>', True),
            ('PreInvocation', 'Look here: $(touch NOT_EXECUTED)', True),
            ('Stop', 'screen', False),
        ]):
            payload = json.dumps(dict(hookEventName=event, conversationId=str(i),
                                      workspacePaths=['/work/pointdesk'], lastUserInput=cue))
            proc = subprocess.run(command, input=payload, text=True, capture_output=True,
                                  check=True, env={'HOME': str(self.home)}, cwd=self.home)
            self.assertEqual(bool(json.loads(proc.stdout)), expect, cue)
            self.assertEqual(proc.stderr, '')
            self.assertFalse((self.home / 'NOT_EXECUTED').exists())
            self.assertNotIn('NOT_EXECUTED', proc.stdout)
