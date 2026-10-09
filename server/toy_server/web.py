"""HTTP API for the web UI.

Unlike the device WebSocket, every request carries a whole turn (a recording or typed text) plus the
conversation so far, and the reply streams back as newline-delimited JSON. The server keeps no
per-user state, so this runs unchanged on serverless hosts such as Vercel.

Response events (one JSON object per line):
  {"type": "transcript", "role": "user" | "assistant", "text": str}
  {"type": "speech_start"} / {"type": "speech_end"}
  {"type": "audio", "rate": 24000, "data": base64 PCM16 mono}
  {"type": "error", "message": str}
  {"type": "done", "history": [{"role", "text"}], "timing": {"stt", "sentence", "audio"}}
"""

import asyncio
import base64
import binascii
import hmac
import json
import logging
import time
from collections import deque
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import audio, lessons
from .audio import INPUT_RATE
from .config import Settings, get_settings
from .engines.pipeline import MAX_UTTERANCE_S, MIN_UTTERANCE_S, PipelineEngine
from .persona import load_persona
from .providers import create_llm, create_stt, create_tts
from .providers.base import Turn

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

MAX_TEXT_CHARS = 1000
# 60 s at a generous 128 kbit/s; Opus speech from the browser is ~24 kbit/s.
MAX_ENCODED_BYTES = 1_000_000
MIN_ENCODED_BYTES = 200


class HistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=4000)


class TurnRequest(BaseModel):
    audio: str | None = Field(default=None, description="base64 audio: raw PCM16 mono, or a compressed file")
    audio_format: Literal["pcm16", "webm", "ogg", "mp4", "wav"] = "pcm16"
    sample_rate: int = Field(default=INPUT_RATE, ge=8000, le=48000, description="only for pcm16")
    text: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)
    history: list[HistoryItem] = Field(default_factory=list, max_length=200)


class QueueSink:
    """Collects engine output as JSON events instead of sending it to a device."""

    output_rate = audio.OUTPUT_RATE

    # Fewer, larger audio events (~120 ms) mean fewer joins for the browser to schedule: no clicks.
    MIN_AUDIO_BYTES = audio.OUTPUT_RATE * 2 * 120 // 1000

    def __init__(self) -> None:
        self.queue: asyncio.Queue[dict | None] = asyncio.Queue()
        self._pending = bytearray()

    async def send_json(self, message: dict) -> None:
        await self.flush_audio()  # keep audio and events in order
        await self.queue.put(message)

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        self._pending.extend(audio.resample(pcm, rate, self.output_rate))
        if len(self._pending) >= self.MIN_AUDIO_BYTES:
            await self.flush_audio()

    async def flush_audio(self) -> None:
        if self._pending:
            data = base64.b64encode(bytes(self._pending)).decode()
            self._pending.clear()
            await self.queue.put({"type": "audio", "rate": self.output_rate, "data": data})

    async def interrupt(self) -> None:
        """Nothing to do: the browser stops playback itself and aborts the request."""


def require_access(
    x_access_code: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> Settings:
    expected = settings.app_access_code
    if expected and not hmac.compare_digest((x_access_code or "").encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="access code required")
    return settings


class DemoLimiter:
    """Sliding-window limits for voice sessions opened without the access code (public demo)."""

    def __init__(self) -> None:
        self.by_ip: dict[str, deque[float]] = {}
        self.all: deque[float] = deque()

    def allow(self, ip: str, per_ip_hour: int, per_day: int, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        while self.all and now - self.all[0] > 86400:
            self.all.popleft()
        hits = self.by_ip.setdefault(ip, deque())
        while hits and now - hits[0] > 3600:
            hits.popleft()
        if len(hits) >= per_ip_hour or len(self.all) >= per_day:
            return False
        hits.append(now)
        self.all.append(now)
        if len(self.by_ip) > 10000:  # forget idle visitors
            self.by_ip = {k: v for k, v in self.by_ip.items() if v}
        return True


demo_limiter = DemoLimiter()


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


def require_live_access(
    request: Request,
    x_access_code: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> Settings:
    """Voice sessions: the access code, or (public demo) a rate-limited session without it."""
    expected = settings.app_access_code
    if not expected or hmac.compare_digest((x_access_code or "").encode(), expected.encode()):
        return settings
    if not settings.public_demo:
        raise HTTPException(status_code=401, detail="access code required")
    if not demo_limiter.allow(client_ip(request), settings.demo_tokens_per_ip_hour, settings.demo_tokens_per_day):
        raise HTTPException(status_code=429, detail="Demo limiti tugadi, birozdan keyin qayta urinib ko'ring.")
    return settings


def build_engine(settings: Settings, sink: QueueSink, history: list[Turn]) -> PipelineEngine:
    engine = PipelineEngine(
        sink,
        load_persona(settings),
        stt=create_stt(settings),
        llm=create_llm(settings),
        tts=create_tts(settings),
        max_history_turns=settings.max_history_turns,
        log_transcripts=settings.log_transcripts,
    )
    engine.history = history[-settings.max_history_turns * 2:]
    return engine


@router.get("/config")
async def web_config(settings: Settings = Depends(get_settings)) -> dict:
    return {
        "toy_name": settings.toy_name,
        "target_language": settings.target_language,
        "native_language": settings.native_language,
        # In the public demo the web app's voice lessons work without the code.
        "access_code_required": bool(settings.app_access_code) and not (settings.public_demo and settings.web_engine == "live"),
        "demo": settings.public_demo,
        "engine": settings.web_engine,
        "songs": lessons.available_songs(),
        "vocals": lessons.available_vocals(),
    }


LIVE_API_VERSION = "v1alpha"  # ephemeral tokens are only accepted on v1alpha


class LiveTokenRequest(BaseModel):
    kind: Literal["unit", "song", "review", "chat"] = Field(default="chat", description="activity type")
    id: str | None = Field(default=None, max_length=64, description="unit id (unit/song) or conversation id (chat)")
    known: list[str] = Field(default_factory=list, max_length=500, description="words the learner has stars for")


def live_session_config(
    settings: Settings, kind: str = "chat", item_id: str | None = None, known: list[str] | None = None
) -> dict:
    """Persona + the activity's plan and screen tools."""
    from .engines.gemini_live import build_live_config

    plan, tools = lessons.session_plan(kind, item_id, known or [], screen=True)
    prompt = load_persona(settings) + ("\n\n" + plan if plan else "")
    return build_live_config(prompt, settings.live_voice, tools=tools, hands_free=True)


def create_live_token(
    settings: Settings, kind: str = "chat", item_id: str | None = None, known: list[str] | None = None
) -> str:
    """A single-use Gemini Live token. The persona, lesson plan, tools, voice and turn-taking settings are
    locked into it, so the browser gets neither the API key nor the ability to change the system prompt."""
    from datetime import datetime, timedelta, timezone

    from google import genai

    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    client = genai.Client(api_key=settings.gemini_api_key, http_options={"api_version": LIVE_API_VERSION})
    now = datetime.now(timezone.utc)
    token = client.auth_tokens.create(config={
        "uses": 1,
        "expire_time": now + timedelta(minutes=30),
        # The browser fetches a token for the likely next lesson ahead of time, so allow a few minutes
        # before the session starts. The token still opens only one session.
        "new_session_expire_time": now + timedelta(minutes=5),
        "live_connect_constraints": {
            "model": settings.live_model,
            "config": live_session_config(settings, kind, item_id, known),
        },
    })
    return token.name


@router.post("/live-token")
async def live_token(
    req: LiveTokenRequest | None = None, settings: Settings = Depends(require_live_access)
) -> dict:
    req = req or LiveTokenRequest()
    if not lessons.is_valid(req.kind, req.id):
        raise HTTPException(status_code=400, detail=f"unknown {req.kind}")
    try:
        token = await asyncio.to_thread(create_live_token, settings, req.kind, req.id, req.known)
    except Exception as exc:
        log.exception("could not create a Gemini Live token")
        raise HTTPException(status_code=502, detail=f"could not start a voice session: {exc}"[:300])
    return {"token": token, "model": settings.live_model, "api_version": LIVE_API_VERSION}


@router.post("/warm")
async def warm(settings: Settings = Depends(require_access)) -> dict:
    """Called when the user starts talking, so provider connections are open before the request."""
    try:
        engine = build_engine(settings, QueueSink(), [])
    except Exception as exc:  # a missing key is reported properly by /api/turn
        log.warning("warm-up failed: %s", exc)
        return {"ok": False}
    providers = (engine.stt, engine.llm, engine.tts)
    await asyncio.gather(*(p.warm() for p in providers if hasattr(p, "warm")), return_exceptions=True)
    return {"ok": True}


@router.post("/turn")
async def turn(req: TurnRequest, settings: Settings = Depends(require_access)) -> StreamingResponse:
    pcm = b""
    encoded = b""
    if req.audio:
        try:
            raw = base64.b64decode(req.audio, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=400, detail="audio must be base64")
        if req.audio_format == "pcm16":
            pcm = audio.resample(raw[: len(raw) - len(raw) % 2], req.sample_rate, audio.INPUT_RATE)
            seconds = audio.duration_s(pcm, audio.INPUT_RATE)
            if seconds > MAX_UTTERANCE_S:
                raise HTTPException(status_code=413, detail=f"recording longer than {MAX_UTTERANCE_S:.0f} s")
            if seconds < MIN_UTTERANCE_S:
                raise HTTPException(status_code=400, detail="recording too short")
        else:
            # Compressed: the duration isn't known without decoding, so cap the size instead.
            if len(raw) > MAX_ENCODED_BYTES:
                raise HTTPException(status_code=413, detail="recording too large")
            if len(raw) < MIN_ENCODED_BYTES:
                raise HTTPException(status_code=400, detail="recording too short")
            encoded = raw
    elif not (req.text and req.text.strip()):
        raise HTTPException(status_code=400, detail="send audio or text")

    sink = QueueSink()
    try:
        engine = build_engine(settings, sink, [Turn(h.role, h.text) for h in req.history])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)[:200])

    async def run() -> None:
        try:
            if pcm:
                await engine.respond(pcm)
            elif encoded:
                await engine.respond_file(encoded, req.audio_format)
            else:
                await engine.respond_text(req.text or "")
            await sink.send_json({
                "type": "done",
                "history": [{"role": t.role, "text": t.text} for t in engine.history],
                "timing": {k: round(v, 3) for k, v in engine.timing.items()},
            })
        finally:
            await sink.flush_audio()
            await sink.queue.put(None)

    async def events():
        task = asyncio.create_task(run())
        try:
            while (event := await sink.queue.get()) is not None:
                yield json.dumps(event, ensure_ascii=False) + "\n"
        finally:
            task.cancel()  # the browser aborted (user interrupted) or the turn finished

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
