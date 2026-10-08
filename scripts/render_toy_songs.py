"""Render the toy's songs (web/songs/<unit>.mp3): the same arrangement as web/music.js, offline.

The toy has no screen, so each file holds both parts of the sing-along back to back:
  1. count-in, Lingo sings with the band (its vocal from make_vocals.py, guide melody quiet)
  2. a "your turn" chime, count-in, the band with the guide melody for the child to sing

    .venv\\Scripts\\python scripts\\render_toy_songs.py           # all songs with a vocal
    .venv\\Scripts\\python scripts\\render_toy_songs.py colours
"""

import argparse
import io
import json
import re
from pathlib import Path

import av
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
CURRICULUM = ROOT / "web" / "curriculum.json"
SONGS = ROOT / "web" / "songs"
FS = 24000
RNG = np.random.default_rng(7)

NOTE_RE = re.compile(r"^([A-G])(#|b)?(-?\d)$")
STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
CHORDS = [  # same harmony as music.js
    ("C", [0, 4, 7], 48, 0.3),
    ("F", [5, 9, 0], 41, 0.1),
    ("G", [7, 11, 2], 43, 0.15),
    ("Am", [9, 0, 4], 45, 0.0),
]


def midi_of(name: str) -> int:
    m = NOTE_RE.match(name)
    return 12 * (int(m[3]) + 1) + STEPS[m[1]] + (1 if m[2] == "#" else -1 if m[2] == "b" else 0)


def hz(midi):
    return 440.0 * 2 ** ((np.asarray(midi) - 69) / 12)


def envelope(n: int, attack: float, release: float) -> np.ndarray:
    a = max(1, int(attack * FS))
    r = max(1, int(release * FS))
    env = np.ones(n)
    env[:a] = np.linspace(0, 1, min(a, n))[: min(a, n)]
    if r < n:
        env[-r:] *= np.exp(np.linspace(0, -6, r))
    return env


def add(out: np.ndarray, at: float, sig: np.ndarray, gain: float) -> None:
    i = int(at * FS)
    if i >= len(out):
        return
    j = min(len(out), i + len(sig))
    out[i:j] += gain * sig[: j - i]


def tri(freq, n):
    phase = np.cumsum(np.full(n, freq) / FS) if np.isscalar(freq) else np.cumsum(freq / FS)
    return 2 * np.abs(2 * (phase % 1) - 1) - 1


def sine(freq, n):
    phase = np.cumsum(np.full(n, freq) / FS) if np.isscalar(freq) else np.cumsum(freq / FS)
    return np.sin(2 * np.pi * phase)


def lead(dur: float, midi: int) -> np.ndarray:
    n = int((dur + 0.35) * FS)
    t = np.arange(n) / FS
    f = hz(midi) * (1 + 0.006 * np.sin(2 * np.pi * 5.5 * t) * np.clip(t / max(dur, 0.01), 0, 1) * (dur > 0.45))
    sig = tri(f, n) + 0.25 * sine(2 * f, n)
    env = envelope(n, 0.02, min(0.35, dur * 0.6) + 0.3)
    env[int(dur * FS):] *= np.exp(-np.arange(n - int(dur * FS)) / (0.08 * FS))
    return sig * env


def pad(dur: float, pcs) -> np.ndarray:
    n = int((dur + 0.3) * FS)
    sig = sum(sine(hz(60 + pc - (12 if pc > 7 else 0)), n) for pc in pcs)
    return sig * envelope(n, 0.12, 0.3)


def bass(dur: float, midi: int) -> np.ndarray:
    n = int((dur + 0.1) * FS)
    return tri(hz(midi), n) * envelope(n, 0.01, dur * 0.6)


def kick() -> np.ndarray:
    n = int(0.3 * FS)
    t = np.arange(n) / FS
    f = 48 + (140 - 48) * np.exp(-t / 0.04)
    return sine(f, n) * np.exp(-t / 0.07)


def noise_hit(decay: float, highpass: bool) -> np.ndarray:
    n = int((decay + 0.05) * FS)
    x = RNG.uniform(-1, 1, n)
    x = np.diff(x, prepend=0) if highpass else x - np.convolve(x, np.ones(8) / 8, mode="same")
    return x * np.exp(-np.arange(n) / (decay / 3 * FS))


def click(accent: bool) -> np.ndarray:
    n = int(0.1 * FS)
    return sine(1568 if accent else 1175, n) * np.exp(-np.arange(n) / (0.02 * FS))


def pick_chord(events):
    best, best_score = CHORDS[0], -1.0
    for chord in CHORDS:
        score = chord[3] + sum(b * (1.5 if i == 0 else 1) for i, (m, b) in enumerate(events) if m % 12 in chord[1])
        if score > best_score:
            best, best_score = chord, score
    return best


def render_part(song: dict, vocal: np.ndarray | None, guide: float) -> np.ndarray:
    spb = 60 / song["bpm"]
    bar = song.get("beats_per_bar", 4)
    notes = [(midi_of(n), b) for line in song["lines"] for _, n, b in line["notes"]]
    total = int(np.ceil(sum(b for _, b in notes) / bar) * bar)
    start = bar * spb  # after the count-in
    out = np.zeros(int((start + total * spb + 2.0) * FS))

    for i in range(bar):
        add(out, i * spb, click(i == 0), 0.3 if i == 0 else 0.2)
    beat = 0.0
    events = []
    for midi, b in notes:
        if guide > 0:
            add(out, start + beat * spb, lead(b * spb, midi), 0.2 * guide)
        events.append((beat, midi, b))
        beat += b
    for b0 in range(0, total, bar):
        bar_events = [(m, d) for (bt, m, d) in events if b0 <= bt < b0 + bar] or [(60, 1)]
        _, pcs, root, _ = pick_chord(bar_events)
        t = start + b0 * spb
        add(out, t, pad(bar * spb, pcs), 0.045)
        add(out, t, bass(spb * (1.5 if bar == 3 else 1.8), root), 0.32)
        add(out, t + 2 * spb, bass(spb * (0.9 if bar == 3 else 1.6), root + 7), 0.32)
    for i in range(total):
        t = start + i * spb
        pos = i % bar
        if pos == 0 or (bar == 4 and pos == 2):
            add(out, t, kick(), 0.55)
        if (bar == 4 and pos in (1, 3)) or (bar == 3 and pos == 2):
            add(out, t, noise_hit(0.13, False), 0.3)
        add(out, t, noise_hit(0.035, True), 0.06)
        add(out, t + spb / 2, noise_hit(0.035, True), 0.035)
    end = start + total * spb
    add(out, end, kick(), 0.55)
    add(out, end, pad(1.1, [0, 4, 7]), 0.045)
    add(out, end, bass(1.0, 36), 0.32)
    if vocal is not None:
        add(out, start, vocal, 1.0)
    return out


def chime() -> np.ndarray:
    n = int(0.9 * FS)
    t = np.arange(n) / FS
    a = sine(784, n) * np.exp(-t / 0.15)
    b = np.zeros(n)
    k = int(0.14 * FS)
    b[k:] = sine(1047, n - k) * np.exp(-t[: n - k] / 0.25)
    return 0.3 * (a + b)


def decode_mp3(path: Path) -> np.ndarray:
    with av.open(str(path)) as f:
        resampler = av.AudioResampler(format="flt", layout="mono", rate=FS)
        chunks = [r.to_ndarray().ravel() for frame in f.decode(audio=0) for r in resampler.resample(frame)]
    return np.concatenate(chunks)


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
    args = parser.parse_args()
    for unit in json.loads(CURRICULUM.read_text(encoding="utf-8"))["units"]:
        if args.units and unit["id"] not in args.units:
            continue
        vocal_path = SONGS / f"{unit['id']}-vocal.mp3"
        if not vocal_path.is_file():
            print(f"{unit['id']:10} no vocal yet (run make_vocals.py), skipping")
            continue
        vocal = decode_mp3(vocal_path) * 1.1
        lingo = render_part(unit["song"], vocal, guide=0.3)
        child = render_part(unit["song"], None, guide=1.0)
        mix = np.concatenate([lingo, np.zeros(int(0.3 * FS)), chime(), np.zeros(int(0.4 * FS)), child])
        mix = np.tanh(mix * 0.9)  # gentle limiter
        mix *= 0.89 / max(1e-6, np.abs(mix).max())
        mp3 = to_mp3(mix)
        (SONGS / f"{unit['id']}.mp3").write_bytes(mp3)
        print(f"{unit['id']:10} {len(mix) / FS:5.1f}s  {len(mp3) // 1024} KB")


if __name__ == "__main__":
    main()
