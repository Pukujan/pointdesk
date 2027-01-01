"""Local MLX inference. Imported only by the optional Apple Silicon Live process."""
import io
import os
from pathlib import Path
import re
import wave

MODEL = "LiquidAI/LFM3-Omni-2B-MLX-4bit"
REVISION = "4c62e4b7007ea0c7d7c12d27d11a84f739b5eab6"
VOICES = {
    "us-f": "American English using a female voice",
    "us-m": "American English using a male voice",
    "uk-f": "British English using a female voice",
    "uk-m": "British English using a male voice",
}


def plain(text):
    return re.sub(r"<think>.*?</think>|<\|.*?\|>", "", text, flags=re.S).strip().replace("**", "")


def as_wave(samples, rate):
    import numpy as np
    target = io.BytesIO()
    with wave.open(target, "wb") as file:
        file.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        file.writeframes((np.clip(samples, -1., 1.) * 32767).astype("<i2").tobytes())
    return target.getvalue()


class Omni:
    def __init__(self, path=None):
        path = Path(path or Path.home() / ".pointdesk/live/model")
        if not (path / "model.safetensors").is_file():
            raise FileNotFoundError("Install the local Live model first.")
        os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")
        import mlx.core as mx
        from mlx_vlm import load
        mx.set_cache_limit(256 * 1024 * 1024)
        self.model, self.processor = load(str(path), trust_remote_code=False)

    def infer(self, system, prompt="", images=(), audio=None, tools=None, limit=96, video=None):
        from mlx_vlm import generate
        content = [{"type": "image"} for _ in images]
        if video is not None:
            content.append({"type": "video"})
        if audio is not None:
            content.append({"type": "audio"})
        if prompt:
            content.append({"type": "text", "text": prompt})
        chat = self.processor.tokenizer.apply_chat_template(
            [{"role": "system", "content": system}, {"role": "user", "content": content}],
            tools=tools, add_generation_prompt=True, tokenize=False, enable_thinking=False)
        result = generate(self.model, self.processor, chat, temperature=0, verbose=False,
                          image=list(images) or None, audio=[audio] if audio is not None else None,
                          max_tokens=limit, **({"video": [video], "fps": 2.0} if video is not None else {}))
        # Preserve literal text (including Markdown) inside typed tool arguments.
        return result.text.strip() if tools and "<tool_call>" in result.text else plain(result.text)

    def hear(self, pcm):
        import numpy as np
        waveform = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        return self.infer("Perform ASR in English.", audio=waveform, limit=200)

    def speak(self, text, voice):
        from mlx_vlm import apply_chat_template, generate_audio
        import numpy as np
        chat = apply_chat_template(self.processor, self.model.config, [
            {"role": "system", "content": "Perform TTS in " + VOICES[voice] + "."},
            {"role": "user", "content": text}], enable_thinking=False, use_tts_template=True)
        result = generate_audio(self.model, self.processor, chat, verbose=False, temperature=0,
                                max_tokens=min(360, len(text) * 2 + 44))
        waveform = np.asarray(result.audio, dtype=np.float32).reshape(-1)
        if not waveform.size or not np.isfinite(waveform).all():
            raise ValueError("The local model returned no usable speech.")
        return as_wave(waveform, result.sample_rate)
