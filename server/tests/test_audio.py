import numpy as np

from toy_server import audio


def tone(rate: int, seconds: float) -> bytes:
    t = np.arange(int(rate * seconds)) / rate
    return (np.sin(2 * np.pi * 440 * t) * 10000).astype(np.int16).tobytes()


def test_resample_changes_length_proportionally():
    pcm = tone(24000, 1.0)
    out = audio.resample(pcm, 24000, 16000)
    assert abs(len(out) // 2 - 16000) <= 1


def test_wav_roundtrip():
    pcm = tone(16000, 0.25)
    back, rate = audio.wav_to_pcm16(audio.pcm16_to_wav(pcm, 16000))
    assert rate == 16000 and back == pcm


def test_chunks_are_small_and_complete():
    pcm = tone(24000, 1.0)
    frames = list(audio.chunks(pcm, 24000, ms=40))
    assert all(len(f) <= 1920 for f in frames)
    assert b"".join(frames) == pcm
