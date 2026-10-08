"""Gemini providers (Interactions API). `store=False` everywhere: nothing is kept server-side at Google
beyond what their terms require, and conversation state lives in our own session.
"""

import base64
from typing import AsyncIterator

from google import genai

from ..audio import pcm16_to_wav
from .base import Turn

STT_PROMPT = (
    "Transcribe exactly what the speaker says in this audio. The speaker is a language learner and may "
    "speak {target}, {native}, or mix both, with mistakes. Write each word in the language it was spoken, "
    "keep the learner's mistakes, and do not translate or correct anything. Output only the transcript. "
    "If there is no intelligible speech, output nothing."
)


def _client(api_key: str | None) -> genai.Client:
    # With api_key=None the SDK reads GEMINI_API_KEY / GOOGLE_API_KEY from the environment.
    return genai.Client(api_key=api_key) if api_key else genai.Client()


def _text_deltas(event) -> str | None:
    if event.event_type == "step.delta" and getattr(event.delta, "type", None) == "text":
        return event.delta.text
    return None


class GeminiSTT:
    def __init__(self, model: str, api_key: str | None, target_language: str, native_language: str) -> None:
        self.client = _client(api_key)
        self.model = model
        self.prompt = STT_PROMPT.format(target=target_language, native=native_language)

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        wav = pcm16_to_wav(pcm, rate)
        interaction = await self.client.aio.interactions.create(
            model=self.model,
            store=False,
            input=[
                {"type": "text", "text": self.prompt},
                {"type": "audio", "data": base64.b64encode(wav).decode(), "mime_type": "audio/wav"},
            ],
            generation_config={"thinking_level": "low", "temperature": 0.0},
        )
        return (interaction.output_text or "").strip()


class GeminiLLM:
    def __init__(self, model: str, api_key: str | None, temperature: float = 0.7) -> None:
        self.client = _client(api_key)
        self.model = model
        self.temperature = temperature

    async def stream(self, system: str, history: list[Turn]) -> AsyncIterator[str]:
        steps = [
            {
                "type": "user_input" if t.role == "user" else "model_output",
                "content": [{"type": "text", "text": t.text}],
            }
            for t in history
        ]
        stream = await self.client.aio.interactions.create(
            model=self.model,
            store=False,
            stream=True,
            system_instruction=system,
            input=steps,
            # Low thinking keeps time-to-first-word low ("minimal" is rejected by gemini-3.8-flash).
            generation_config={"thinking_level": "low", "temperature": self.temperature},
        )
        async for event in stream:
            if text := _text_deltas(event):
                yield text


class GeminiTTS:
    sample_rate = 24000

    def __init__(self, model: str, api_key: str | None, voice: str, style: str) -> None:
        self.client = _client(api_key)
        self.model = model
        self.voice = voice
        self.style = style

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        stream = await self.client.aio.interactions.create(
            model=self.model,
            store=False,
            stream=True,
            input=[{
                "type": "user_input",
                "content": [{
                    "type": "text",
                    "text": text,
                    "annotations": [{"type": "speech_metadata", "style": self.style}],
                }],
            }],
            response_format={"type": "audio", "mime_type": "audio/l16", "sample_rate": self.sample_rate},
            generation_config={"speech_config": [{"voice": self.voice}]},
        )
        carry = b""  # keep PCM16 frames whole if a chunk ends mid-sample
        async for event in stream:
            if event.event_type == "step.delta" and getattr(event.delta, "type", None) == "audio":
                data = base64.b64decode(event.delta.data or "")
                if data[:4] == b"RIFF":  # defensive: some responses may still carry a WAV header
                    idx = data.find(b"data")
                    data = data[idx + 8:] if idx >= 0 else b""
                data = carry + data
                cut = len(data) - len(data) % 2
                carry = data[cut:]
                if cut:
                    yield data[:cut]
