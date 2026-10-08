"""Groq (OpenAI-compatible) and Deepgram providers against mocked HTTP APIs."""

import json

import httpx
import pytest

from toy_server.providers.base import Turn
from toy_server.providers.deepgram import DeepgramTTS
from toy_server.providers.openai_compat import groq_llm, groq_stt


def mock_client(handler, auth: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), headers={"Authorization": auth})


async def test_groq_stt_sends_wav_and_reads_text():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.content
        return httpx.Response(200, json={"text": " Hello there. "})

    stt = groq_stt("k", "whisper-large-v3-turbo")
    stt._client = mock_client(handler, "Bearer k")
    assert await stt.transcribe(b"\x00\x00" * 1600, 16000) == "Hello there."
    assert seen["url"].endswith("/openai/v1/audio/transcriptions")
    assert seen["auth"] == "Bearer k"
    assert b"whisper-large-v3-turbo" in seen["body"] and b"RIFF" in seen["body"]


async def test_groq_stt_uploads_compressed_files_as_is():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.content
        return httpx.Response(200, json={"text": "ok"})

    stt = groq_stt("k", "whisper-large-v3-turbo")
    stt._client = mock_client(handler, "Bearer k")
    assert await stt.transcribe_file(b"OPUSDATA", "webm") == "ok"
    assert b'filename="speech.webm"' in seen["body"] and b"audio/webm" in seen["body"]
    assert b"OPUSDATA" in seen["body"]


async def test_groq_llm_streams_deltas_and_hides_reasoning():
    sent = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        events = [
            {"choices": [{"delta": {"role": "assistant"}}]},
            {"choices": [{"delta": {"content": "Hi"}}]},
            {"choices": [{"delta": {"content": " there!"}}]},
        ]
        body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    llm = groq_llm("k", "openai/gpt-oss-120b")
    llm._client = mock_client(handler, "Bearer k")
    out = [d async for d in llm.stream("be nice", [Turn("user", "hello")])]
    assert "".join(out) == "Hi there!"
    assert sent["messages"][0] == {"role": "system", "content": "be nice"}
    assert sent["stream"] is True and sent["include_reasoning"] is False


async def test_groq_llm_reports_api_errors():
    llm = groq_llm("k", "openai/gpt-oss-120b")
    llm._client = mock_client(lambda r: httpx.Response(429, text="rate limited"), "Bearer k")
    with pytest.raises(RuntimeError, match="429"):
        [d async for d in llm.stream("s", [Turn("user", "x")])]


async def test_deepgram_tts_streams_raw_pcm_keeping_samples_whole():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["params"] = dict(request.url.params)
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, content=b"\x01\x02\x03\x04\x05")  # odd length: last byte must be held back

    tts = DeepgramTTS("k", "aura-2-thalia-en")
    tts._client = mock_client(handler, "Token k")
    chunks = [c async for c in tts.stream("Hello")]
    assert b"".join(chunks) == b"\x01\x02\x03\x04"
    assert seen["params"] == {"model": "aura-2-thalia-en", "encoding": "linear16", "sample_rate": "24000", "container": "none"}
    assert seen["auth"] == "Token k"


def test_missing_keys_give_clear_errors():
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        groq_llm(None, "openai/gpt-oss-120b")
    with pytest.raises(RuntimeError, match="DEEPGRAM_API_KEY"):
        DeepgramTTS(None, "aura-2-thalia-en")
