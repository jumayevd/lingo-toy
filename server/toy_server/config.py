from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SERVER_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = SERVER_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_DIR / ".env", SERVER_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str | None = None
    groq_api_key: str | None = None
    deepgram_api_key: str | None = None

    host: str = "0.0.0.0"
    port: int = 8765
    device_tokens: str = ""
    # Required by the web UI's /api endpoints when set. Set it on any public deployment.
    app_access_code: str = ""
    # Public demo: voice lessons (/api/live-token) work without the access code, within these limits
    # (counted per server instance; on serverless hosts they are best effort). /api/turn still needs the code.
    public_demo: bool = False
    demo_tokens_per_ip_hour: int = 30
    demo_tokens_per_day: int = 800

    engine: Literal["live", "pipeline"] = "pipeline"
    # The web UI: "live" = the browser talks to Gemini Live with a short-lived token from /api/live-token;
    # "pipeline" = /api/turn (STT -> LLM -> TTS on the server).
    web_engine: Literal["live", "pipeline"] = "live"

    toy_name: str = "Lingo"
    target_language: str = "English"
    native_language: str = "Uzbek"
    persona_file: str = "prompts/persona.md"

    live_model: str = "gemini-3.8-live"
    live_voice: str = "Kore"

    # Toys (ENGINE=live): voice-only lessons from web/curriculum.json, progress saved per device.
    toy_lessons: bool = True
    toy_autostart: bool = True  # greet and start the next lesson as soon as the toy connects
    progress_dir: str = "data/progress"

    stt_provider: Literal["azure", "groq", "gemini", "whisper"] = "azure"
    llm_provider: Literal["groq", "gemini", "ollama"] = "groq"
    tts_provider: Literal["azure", "deepgram", "kokoro", "gemini"] = "azure"

    azure_speech_key: str | None = None
    azure_speech_region: str | None = None
    azure_speech_endpoint: str | None = None  # only for custom-domain resources
    azure_stt_locales: str = "en-US,uz-UZ"
    azure_tts_voice: str = "en-US-AvaMultilingualNeural"
    azure_tts_native_voice: str = "uz-UZ-MadinaNeural"
    azure_tts_native_locale: str = "uz-UZ"
    azure_tts_native_mode: Literal["voice", "lang"] = "voice"
    azure_tts_rate: str = "-5%"

    groq_stt_model: str = "whisper-large-v3-turbo"
    groq_llm_model: str = "openai/gpt-oss-20b"
    deepgram_tts_model: str = "aura-2-thalia-en"

    gemini_stt_model: str = "gemini-3.8-flash"
    gemini_llm_model: str = "gemini-3.8-flash"
    gemini_tts_model: str = "gemini-3.8-flash-tts"
    gemini_tts_voice: str = "Kore"
    gemini_tts_style: str = "warm, friendly, patient and clear, at a slightly slow pace for a language learner"

    whisper_model: str = "large-v3-turbo"
    whisper_device: str = "auto"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:8b"
    kokoro_voice: str = "af_heart"
    kokoro_lang: str = "a"

    max_history_turns: int = 20
    log_transcripts: bool = False

    @field_validator(
        "gemini_api_key", "groq_api_key", "deepgram_api_key", "azure_speech_key", "azure_speech_region",
        "app_access_code", mode="before",
    )
    @classmethod
    def _strip_secret(cls, value):
        # Values pasted or piped into env settings often carry a trailing newline / \r.
        return value.strip() if isinstance(value, str) else value

    @property
    def allowed_tokens(self) -> set[str]:
        return {t.strip() for t in self.device_tokens.split(",") if t.strip()}

    @property
    def progress_path(self) -> Path:
        path = Path(self.progress_dir)
        return path if path.is_absolute() else REPO_DIR / path

    @property
    def persona_path(self) -> Path:
        path = Path(self.persona_file)
        return path if path.is_absolute() else SERVER_DIR / path


@lru_cache
def get_settings() -> Settings:
    return Settings()
