"""Deepgram Aura text-to-speech over REST. Audio streams back as raw PCM16 while it is generated."""

from typing import AsyncIterator

import httpx

from .openai_compat import LIMITS, warm_connection

SPEAK_URL = "https://api.deepgram.com/v1/speak"


class DeepgramTTS:
    sample_rate = 24000

    def __init__(self, api_key: str | None, model: str) -> None:
        if not api_key:
            raise RuntimeError("DEEPGRAM_API_KEY is not set. Add it as an environment variable or in .env")
        self.params = {
            "model": model,
            "encoding": "linear16",
            "sample_rate": str(self.sample_rate),
            "container": "none",  # headerless PCM, ready to send to the device
        }
        self._client = httpx.AsyncClient(
            headers={"Authorization": f"Token {api_key}"},
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=LIMITS,
        )

    async def warm(self) -> None:
        await warm_connection(self._client, SPEAK_URL)

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        async with self._client.stream("POST", SPEAK_URL, params=self.params, json={"text": text}) as resp:
            if resp.status_code >= 400:
                detail = (await resp.aread()).decode(errors="replace")[:300]
                raise RuntimeError(f"Deepgram TTS failed ({resp.status_code}): {detail}")
            carry = b""  # keep PCM16 samples whole across network chunks
            async for chunk in resp.aiter_bytes():
                data = carry + chunk
                cut = len(data) - len(data) % 2
                carry = data[cut:]
                if cut:
                    yield data[:cut]
