# Toy Project — talking language-learning companion

A push-to-talk voice companion: an ESP32-S3 toy streams the learner's voice to a server, which answers in speech.

```
 ESP32-S3 toy / PC client ──WebSocket──▶ toy_server ──▶ ENGINE=pipeline STT ─▶ safety ─▶ LLM ─▶ safety ─▶ TTS
  button, mic, speaker      PCM16 audio   (FastAPI)  └─▶ ENGINE=live      Gemini Live (speech-to-speech)
```

| Folder | What it is |
|---|---|
| `server/` | Python voice server. Engines, providers, persona prompt, tests |
| `clients/pc_client.py` | Behaves exactly like the toy, so you can develop without hardware |
| `firmware/esp32/` | PlatformIO firmware for ESP32-S3 + INMP441 mic + MAX98357A amp |

## Engines and providers

Set in `.env` (copy from `.env.example`):

| Setting | Options | Notes |
|---|---|---|
| `ENGINE` | `pipeline` (default), `live` | `pipeline` gives text at every step for safety checks and lets you swap each stage; `live` (Gemini speech-to-speech) has the lowest latency but needs a working Gemini project |
| `STT_PROVIDER` | `azure` (default), `groq`, `whisper`, `gemini` | `azure` understands English and Uzbek (free F0: 5 h/month); `groq` = Whisper, fast but poor at Uzbek; `whisper` is free and local |
| `LLM_PROVIDER` | `groq` (default), `ollama`, `gemini` | `groq` = `openai/gpt-oss-20b` (fastest) or `openai/gpt-oss-120b`, free tier; `ollama` is free and local, needs a GPU to be fast |
| `TTS_PROVIDER` | `azure` (default), `deepgram`, `kokoro`, `gemini` | `azure` speaks English and switches to an Uzbek voice for Uzbek (free F0: 500k characters/month); `deepgram` and `kokoro` are English only |

The default stack needs `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION` (a free F0 Speech resource from [portal.azure.com](https://portal.azure.com)) and `GROQ_API_KEY` ([console.groq.com](https://console.groq.com)). Free-tier limits change; check each console. The model marks Uzbek text «like this» (see `server/prompts/persona.md`) so it's spoken with the Uzbek voice.

Adding a provider = one class with `transcribe()`, `stream()` or `stream()` (see `server/toy_server/providers/base.py`) plus one line in `providers/__init__.py`.

## Quick start (Windows)

```bash
python -m venv .venv
.venv\Scripts\python -m pip install -r server\requirements.txt
copy .env.example .env
```

Set your API keys as environment variables (never commit them or put them in firmware):

```bash
setx GROQ_API_KEY "your-groq-key"
```

```bash
setx DEEPGRAM_API_KEY "your-deepgram-key"
```

Run the server (open a new terminal after `setx`):

```bash
cd server
..\.venv\Scripts\python -m toy_server
```

Open the web UI at **http://localhost:8765**: hold the big button (or Space) to talk, or type a message. Chrome and Edge ask for microphone access the first time.

Or talk to it from a terminal client that behaves exactly like the toy (Enter to start talking, Enter to stop):

```bash
.venv\Scripts\python clients\pc_client.py
```

Or send a recorded question and save the reply:

```bash
.venv\Scripts\python clients\pc_client.py --wav question.wav --out reply.wav
```

### Free local providers

```bash
.venv\Scripts\python -m pip install --extra-index-url https://download.pytorch.org/whl/cpu -r server\requirements-local.txt
```

Then in `.env`: `STT_PROVIDER=whisper`, `TTS_PROVIDER=kokoro`, and optionally `LLM_PROVIDER=ollama` after installing [Ollama](https://ollama.com) and running `ollama pull qwen3:8b`. Models download on first use.

## Deploy the web UI to Vercel

The web UI (`web/`) and its API (`/api/turn`, `/api/warm`, `/api/config` in `server/toy_server/web.py`) run on Vercel as one FastAPI function: `app.py` is the entrypoint and `pyproject.toml` lists the runtime dependencies. Each request carries the whole turn plus the conversation so far, so nothing needs to stay in server memory. The toy's WebSocket (`/ws`) needs a long-running server, so keep running the ESP32 against `python -m toy_server`.

1. Install the CLI and log in:
   ```bash
   npm i -g vercel
   ```
   ```bash
   vercel login
   ```
2. From the project folder, link the project (accept the detected FastAPI settings):
   ```bash
   vercel link
   ```
3. Add the keys, and an access code so strangers can't use up your free quota (each command asks for the value):
   ```bash
   vercel env add GROQ_API_KEY production
   ```
   ```bash
   vercel env add DEEPGRAM_API_KEY production
   ```
   ```bash
   vercel env add APP_ACCESS_CODE production
   ```
4. Deploy:
   ```bash
   vercel deploy --prod
   ```

Open the URL it prints, tap the settings icon, and enter your access code. Provider settings such as `GROQ_LLM_MODEL` or `DEEPGRAM_TTS_MODEL` can be added the same way as environment variables. Only the cloud providers (Groq, Deepgram, Gemini) work on Vercel; the local ones (Whisper, Kokoro, Ollama) need your own machine.

## Public demo and project page

- **Project page:** `web/pitch/` is served at `/pitch/`: the concept video, 3D renders of the toy and a link to the demo. The video and renders are made from `pitch/` (`make_voice.py` → `make_audio.py` → `node render3d.mjs --sprites` → `node capture.mjs`; 3D views: `node render3d.mjs`), then copied into `web/pitch/`.
- **Demo without the access code:** set `PUBLIC_DEMO=true`. Voice lessons (`/api/live-token`) then work without the code, limited to `DEMO_TOKENS_PER_IP_HOUR` (30) per visitor and `DEMO_TOKENS_PER_DAY` (800) in total. The limits are counted per server instance, so on Vercel they are best effort; the code still skips them, and `/api/turn` still requires it. Turn the demo off again by removing the variable.

## Android app (APK)

`mobile/` wraps the web app in a native Android shell with [Capacitor 8](https://capacitorjs.com): the screens, curriculum and Lingo's vocals are bundled in the APK (they open instantly), and the voice sessions use the deployed API at `https://lingo-toy.vercel.app`. Native extras: app icon and launch screen, the Android back button, microphone permission, screen kept on during lessons, a vibration on each star, system bars that follow the light/dark theme.

Requirements: Node 22+, JDK 21 (`JAVA_HOME`), Android SDK (`ANDROID_HOME`).

```bash
cd mobile
npm install
npm run assets
npm run apk
```

The signed APK is written to `mobile/android/app/build/outputs/apk/release/app-release.apk`. `npm run apk` re-copies `web/` first, so web changes reach the app on the next build.

Release signing uses `mobile/android/lingo-release.jks` with its passwords in `mobile/android/keystore.properties`. Both are git-ignored: **back them up**. Updates to an installed app must be signed with the same key. To change the version, edit `versionCode` / `versionName` in `mobile/android/app/build.gradle`.

## Hardware

| Part | Pins (edit in `firmware/esp32/include/config.h`) |
|---|---|
| ESP32-S3-DevKitC-1 (N16R8, needs PSRAM) | |
| INMP441 I2S microphone | SCK 4, WS 5, SD 6, L/R to GND |
| MAX98357A I2S amplifier + 4 Ω/8 Ω speaker | BCLK 15, LRC 16, DIN 7 |
| Push button to GND | GPIO 0 (the dev kit BOOT button works) |

```bash
cd firmware\esp32
copy include\config.example.h include\config.h
pio run -t upload
pio device monitor
```

`config.h` holds your Wi-Fi password and the server's LAN IP; it is git-ignored. LED: red = connecting, dim green = ready, blue = listening, amber = thinking, green = speaking.

## Protocol

Documented in `server/toy_server/protocol.py`. In short: the device sends `hello`, then `start` / 16 kHz PCM16 frames / `stop` for each push-to-talk turn; the server sends `transcript` events and 24 kHz PCM16 audio between `speech_start` and `speech_end`, paced near real time so the device buffer stays small. Pressing the button while the toy is talking interrupts it.

## Tests

```bash
cd server
..\.venv\Scripts\python -m pytest
```

The tests run a full device session through the WebSocket with fake providers: protocol, auth, sentence streaming, safety replacement and conversation history.

## Lessons, songs and progress

The home screen groups activities into categories: 📚 **Lug'at** (vocabulary units), 🎵 **Qo'shiqlar** (listen to a unit's song, or practise it line by line), 🔁 **Takrorlash** (a quiz on learned words, unlocked after 3) and 💬 **Suhbat** (free chat and role-plays).

- `web/curriculum.json` — units, words (English, Uzbek, emoji), each unit's song lyrics, and conversation scenarios. The server and the browser read the same file.
- `server/toy_server/lessons.py` — turns the chosen activity into a plan inside the system prompt and declares the tools Lingo calls: `show_card`, `award_star`, `show_line`, `mark_correct`, `play_song`, `unit_complete`, `practice_complete`. In the web app they're locked into the Gemini Live token.
- **The toy** (`ENGINE=live`) runs the same units by voice (`server/toy_server/toy_lessons.py`): when it connects, Lingo greets the child and starts the next unfinished unit, stars are saved per device in `data/progress/`, songs stream through the toy's speaker, and the child can ask for another topic (`switch_unit`). Turn off with `TOY_LESSONS=false` or `TOY_AUTOSTART=false`.
- **Web sing-alongs** are played by `web/music.js` from each song's notes in `curriculum.json` (public-domain melodies; every syllable has a note): a synthesized guide melody, chords, bass and drums, with the lyrics lit up syllable by syllable in time. Edit a song by changing its `notes` (`[syllable, "C4", beats]`); the tests check that syllables spell the line and fill whole bars.
- **Web lessons are hands-free**: the microphone opens with the activity and Gemini detects when the learner has finished speaking; the learner can interrupt Lingo at any time. Tap Lingo or the microphone pill to mute.
- **Songs come in two parts, one tap:** Lingo sings the song first (its voice on the beat with the band), then a "your turn" banner and the band again for the learner to sing.
- `web/songs/<unit>-vocal.mp3` — Lingo's singing voice, made by `scripts/make_vocals.py`: each word is spoken by Kokoro, then the WORLD vocoder re-pitches it to its note and stretches it to the note's length (measured within 50 cents on 98% of notes). Needs `requirements-local.txt` plus `pip install pyworld`:
  ```bash
  .venv\Scripts\python scripts\make_vocals.py colours
  ```
- `web/songs/<unit>.mp3` — the toy's songs (no screen): both parts rendered offline from the same notes by `scripts/render_toy_songs.py`, after the vocals:
  ```bash
  .venv\Scripts\python scripts\render_toy_songs.py
  ```
- Stars, finished units and the daily streak are stored in the browser (localStorage); Settings → "Natijalarni o'chirish" resets them.

## Where to change behaviour

- `server/prompts/persona.md` — who the toy is and how it teaches (placeholders: `{toy_name}`, `{target_language}`, `{native_language}`)
- `server/toy_server/safety.py` — checks on every user transcript and every sentence before it is spoken (pipeline engine)
- Lessons, songs and curriculum: next phase — see "Next steps" below

## Troubleshooting (Windows)

- **pip crashes with `access violation` / connection aborted** — add `--use-deprecated=legacy-certs` to the `pip install` command.
- **PlatformIO fails unpacking with `FileNotFoundError` on a long path** — Windows' 260-character path limit. Use a short core folder before building: `set PLATFORMIO_CORE_DIR=C:\pio` (PowerShell: `$env:PLATFORMIO_CORE_DIR="C:\pio"`).
- **Gemini `API key not valid`** — keys are usually 39 characters starting with `AIza`. Re-copy it from Google AI Studio and `setx` it again, then open a new terminal.
- **Local providers are slow** — on a laptop CPU, Whisper `base` takes ~3 s and Kokoro ~1.5x real time. They are meant for a GPU server; use `WHISPER_MODEL=base` for CPU experiments.

## Next steps

1. Lesson engine: curriculum, activities and songs as structured content; the LLM plays them via tool calls
2. Replace the keyword safety filter with a classifier (e.g. Qwen3Guard-Stream) and add a red-team test suite
3. Parent/owner app: Wi-Fi provisioning over BLE, device tokens, progress
4. TLS (`wss://`) and per-device credentials before anything leaves your LAN
