"""Gemini Live native-audio engine (speech-to-speech).

Push-to-talk drives turn-taking: automatic voice activity detection is disabled and the
button press/release are sent as activity_start / activity_end, which is more reliable than
silence detection in a noisy room. The connection is re-established transparently with
session resumption when Google asks us to reconnect (go_away) or the socket drops.
"""

import asyncio
import logging
from typing import TYPE_CHECKING

from google import genai
from google.genai import types

from .. import audio, protocol
from ..config import Settings
from .base import OutputSink, VoiceEngine

if TYPE_CHECKING:
    from ..toy_lessons import ToyLessons

log = logging.getLogger(__name__)

CONNECT_TIMEOUT_S = 15
LIVE_INPUT_MIME = f"audio/pcm;rate={audio.INPUT_RATE}"
# The persona treats this exact message as "greet the learner and begin the lesson".
START_SIGNAL = "[start]"


PUSH_TO_TALK = {"automatic_activity_detection": {"disabled": True}}
# Hands-free (web app): Gemini detects when the learner starts and stops talking. Low start
# sensitivity ignores background noise and echo; a longer silence lets learners pause to think.
HANDS_FREE = {
    "automatic_activity_detection": {
        "disabled": False,
        "start_of_speech_sensitivity": "START_SENSITIVITY_LOW",
        "end_of_speech_sensitivity": "END_SENSITIVITY_LOW",
        "prefix_padding_ms": 200,
        "silence_duration_ms": 800,
    }
}


def build_live_config(
    system_prompt: str,
    voice: str,
    resume_handle: str | None = None,
    tools: list[dict] | None = None,
    hands_free: bool = False,
) -> dict:
    """Live session settings. Shared by this engine and the web UI's ephemeral tokens, where they are
    locked into the token so the browser can't change the persona or the tools."""
    config = {
        "response_modalities": ["AUDIO"],
        "system_instruction": system_prompt,
        "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": voice}}},
        # The toy uses its button (push-to-talk); the web app listens hands-free.
        "realtime_input_config": HANDS_FREE if hands_free else PUSH_TO_TALK,
        "input_audio_transcription": {},
        "output_audio_transcription": {},
        # Lets a conversation run past the per-session context limit.
        "context_window_compression": {"sliding_window": {}},
        "session_resumption": {"handle": resume_handle} if resume_handle else {},
    }
    if tools:
        config["tools"] = tools
    return config


class GeminiLiveEngine(VoiceEngine):
    name = "live"

    def __init__(
        self,
        sink: OutputSink,
        system_prompt: str,
        settings: Settings,
        lessons: "ToyLessons | None" = None,
        autostart: bool = False,
    ) -> None:
        super().__init__(sink)
        key = settings.gemini_api_key
        self.client = genai.Client(api_key=key) if key else genai.Client()
        self.model = settings.live_model
        self.voice = settings.live_voice
        self.system_prompt = system_prompt
        self.log_transcripts = settings.log_transcripts
        self.lessons = lessons

        self._session = None
        self._connected = asyncio.Event()
        self._start_error: Exception | None = None
        self._runner: asyncio.Task | None = None
        self._closing = False
        self._resume_handle: str | None = None
        self._restarting = False  # switching units: reconnect with the new lesson plan
        self._start_pending = autostart  # greet and begin the lesson as soon as the session opens
        self._song_stop: asyncio.Event | None = None
        self._tool_tasks: set[asyncio.Task] = set()

        self._listening = False
        self._speaking = False
        self._user_text: list[str] = []
        self._model_text: list[str] = []

    # --- lifecycle --------------------------------------------------------------------

    async def start(self) -> None:
        self._runner = asyncio.create_task(self._run())
        await asyncio.wait_for(self._connected.wait(), CONNECT_TIMEOUT_S)
        if self._start_error:
            raise self._start_error

    async def close(self) -> None:
        self._closing = True
        if self._song_stop:
            self._song_stop.set()
        for task in list(self._tool_tasks):
            task.cancel()
        if self._runner:
            self._runner.cancel()
            try:
                await self._runner
            except (asyncio.CancelledError, Exception):
                pass

    def _config(self) -> dict:
        prompt, tools = self.system_prompt, None
        if self.lessons:
            plan, tools = self.lessons.plan()
            prompt += "\n\n" + plan
        return build_live_config(prompt, self.voice, self._resume_handle, tools)

    async def _run(self) -> None:
        while not self._closing:
            try:
                async with self.client.aio.live.connect(model=self.model, config=self._config()) as session:
                    self._session = session
                    self._connected.set()
                    log.info(
                        "gemini live connected (resumed=%s, unit=%s)",
                        bool(self._resume_handle), self.lessons.unit["id"] if self.lessons else None,
                    )
                    if self._start_pending:
                        self._start_pending = False
                        await session.send_client_content(
                            turns=[{"role": "user", "parts": [{"text": START_SIGNAL}]}], turn_complete=True
                        )
                    await self._receive(session)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not self._connected.is_set():
                    self._start_error = exc
                    self._connected.set()
                    return
                if not self._restarting:
                    log.warning("gemini live connection lost: %s; reconnecting", exc)
                    await asyncio.sleep(1)
            finally:
                self._session = None
                self._restarting = False

    # --- device events ----------------------------------------------------------------

    async def begin_turn(self) -> None:
        if self._song_stop:
            self._song_stop.set()  # the child pressed the button: stop the song
        session = await self._wait_session()
        await self.sink.interrupt()
        self._speaking = False
        self._flush_model_text()
        self._listening = True
        await session.send_realtime_input(activity_start=types.ActivityStart())

    async def push_audio(self, pcm: bytes) -> None:
        if self._listening and self._session:
            await self._session.send_realtime_input(audio=types.Blob(data=pcm, mime_type=LIVE_INPUT_MIME))

    async def end_turn(self) -> None:
        if not self._listening:
            return
        self._listening = False
        if self._session:
            await self._session.send_realtime_input(activity_end=types.ActivityEnd())

    async def _wait_session(self):
        for _ in range(50):  # up to ~5 s while reconnecting
            if self._session:
                return self._session
            await asyncio.sleep(0.1)
        raise RuntimeError("gemini live session unavailable")

    # --- model events -----------------------------------------------------------------

    async def _receive(self, session) -> None:
        while not self._closing:
            got_any = False
            async for msg in session.receive():
                got_any = True
                update = msg.session_resumption_update
                if update and update.resumable and update.new_handle:
                    self._resume_handle = update.new_handle
                if msg.go_away:
                    log.info("gemini live go_away (time left %s); reconnecting", msg.go_away.time_left)
                    return
                if msg.tool_call:
                    for call in msg.tool_call.function_calls or []:
                        # Run tools in the background: play_song lasts as long as the song.
                        task = asyncio.create_task(self._handle_tool(session, call))
                        self._tool_tasks.add(task)
                        task.add_done_callback(self._tool_tasks.discard)
                if msg.server_content:
                    await self._on_content(msg.server_content)
                if self._restarting:
                    return
            if not got_any or self._restarting:
                return  # stream ended (connection closed) or switching units

    # --- lesson tools -----------------------------------------------------------------

    async def _handle_tool(self, session, call) -> None:
        name, args = call.name, dict(call.args or {})
        switching = False
        try:
            if name == "play_song":
                response = await self._play_song()
            elif name == "switch_unit" and self.lessons:
                response = self.lessons.switch(str(args.get("unit_id", "")))
                switching = response.get("ok", False)
            elif self.lessons:
                response = self.lessons.run_tool(name, args)
            else:
                response = {"ok": False, "error": "no lesson is running"}
        except Exception as exc:
            log.exception("tool %s failed", name)
            response = {"ok": False, "error": str(exc)[:200]}
        log.info("tool %s(%s) -> %s", name, args, response)
        try:
            await session.send_tool_response(
                function_responses=[types.FunctionResponse(id=call.id, name=name, response=response)]
            )
        except Exception:
            pass  # session closed meanwhile
        if switching:
            await self._switch_session(session)

    async def _switch_session(self, session) -> None:
        """Reconnect with the new unit's lesson plan; the new session greets and starts teaching."""
        await asyncio.sleep(1.5)  # let the goodbye to the old topic play
        self._resume_handle = None  # a new plan means a new conversation
        self._start_pending = True
        self._restarting = True
        await session.close()

    async def _play_song(self) -> dict:
        if not self.lessons or not self.lessons.has_song():
            return {"ok": False, "error": "this unit has no song"}
        mp3 = self.lessons.song_path().read_bytes()
        pcm = await asyncio.to_thread(audio.decode_to_pcm16, mp3, audio.OUTPUT_RATE)
        self._song_stop = stop = asyncio.Event()
        try:
            await self.sink.send_json({"type": protocol.SPEECH_START})
            await self.sink.send_audio(pcm, audio.OUTPUT_RATE)
            await self.sink.send_json({"type": protocol.SPEECH_END})
            try:
                # The device plays it in real time; answer the tool when the song is over.
                await asyncio.wait_for(stop.wait(), audio.duration_s(pcm, audio.OUTPUT_RATE) + 0.5)
                return {"ok": True, "finished": False, "stopped_by_learner": True}
            except asyncio.TimeoutError:
                return {"ok": True, "finished": True}
        finally:
            self._song_stop = None

    async def _on_content(self, content) -> None:
        if content.input_transcription and content.input_transcription.text:
            self._user_text.append(content.input_transcription.text)
        if content.output_transcription and content.output_transcription.text:
            self._model_text.append(content.output_transcription.text)

        if content.model_turn and not self._listening:
            for part in content.model_turn.parts or []:
                if part.inline_data and part.inline_data.data:
                    if not self._speaking:
                        await self._flush_user_text()
                        await self.sink.send_json({"type": protocol.SPEECH_START})
                        self._speaking = True
                    await self.sink.send_audio(part.inline_data.data, audio.OUTPUT_RATE)

        if content.interrupted:
            self._speaking = False
            self._flush_model_text()

        if content.turn_complete:
            await self._flush_user_text()
            await self._send_model_text()
            if self._speaking:
                await self.sink.send_json({"type": protocol.SPEECH_END})
                self._speaking = False

    async def _flush_user_text(self) -> None:
        text = "".join(self._user_text).strip()
        self._user_text.clear()
        if text:
            await self.sink.send_json({"type": protocol.TRANSCRIPT, "role": "user", "text": text})
            if self.log_transcripts:
                log.info("user: %s", text)

    async def _send_model_text(self) -> None:
        text = "".join(self._model_text).strip()
        self._model_text.clear()
        if text:
            await self.sink.send_json({"type": protocol.TRANSCRIPT, "role": "assistant", "text": text})
            if self.log_transcripts:
                log.info("assistant: %s", text)

    def _flush_model_text(self) -> None:
        self._model_text.clear()
