"""The web UI's HTTP API with fake providers."""

import base64
import json

import pytest
from fastapi.testclient import TestClient

from test_server import FakeLLM, FakeSTT, FakeTTS
from toy_server import main, web
from toy_server.config import Settings, get_settings

SPEECH_B64 = base64.b64encode(b"\x01\x00" * 16000).decode()


@pytest.fixture
def api(monkeypatch):
    def make(access_code="", llm=None, stt=None):
        llm = llm or FakeLLM("Hello there! What is your name?")
        monkeypatch.setattr(web, "create_stt", lambda s: stt or FakeSTT("hi"))
        monkeypatch.setattr(web, "create_llm", lambda s: llm)
        monkeypatch.setattr(web, "create_tts", lambda s: FakeTTS())
        main.app.dependency_overrides[get_settings] = lambda: Settings(app_access_code=access_code)
        return TestClient(main.app), llm

    yield make
    main.app.dependency_overrides.clear()


def events(resp) -> list[dict]:
    return [json.loads(line) for line in resp.text.splitlines() if line]


def test_voice_turn_streams_transcripts_audio_and_history(api):
    client, llm = api()
    resp = client.post("/api/turn", json={"audio": SPEECH_B64, "history": [
        {"role": "user", "text": "earlier"}, {"role": "assistant", "text": "reply"},
    ]})
    assert resp.status_code == 200
    evs = events(resp)
    types = [e["type"] for e in evs]
    assert evs[0] == {"type": "transcript", "role": "user", "text": "hi"}
    assert types.count("audio") == 2 and types[-1] == "done"
    assert all(e["rate"] == 24000 for e in evs if e["type"] == "audio")
    done = evs[-1]
    assert [h["text"] for h in done["history"]] == ["earlier", "reply", "hi", "Hello there! What is your name?"]
    assert {"stt", "sentence", "audio"} <= done["timing"].keys()
    assert [t.text for t in llm.seen[0]] == ["earlier", "reply", "hi"]


def test_text_turn_skips_stt(api):
    client, _ = api()
    evs = events(client.post("/api/turn", json={"text": "Teach me a word"}))
    assert evs[0] == {"type": "transcript", "role": "user", "text": "Teach me a word"}
    assert evs[-1]["type"] == "done"


def test_access_code_is_enforced(api):
    client, _ = api(access_code="letmein")
    assert client.get("/api/config").json()["access_code_required"] is True
    assert client.post("/api/turn", json={"text": "hi"}).status_code == 401
    ok = client.post("/api/turn", json={"text": "hi"}, headers={"X-Access-Code": "letmein"})
    assert ok.status_code == 200


def test_rejects_bad_requests(api):
    client, _ = api()
    assert client.post("/api/turn", json={}).status_code == 400
    assert client.post("/api/turn", json={"audio": "not base64!!"}).status_code == 400
    short = base64.b64encode(b"\x00\x00" * 100).decode()
    assert client.post("/api/turn", json={"audio": short}).status_code == 400


class FileSTT(FakeSTT):
    """An STT that, like Groq, accepts compressed files directly."""

    def __init__(self) -> None:
        super().__init__("from file")
        self.files: list[tuple[int, str]] = []

    async def transcribe_file(self, data: bytes, fmt: str) -> str:
        self.files.append((len(data), fmt))
        return self.text


def encode_opus(seconds: float = 1.0, container: str = "webm") -> bytes:
    """A real Opus recording, like the browser's MediaRecorder produces."""
    av = pytest.importorskip("av")
    import io

    import numpy as np

    buf = io.BytesIO()
    with av.open(buf, "w", format=container) as out:
        stream = out.add_stream("libopus", rate=48000, layout="mono")
        stream.bit_rate = 24000  # what the web client asks MediaRecorder for
        t = np.arange(int(48000 * seconds)) / 48000
        samples = (np.sin(2 * np.pi * 440 * t) * 8000).astype(np.int16).reshape(1, -1)
        frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
        frame.sample_rate = 48000
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()


def test_compressed_audio_goes_straight_to_stt(api):
    stt = FileSTT()
    client, _ = api(stt=stt)
    opus = encode_opus()
    evs = events(client.post("/api/turn", json={"audio": base64.b64encode(opus).decode(), "audio_format": "webm"}))
    assert evs[0] == {"type": "transcript", "role": "user", "text": "from file"}
    assert stt.files == [(len(opus), "webm")]
    assert len(opus) < 16000 * 2 / 4  # well under a quarter of the raw PCM size


def test_compressed_audio_is_decoded_for_pcm_only_stt(api):
    seen = {}

    class PcmOnlySTT(FakeSTT):
        async def transcribe(self, pcm, rate):
            seen["seconds"] = len(pcm) / 2 / rate
            return "decoded"

    client, _ = api(stt=PcmOnlySTT())
    opus = encode_opus(1.0, container="ogg")
    evs = events(client.post("/api/turn", json={"audio": base64.b64encode(opus).decode(), "audio_format": "ogg"}))
    assert evs[0]["text"] == "decoded"
    assert abs(seen["seconds"] - 1.0) < 0.1


def test_compressed_audio_size_limits(api):
    client, _ = api()
    tiny = base64.b64encode(b"x" * 50).decode()
    assert client.post("/api/turn", json={"audio": tiny, "audio_format": "webm"}).status_code == 400
    huge = base64.b64encode(b"x" * (web.MAX_ENCODED_BYTES + 1)).decode()
    assert client.post("/api/turn", json={"audio": huge, "audio_format": "webm"}).status_code == 413


def test_live_token_requires_access_and_returns_token(api, monkeypatch):
    client, _ = api(access_code="letmein")
    monkeypatch.setattr(web, "create_live_token", lambda *args: "auth_tokens/abc")
    assert client.get("/api/config").json()["engine"] == "live"
    assert client.post("/api/live-token").status_code == 401
    ok = client.post("/api/live-token", headers={"X-Access-Code": "letmein"})
    assert ok.status_code == 200
    assert ok.json() == {"token": "auth_tokens/abc", "model": "gemini-3.8-live", "api_version": "v1alpha"}


def test_public_demo_opens_voice_sessions_within_limits(monkeypatch):
    monkeypatch.setattr(web, "create_live_token", lambda *args: "auth_tokens/abc")
    monkeypatch.setattr(web, "demo_limiter", web.DemoLimiter())
    main.app.dependency_overrides[get_settings] = lambda: Settings(
        app_access_code="letmein", public_demo=True, demo_tokens_per_ip_hour=2, demo_tokens_per_day=100)
    try:
        client = TestClient(main.app)
        cfg = client.get("/api/config").json()
        assert cfg["access_code_required"] is False and cfg["demo"] is True
        visitor = {"X-Forwarded-For": "203.0.113.7"}
        assert client.post("/api/live-token", headers=visitor).status_code == 200
        assert client.post("/api/live-token", headers=visitor).status_code == 200
        assert client.post("/api/live-token", headers=visitor).status_code == 429  # per-visitor limit
        assert client.post("/api/live-token", headers={"X-Forwarded-For": "198.51.100.1"}).status_code == 200
        # the code still skips the limits, and the server pipeline still needs it
        assert client.post("/api/live-token", headers={**visitor, "X-Access-Code": "letmein"}).status_code == 200
        assert client.post("/api/turn", json={"text": "hi"}).status_code == 401
    finally:
        main.app.dependency_overrides.clear()


def test_demo_limiter_daily_cap_and_window():
    lim = web.DemoLimiter()
    assert lim.allow("a", 5, 2, now=0) and lim.allow("b", 5, 2, now=1)
    assert not lim.allow("c", 5, 2, now=2)  # daily cap reached
    assert lim.allow("c", 5, 2, now=86402)  # a day later


def test_live_token_errors_are_reported(api, monkeypatch):
    client, _ = api()

    def boom(*args):
        raise RuntimeError("GEMINI_API_KEY is not set")

    monkeypatch.setattr(web, "create_live_token", boom)
    resp = client.post("/api/live-token")
    assert resp.status_code == 502 and "GEMINI_API_KEY" in resp.json()["detail"]


def test_serves_web_ui(api):
    client, _ = api()
    page = client.get("/")
    assert page.status_code == 200 and "talk-btn" in page.text
    assert client.get("/app.js").status_code == 200
