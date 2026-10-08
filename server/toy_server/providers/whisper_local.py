"""Local speech-to-text with faster-whisper (free, MIT). Install server/requirements-local.txt."""

import asyncio

import numpy as np


class WhisperSTT:
    def __init__(self, model: str, device: str = "auto") -> None:
        import ctranslate2
        from faster_whisper import WhisperModel

        if device == "auto":
            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        # int8 on CPU is several times faster than the float32 fallback with near-identical accuracy.
        compute_type = "int8" if device == "cpu" else "float16"
        self.model = WhisperModel(model, device=device, compute_type=compute_type)

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        if rate != 16000:
            from ..audio import resample

            pcm = resample(pcm, rate, 16000)
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        return await asyncio.to_thread(self._run, samples)

    def _run(self, samples: np.ndarray) -> str:
        segments, _info = self.model.transcribe(samples, beam_size=5, vad_filter=True)
        return " ".join(seg.text.strip() for seg in segments).strip()
