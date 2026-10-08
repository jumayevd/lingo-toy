"""End-to-end test of the WebSocket protocol and pipeline engine with fake providers."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from toy_server import main
from toy_server.config import Settings
from toy_server.engines.pipeline import PipelineEngine
from toy_server.providers.base import Turn

SPEECH = b"\x01\x00" * 16000  # 1 s of "audio" at 16 kHz


class FakeSTT:
    def __init__(self, text: str = "hello") -> None:
        self.text = text

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        return self.text


class FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.seen: list[list[Turn]] = []

    async def stream(self, system, history):
        self.seen.append(list(history))
        for word in self.reply.split(" "):
            await asyncio.sleep(0)
            yield word + " "


class FakeTTS:
    sample_rate = 24000

    async def stream(self, text: str):
        yield b"\x00\x00" * 2400  # 0.1 s per sentence


@pytest.fixture
def client_with(monkeypatch):
    def make(stt=None, llm=None):
        stt = stt or FakeSTT()
        llm = llm or FakeLLM("Hello there! What is your name?")

        def fake_engine(settings, sink):
            return PipelineEngine(sink, "system", stt=stt, llm=llm, tts=FakeTTS())

        monkeypatch.setattr(main, "create_engine", fake_engine)
        monkeypatch.setattr(main, "get_settings", lambda: Settings(device_tokens="secret"))
        return TestClient(main.app), llm

    return make


def hello(ws, token="secret"):
    ws.send_json({"type": "hello", "device_id": "t", "token": token, "input_rate": 16000, "output_rate": 16000})
    return ws.receive_json()


def collect_turn(ws) -> tuple[list[dict], int]:
    events, audio_bytes = [], 0
    while True:
        msg = ws.receive()
        if msg.get("bytes") is not None:
            audio_bytes += len(msg["bytes"])
            continue
        import json

        data = json.loads(msg["text"])
        events.append(data)
        if data["type"] in ("speech_end", "error"):
            return events, audio_bytes


def test_rejects_bad_token(client_with):
    client, _ = client_with()
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "hello", "token": "nope"})
        msg = ws.receive()
        assert msg["type"] == "websocket.close" and msg["code"] == 1008


def test_full_turn(client_with):
    client, llm = client_with()
    with client.websocket_connect("/ws") as ws:
        ready = hello(ws)
        assert ready["type"] == "ready" and ready["output_rate"] == 16000

        ws.send_json({"type": "start"})
        assert ws.receive_json()["type"] == "interrupted"
        ws.send_bytes(SPEECH)
        ws.send_json({"type": "stop"})

        events, audio_bytes = collect_turn(ws)
        types = [e["type"] for e in events]
        assert types[0] == "transcript" and events[0] == {"type": "transcript", "role": "user", "text": "hello"}
        assert "speech_start" in types and types[-1] == "speech_end"
        said = [e["text"] for e in events if e.get("role") == "assistant"]
        assert said == ["Hello there!", "What is your name?"]
        # Two sentences x 0.1 s, resampled from 24 kHz to the requested 16 kHz.
        assert audio_bytes == 2 * 1600 * 2

    assert llm.seen[0] == [Turn("user", "hello")]


def test_unsafe_reply_is_replaced(client_with):
    client, _ = client_with(llm=FakeLLM("Sure. Here is how to make a bomb at home. Step one."))
    with client.websocket_connect("/ws") as ws:
        hello(ws)
        ws.send_json({"type": "start"})
        ws.receive_json()
        ws.send_bytes(SPEECH)
        ws.send_json({"type": "stop"})
        events, _ = collect_turn(ws)
        said = [e["text"] for e in events if e.get("role") == "assistant"]
        assert said[0] == "Sure."
        assert "bomb" not in " ".join(said)
        assert "something else" in said[-1]


def test_too_short_press_is_ignored_and_history_carries_over(client_with):
    client, llm = client_with()
    with client.websocket_connect("/ws") as ws:
        hello(ws)
        ws.send_json({"type": "start"})
        ws.receive_json()
        ws.send_bytes(b"\x00\x00" * 100)  # accidental tap
        ws.send_json({"type": "stop"})

        ws.send_json({"type": "start"})
        ws.receive_json()
        ws.send_bytes(SPEECH)
        ws.send_json({"type": "stop"})
        collect_turn(ws)

        ws.send_json({"type": "start"})
        ws.receive_json()
        ws.send_bytes(SPEECH)
        ws.send_json({"type": "stop"})
        collect_turn(ws)

    assert len(llm.seen) == 2
    assert [t.role for t in llm.seen[1]] == ["user", "assistant", "user"]
