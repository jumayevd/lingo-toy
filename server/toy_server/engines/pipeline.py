"""STT -> LLM -> TTS engine.

The user's utterance is transcribed once push-to-talk is released. The LLM reply is
streamed, split into sentences, checked by the safety filter, and each sentence is
synthesised while the next one is still being generated.
"""

import asyncio
import logging
import time

from .. import audio, protocol
from ..providers.base import LLM, STT, TTS, Turn
from ..safety import SafetyFilter
from ..text import SentenceSplitter, clean_for_speech
from .base import OutputSink, VoiceEngine

log = logging.getLogger(__name__)

MIN_UTTERANCE_S = 0.3
MAX_UTTERANCE_S = 60.0
NOT_HEARD = "Sorry, I didn't catch that. Can you say it again?"


class PipelineEngine(VoiceEngine):
    name = "pipeline"

    def __init__(
        self,
        sink: OutputSink,
        system_prompt: str,
        stt: STT,
        llm: LLM,
        tts: TTS,
        safety: SafetyFilter | None = None,
        max_history_turns: int = 20,
        log_transcripts: bool = False,
    ) -> None:
        super().__init__(sink)
        self.system_prompt = system_prompt
        self.stt, self.llm, self.tts = stt, llm, tts
        self.safety = safety or SafetyFilter()
        self.max_history_turns = max_history_turns
        self.log_transcripts = log_transcripts
        self.history: list[Turn] = []
        self._buffer = bytearray()
        self._recording = False
        self._response: asyncio.Task | None = None
        self._turn_start = 0.0
        self._timing: dict[str, float] = {}
        self._warmups: set[asyncio.Task] = set()

    # --- turn handling ----------------------------------------------------------------

    async def begin_turn(self) -> None:
        if self._response and not self._response.done():
            self._response.cancel()
        # Audio from the last reply may still be queued even if generation has finished.
        await self.sink.interrupt()
        self._buffer.clear()
        self._recording = True
        self._warm_providers()

    async def push_audio(self, pcm: bytes) -> None:
        if self._recording and len(self._buffer) < MAX_UTTERANCE_S * audio.INPUT_RATE * 2:
            self._buffer.extend(pcm)

    async def end_turn(self) -> None:
        if not self._recording:
            return
        self._recording = False
        utterance = bytes(self._buffer)
        self._buffer.clear()
        if audio.duration_s(utterance, audio.INPUT_RATE) < MIN_UTTERANCE_S:
            return
        self._response = asyncio.create_task(self._respond(utterance))

    async def close(self) -> None:
        if self._response and not self._response.done():
            self._response.cancel()

    def _warm_providers(self) -> None:
        """While the user is still talking, open connections to every cloud provider (if it supports it)."""
        for provider in (self.stt, self.llm, self.tts):
            warm = getattr(provider, "warm", None)
            if warm:
                task = asyncio.create_task(warm())
                self._warmups.add(task)
                task.add_done_callback(self._warmups.discard)

    # --- response ---------------------------------------------------------------------

    def _mark(self, stage: str) -> None:
        """Record when a stage of the current turn finished, relative to push-to-talk release."""
        if stage not in self._timing:
            self._timing[stage] = time.perf_counter() - self._turn_start

    # Public entry points for callers that already have the whole turn (the HTTP API).

    async def respond(self, utterance: bytes) -> None:
        """Run one complete turn for a recorded utterance (PCM16 mono, 16 kHz)."""
        self._warm_providers()  # LLM and TTS connections open while speech-to-text runs
        await self._respond(utterance)

    async def respond_file(self, data: bytes, fmt: str) -> None:
        """Run one complete turn for a compressed recording (webm/ogg/mp4 from a browser)."""
        self._warm_providers()
        self._turn_start, self._timing = time.perf_counter(), {}
        try:
            transcribe_file = getattr(self.stt, "transcribe_file", None)
            if transcribe_file:  # the provider accepts the file as-is: no decoding, small upload
                text = (await transcribe_file(data, fmt)).strip()
            else:
                pcm = await asyncio.to_thread(audio.decode_to_pcm16, data, audio.INPUT_RATE)
                text = (await self.stt.transcribe(pcm, audio.INPUT_RATE)).strip()
            self._mark("stt")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("speech-to-text failed")
            await self.sink.send_json({"type": protocol.ERROR, "message": str(exc)[:200]})
            return
        await self._handle_user_text(text)

    async def respond_text(self, text: str) -> None:
        """Run one complete turn for typed text, skipping speech-to-text."""
        self._warm_providers()  # the TTS connection opens while the LLM is thinking
        self._turn_start, self._timing = time.perf_counter(), {}
        await self._handle_user_text(text.strip())

    @property
    def timing(self) -> dict[str, float]:
        return dict(self._timing)

    async def _respond(self, utterance: bytes) -> None:
        self._turn_start, self._timing = time.perf_counter(), {}
        try:
            text = (await self.stt.transcribe(utterance, audio.INPUT_RATE)).strip()
            self._mark("stt")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("speech-to-text failed")
            await self.sink.send_json({"type": protocol.ERROR, "message": str(exc)[:200]})
            return
        await self._handle_user_text(text)

    async def _handle_user_text(self, text: str) -> None:
        try:
            if not text:
                await self._speak_fixed(NOT_HEARD)
                return
            await self.sink.send_json({"type": protocol.TRANSCRIPT, "role": "user", "text": text})
            if self.log_transcripts:
                log.info("user: %s", text)

            verdict = self.safety.check_user(text)
            if not verdict.allowed:
                log.info("user turn blocked: %s", verdict.reason)
                await self._speak_fixed(verdict.replacement or "")
                return

            self.history.append(Turn("user", text))
            reply = await self._stream_reply()
            if reply:
                self.history.append(Turn("assistant", reply))
            self._trim_history()
            log.info(
                "turn timing: stt %.2fs, first sentence %.2fs, first audio %.2fs",
                self._timing.get("stt", -1), self._timing.get("sentence", -1), self._timing.get("audio", -1),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # keep the device session alive on provider errors
            log.exception("pipeline turn failed")
            await self.sink.send_json({"type": protocol.ERROR, "message": str(exc)[:200]})

    async def _stream_reply(self) -> str:
        """Generate, filter and speak the reply. Returns the text that was actually spoken."""
        sentences: asyncio.Queue[str | None] = asyncio.Queue()
        spoken: list[str] = []
        speaker = asyncio.create_task(self._speak_queue(sentences, spoken))
        splitter = SentenceSplitter()
        try:
            async for delta in self.llm.stream(self.system_prompt, self.history):
                for sentence in splitter.feed(delta):
                    if not await self._enqueue_checked(sentence, sentences):
                        return await self._finish(sentences, speaker, spoken)
            for sentence in splitter.flush():
                if not await self._enqueue_checked(sentence, sentences):
                    break
            return await self._finish(sentences, speaker, spoken)
        except BaseException:
            speaker.cancel()
            raise

    async def _enqueue_checked(self, sentence: str, sentences: asyncio.Queue) -> bool:
        """Queue a sentence for speech. Returns False if the reply must stop here."""
        sentence = clean_for_speech(sentence)
        if not sentence:
            return True
        verdict = self.safety.check_assistant(sentence)
        if not verdict.allowed:
            log.info("assistant sentence blocked: %s", verdict.reason)
            await sentences.put(verdict.replacement or "")
            return False
        self._mark("sentence")
        await sentences.put(sentence)
        return True

    async def _finish(self, sentences: asyncio.Queue, speaker: asyncio.Task, spoken: list[str]) -> str:
        await sentences.put(None)
        await speaker
        return " ".join(spoken)

    async def _speak_queue(self, sentences: asyncio.Queue, spoken: list[str]) -> None:
        started = False
        while (sentence := await sentences.get()) is not None:
            if not started:
                await self.sink.send_json({"type": protocol.SPEECH_START})
                started = True
            await self.sink.send_json({"type": protocol.TRANSCRIPT, "role": "assistant", "text": sentence})
            if self.log_transcripts:
                log.info("assistant: %s", sentence)
            async for pcm in self.tts.stream(sentence):
                self._mark("audio")
                await self.sink.send_audio(pcm, self.tts.sample_rate)
            spoken.append(sentence)
        if started:
            await self.sink.send_json({"type": protocol.SPEECH_END})

    async def _speak_fixed(self, text: str) -> None:
        sentences: asyncio.Queue[str | None] = asyncio.Queue()
        await sentences.put(text)
        await sentences.put(None)
        await self._speak_queue(sentences, [])

    def _trim_history(self) -> None:
        excess = len(self.history) - self.max_history_turns * 2
        if excess > 0:
            del self.history[:excess]
