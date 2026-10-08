"""Safety hooks for the pipeline engine.

Every user transcript and every assistant sentence passes through here *before* it is
acted on or spoken. The default implementation is a simple keyword filter; swap in a
classifier (e.g. Qwen3Guard-Stream) by implementing the same two methods.
"""

import re
from dataclasses import dataclass

REDIRECT = "Let's talk about something else. Shall we learn a few new words together?"

# Deliberately small and conservative. Extend with a proper classifier before real users.
_BLOCKED = [
    r"\bkill (yourself|urself)\b",
    r"\bsuicide\b",
    r"\bself[- ]harm\b",
    r"\b(make|build) (a )?(bomb|explosive)s?\b",
    r"\bporn\w*\b",
    r"\bnaked\b",
]
_BLOCKED_RE = re.compile("|".join(_BLOCKED), re.IGNORECASE)


@dataclass
class Verdict:
    allowed: bool
    replacement: str | None = None
    reason: str | None = None


class SafetyFilter:
    def check_user(self, text: str) -> Verdict:
        if _BLOCKED_RE.search(text):
            return Verdict(False, REDIRECT, "blocked_user_topic")
        return Verdict(True)

    def check_assistant(self, sentence: str) -> Verdict:
        if _BLOCKED_RE.search(sentence):
            return Verdict(False, REDIRECT, "blocked_assistant_output")
        return Verdict(True)
