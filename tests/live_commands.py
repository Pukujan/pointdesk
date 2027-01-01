"""Offline voice to first proposed action time. Does not invoke the native helper."""
import base64
import json
from pathlib import Path
from statistics import median
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_spoken import voice
from live_video import Omni
from live_actions import TOOLS, tool_calls
from live import Live
from unittest.mock import Mock

COMMANDS = (
    ("Scroll down a little.", {"action":"scroll","lines":2}),
    ("Scroll up.", {"action":"scroll","lines":-6}),
    ("Click here.", {"action":"click"}),
    ("Click Save.", {"action":"click","label":"save"}),
    ("Press Enter.", {"action":"key","key":"enter"}),
    ("Press tab.", {"action":"key","key":"tab"}),
    ("Open Brave.", {"action":"app","name":"brave"}),
    ("Search Brave for iPhone 15.", {"action":"search","app":"com.brave.Browser","text":"iphone 15"}),
)


def main():
    audio = [base64.b64encode(voice(s)).decode() for s,_ in COMMANDS]
    model = Omni()
    local = Live(Mock(), model, Mock())
    # Simulate speech boundary notifications. 180 ms into the pause we
    # transcribe. We only dispatch a final identical request after 700 ms.
    model.hear(voice("Hello."))
    rows = []
    for i in range(2):
        for (request, goal), pcm in zip(COMMANDS, audio):
            start = time.monotonic()
            local.handle(dict(op="preview", audio=pcm))
            preview = time.monotonic()-start
            time.sleep(max(0, .52-preview))
            text = local.transcribe(dict(audio=pcm))
            local.preview = None
            result = tool_calls(model.infer("You are PointDesk. Use functions for requested Mac actions.",
                                            text, tools=TOOLS, limit=1024))
            total = .18+time.monotonic()-start
            hit = json.dumps(result,sort_keys=True).casefold() == json.dumps([goal],sort_keys=True).casefold()
            rows.append(dict(request=request, text=text, planned=result, correct=hit,
                             asr_ms=round(preview*1000), with_pause_ms=round(total*1000)))
            print(json.dumps(rows[-1]), flush=True)
    print(json.dumps(dict(correct=sum(r["correct"] for r in rows), total=len(rows),
                          median_asr_ms=median(r["asr_ms"] for r in rows),
                          median_with_pause_ms=median(r["with_pause_ms"] for r in rows))))


if __name__ == "__main__":
    main()
