"""Azure Speech providers against mocked HTTP."""

import json

import httpx
import pytest

from toy_server.providers.azure import AzureSTT, AzureTTS, looks_native


def tts(mode="voice") -> AzureTTS:
    return AzureTTS("k", "eastus", "en-US-AvaMultilingualNeural", "uz-UZ-MadinaNeural", "uz-UZ", mode, "-5%")


def test_detects_uzbek_sentences():
    assert looks_native("Salom! Bu so'z inglizcha qanday aytiladi?")
    assert looks_native("Juda yaxshi, endi yana takrorlang.")
    assert not looks_native("The English word for apple is apple.")
    assert not looks_native("Can you say it again?")


def test_marked_uzbek_gets_the_uzbek_voice():
    ssml = tts().ssml("The English word for «olma» is apple.")
    assert ssml.count("<voice") == 3
    assert '<voice name="uz-UZ-MadinaNeural"><prosody rate="-5%">olma</prosody></voice>' in ssml
    assert ssml.index("en-US-AvaMultilingualNeural") < ssml.index("uz-UZ-MadinaNeural")


def test_unmarked_uzbek_sentence_uses_uzbek_voice_and_english_stays_english():
    assert "uz-UZ-MadinaNeural" in tts().ssml("Juda yaxshi, endi yana takrorlang.")
    assert "uz-UZ-MadinaNeural" not in tts().ssml("Great job, say it again.")


def test_lang_mode_keeps_one_voice_and_escapes_xml():
    ssml = tts("lang").ssml('Say «salom» & "hello" <now>.')
    assert ssml.count("<voice") == 1
    assert '<lang xml:lang="uz-UZ">salom</lang>' in ssml
    assert "&amp;" in ssml and "&lt;now&gt;" in ssml


async def test_tts_streams_pcm_with_ssml_request():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["headers"] = request.headers
        seen["body"] = request.content.decode()
        return httpx.Response(200, content=b"\x01\x02\x03")

    t = tts()
    t._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), headers=t._client.headers)
    audio = b"".join([c async for c in t.stream("Hello «dunyo»")])
    assert audio == b"\x01\x02"
    assert seen["headers"]["x-microsoft-outputformat"] == "raw-24khz-16bit-mono-pcm"
    assert seen["headers"]["ocp-apim-subscription-key"] == "k"
    assert "<speak" in seen["body"] and "dunyo" in seen["body"]


async def test_stt_sends_file_with_candidate_locales_and_reads_text():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content
        return httpx.Response(200, json={
            "combinedPhrases": [{"text": "Men olmani yaxshi ko'raman."}],
            "phrases": [{"text": "Men olmani yaxshi ko'raman.", "locale": "uz-UZ", "confidence": 0.9}],
        })

    stt = AzureSTT("k", "eastus", ["en-US", "uz-UZ"])
    stt._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert await stt.transcribe_file(b"OPUS", "webm") == "Men olmani yaxshi ko'raman."
    assert stt.last_locale == "uz-UZ"
    assert seen["url"].startswith("https://eastus.api.cognitive.microsoft.com/speechtotext/transcriptions:transcribe")
    assert b'name="audio"; filename="speech.webm"' in seen["body"]
    assert json.dumps({"locales": ["en-US", "uz-UZ"]}).encode() in seen["body"]


async def test_stt_reports_errors_and_empty_results():
    stt = AzureSTT("k", "eastus", ["en-US"])
    stt._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    assert await stt.transcribe_file(b"x", "wav") == ""
    stt._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(401, text="bad key")))
    with pytest.raises(RuntimeError, match="401"):
        await stt.transcribe_file(b"x", "wav")


def test_missing_azure_settings_give_clear_errors():
    with pytest.raises(RuntimeError, match="AZURE_SPEECH_KEY"):
        AzureSTT(None, "eastus", ["en-US"])
    with pytest.raises(RuntimeError, match="AZURE_SPEECH_REGION"):
        AzureTTS("k", None, "v", "nv", "uz-UZ")
