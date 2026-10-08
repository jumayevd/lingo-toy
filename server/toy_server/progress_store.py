"""Per-device learning progress for toys: stars per word, finished units, practised songs.

Stored as one small JSON file per device under PROGRESS_DIR (default: data/progress). The web app
keeps its own progress in the browser.
"""

import json
import re
import threading
import time
from pathlib import Path

from . import lessons

_lock = threading.Lock()


def _safe_name(device_id: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", device_id)[:64].strip("._")
    return name or "unknown"


class DeviceProgress:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict = {"stars": {}, "done": {}, "songs": {}}
        if path.is_file():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass  # unreadable file: start fresh rather than fail the session

    def save(self) -> None:
        with _lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)

    def has_star(self, word: str) -> bool:
        return word in self.data["stars"]

    def known_words(self) -> list[str]:
        return list(self.data["stars"])

    def add_star(self, word: str) -> bool:
        if self.has_star(word):
            return False
        self.data["stars"][word] = int(time.time())
        self.save()
        return True

    def unit_stars(self, unit: dict) -> int:
        return sum(self.has_star(w["en"]) for w in unit["words"])

    def complete_unit(self, unit_id: str) -> None:
        self.data["done"][unit_id] = int(time.time())
        self.save()

    def is_done(self, unit_id: str) -> bool:
        return unit_id in self.data["done"]

    def practised_song(self, unit_id: str) -> None:
        self.data["songs"][unit_id] = int(time.time())
        self.save()

    def next_unit(self) -> dict:
        units = lessons.load_curriculum()["units"]
        return next((u for u in units if not self.is_done(u["id"])), units[0])


def for_device(device_id: str, directory: Path) -> DeviceProgress:
    return DeviceProgress(directory / f"{_safe_name(device_id)}.json")
