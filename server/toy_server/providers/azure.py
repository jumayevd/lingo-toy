"""Azure AI Speech over REST (works on the free F0 tier; no SDK needed).

STT: fast transcription with candidate locales (e.g. en-US + uz-UZ). Azure picks the main
     language of each recording and accepts browser recordings (webm/ogg) as-is.
TTS: SSML. Text the LLM marks as the learner's native language «like this», or whole sentences
     that look Uzbek, are spoken with a native voice (or with <lang> on a multilingual voice),
     so Uzbek words are pronounced properly instead of being read by an English voice.
"""

import json
import re
from typing import AsyncIterator
from xml.sax.saxutils import escape

import httpx

from ..audio import AUDIO_MIME, pcm16_to_wav
from .openai_compat import LIMITS, warm_connection

STT_API_VERSION = "2025-10-15"

_MARKED = re.compile(r"«([^«»]+)»")
# Words and spellings that are common in Uzbek (Latin script) and rare in English.
_UZ_WORD = re.compile(
    r"[oOgG][ʻʼ'‘`]|\b(?:va|bu|men|sen|siz|biz|ular|nima|qanday|qachon|qayerda|uchun|bilan|emas|ham|"
    r"yaxshi|juda|kerak|mumkin|rahmat|salom|yo[ʻ'‘]q|inglizcha|o[ʻ'‘]zbekcha|deyiladi|aytiladi|"
    r"bo[ʻ'‘]ladi|so[ʻ'‘]z|takrorlang|ayting|qiling|keling|endi|yana|bilasizmi|tushundingizmi)\b",
    re.IGNORECASE,
)


def _require(value: str | None, name: str) -> str:
    if not value:
        raise RuntimeError(f"{name} is not set. Add it as an environment variable or in .env")
    return value


def looks_native(text: str) -> bool:
    """Heuristic: is this whole sentence Uzbek rather than English?"""
    words = re.findall(r"[^\W\d_]+(?:[ʻʼ'‘`][^\W\d_]+)?", text)
    if not words:
        return False
    return len(_UZ_WORD.findall(text)) / len(words) >= 0.25


class AzureSTT:
    def __init__(self, key: str | None, region: str | None, locales: list[str], endpoint: str | None = None) -> None:
        key = _require(key, "AZURE_SPEECH_KEY")
        base = endpoint.rstrip("/") if endpoint else f"https://{_require(region, 'AZURE_SPEECH_REGION')}.api.cognitive.microsoft.com"
        self.url = f"{base}/speechtotext/transcriptions:transcribe?api-version={STT_API_VERSION}"
        self.definition = json.dumps({"locales": locales})
        self.last_locale: str | None = None
        self._client = httpx.AsyncClient(
            headers={"Ocp-Apim-Subscription-Key": key},
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=LIMITS,
        )

    async def warm(self) -> None:
        await warm_connection(self._client, self.url)

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        return await self.transcribe_file(pcm16_to_wav(pcm, rate), "wav")

    async def transcribe_file(self, data: bytes, fmt: str) -> str:
        files = {
            "audio": (f"speech.{fmt}", data, AUDIO_MIME.get(fmt, "application/octet-stream")),
            "definition": (None, self.definition),
        }
        resp = await self._client.post(self.url, files=files)
        if resp.status_code >= 400:
            raise RuntimeError(f"Azure speech-to-text failed ({resp.status_code}): {resp.text[:300]}")
        result = resp.json()
        phrases = result.get("phrases") or []
        self.last_locale = phrases[0].get("locale") if phrases else None
        combined = result.get("combinedPhrases") or []
        return " ".join(p.get("text", "") for p in combined).strip()


class AzureTTS:
    sample_rate = 24000

    def __init__(
        self,
        key: str | None,
        region: str | None,
        voice: str,
        native_voice: str,
        native_locale: str,
        native_mode: str = "voice",
        rate: str = "-5%",
    ) -> None:
        key = _require(key, "AZURE_SPEECH_KEY")
        region = _require(region, "AZURE_SPEECH_REGION")
        self.url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
        self.voice = voice
        self.native_voice = native_voice
        self.native_locale = native_locale
        self.native_mode = native_mode  # "voice": switch to the native voice; "lang": <lang> on a multilingual voice
        self.rate = rate
        self._client = httpx.AsyncClient(
            headers={
                "Ocp-Apim-Subscription-Key": key,
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "raw-24khz-16bit-mono-pcm",
                "User-Agent": "lingo-toy",
            },
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=LIMITS,
        )

    async def warm(self) -> None:
        await warm_connection(self._client, self.url)

    def segments(self, text: str) -> list[tuple[bool, str]]:
        """Split into (is_native, text) runs. «Marked» spans are native; an unmarked sentence that looks Uzbek is too."""
        if not _MARKED.search(text):
            return [(looks_native(text), text)]
        out, pos = [], 0
        for m in _MARKED.finditer(text):
            if m.start() > pos:
                out.append((False, text[pos:m.start()]))
            out.append((True, m.group(1)))
            pos = m.end()
        if pos < len(text):
            out.append((False, text[pos:]))
        return [(native, seg) for native, seg in out if seg.strip()]

    def ssml(self, text: str) -> str:
        def prosody(content: str) -> str:
            return f'<prosody rate="{self.rate}">{content}</prosody>' if self.rate else content

        segs = self.segments(text)
        if self.native_mode == "lang":
            body = "".join(
                f'<lang xml:lang="{self.native_locale}">{escape(seg)}</lang>' if native else escape(seg)
                for native, seg in segs
            )
            voices = f'<voice name="{self.voice}">{prosody(body)}</voice>'
        else:
            # Merge neighbouring runs of the same voice, then emit one <voice> element per run.
            runs: list[tuple[bool, str]] = []
            for native, seg in segs:
                if runs and runs[-1][0] == native:
                    runs[-1] = (native, runs[-1][1] + seg)
                else:
                    runs.append((native, seg))
            voices = "".join(
                f'<voice name="{self.native_voice if native else self.voice}">{prosody(escape(seg.strip()))}</voice>'
                for native, seg in runs
                if seg.strip()
            )
        return (
            '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            f'xmlns:mstts="https://www.w3.org/2001/mstts" xml:lang="en-US">{voices}</speak>'
        )

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        async with self._client.stream("POST", self.url, content=self.ssml(text).encode()) as resp:
            if resp.status_code >= 400:
                detail = (await resp.aread()).decode(errors="replace")[:300]
                raise RuntimeError(f"Azure text-to-speech failed ({resp.status_code}): {detail}")
            carry = b""
            async for chunk in resp.aiter_bytes():
                data = carry + chunk
                cut = len(data) - len(data) % 2
                carry = data[cut:]
                if cut:
                    yield data[:cut]
