"""Encode the PNG frames that capture.mjs pipes in (4-byte length + PNG each) into Lingo-concept.mp4,
with build/audio.wav as the soundtrack.

    python encode.py 30 < frames             (what capture.mjs runs)
    python encode.py 30 --from old.mp4       re-encode the frames of an earlier render
"""

import io
import struct
import sys
import wave
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "Lingo-concept.mp4"
fps = int(sys.argv[1]) if len(sys.argv) > 1 else 30
source = sys.argv[sys.argv.index("--from") + 1] if "--from" in sys.argv else None


def piped_frames():
    stdin = sys.stdin.buffer
    while (head := stdin.read(4)) and len(head) == 4:
        png = stdin.read(struct.unpack("<I", head)[0])
        with av.open(io.BytesIO(png), format="png_pipe") as img:
            yield next(img.decode(video=0))


def file_frames(path):
    with av.open(path) as f:
        yield from f.decode(video=0)


tmp = OUT.with_suffix(".tmp.mp4")
container = av.open(str(tmp), "w", options={"movflags": "faststart"})
video = container.add_stream("libx264", rate=fps, options={"crf": "20", "preset": "slow", "profile": "high"})
video.width, video.height, video.pix_fmt = 1920, 1080, "yuv420p"
video.time_base = Fraction(1, fps)
audio = container.add_stream("aac", rate=48000, layout="mono")
audio.bit_rate = 160000

n = 0
for frame in (file_frames(source) if source else piped_frames()):
    frame = frame.reformat(format="yuv420p")
    frame.pts, frame.time_base = n, Fraction(1, fps)
    frame.pict_type = av.video.frame.PictureType.NONE  # decoded images say "I"; let x264 choose
    for packet in video.encode(frame):
        container.mux(packet)
    n += 1
for packet in video.encode(None):
    container.mux(packet)

with wave.open(str(HERE / "build" / "audio.wav")) as w:
    pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16)
pcm = pcm[: int(n / fps * 48000)]
for i in range(0, len(pcm), 1024):
    af = av.AudioFrame.from_ndarray(pcm[i:i + 1024].reshape(1, -1), format="s16", layout="mono")
    af.sample_rate, af.pts, af.time_base = 48000, i, Fraction(1, 48000)
    for packet in audio.encode(af):
        container.mux(packet)
for packet in audio.encode(None):
    container.mux(packet)
container.close()
tmp.replace(OUT)
print(f"{OUT.name}: {n} frames, {n / fps:.1f}s, {OUT.stat().st_size / 1e6:.1f} MB")
