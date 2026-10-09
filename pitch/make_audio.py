r"""Build the video's soundtrack and timeline from the recorded lines (pitch/voice, see make_voice.py).

    .venv\Scripts\python pitch\make_audio.py

Writes pitch/build/audio.wav + audio.mp3 (the soundtrack) and pitch/build/timeline.js (scene and line
times, song syllables, Lingo's mouth movement per frame), which lingo-video.html reads.
"""

import io
import json
import sys
import wave
from pathlib import Path

import av
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = HERE / "build"
sys.path.insert(0, str(ROOT / "scripts"))
import render_toy_songs as songs  # noqa: E402

FS = 48000
FPS = 30
RNG = np.random.default_rng(3)

# What each line says, for the on-screen captions (Uzbek, with an English subtitle).
TEXT = {
    "u1": ("Salom, Lingo! Qalaysan?", "Hi, Lingo! How are you?"),
    "l1": ("Salom! Men Lingoman. Bugun mevalarni o'rganamiz!", "Hi! I'm Lingo. Today we're learning fruits!"),
    "l2": ("Olma inglizchada apple bo'ladi. Qani, ayting: apple!", "“Olma” is “apple” in English. Your turn: apple!"),
    "u2": ("Apple!", "Apple!"),
    "l3": ("Zo'r! Juda chiroyli talaffuz! Mana sizga yulduzcha!", "Great! Lovely pronunciation! Here's a star!"),
    "l4": ("Endi birga qo'shiq aytamiz!", "Now let's sing together!"),
}


# ---------- loading ----------

def load(path: Path) -> np.ndarray:
    with av.open(str(path)) as f:
        rs = av.AudioResampler(format="flt", layout="mono", rate=FS)
        chunks = [r.to_ndarray().ravel() for fr in f.decode(audio=0) for r in rs.resample(fr)]
        chunks += [r.to_ndarray().ravel() for r in rs.resample(None)]
    return np.concatenate(chunks).astype(np.float64)


def upsample(x: np.ndarray, rate: int) -> np.ndarray:
    n = int(len(x) * FS / rate)
    return np.interp(np.arange(n) * rate / FS, np.arange(len(x)), x)


def trim(x: np.ndarray, floor: float = 0.01) -> np.ndarray:
    """Cut silence off both ends (keeps 40 ms either side)."""
    idx = np.nonzero(np.abs(x) > floor)[0]
    if not len(idx):
        return x
    pad = int(0.04 * FS)
    return x[max(0, idx[0] - pad): idx[-1] + pad]


def add(out: np.ndarray, at: float, sig: np.ndarray, gain: float = 1.0) -> None:
    i = int(round(at * FS))
    j = min(len(out), i + len(sig))
    if i < len(out):
        out[i:j] += gain * sig[: j - i]


# ---------- sound design ----------

def t_(dur):
    return np.arange(int(dur * FS)) / FS


def pluck(freq: float, dur: float) -> np.ndarray:
    """Karplus-Strong string: a soft ukulele-like pluck."""
    n = int(dur * FS)
    period = int(FS / freq)
    buf = RNG.uniform(-1, 1, period)
    buf = np.convolve(buf, np.ones(4) / 4, mode="same")
    out = np.empty(n)
    for i in range(n):
        out[i] = buf[i % period]
        buf[i % period] = 0.4985 * (buf[i % period] + buf[(i + 1) % period])
    return out * np.exp(-t_(dur) / 1.2)


def pad(freqs, dur: float) -> np.ndarray:
    t = t_(dur)
    sig = sum(np.sin(2 * np.pi * f * d * t) for f in freqs for d in (0.997, 1.003))
    env = np.minimum(1, t / 0.6) * np.minimum(1, (dur - t) / 0.6)
    return sig * env / (2 * len(freqs))


def kick() -> np.ndarray:
    t = t_(0.35)
    f = 50 + 70 * np.exp(-t / 0.04)
    return np.sin(2 * np.pi * np.cumsum(f) / FS) * np.exp(-t / 0.12)


def shaker() -> np.ndarray:
    t = t_(0.08)
    n = RNG.uniform(-1, 1, len(t))
    n = np.diff(n, prepend=0)  # brighter
    return n * np.exp(-t / 0.02)


def noise_sweep(dur: float, up: bool = True) -> np.ndarray:
    """A whoosh: noise through a lowpass whose cutoff sweeps."""
    n = int(dur * FS)
    x = RNG.uniform(-1, 1, n)
    cut = np.linspace(0.02, 0.35, n) if up else np.linspace(0.35, 0.02, n)
    y = np.empty(n)
    acc = 0.0
    for i in range(n):
        acc += cut[i] * (x[i] - acc)
        y[i] = acc
    env = np.sin(np.pi * np.linspace(0, 1, n)) ** 2
    return y * env * 2.2


def tone(freq: float, dur: float, decay: float) -> np.ndarray:
    t = t_(dur)
    return (np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(4 * np.pi * freq * t)) * np.exp(-t / decay) * np.minimum(1, t / 0.004)


def tap() -> np.ndarray:
    t = t_(0.12)
    thump = np.sin(2 * np.pi * 140 * t) * np.exp(-t / 0.025)
    click = RNG.uniform(-1, 1, len(t)) * np.exp(-t / 0.004)
    return 0.8 * thump + 0.35 * click


def blip(up: bool = True) -> np.ndarray:
    a, b = (660, 990) if up else (990, 660)
    out = np.zeros(int(0.32 * FS))
    add(out, 0, tone(a, 0.2, 0.06), 0.5)
    add(out, 0.09, tone(b, 0.22, 0.08), 0.5)
    return out


def sparkle() -> np.ndarray:
    out = np.zeros(int(1.4 * FS))
    for i, f in enumerate([1047, 1319, 1568, 2093, 2637]):
        add(out, i * 0.055, tone(f, 1.0, 0.25), 0.28)
    return out


def pop() -> np.ndarray:
    t = t_(0.14)
    f = 300 + 500 * np.exp(-t / 0.03)
    return np.sin(2 * np.pi * np.cumsum(f) / FS) * np.exp(-t / 0.05)


NOTE = lambda m: 440 * 2 ** ((m - 69) / 12)  # noqa: E731


def music_bed(dur: float) -> np.ndarray:
    """Gentle C-major loop: pad, plucked arpeggio, soft kick and shaker (gain shaped later)."""
    out = np.zeros(int(dur * FS) + FS)
    spb = 60 / 96
    prog = [(48, [60, 64, 67, 72]), (45, [57, 60, 64, 69]), (41, [53, 57, 60, 65]), (43, [55, 59, 62, 67])]
    pattern = [0, 2, 1, 3, 2, 1, 3, 2]  # arpeggio order per eighth
    bar_len = 4 * spb
    bars = int(dur / bar_len) + 1
    plucks = {}
    for b in range(bars):
        root, chord = prog[b % 4]
        t0 = b * bar_len
        add(out, t0, pad([NOTE(m) for m in chord[:3]], bar_len + 0.6), 0.10)
        add(out, t0, tone(NOTE(root), bar_len, 1.0), 0.16)
        for e, k in enumerate(pattern):
            m = chord[k] + 12
            if m not in plucks:
                plucks[m] = pluck(NOTE(m), 1.6)
            add(out, t0 + e * spb / 2, plucks[m], 0.11 if e % 2 == 0 else 0.08)
        for q in range(4):
            if q in (0, 2):
                add(out, t0 + q * spb, kick(), 0.22)
            add(out, t0 + q * spb + spb / 2, shaker(), 0.05)
    return out[: int(dur * FS)]


def envelope(points, n: int) -> np.ndarray:
    """Piecewise-linear gain from [(time, gain), ...]."""
    ts, gs = zip(*points)
    return np.interp(np.arange(n) / FS, ts, gs)


# ---------- the cut ----------

def voice(line_id: str) -> np.ndarray:
    with wave.open(str(HERE / "voice" / f"{line_id}.wav")) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16) / 32768
        return trim(upsample(pcm, w.getframerate()))


def main() -> None:
    BUILD.mkdir(exist_ok=True)
    clips = {k: voice(k) for k in TEXT}
    dur = {k: len(v) / FS for k, v in clips.items()}

    scenes, lines, sfx = {}, [], []
    t = 0.0
    scenes["intro"] = t
    t = 5.2
    scenes["noscreen"] = t
    t = 9.0
    scenes["chat"] = t

    def say(line_id, at):
        who = "lingo" if line_id.startswith("l") else "learner"
        lines.append({"id": line_id, "who": who, "start": round(at, 3), "end": round(at + dur[line_id], 3),
                      "uz": TEXT[line_id][0], "en": TEXT[line_id][1]})
        return at + dur[line_id]

    events = {}
    t += 0.8
    events["tap1"] = t
    sfx.append(("tap", t))
    sfx.append(("blip", t + 0.05))
    t = say("u1", t + 0.35)
    events["think1"] = t + 0.1
    t = say("l1", t + 0.6)
    t = say("l2", t + 0.45)
    events["card"] = lines[-1]["start"] + 0.2
    sfx.append(("pop", events["card"]))
    events["tap2"] = t + 0.45
    sfx.append(("tap", events["tap2"]))
    sfx.append(("blip", events["tap2"] + 0.05))
    t = say("u2", events["tap2"] + 0.35)
    events["think2"] = t + 0.08
    t = say("l3", t + 0.45)
    events["star"] = lines[-1]["start"] + dur["l3"] * 0.62
    sfx.append(("sparkle", events["star"]))
    t = say("l4", t + 0.45)

    # The song: part 1 of the toy's sing-along (Lingo sings with the band), first two lines.
    t += 0.6
    scenes["song"] = t
    sfx.append(("whoosh", t - 0.35))
    fruits = next(u for u in json.loads((ROOT / "web" / "curriculum.json").read_text(encoding="utf-8"))["units"]
                  if u["id"] == "fruits")
    song = {**fruits["song"], "lines": fruits["song"]["lines"][:2]}
    spb = 60 / song["bpm"]
    beats = sum(b for line in song["lines"] for _, _, b in line["notes"])
    vocal24 = songs.decode_mp3(ROOT / "web" / "songs" / "fruits-vocal.mp3") * 1.1
    keep = int((beats * spb + 0.25) * songs.FS)
    vocal24 = vocal24[:keep] * np.minimum(1, np.linspace(keep / songs.FS, 0, keep) / 0.25)
    part = songs.render_part(song, vocal24, guide=0.3)
    part = np.tanh(part * 0.9)
    part = upsample(part, songs.FS)
    song_start = t + 0.5
    song_audio = (song_start, part * 0.95)
    vocal_only = (song_start + 4 * spb, upsample(vocal24, songs.FS))
    syl, beat = [], 0.0
    for li, line in enumerate(song["lines"]):
        for text, _, b in line["notes"]:
            syl.append({"line": li, "text": text, "start": round(song_start + (4 + beat) * spb, 3),
                        "end": round(song_start + (4 + beat + b) * spb, 3)})
            beat += b
    song_info = {"start": song_start, "countin": round(song_start, 3), "spb": spb,
                 "lines": [{"en": l["en"], "uz": l["uz"]} for l in song["lines"]], "syllables": syl}
    t = song_start + len(part) / FS - 0.6

    scenes["inside"] = t
    sfx.append(("whoosh", t - 0.35))
    for i in range(6):
        sfx.append(("tick", t + 1.2 + i * 0.55))
    events["cloud"] = t + 5.0
    sfx.append(("blip", events["cloud"]))
    t += 11.0
    scenes["learn"] = t
    sfx.append(("whoosh", t - 0.35))
    for i in range(8):
        sfx.append(("tick", t + 0.6 + i * 0.16))
    t += 8.0
    scenes["outro"] = t
    sfx.append(("whoosh", t - 0.35))
    sfx.append(("sparkle", t + 1.0))
    total = t + 7.5
    scenes["end"] = total

    n = int(total * FS)
    voice_bus = np.zeros(n)
    lingo_bus = np.zeros(n)  # Lingo's voice only, for the mouth
    for line in lines:
        add(voice_bus, line["start"], clips[line["id"]], 0.95)
        if line["who"] == "lingo":
            add(lingo_bus, line["start"], clips[line["id"]])
    add(lingo_bus, *vocal_only)

    # Music bed: full in the intro, ducked under speech, out for the song, back for the rest.
    bed = music_bed(total)
    pts = [(0, 0), (0.8, 0.9), (scenes["chat"] - 0.3, 0.9), (scenes["chat"] + 0.4, 0.42)]
    for line in lines:
        pts += [(line["start"] - 0.25, 0.42), (line["start"], 0.16), (line["end"], 0.16), (line["end"] + 0.35, 0.42)]
    pts += [(scenes["song"] - 0.2, 0.3), (song_start + 0.2, 0.0), (scenes["inside"] - 0.4, 0.0), (scenes["inside"] + 0.6, 0.85),
            (total - 2.5, 0.85), (total - 0.2, 0.0), (total, 0.0)]
    pts.sort()
    bed *= envelope(pts, n)

    fx = np.zeros(n)
    bank = {"tap": (tap(), 0.0), "blip": (blip(), 0.32), "pop": (pop(), 0.35), "sparkle": (sparkle(), 0.55),
            "whoosh": (noise_sweep(0.7), 0.16), "tick": (tone(1568, 0.25, 0.05), 0.12)}
    for name, at in sfx:
        sig, g = bank[name]
        add(fx, at, sig, g)

    music = np.zeros(n)
    add(music, *song_audio)
    # Final chord swell for the outro.
    add(music, scenes["outro"] + 0.9, pad([NOTE(60), NOTE(64), NOTE(67), NOTE(72)], 5.5), 0.25)

    mix = voice_bus + bed + fx + music
    mix = np.tanh(mix * 1.1) / np.tanh(1.1)
    mix *= 0.9 / np.abs(mix).max()

    pcm = (mix * 32767).astype(np.int16)
    with wave.open(str(BUILD / "audio.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(FS)
        w.writeframes(pcm.tobytes())
    buf = io.BytesIO()
    with av.open(buf, "w", format="mp3") as out:
        st = out.add_stream("libmp3lame", rate=FS, layout="mono")
        st.bit_rate = 128000
        fr = av.AudioFrame.from_ndarray(pcm.reshape(1, -1), format="s16", layout="mono")
        fr.sample_rate = FS
        for p in st.encode(fr):
            out.mux(p)
        for p in st.encode(None):
            out.mux(p)
    (BUILD / "audio.mp3").write_bytes(buf.getvalue())

    # Lingo's mouth: loudness of its voice per video frame, 0..1.
    hop = FS // FPS
    frames = int(total * FPS) + 1
    rms = np.array([np.sqrt(np.mean(lingo_bus[i * hop:(i + 1) * hop] ** 2)) if i * hop < n else 0 for i in range(frames)])
    mouth = np.clip(rms / (np.percentile(rms[rms > 0.01], 90) if (rms > 0.01).any() else 1), 0, 1)
    mouth = np.convolve(mouth, [0.25, 0.5, 0.25], mode="same")

    timeline = {"fps": FPS, "duration": round(total, 3), "scenes": {k: round(v, 3) for k, v in scenes.items()},
                "events": {k: round(v, 3) for k, v in events.items()}, "lines": lines, "song": song_info,
                "mouth": [round(float(m), 2) for m in mouth]}
    (BUILD / "timeline.js").write_text("window.TL = " + json.dumps(timeline, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"{total:.1f}s  scenes: " + ", ".join(f"{k} {v:.1f}" for k, v in scenes.items()))


if __name__ == "__main__":
    main()
