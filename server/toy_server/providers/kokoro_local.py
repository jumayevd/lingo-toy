"""Local text-to-speech with Kokoro-82M (free, Apache 2.0). English and a few other languages; no Uzbek.

Install server/requirements-local.txt. Voices: https://huggingface.co/hexgrad/Kokoro-82M
"""

import asyncio
from typing import AsyncIterator

import numpy as np

from ..audio import float_to_pcm16


class KokoroTTS:
    sample_rate = 24000

    def __init__(self, voice: str = "af_heart", lang_code: str = "a", speed: float = 0.95) -> None:
        from kokoro import KPipeline

        self.pipeline = KPipeline(lang_code=lang_code)
        self.voice = voice
        self.speed = speed

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        chunks = await asyncio.to_thread(self._run, text)
        for chunk in chunks:
            yield chunk

    def _run(self, text: str) -> list[bytes]:
        out = []
        for _graphemes, _phonemes, samples in self.pipeline(text, voice=self.voice, speed=self.speed):
            if samples is not None:
                out.append(float_to_pcm16(np.asarray(samples, dtype=np.float32)))
        return out
