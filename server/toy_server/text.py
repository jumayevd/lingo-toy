"""Text utilities for turning streamed LLM output into speakable sentences."""

import re

# Group 1 = closing quotes/brackets after the punctuation; they belong to the sentence.
_SENTENCE_END = re.compile(r"(?<=[.!?…])([\"'”’)\]»]*)\s+|\n+")
_ABBREVIATIONS = {"mr.", "mrs.", "ms.", "dr.", "e.g.", "i.e.", "etc.", "vs.", "st."}
_MAX_CHARS = 220

_MARKDOWN = re.compile(r"[*_`#>~|]+")
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF‍️]+"
)
_SPACES = re.compile(r"\s+")


class SentenceSplitter:
    """Accumulates streamed text and yields complete sentences as soon as they are available.

    Speaking sentence-by-sentence lets TTS start before the LLM has finished,
    and gives the safety filter a complete unit to check before it is spoken.
    """

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, text: str) -> list[str]:
        self._buf += text
        out: list[str] = []
        start = 0
        for m in _SENTENCE_END.finditer(self._buf):
            end = m.end(1) if m.group(1) is not None else m.start()
            candidate = self._buf[start:end].strip()
            last_word = candidate.rsplit(" ", 1)[-1].lower() if candidate else ""
            if last_word in _ABBREVIATIONS:
                continue
            if candidate:
                out.append(candidate)
            start = m.end()
        self._buf = self._buf[start:]

        # Very long clause without punctuation: break at the last comma/space so TTS isn't starved.
        while len(self._buf) > _MAX_CHARS:
            cut = max(self._buf.rfind(", ", 0, _MAX_CHARS), self._buf.rfind(" ", 0, _MAX_CHARS))
            if cut <= 0:
                cut = _MAX_CHARS
            out.append(self._buf[:cut + 1].strip())
            self._buf = self._buf[cut + 1:]
        return out

    def flush(self) -> list[str]:
        rest = self._buf.strip()
        self._buf = ""
        return [rest] if rest else []


def clean_for_speech(text: str) -> str:
    """Remove things a TTS engine would read out literally (markdown, emoji)."""
    text = _MARKDOWN.sub("", text)
    text = _EMOJI.sub("", text)
    return _SPACES.sub(" ", text).strip()
