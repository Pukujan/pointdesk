"""Run the installed MLX dependencies against synthetic audio, screens and a simulated desktop."""
import base64
import io
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_spoken import voice
from live_video import draw
if os.environ.get("POINTDESK_TEST_BUILD"):
    sys.path.insert(0, str(Path(os.environ["POINTDESK_TEST_BUILD"]) / "pointdesk.pyz"))

from live import Live, Desktop, Omni


def test():
    start = monotonic()
    events, actions = [], []
    def send(event, **kwargs):
        if event != "sampled":
            print(round(monotonic()-start,2), event, kwargs.get("text", ""), len(kwargs.get("audio","")), flush=True)
        events.append((event, kwargs))
    def invoke(request):
        if request["op"] == "capture":
            return frame
        if request["op"] == "act":
            actions.append(request)
            return {"ok":True}
        raise AssertionError("Unexpected action")
    def sample(state):
        buffer = io.BytesIO()
        draw("alert", ("Saved", "Offline"), state, 0).save(buffer, format="JPEG", quality=88)
        frame["data"] = base64.b64encode(buffer.getvalue()).decode()
        worker.handle(dict(op="sample"))
    with TemporaryDirectory() as directory:
        desk = Desktop(root=directory, workspace=True, invoke=invoke)
        frame = dict(app="org.example.fixture", display="fixture", target="sample", width=512, height=288,
                     x=54, y=127, mime="image/jpeg")
        mic = base64.b64encode(voice("Scroll down a little.")).decode()
        question = base64.b64encode(voice("Which message appeared first? Saved or offline?")).decode()
        worker = Live(desk, Omni(), send, now=lambda: 1)
        sample(None)
        worker.handle(dict(op="turn", audio=mic, voice="us-f"))
        assert len(actions)==1 and actions[0]["lines"]==2
        assert any(e=="speech" and base64.b64decode(d["audio"]).startswith(b"RIFF") for e,d in events)
        events.clear()
        for state in (None,None,0,0,1,1,None,None):
            sample(state)
        worker.handle(dict(op="turn", audio=question))
        assert any(e=="status" and d["text"]=="Reviewing" for e,d in events)
        assert any(e=="reply" and d["text"].lower().strip(" .") == "saved" for e,d in events)
        assert len(actions)==1
        worker.handle(dict(op="clear"))
        assert not worker.history and not worker.frames
    print("Passed synthetic ASR, action dispatch, voice synthesis, video question and reset.")


if __name__ == "__main__":
    test()
