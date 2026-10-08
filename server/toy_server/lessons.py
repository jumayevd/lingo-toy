"""Curriculum-driven activities for Gemini Live sessions.

The curriculum lives in web/curriculum.json (the web app shows the same file). An activity is one of:

  unit    learn a vocabulary unit's words (stars per word, the unit's song at the end)
  song    practise a unit's song line by line, then sing along
  review  a quiz on words the learner already knows
  chat    free conversation or a role-play scenario

For each session the server appends the activity's plan to the persona and declares the tools the
model calls to drive the screen (web) or the toy (voice only). Tool names are shared:
show_card, award_star, show_line, mark_correct, play_song, unit_complete, practice_complete,
and on the toy, switch_unit.
"""

import json
import random
from functools import lru_cache

from .config import REPO_DIR

CURRICULUM_PATH = REPO_DIR / "web" / "curriculum.json"
SONGS_DIR = REPO_DIR / "web" / "songs"
MAX_KNOWN_WORDS = 300
REVIEW_WORDS = 10
KINDS = ("unit", "song", "review", "chat")


@lru_cache
def load_curriculum() -> dict:
    return json.loads(CURRICULUM_PATH.read_text(encoding="utf-8"))


def get_unit(unit_id: str | None) -> dict | None:
    return next((u for u in load_curriculum()["units"] if u["id"] == unit_id), None)


def get_conversation(conv_id: str | None) -> dict | None:
    return next((c for c in load_curriculum().get("conversations", []) if c["id"] == conv_id), None)


def has_song(unit_id: str, screen: bool = True) -> bool:
    """The web app plays a sing-along from the song's notes; the toy plays a recorded MP3."""
    if not screen:
        return has_song_audio(unit_id)
    unit = get_unit(unit_id)
    return bool(unit and unit.get("song", {}).get("lines") and all(line.get("notes") for line in unit["song"]["lines"]))


def has_song_audio(unit_id: str) -> bool:
    return (SONGS_DIR / f"{unit_id}.mp3").is_file()


def song_path(unit_id: str):
    return SONGS_DIR / f"{unit_id}.mp3"


def available_songs() -> list[str]:
    """Songs the web app can play (sing-alongs from notes)."""
    return [u["id"] for u in load_curriculum()["units"] if has_song(u["id"])]


def available_vocals() -> list[str]:
    """Songs with Lingo's sung vocal (scripts/make_vocals.py), so Lingo can sing first."""
    return [u["id"] for u in load_curriculum()["units"] if (SONGS_DIR / f"{u['id']}-vocal.mp3").is_file()]


def curriculum_words() -> dict[str, dict]:
    """English word (lowercase) -> word entry, across all units."""
    return {w["en"].lower(): w for u in load_curriculum()["units"] for w in u["words"]}


def sanitize_known(known: list) -> list[str]:
    """Keep only real curriculum words: this list goes into the system prompt, so nothing else may."""
    words = curriculum_words()
    out: list[str] = []
    for word in list(known)[:MAX_KNOWN_WORDS]:
        entry = words.get(str(word).strip().lower())
        if entry and entry["en"] not in out:
            out.append(entry["en"])
    return out


def is_valid(kind: str, item_id: str | None) -> bool:
    if kind in ("unit", "song"):
        unit = get_unit(item_id)
        return bool(unit) and (kind == "unit" or has_song(unit["id"]))
    if kind == "chat":
        return item_id is None or get_conversation(item_id) is not None
    return kind == "review"


# --- shared instruction pieces -------------------------------------------------------------

def _speech_only_note() -> str:
    return (
        "The learner can't see anything: you are a talking toy with a speaker and a button. "
        "Everything happens by voice, so say each English word clearly and explain in Uzbek."
    )


def _tool_rules(screen: bool) -> list[str]:
    if screen:
        return [
            "# The screen",
            "The learner talks to you hands-free, like on a phone call, and may pause to think: give them time. "
            "They also see a screen with a flashcard, stars and a sing-along player. Keep it in sync by calling tools. "
            "Tools only change the screen; keep talking to the learner as usual and don't mention them.",
        ]
    return ["# The toy", _speech_only_note(), "Call the tools below as described; don't mention them to the learner."]


def _word_list(words: list[dict]) -> str:
    return "\n".join(f'- "{w["en"]}" = {w["uz"]}' for w in words)


def _fn(name: str, description: str, properties: dict | None = None, required: list[str] | None = None) -> dict:
    params: dict = {"type": "object", "properties": properties or {}}
    if required:
        params["required"] = required
    return {"name": name, "description": description, "parameters": params}


def _word_param(words: list[str]) -> dict:
    return {"word": {"type": "string", "enum": words}}


# --- unit: learn new words -------------------------------------------------------------------

def lesson_instructions(unit: dict, known: list[str], screen: bool = True) -> str:
    unit_words = {w["en"] for w in unit["words"]}
    learned = [w["en"] for w in unit["words"] if w["en"] in known]
    from_other_units = [w for w in known if w not in unit_words]
    lines = [
        "# Today's lesson",
        f'This session is the unit "{unit["title"]}". Follow this plan instead of the default topic order.',
        "Words of this unit, in teaching order:",
        _word_list(unit["words"]),
    ]
    if learned:
        lines.append(
            "The learner already has a star for: " + ", ".join(f'"{w}"' for w in learned)
            + ". Review those quickly, then teach the rest."
        )
    if from_other_units:
        lines.append(
            "Words the learner learned in earlier units (use them now and then for review): "
            + ", ".join(f'"{w}"' for w in from_other_units[-30:]) + "."
        )
    lines += ["", *_tool_rules(screen)]
    if screen:
        lines.append(
            "- Right before you start teaching a word of this unit, call show_card with that English word. "
            "Also call it when you review one."
        )
    lines.append(
        "- When the learner says or types a word correctly, call award_star with that word, then praise them. "
        "Only star the word the learner actually said in their last turn, and give each word one star."
    )
    if has_song(unit["id"], screen):
        lines += [
            f'- This unit has a song, "{unit["song"]["title"]}". After the last word and the quick quiz, say one '
            'short excited line like "Keling, qo\'shiq aytamiz! Avval men kuylayman, keyin siz!", then call '
            "play_song. The device plays the song with music: first you (Lingo) sing it, then the learner sings it; "
            "never sing it yourself in your own voice. When play_song returns, react like a friend who just heard "
            "them sing (one or two sentences) and continue.",
            "- If the learner asks for the song at any time, call play_song.",
        ]
    lines.append(
        "- When every word of the unit has a star and the quiz is done, call unit_complete, congratulate the "
        "learner warmly, and ask if they want to continue with the next unit."
    )
    if screen:
        lines.append(
            "- If the learner says yes, they want to continue, call start_next_unit: the next lesson opens by itself."
        )
    return "\n".join(lines)


def lesson_tools(unit: dict, screen: bool = True) -> list[dict]:
    words = [w["en"] for w in unit["words"]]
    decls = []
    if screen:
        decls.append(_fn("show_card", "Show the flashcard (picture, English word, Uzbek meaning) for the word you are "
                         "teaching or reviewing.", _word_param(words), ["word"]))
    decls += [
        _fn("award_star", "Give the learner a star for saying or typing this word correctly.", _word_param(words), ["word"]),
        _fn("unit_complete", "Mark the unit as finished when every word has a star and the quiz is done."),
    ]
    if has_song(unit["id"], screen):
        decls.append(_fn("play_song", "Play this unit's song. Returns when the song has finished or the learner stopped it."))
    if screen:
        decls.append(_fn("start_next_unit", "Open the next unit's lesson, after the learner said they want to continue."))
    return [{"function_declarations": decls}]


# --- song: practise the lyrics ---------------------------------------------------------------

def song_instructions(unit: dict, screen: bool = True) -> str:
    song = unit["song"]
    numbered = "\n".join(f'{i}. "{line["en"]}" = {line["uz"]}' for i, line in enumerate(song["lines"], 1))
    lines = [
        "# Today's activity: song practice",
        f'Teach the song "{song["title"]}" from the unit "{unit["title"]}". Follow this plan instead of the default topic order.',
        "The lyrics, line by line:",
        numbered,
        "Go through the song one line at a time: say what the line means in Uzbek, say the English line slowly and "
        "clearly (speak it, don't sing), and ask the learner to repeat it. Help with difficult words. When all "
        "lines are done, play the whole song so the learner can sing along, then praise them and offer to play it again.",
        "",
        *_tool_rules(screen),
    ]
    if screen:
        lines.append("- Right before you teach a line, call show_line with its number so the learner can read it.")
    lines += [
        '- To play the whole song, say one short excited line like "Endi musiqa bilan! Avval men, keyin siz!", '
        "then call play_song. The device plays it with music and shows the words: first you (Lingo) sing it, then "
        "the learner sings it. Never sing it yourself in your own voice. When play_song returns, react warmly and "
        "offer to sing it again.",
        "- After the learner has sung along once, call practice_complete.",
    ]
    return "\n".join(lines)


def song_tools(unit: dict, screen: bool = True) -> list[dict]:
    decls = []
    if screen:
        decls.append(_fn("show_line", "Show one line of the song's lyrics on the screen.",
                         {"line": {"type": "integer", "description": f"1 to {len(unit['song']['lines'])}"}}, ["line"]))
    decls += [
        _fn("play_song", "Play the whole song. Returns when the song has finished or the learner stopped it."),
        _fn("practice_complete", "Mark the song practice as done after the learner has sung along."),
    ]
    return [{"function_declarations": decls}]


# --- review: quiz on known words -------------------------------------------------------------

def review_words(known: list[str], count: int = REVIEW_WORDS, rng: random.Random | None = None) -> list[dict]:
    entries = curriculum_words()
    words = [entries[w.lower()] for w in known if w.lower() in entries]
    (rng or random).shuffle(words)
    return words[:count]


def review_instructions(words: list[dict], screen: bool = True) -> str:
    if not words:
        return (
            "# Today's activity: review\n"
            "The learner hasn't learned any words yet. Say so kindly in Uzbek and suggest starting with the first "
            "vocabulary unit (greetings). Then have a short friendly chat."
        )
    lines = [
        "# Today's activity: review game",
        "Quiz the learner on words they already learned. Follow this plan instead of the default topic order.",
        "Words to review (ask them in a mixed order):",
        _word_list(words),
        "Make it a quick, playful game: ask in Uzbek how to say a word in English, or say the English word and ask "
        "what it means. One question at a time. Count the correct answers aloud now and then to motivate. "
        "If the answer is wrong, give the right answer warmly and come back to that word later. "
        "After all the words, tell the learner their score.",
        "",
        *_tool_rules(screen),
    ]
    if screen:
        lines.append("- When you ask about a word, call show_card with it, but only after the learner has answered, "
                     "so the card doesn't give away the answer.")
    lines += [
        "- When the learner answers correctly, call mark_correct with the word, then praise them.",
        "- After the last word, call practice_complete.",
    ]
    return "\n".join(lines)


def review_tools(words: list[dict], screen: bool = True) -> list[dict] | None:
    if not words:
        return None
    names = [w["en"] for w in words]
    decls = []
    if screen:
        decls.append(_fn("show_card", "Show the flashcard for a word, after the learner answered.", _word_param(names), ["word"]))
    decls += [
        _fn("mark_correct", "The learner answered this word correctly.", _word_param(names), ["word"]),
        _fn("practice_complete", "The review game is over."),
    ]
    return [{"function_declarations": decls}]


# --- chat: free conversation or a role-play --------------------------------------------------

def chat_instructions(conv: dict | None, known: list[str]) -> str:
    vocab = (
        "Words the learner knows: " + ", ".join(f'"{w}"' for w in known[-40:]) + ". Use them where they fit."
        if known else "The learner is just starting; keep the English very simple."
    )
    if not conv or not conv.get("goal"):
        return "# Today's activity: free conversation\nChat about whatever the learner likes, teaching a few useful English phrases along the way.\n" + vocab
    return (
        f'# Today\'s activity: role-play "{conv["title"]}"\n'
        f"{conv['goal']}\n"
        "Start by explaining the situation in one or two Uzbek sentences, then play your role. Prompt the learner "
        "with the English phrase they need when they get stuck. At the end, praise them and recap the phrases.\n"
        + vocab
    )


# --- entry point -------------------------------------------------------------------------

def session_plan(kind: str, item_id: str | None, known: list[str], screen: bool = True) -> tuple[str, list[dict] | None]:
    """Instructions to append to the persona, and the tools for this activity."""
    known = sanitize_known(known)
    if kind == "unit" and (unit := get_unit(item_id)):
        return lesson_instructions(unit, known, screen), lesson_tools(unit, screen)
    if kind == "song" and (unit := get_unit(item_id)) and has_song(unit["id"], screen):
        return song_instructions(unit, screen), song_tools(unit, screen)
    if kind == "review":
        words = review_words(known)
        return review_instructions(words, screen), review_tools(words, screen)
    if kind == "chat":
        return chat_instructions(get_conversation(item_id), known), None
    return "", None
