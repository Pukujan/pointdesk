"""Compare native audio + video to ASR then video using the same synthetic spoken questions."""
import functools
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import time
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_video import cases, Omni, MODEL, REVISION, SYSTEM


@functools.lru_cache(maxsize=32)
def voice(prompt):
    with tempfile.TemporaryDirectory() as folder:
        aiff = Path(folder) / "question.aiff"
        wav = aiff.with_suffix(".wav")
        subprocess.run(["say", "-v", "Samantha", "-r", "215", "-o", aiff, prompt], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", aiff, wav], check=True)
        with wave.open(str(wav), "rb") as f:
            assert f.getframerate() == 16000 and f.getnchannels() == 1 and f.getsampwidth() == 2
            return f.readframes(f.getnframes())


def run():
    import numpy as np
    import mlx.core as mx
    trials = [(mode, c) for c in cases() if c[1] in (0, 2) for mode in ("audio+video", "asr+video")]
    random.Random(411).shuffle(trials)
    for _, (_, _, prompt, _, _) in trials:
        voice(prompt)
    print(json.dumps(dict(model=MODEL, revision=REVISION, system=SYSTEM,
                          voice="Samantha", rate=215, fps=2, frames=8)), flush=True)
    model = Omni()
    for mode, (kind, variant, prompt, clip, goal) in trials:
        pcm = voice(prompt)
        start = time.monotonic()
        transcription = ""
        if mode == "asr+video":
            transcription = model.hear(pcm)
            raw = model.infer(SYSTEM, transcription, video=clip, limit=14)
        else:
            samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)/32768
            raw = model.infer(SYSTEM, video=clip, audio=samples, limit=14)
        guess = re.sub(r"""[\s.,!?'"`]+""", "", raw).casefold()
        print(json.dumps(dict(mode=mode, kind=kind, variant=variant, prompt=prompt, goal=goal,
                              transcript=transcription, hit=guess==goal.casefold(), response=raw,
                              speech_seconds=round(len(pcm)/32000, 2), seconds=round(time.monotonic()-start,3),
                              peak_mlx_gb=round(mx.get_peak_memory()/1e9,3))), flush=True)


if __name__ == "__main__":
    run()
