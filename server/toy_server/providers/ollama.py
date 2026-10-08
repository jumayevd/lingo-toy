"""Local LLM through Ollama (free, runs on your own machine). `ollama pull qwen3:8b` first."""

import json
from typing import AsyncIterator

import httpx

from .base import Turn


class OllamaLLM:
    def __init__(self, url: str, model: str, temperature: float = 0.7) -> None:
        self.url = url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0))

    async def stream(self, system: str, history: list[Turn]) -> AsyncIterator[str]:
        messages = [{"role": "system", "content": system}]
        messages += [{"role": t.role, "content": t.text} for t in history]
        body = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "think": False,  # no hidden reasoning: first words arrive sooner
            "options": {"temperature": self.temperature},
        }
        async with self._client.stream("POST", f"{self.url}/api/chat", json=body) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                if text := chunk.get("message", {}).get("content"):
                    yield text
                if chunk.get("done"):
                    break
