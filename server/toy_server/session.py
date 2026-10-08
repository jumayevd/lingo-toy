import asyncio
import logging
import time
import uuid

from fastapi import WebSocket

from . import audio, protocol

log = logging.getLogger(__name__)

# How far ahead of real time we let audio run. The device only needs a small buffer,
# and staying close to real time means an interruption stops the toy almost instantly.
PLAYBACK_LEAD_S = 0.8


class DeviceSession:
    """Owns the WebSocket to one device and serialises everything sent to it.

    Engines call send_json / send_audio from any task; a single sender task writes to the
    socket in order and paces audio so a device with a small buffer never overflows.
    """

    def __init__(self, ws: WebSocket, device_id: str, input_rate: int, output_rate: int) -> None:
        self.ws = ws
        self.device_id = device_id
        self.session_id = uuid.uuid4().hex[:12]
        self.input_rate = input_rate
        self.output_rate = output_rate
        self._queue: asyncio.Queue[tuple[str, object]] = asyncio.Queue()
        self._sender: asyncio.Task | None = None
        self._clock_start = 0.0
        self._audio_sent_s = 0.0

    def start(self) -> None:
        self._sender = asyncio.create_task(self._send_loop())

    async def close(self) -> None:
        if self._sender:
            self._sender.cancel()
            try:
                await self._sender
            except (asyncio.CancelledError, Exception):
                pass

    # --- OutputSink -------------------------------------------------------------------

    async def send_json(self, message: dict) -> None:
        await self._queue.put(("json", message))

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        pcm = audio.resample(pcm, rate, self.output_rate)
        for frame in audio.chunks(pcm, self.output_rate):
            await self._queue.put(("audio", frame))

    async def interrupt(self) -> None:
        dropped = 0
        while not self._queue.empty():
            kind, _ = self._queue.get_nowait()
            dropped += kind == "audio"
        self._audio_sent_s = 0.0
        await self._queue.put(("json", {"type": protocol.INTERRUPTED}))
        if dropped:
            log.debug("[%s] interrupted, dropped %d queued frames", self.session_id, dropped)

    # --- sender -----------------------------------------------------------------------

    async def _send_loop(self) -> None:
        while True:
            kind, payload = await self._queue.get()
            if kind == "json":
                await self.ws.send_json(payload)
            else:
                frame: bytes = payload  # type: ignore[assignment]
                now = time.monotonic()
                ahead = self._audio_sent_s - (now - self._clock_start)
                if ahead < 0:
                    # The device has played everything it had; restart the playback clock.
                    self._clock_start, self._audio_sent_s = now, 0.0
                elif ahead > PLAYBACK_LEAD_S:
                    await asyncio.sleep(ahead - PLAYBACK_LEAD_S)
                await self.ws.send_bytes(frame)
                self._audio_sent_s += audio.duration_s(frame, self.output_rate)
