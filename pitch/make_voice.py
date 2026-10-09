r"""Record the video's spoken lines with Gemini Live, the same model and voice as the toy.

    .venv\Scripts\python pitch\make_voice.py          # only lines not recorded yet
    .venv\Scripts\python pitch\make_voice.py --force  # all again

Writes pitch/voice/<id>.wav (24 kHz mono) and prints what the model actually said.
Needs GEMINI_API_KEY.
"""

import argparse
import asyncio
import os
import wave
from pathlib import Path

from google import genai

OUT = Path(__file__).resolve().parent / "voice"
MODEL = "gemini-3.8-live"

LINGO, LEARNER = "Kore", "Puck"
LINES = [  # id, voice, text
    ("u1", LEARNER, "Salom, Lingo! Qalaysan?"),
    ("l1", LINGO, "Salom! Men Lingoman. Bugun mevalarni o'rganamiz!"),
    ("l2", LINGO, "Olma inglizchada apple bo'ladi. Qani, ayting: apple!"),
    ("u2", LEARNER, "Apple!"),
    ("l3", LINGO, "Zo'r! Juda chiroyli talaffuz! Mana sizga yulduzcha!"),
    ("l4", LINGO, "Endi birga qo'shiq aytamiz!"),
]

ACTOR = (
    "You are a voice actor recording lines for an animated video about Lingo, a friendly talking toy "
    "that teaches English to Uzbek speakers. When you receive a line, read it aloud exactly as written, "
    "word for word, in natural fluent Uzbek pronunciation (English words in clear English). "
    "Sound warm, cheerful and lively. Never add, translate or explain anything."
)


async def record(client: genai.Client, voice: str, text: str) -> tuple[bytes, str]:
    config = {
        "response_modalities": ["AUDIO"],
        "system_instruction": ACTOR,
        "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": voice}}},
        "output_audio_transcription": {},
    }
    pcm, said = bytearray(), []
    async with client.aio.live.connect(model=MODEL, config=config) as session:
        await session.send_client_content(turns={"role": "user", "parts": [{"text": f"Line: {text}"}]})
        async for msg in session.receive():
            sc = msg.server_content
            if not sc:
                continue
            if sc.model_turn:
                for part in sc.model_turn.parts:
                    if part.inline_data and part.inline_data.data:
                        pcm += part.inline_data.data
            if sc.output_transcription and sc.output_transcription.text:
                said.append(sc.output_transcription.text)
            if sc.turn_complete:
                break
    return bytes(pcm), "".join(said).strip()


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    parser.add_argument("ids", nargs="*")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"].strip())
    for line_id, voice, text in LINES:
        path = OUT / f"{line_id}.wav"
        if (args.ids and line_id not in args.ids) or (path.exists() and not args.force and not args.ids):
            continue
        pcm, said = await record(client, voice, text)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(pcm)
        print(f"{line_id} {len(pcm) / 48000:4.1f}s  want: {text}\n{'':9}said: {said}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
