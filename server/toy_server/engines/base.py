from abc import ABC, abstractmethod
from typing import Protocol


class OutputSink(Protocol):
    """Where an engine sends what the toy should say. Implemented by DeviceSession."""

    output_rate: int  # rate the engine produces audio at is converted to this by the sink

    async def send_json(self, message: dict) -> None: ...
    async def send_audio(self, pcm: bytes, rate: int) -> None: ...
    async def interrupt(self) -> None:
        """Drop any audio queued for the device and tell it to stop playing."""
        ...


class VoiceEngine(ABC):
    """One conversation with one device. Audio in is PCM16 mono at 16 kHz."""

    name: str

    def __init__(self, sink: OutputSink) -> None:
        self.sink = sink

    async def start(self) -> None:
        """Open connections / warm up. Called once before the first turn."""

    @abstractmethod
    async def begin_turn(self) -> None:
        """Push-to-talk pressed. Interrupt the toy if it is speaking."""

    @abstractmethod
    async def push_audio(self, pcm: bytes) -> None:
        """Microphone audio for the current turn."""

    @abstractmethod
    async def end_turn(self) -> None:
        """Push-to-talk released. Produce a response."""

    async def close(self) -> None:
        """Release resources. Must be safe to call more than once."""
