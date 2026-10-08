from dataclasses import dataclass
from typing import AsyncIterator, Literal, Protocol


@dataclass
class Turn:
    role: Literal["user", "assistant"]
    text: str


class STT(Protocol):
    async def transcribe(self, pcm: bytes, rate: int) -> str:
        """Return what was said in a complete utterance (PCM16 mono)."""
        ...


class LLM(Protocol):
    def stream(self, system: str, history: list[Turn]) -> AsyncIterator[str]:
        """Stream the assistant's reply to the last user turn in `history` as text deltas."""
        ...


class TTS(Protocol):
    sample_rate: int

    def stream(self, text: str) -> AsyncIterator[bytes]:
        """Stream PCM16 mono audio at `sample_rate` for one sentence."""
        ...
