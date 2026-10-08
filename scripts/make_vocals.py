"""Make Lingo's singing voice for each song: every syllable is sung exactly on its note.

Each word is spoken by Kokoro (a free local voice), analysed with the WORLD vocoder (pitch,
spectrum, aperiodicity), and resynthesised at the note's pitch and length: consonants keep
their natural length, the vowel is stretched to fill the note, with a short glide from the
previous note and a gentle vibrato on long notes. The result is placed on the song's beat grid,
so web/music.js can play it in sync with the band.

    .venv\\Scripts\\python scripts\\make_vocals.py            # all songs
    .venv\\Scripts\\python scripts\\make_vocals.py colours    # one song

Needs requirements-local.txt (kokoro, av) plus pyworld. Output: web/songs/<unit>-vocal.mp3
"""

import argparse
import io
import json
import re
import sys
from functools import lru_cache
from pathlib import Path

import av
import numpy as np
import pyworld as pw

ROOT = Path(__file__).resolve().parent.parent
CURRICULUM = ROOT / "web" / "curriculum.json"
OUT_DIR = ROOT / "web" / "songs"
FS = 24000
FRAME_MS = 5.0
VOICE = "af_heart"
NOTE_FILL = 0.92  # sing 92% of each note, leaving a tiny breath before the next

NOTE_RE = re.compile(r"^([A-G])(#|b)?(-?\d)$")
STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def midi_of(name: str) -> int:
    m = NOTE_RE.match(name)
    return 12 * (int(m[3]) + 1) + STEPS[m[1]] + (1 if m[2] == "#" else -1 if m[2] == "b" else 0)


def hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


_pipeline = None


def speak(word: str) -> np.ndarray:
    """Spoken audio for one word, trimmed of silence."""
    global _pipeline
    if _pipeline is None:
        from kokoro import KPipeline

        _pipeline = KPipeline(lang_code="a")
    parts = [np.asarray(a, dtype=np.float64) for _, _, a in _pipeline(word, voice=VOICE, speed=0.95) if a is not None]
    x = np.concatenate(parts) if parts else np.zeros(1)
    level = np.abs(x)
    idx = np.where(level > 0.02 * level.max())[0]
    return x[max(0, idx[0] - 120): idx[-1] + 240] if len(idx) else x


@lru_cache(maxsize=None)
def analyse(word: str):
    x = speak(word)
    f0, t = pw.harvest(x, FS, frame_period=FRAME_MS, f0_floor=70, f0_ceil=600)
    sp = pw.cheaptrick(x, f0, t, FS)
    ap = pw.d4c(x, f0, t, FS)
    return f0, sp, ap


def spoken_word(syllables: list[str]) -> str:
    """The word to speak for these syllables ("yel", "low" -> "yellow"; "E-" -> "E")."""
    word = "".join(syllables)
    word = re.sub(r"[^A-Za-z']", "", word)
    return word or "la"


def sing_part(f0, sp, ap, frames: slice, midi: float, prev_midi: float | None, seconds: float) -> np.ndarray:
    """Resynthesise one syllable's frames at `midi` pitch, `seconds` long."""
    f0p, spp, app = f0[frames], sp[frames], ap[frames]
    n_src = len(f0p)
    n_out = max(4, int(round(seconds * 1000 / FRAME_MS)))
    voiced = np.where(f0p > 0)[0]
    if len(voiced) == 0:  # no vowel detected: treat the middle as voiced
        voiced = np.arange(n_src // 3, max(n_src // 3 + 1, 2 * n_src // 3))
    v0, v1 = voiced[0], voiced[-1] + 1
    head = min(v0, int(n_out * 0.35))  # consonant onset keeps its length (up to 35% of the note)
    tail = min(n_src - v1, int(n_out * 0.2))
    body = max(1, n_out - head - tail)
    # Frame index map: onset as-is, vowel stretched, coda as-is.
    idx = np.concatenate([
        np.arange(v0 - head, v0),
        np.linspace(v0, v1 - 1, body),
        np.arange(v1, v1 + tail),
    ]).clip(0, n_src - 1)
    lo = np.floor(idx).astype(int)
    hi = np.minimum(lo + 1, n_src - 1)
    w = (idx - lo)[:, None]
    sp_out = np.ascontiguousarray((1 - w) * spp[lo] + w * spp[hi])
    ap_out = np.ascontiguousarray((1 - w) * app[lo] + w * app[hi])

    target = hz(midi)
    t = np.arange(len(idx)) * FRAME_MS / 1000
    pitch = np.full(len(idx), float(midi))
    if prev_midi is not None:  # short glide from the previous note
        glide = np.clip(t / 0.05, 0, 1)
        pitch = prev_midi + (midi - prev_midi) * (1 - (1 - glide) ** 2)
    vib_start = 0.2
    vibrato = 0.25 * np.sin(2 * np.pi * 5.5 * t) * np.clip((t - vib_start) / 0.15, 0, 1)
    f0_out = hz(pitch + vibrato)
    unvoiced = np.zeros(len(idx), dtype=bool)
    unvoiced[:head] = f0p[np.clip(np.arange(v0 - head, v0), 0, n_src - 1)] == 0
    unvoiced[head + body:] = f0p[np.clip(np.arange(v1, v1 + tail), 0, n_src - 1)] == 0
    f0_out[unvoiced] = 0
    y = pw.synthesize(np.ascontiguousarray(f0_out), sp_out, ap_out, FS, FRAME_MS)
    fade = min(len(y) // 4, int(0.008 * FS))
    if fade:
        y[:fade] *= np.linspace(0, 1, fade)
        y[-fade:] *= np.linspace(1, 0, fade)
    return y


def words_of(notes: list) -> list[list[int]]:
    """Group note indices into words (a syllable ending in a space or punctuation ends a word)."""
    groups, current = [], []
    for i, (syl, _, _) in enumerate(notes):
        current.append(i)
        if syl.endswith(" ") or i == len(notes) - 1 or re.search(r"[-,.!?]$", syl.strip()):
            groups.append(current)
            current = []
    return groups


def make_vocal(song: dict) -> np.ndarray:
    spb = 60 / song["bpm"]
    total_beats = sum(b for line in song["lines"] for _, _, b in line["notes"])
    out = np.zeros(int((total_beats * spb + 1.5) * FS))
    beat = 0.0
    prev_midi = None
    for line in song["lines"]:
        notes = line["notes"]
        starts = []
        for _, _, b in notes:
            starts.append(beat)
            beat += b
        for group in words_of(notes):
            word = spoken_word([notes[i][0] for i in group])
            f0, sp, ap = analyse(word)
            bounds = np.linspace(0, len(f0), len(group) + 1).astype(int)  # split long words evenly by syllable
            for k, i in enumerate(group):
                syl, note, beats = notes[i]
                midi = midi_of(note)
                y = sing_part(f0, sp, ap, slice(bounds[k], max(bounds[k] + 2, bounds[k + 1])), midi, prev_midi, beats * spb * NOTE_FILL)
                at = int(starts[i] * spb * FS)
                end = min(len(out), at + len(y))
                out[at:end] += y[: end - at]
                prev_midi = midi
    peak = np.abs(out).max() or 1
    return (out / peak * 0.85).astype(np.float32)


def to_mp3(samples: np.ndarray) -> bytes:
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16).reshape(1, -1)
    buf = io.BytesIO()
    with av.open(buf, "w", format="mp3") as out:
        stream = out.add_stream("libmp3lame", rate=FS, layout="mono")
        stream.bit_rate = 64000
        frame = av.AudioFrame.from_ndarray(pcm, format="s16", layout="mono")
        frame.sample_rate = FS
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("units", nargs="*")
    parser.add_argument("--wav", action="store_true", help="also write a WAV next to the MP3")
    args = parser.parse_args()
    units = json.loads(CURRICULUM.read_text(encoding="utf-8"))["units"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for unit in units:
        if args.units and unit["id"] not in args.units:
            continue
        vocal = make_vocal(unit["song"])
        mp3 = to_mp3(vocal)
        path = OUT_DIR / f"{unit['id']}-vocal.mp3"
        path.write_bytes(mp3)
        if args.wav:
            import wave

            with wave.open(str(path.with_suffix(".wav")), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(FS)
                w.writeframes((vocal * 32767).astype(np.int16).tobytes())
        print(f"{unit['id']:10} {len(vocal) / FS:5.1f}s  {len(mp3) // 1024} KB -> {path.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
