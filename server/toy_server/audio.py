"""PCM16 helpers. All audio inside the server is mono, 16-bit signed little-endian."""

import io
import wave

import numpy as np

INPUT_RATE = 16000   # what STT / Gemini Live expect
OUTPUT_RATE = 24000  # what Gemini Live / Gemini TTS / Kokoro produce

# Compressed formats browsers record with MediaRecorder (Chrome: webm/opus, Firefox: ogg/opus,
# Safari: mp4/aac), plus wav.
AUDIO_MIME = {"webm": "audio/webm", "ogg": "audio/ogg", "mp4": "audio/mp4", "wav": "audio/wav"}


def resample(pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    if src_rate == dst_rate or not pcm:
        return pcm
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    n_out = int(round(len(samples) * dst_rate / src_rate))
    if n_out == 0:
        return b""
    x_old = np.arange(len(samples))
    x_new = np.linspace(0, len(samples) - 1, n_out)
    return np.interp(x_new, x_old, samples).astype(np.int16).tobytes()


def float_to_pcm16(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16).tobytes()


def pcm16_to_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def wav_to_pcm16(data: bytes) -> tuple[bytes, int]:
    """Decode a WAV file to mono PCM16, returning (pcm, sample_rate)."""
    with wave.open(io.BytesIO(data), "rb") as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError(f"expected 16-bit WAV, got {width * 8}-bit")
    if channels > 1:
        samples = np.frombuffer(frames, dtype=np.int16).reshape(-1, channels)
        frames = samples.mean(axis=1).astype(np.int16).tobytes()
    return frames, rate


def decode_to_pcm16(data: bytes, rate: int = INPUT_RATE) -> bytes:
    """Decode any compressed audio file to mono PCM16 at `rate`.

    Only needed for speech-to-text providers that can't take files directly. Uses PyAV
    (installed with requirements-local.txt), imported lazily so cloud deployments don't need it.
    """
    try:
        import av
    except ImportError as exc:
        raise RuntimeError("decoding compressed audio needs PyAV: pip install av") from exc

    out = bytearray()
    with av.open(io.BytesIO(data)) as container:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
        for frame in container.decode(audio=0):
            for resampled in resampler.resample(frame):
                out.extend(resampled.to_ndarray().tobytes())
        for resampled in resampler.resample(None):
            out.extend(resampled.to_ndarray().tobytes())
    return bytes(out)


def duration_s(pcm: bytes, rate: int) -> float:
    return len(pcm) / 2 / rate


def chunks(pcm: bytes, rate: int, ms: int = 40):
    """Split PCM into frames small enough for a microcontroller to receive in one WebSocket message."""
    size = rate * 2 * ms // 1000
    for i in range(0, len(pcm), size):
        yield pcm[i:i + size]
