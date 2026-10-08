"""Voice-only lessons on the toy: progress per device, tools, song streaming."""

import asyncio

import pytest

from toy_server import lessons, protocol
from toy_server.config import Settings
from toy_server.engines.gemini_live import GeminiLiveEngine
from toy_server.progress_store import for_device
from toy_server.toy_lessons import ToyLessons


def test_progress_is_saved_per_device(tmp_path):
    p = for_device("toy/../001", tmp_path)
    assert p.path.parent == tmp_path  # device ids can't escape the directory
    assert p.add_star("red") and not p.add_star("red")
    p.complete_unit("greetings")
    again = for_device("toy/../001", tmp_path)
    assert again.known_words() == ["red"] and again.is_done("greetings")
    assert again.next_unit()["id"] == "colours"


def test_toy_lessons_tools_and_switching(tmp_path):
    t = ToyLessons(for_device("toy-1", tmp_path))
    assert t.unit["id"] == "greetings"
    text, tools = t.plan()
    names = [d["name"] for d in tools[0]["function_declarations"]]
    assert "switch_unit" in names and "show_card" not in names
    assert "colours: Ranglar" in text

    r = t.run_tool("award_star", {"word": "Hello"})
    assert r["ok"] and r["new_star"] and r["unit_stars"] == 1
    assert t.run_tool("award_star", {"word": "apple"})["ok"] is False  # not in this unit
    r = t.run_tool("unit_complete", {})
    assert r["next_unit"]["id"] == "colours"
    assert t.switch("fruits")["ok"] and t.unit["id"] == "fruits"
    assert t.switch("nope")["ok"] is False


class FakeSink:
    output_rate = 24000

    def __init__(self) -> None:
        self.events: list = []

    async def send_json(self, message: dict) -> None:
        self.events.append(message["type"])

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        self.events.append(("audio", len(pcm)))

    async def interrupt(self) -> None:
        self.events.append("interrupted")


@pytest.mark.skipif(not lessons.has_song("colours"), reason="song not generated")
async def test_song_streams_to_the_toy_and_stops_on_button(tmp_path):
    pytest.importorskip("av")
    sink = FakeSink()
    t = ToyLessons(for_device("toy-2", tmp_path))
    t.switch("colours")
    engine = GeminiLiveEngine(sink, "persona", Settings(gemini_api_key="k"), lessons=t)

    task = asyncio.create_task(engine._play_song())
    for _ in range(100):  # wait until the song has been queued
        if sink.events and sink.events[-1] == protocol.SPEECH_END:
            break
        await asyncio.sleep(0.05)
    assert sink.events[0] == protocol.SPEECH_START
    assert sink.events[1][0] == "audio" and sink.events[1][1] > 24000 * 2 * 10  # > 10 s of audio
    engine._song_stop.set()  # what begin_turn does when the child presses the button
    result = await task
    assert result == {"ok": True, "finished": False, "stopped_by_learner": True}


async def test_tools_answer_and_switch_reconnects(tmp_path):
    sink = FakeSink()
    t = ToyLessons(for_device("toy-3", tmp_path))
    engine = GeminiLiveEngine(sink, "persona", Settings(gemini_api_key="k"), lessons=t)

    class Call:
        def __init__(self, name, args):
            self.id, self.name, self.args = "c1", name, args

    class Session:
        def __init__(self):
            self.responses, self.closed = [], False

        async def send_tool_response(self, function_responses):
            self.responses += function_responses

        async def close(self):
            self.closed = True

    s = Session()
    await engine._handle_tool(s, Call("award_star", {"word": "hello"}))
    assert s.responses[-1].response["new_star"] is True

    s = Session()
    await engine._handle_tool(s, Call("switch_unit", {"unit_id": "animals"}))
    assert s.responses[-1].response == {"ok": True, "unit": "Hayvonlar"}
    assert s.closed and engine._start_pending and engine._restarting and t.unit["id"] == "animals"
    assert '"cow" = sigir' in engine._config()["system_instruction"]
