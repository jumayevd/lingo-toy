"""Generate each unit's song from web/curriculum.json with Gemini text-to-speech (it can sing),
and save it as web/songs/<unit>.mp3. Run once after editing songs; the MP3s are static files.

    .venv\\Scripts\\python scripts\\make_songs.py            # only missing songs
    .venv\\Scripts\\python scripts\\make_songs.py --force    # regenerate all
    .venv\\Scripts\\python scripts\\make_songs.py colours    # just one unit

Needs GEMINI_API_KEY and PyAV (installed with server/requirements-local.txt).
"""

import argparse
import asyncio
import io
import json
import sys
from pathlib import Path

import av
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from toy_server.providers.gemini import GeminiTTS  # noqa: E402

CURRICULUM = ROOT / "web" / "curriculum.json"
OUT_DIR = ROOT / "web" / "songs"
VOICE = "Puck"
RATE = 24000


def style_for(song: dict) -> str:
    return (
        "Sing this children's song cheerfully and in tune, to the melody of "
        f"'{song['melody']}', with a steady, bouncy rhythm and clear English pronunciation. "
        "Sing every line exactly as written, once."
    )


def to_mp3(pcm: bytes, rate: int) -> bytes:
    samples = np.frombuffer(pcm, dtype=np.int16).reshape(1, -1)
    buf = io.BytesIO()
    with av.open(buf, "w", format="mp3") as out:
        stream = out.add_stream("libmp3lame", rate=rate, layout="mono")
        stream.bit_rate = 64000
        frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
        frame.sample_rate = rate
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()


async def make(unit: dict) -> None:
    song = unit["song"]
    tts = GeminiTTS("gemini-3.8-flash-tts", None, VOICE, style_for(song))
    lyrics = "\n".join(line["en"] for line in song["lines"])
    pcm = b"".join([chunk async for chunk in tts.stream(lyrics)])
    mp3 = to_mp3(pcm, RATE)
    path = OUT_DIR / f"{unit['id']}.mp3"
    path.write_bytes(mp3)
    print(f"{unit['id']:10} {len(pcm) / 2 / RATE:5.1f}s  {len(mp3) // 1024} KB  -> {path.relative_to(ROOT)}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("units", nargs="*", help="unit ids (default: all)")
    parser.add_argument("--force", action="store_true", help="regenerate songs that already exist")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    units = json.loads(CURRICULUM.read_text(encoding="utf-8"))["units"]
    for unit in units:
        if args.units and unit["id"] not in args.units:
            continue
        if (OUT_DIR / f"{unit['id']}.mp3").exists() and not args.force:
            print(f"{unit['id']:10} exists, skipping (use --force)")
            continue
        for attempt in range(1, 4):  # the TTS stream occasionally stalls; retry
            try:
                await asyncio.wait_for(make(unit), timeout=90)
                break
            except (asyncio.TimeoutError, Exception) as exc:
                print(f"{unit['id']:10} attempt {attempt} failed: {exc!r}"[:200])


if __name__ == "__main__":
    asyncio.run(main())
