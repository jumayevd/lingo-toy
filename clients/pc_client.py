"""Talk to the toy server from a PC, acting exactly like the device would.

Microphone mode (push-to-talk with Enter):
    python clients/pc_client.py

File mode (send a WAV as one turn, save the reply; useful for automated checks):
    python clients/pc_client.py --wav question.wav --out reply.wav
"""

import argparse
import asyncio
import json
import sys
import threading
import time
import wave

import numpy as np
import websockets

IN_RATE = 16000
OUT_RATE = 24000
FRAME_MS = 20


def resample(pcm: bytes, src: int, dst: int) -> bytes:
    if src == dst:
        return pcm
    s = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    n = int(round(len(s) * dst / src))
    return np.interp(np.linspace(0, len(s) - 1, n), np.arange(len(s)), s).astype(np.int16).tobytes()


def read_wav(path: str) -> bytes:
    with wave.open(path, "rb") as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if width != 2:
        sys.exit("WAV must be 16-bit PCM")
    if ch > 1:
        frames = np.frombuffer(frames, dtype=np.int16).reshape(-1, ch).mean(axis=1).astype(np.int16).tobytes()
    return resample(frames, rate, IN_RATE)


def write_wav(path: str, pcm: bytes, rate: int) -> None:
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


async def hello(ws, token: str) -> dict:
    await ws.send(json.dumps({
        "type": "hello", "device_id": "pc-client", "token": token,
        "input_rate": IN_RATE, "output_rate": OUT_RATE,
    }))
    while True:
        msg = await ws.recv()
        if isinstance(msg, str):
            data = json.loads(msg)
            if data["type"] == "ready":
                return data
            if data["type"] == "error":
                sys.exit(f"server error: {data['message']}")


# --- file mode -------------------------------------------------------------------------

async def run_file(url: str, token: str, wav_path: str, out_path: str, timeout: float) -> int:
    pcm = read_wav(wav_path)
    frame = IN_RATE * 2 * FRAME_MS // 1000
    async with websockets.connect(url, max_size=None) as ws:
        ready = await hello(ws, token)
        print(f"connected: engine={ready['engine']} session={ready['session_id']}")
        await ws.send(json.dumps({"type": "start"}))
        for i in range(0, len(pcm), frame):
            await ws.send(pcm[i:i + frame])
            await asyncio.sleep(FRAME_MS / 1000)  # real time, like a microphone
        await ws.send(json.dumps({"type": "stop"}))
        t_stop = time.monotonic()

        reply = bytearray()
        first_audio = None
        deadline = t_stop + timeout
        while time.monotonic() < deadline:
            try:
                msg = await asyncio.wait_for(ws.recv(), deadline - time.monotonic())
            except asyncio.TimeoutError:
                break
            if isinstance(msg, bytes):
                first_audio = first_audio or time.monotonic()
                reply.extend(msg)
                continue
            data = json.loads(msg)
            if data["type"] == "transcript":
                print(f"{data['role']:>9}: {data['text']}")
            elif data["type"] == "error":
                print(f"    error: {data['message']}")
                return 1
            elif data["type"] == "speech_end":
                break

    if not reply:
        print("no audio received")
        return 1
    write_wav(out_path, bytes(reply), OUT_RATE)
    print(f"first audio after {first_audio - t_stop:.2f}s; reply {len(reply) / 2 / OUT_RATE:.1f}s saved to {out_path}")
    return 0


# --- microphone mode -------------------------------------------------------------------

class Player:
    """Buffers received audio and plays it through the default output device."""

    def __init__(self) -> None:
        import sounddevice as sd

        self._buf = bytearray()
        self._lock = threading.Lock()
        self._stream = sd.RawOutputStream(samplerate=OUT_RATE, channels=1, dtype="int16", callback=self._cb)
        self._stream.start()

    def _cb(self, outdata, frames, _time, _status) -> None:
        need = frames * 2
        with self._lock:
            chunk = bytes(self._buf[:need])
            del self._buf[:need]
        outdata[:len(chunk)] = chunk
        outdata[len(chunk):] = b"\x00" * (need - len(chunk))

    def add(self, pcm: bytes) -> None:
        with self._lock:
            self._buf.extend(pcm)

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()


async def run_mic(url: str, token: str) -> int:
    import sounddevice as sd

    loop = asyncio.get_running_loop()
    mic_q: asyncio.Queue[bytes] = asyncio.Queue()
    talking = threading.Event()
    player = Player()

    def mic_cb(indata, _frames, _time, _status) -> None:
        if talking.is_set():
            loop.call_soon_threadsafe(mic_q.put_nowait, bytes(indata))

    async with websockets.connect(url, max_size=None) as ws:
        ready = await hello(ws, token)
        print(f"connected: engine={ready['engine']}. Press Enter to talk, Enter again to stop. Ctrl+C to quit.")

        async def receiver() -> None:
            async for msg in ws:
                if isinstance(msg, bytes):
                    player.add(msg)
                    continue
                data = json.loads(msg)
                if data["type"] == "transcript":
                    print(f"\r{data['role']:>9}: {data['text']}")
                elif data["type"] == "interrupted":
                    player.clear()
                elif data["type"] == "error":
                    print(f"\r    error: {data['message']}")

        async def sender() -> None:
            while True:
                await ws.send(await mic_q.get())

        def keyboard() -> None:
            while True:
                sys.stdin.readline()
                if talking.is_set():
                    talking.clear()
                    asyncio.run_coroutine_threadsafe(ws.send(json.dumps({"type": "stop"})), loop)
                    print("... thinking")
                else:
                    player.clear()
                    asyncio.run_coroutine_threadsafe(ws.send(json.dumps({"type": "start"})), loop)
                    talking.set()
                    print("... listening (Enter to stop)")

        threading.Thread(target=keyboard, daemon=True).start()
        blocksize = IN_RATE * FRAME_MS // 1000
        with sd.RawInputStream(samplerate=IN_RATE, channels=1, dtype="int16", blocksize=blocksize, callback=mic_cb):
            await asyncio.gather(receiver(), sender())
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="ws://127.0.0.1:8765/ws")  # not "localhost": on Windows it tries IPv6 first and stalls ~2 s
    p.add_argument("--token", default="")
    p.add_argument("--wav", help="send this WAV file as one turn instead of using the microphone")
    p.add_argument("--out", default="reply.wav", help="where to save the reply in --wav mode")
    p.add_argument("--timeout", type=float, default=60.0)
    args = p.parse_args()
    try:
        if args.wav:
            sys.exit(asyncio.run(run_file(args.url, args.token, args.wav, args.out, args.timeout)))
        sys.exit(asyncio.run(run_mic(args.url, args.token)))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
