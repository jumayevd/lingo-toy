"""Providers for any OpenAI-compatible API (Groq, and others such as Cerebras, OpenRouter or a local vLLM).

Plain HTTP via httpx, so no vendor SDK is needed.
"""

import json
from typing import AsyncIterator

import httpx

from ..audio import AUDIO_MIME, pcm16_to_wav
from .base import Turn

GROQ_BASE_URL = "https://api.groq.com/openai/v1"

# Keep idle connections for a while: a fresh TLS handshake to a distant API costs ~0.3 s per stage.
LIMITS = httpx.Limits(keepalive_expiry=300)


def _require(key: str | None, env_name: str) -> str:
    if not key:
        raise RuntimeError(f"{env_name} is not set. Add it as an environment variable or in .env")
    return key


async def warm_connection(client: httpx.AsyncClient, url: str) -> None:
    """Open (or keep alive) a connection to the API host so the real request doesn't pay for the handshake."""
    try:
        await client.head(url)
    except httpx.HTTPError:
        pass


class OpenAICompatSTT:
    def __init__(self, base_url: str, api_key: str, model: str, prompt: str = "") -> None:
        self.url = f"{base_url.rstrip('/')}/audio/transcriptions"
        self.model = model
        self.prompt = prompt
        self._client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=LIMITS,
        )

    async def warm(self) -> None:
        await warm_connection(self._client, self.url)

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        return await self.transcribe_file(pcm16_to_wav(pcm, rate), "wav")

    async def transcribe_file(self, data: bytes, fmt: str) -> str:
        """Transcribe an encoded file (wav, webm, ogg, mp4...) as-is: compressed uploads stay small."""
        form = {"model": self.model, "response_format": "json", "temperature": "0"}
        if self.prompt:
            form["prompt"] = self.prompt  # vocabulary/style hint, not an instruction
        files = {"file": (f"speech.{fmt}", data, AUDIO_MIME.get(fmt, "application/octet-stream"))}
        resp = await self._client.post(self.url, data=form, files=files)
        resp.raise_for_status()
        return resp.json().get("text", "").strip()


class OpenAICompatLLM:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.7,
        extra_body: dict | None = None,
    ) -> None:
        self.url = f"{base_url.rstrip('/')}/chat/completions"
        self.model = model
        self.temperature = temperature
        self.extra_body = extra_body or {}
        self._client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(60.0, connect=5.0),
            limits=LIMITS,
        )

    async def warm(self) -> None:
        await warm_connection(self._client, self.url)

    async def stream(self, system: str, history: list[Turn]) -> AsyncIterator[str]:
        messages = [{"role": "system", "content": system}]
        messages += [{"role": t.role, "content": t.text} for t in history]
        body = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "temperature": self.temperature,
            **self.extra_body,
        }
        async with self._client.stream("POST", self.url, json=body) as resp:
            if resp.status_code >= 400:
                detail = (await resp.aread()).decode(errors="replace")[:300]
                raise RuntimeError(f"LLM request failed ({resp.status_code}): {detail}")
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                choices = json.loads(payload).get("choices") or []
                if choices and (text := (choices[0].get("delta") or {}).get("content")):
                    yield text


def groq_stt(api_key: str | None, model: str, prompt: str = "") -> OpenAICompatSTT:
    return OpenAICompatSTT(GROQ_BASE_URL, _require(api_key, "GROQ_API_KEY"), model, prompt)


def groq_llm(api_key: str | None, model: str) -> OpenAICompatLLM:
    extra: dict = {}
    if model.startswith("openai/gpt-oss"):
        # gpt-oss reasons before answering; keep it short and hidden so the first words arrive fast.
        extra = {"reasoning_effort": "low", "include_reasoning": False}
    return OpenAICompatLLM(GROQ_BASE_URL, _require(api_key, "GROQ_API_KEY"), model, extra_body=extra)
