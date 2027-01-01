# PointDesk reminders for Antigravity on macOS

When a user asks “Can you see my screen?”, the coding agent needs to check PointDesk before answering. Gemini Live can also answer directly without sending the request to the coding agent. In that case this integration cannot intercept the spoken reply. Google describes that split in [How voice mode works](https://antigravity.google/docs/voice-mode/#how-voice-mode-works).

The optional [Antigravity hooks](https://antigravity.google/docs/hooks/) below run when a conversation starts and before a model invocation. They insert a short system reminder on session start or a matching voice or screen request. Each conversation gets at most one reminder in 15 minutes. The program has no timer and never calls PointDesk, takes screenshots, starts recording, or sends prompts anywhere. It checks for the tool listing and the local off switch. A cached tool listing cannot prove access.

The hook receives the normal Antigravity event on standard input. Matching runs locally. A private cache at `~/.pointdesk/antigravity-reminders/recent.json` holds up to 128 shortened hashes of conversation IDs and reminder timestamps. Expired entries are pruned on the next write. No prompt, transcript, file name, screenshot, app name, or voice sample is kept by this script.

This example assumes `hint.sh` and `pointdesk_hint.py` are together under `~/.pointdesk/antigravity-hint/`. Merge just the named entry into `~/.gemini/config/hooks.json` for global use. Keep other hook definitions intact.

```json
{
  "pointdesk-screen-reminder": {
    "SessionStart": [
      {"type": "command", "command": "/bin/sh \"$HOME/.pointdesk/antigravity-hint/hint.sh\"", "timeout": 2}
    ],
    "PreInvocation": [
      {"type": "command", "command": "/bin/sh \"$HOME/.pointdesk/antigravity-hint/hint.sh\"", "timeout": 2}
    ]
  }
}
```

Set `"enabled": false` on that entry to disable the reminder. Run `python3 -B -m unittest discover -s tests -p test_antigravity_hint.py` from the project root for isolated checks. These tests do not start a voice call.
