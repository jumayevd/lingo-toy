"""Voice-only lessons for the toy (no screen).

The toy starts the learner's next unfinished unit when it connects. Lingo gives stars by calling
award_star, plays the unit's song through the toy's speaker with play_song, and switches topics
with switch_unit when the learner asks for something else. Progress is saved per device.
"""

from . import lessons
from .progress_store import DeviceProgress


class ToyLessons:
    def __init__(self, progress: DeviceProgress) -> None:
        self.progress = progress
        self.unit: dict = progress.next_unit()

    def plan(self) -> tuple[str, list[dict]]:
        """Instructions to append to the persona, and the tools, for the current unit."""
        text, tools = lessons.session_plan("unit", self.unit["id"], self.progress.known_words(), screen=False)
        units = lessons.load_curriculum()["units"]
        menu = "\n".join(
            f'- {u["id"]}: {u["title"]}' + (" (finished)" if self.progress.is_done(u["id"]) else "") for u in units
        )
        text += (
            "\n\n# Other topics\n"
            "The learner can ask for another topic, or for a song from another topic. Units (id: title):\n"
            f"{menu}\n"
            "- When the learner wants a different unit, or wants to continue after unit_complete, call switch_unit "
            "with its id. A new lesson for that unit starts right after, so just say a short goodbye to this topic."
        )
        decls = (tools or [{"function_declarations": []}])[0]["function_declarations"] + [{
            "name": "switch_unit",
            "description": "Start a lesson on another unit.",
            "parameters": {
                "type": "object",
                "properties": {"unit_id": {"type": "string", "enum": [u["id"] for u in units]}},
                "required": ["unit_id"],
            },
        }]
        return text, [{"function_declarations": decls}]

    def has_song(self) -> bool:
        return lessons.has_song_audio(self.unit["id"])

    def song_path(self):
        return lessons.song_path(self.unit["id"])

    def switch(self, unit_id: str) -> dict:
        unit = lessons.get_unit(unit_id)
        if not unit:
            return {"ok": False, "error": "unknown unit"}
        self.unit = unit
        return {"ok": True, "unit": unit["title"]}

    def run_tool(self, name: str, args: dict) -> dict:
        """Tools that only change saved progress (play_song and switch_unit are handled by the engine)."""
        if name == "award_star":
            word = next((w for w in self.unit["words"] if w["en"].lower() == str(args.get("word", "")).lower()), None)
            if not word:
                return {"ok": False, "error": "that word is not in this unit"}
            new = self.progress.add_star(word["en"])
            return {
                "ok": True,
                "new_star": new,
                "unit_stars": self.progress.unit_stars(self.unit),
                "unit_words": len(self.unit["words"]),
            }
        if name == "unit_complete":
            self.progress.complete_unit(self.unit["id"])
            nxt = self.progress.next_unit()
            return {"ok": True, "next_unit": {"id": nxt["id"], "title": nxt["title"]}}
        if name == "practice_complete":
            self.progress.practised_song(self.unit["id"])
            return {"ok": True}
        return {"ok": False, "error": f"unknown tool {name}"}
