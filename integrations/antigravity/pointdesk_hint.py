"""Opt-in Antigravity session reminder. This program never invokes an MCP tool.

Antigravity sends JSON over stdin. Only a constant instruction is returned.
Local registration and cached tool names are evidence of setup, not access.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

COOLDOWN = 15 * 60
HINT = (
    "In voice, hand screen requests to the coding conversation before answering. "
    "As the coding agent, use PointDesk before claiming you can't see the screen. "
    "Only for an explicit current-screen or pointing request, use mcp_pointdesk_screen_snapshot "
    "with mode=current once (entire display under the pointer). For capability only, use "
    "mode=status without pixels. For a past mark or motion in an existing recording use "
    "mcp_pointdesk_screen_replay with mode=mark or motion. Never poll. Respect denials and "
    "stop requests. Report the actual result. This reminder is not a request to capture."
)
CUE = re.compile(
    r"\b(?:point[ -]?desk|screen[_ ](?:snapshot|replay)|(?:my|your|this|the) screen|"
    r"look (?:at (?:this|it)|here)|(?:can|could) you see (?:this|it)|"
    r"pointing|scribble(?:d|s)?|circle(?:d|s)?|drew|just happened)\b", re.I
)


def relevant(event):
    if not isinstance(event, dict):
        return False
    # Do not amplify reminders in agents spawned from the main conversation.
    cid = event.get("conversationId")
    if event.get("rootConversationId") not in (None, "", cid):
        return False
    kind = event.get("hookEventName")
    if kind == "SessionStart":
        return True
    if kind != "PreInvocation":
        return False
    prompt = event.get("lastUserInput")
    if not isinstance(prompt, str):
        return False
    # The voice wrapper can contain older utterances or a previous refusal.
    # Its presence is a routing hint, never consent to view a screen.
    if "<voice_instructions>" in prompt and "<talker_agent_context>" in prompt:
        return True
    return bool(CUE.search(prompt))


def message(home):
    folder = home / ".gemini" / "antigravity" / "mcp" / "pointdesk"
    if (home / ".pointdesk" / "disabled").exists():
        return "PointDesk access was off at last check. Respect it and do not re-enable it."
    if (folder / "screen_snapshot.json").is_file():
        return "PointDesk is listed in Antigravity. " + HINT
    return "If deferred, discover pointdesk and screen_snapshot in MCP. " + HINT


def due(home, conversation, now):
    """Retain only bounded, short-lived deduplication times. Never log the input."""
    import fcntl  # local macOS hook
    folder = home / ".pointdesk" / "antigravity-reminders"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = hashlib.sha256(conversation.encode("utf-8")).hexdigest()[:24]
    path = folder / "recent.json"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as f:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            previous = json.loads(f.read(16384))
        except ValueError:
            previous = {}
        if not isinstance(previous, dict):
            previous = {}
        recent = {k: t for k, t in previous.items()
                  if re.fullmatch("[0-9a-f]{24}", k) and type(t) is int and 0 <= now - t < COOLDOWN}
        if key in recent:
            return False
        recent[key] = int(now)
        f.seek(0)
        json.dump(dict(list(recent.items())[-128:]), f, separators=(",", ":"))
        f.truncate()
        return True


def reminder(event, home, now):
    if not relevant(event):
        return {}
    conversation = event.get("conversationId")
    if not isinstance(conversation, str) or not conversation or len(conversation) > 128:
        return {}
    if not due(home, conversation, now):
        return {}
    text = message(home)
    return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}


def main():
    answer = {}
    try:
        data = sys.stdin.buffer.read(1048577)
        if len(data) <= 1048576:
            answer = reminder(json.loads(data), Path.home(), int(time.time()))
    except (OSError, ValueError, TypeError, AttributeError, ImportError, RecursionError):
        # Hooks may be unavailable. Do not interrupt an unrelated conversation.
        pass
    print(json.dumps(answer))


if __name__ == "__main__":
    main()
