"""Provider factories. Local providers are imported lazily so their heavy dependencies stay optional.

Providers are cached per event loop: models (Whisper, Kokoro) load once and API connections are
reused across sessions. Keying by loop keeps async HTTP clients from being shared across loops,
which matters on serverless hosts that may run requests on different loops.
"""

import asyncio
from functools import lru_cache

from ..config import Settings, get_settings
from .base import LLM, STT, TTS


def _loop_key() -> int:
    try:
        return id(asyncio.get_running_loop())
    except RuntimeError:
        return 0


def create_stt(settings: Settings) -> STT:
    return _stt(settings.stt_provider, _loop_key())


def create_llm(settings: Settings) -> LLM:
    return _llm(settings.llm_provider, _loop_key())


def create_tts(settings: Settings) -> TTS:
    return _tts(settings.tts_provider, _loop_key())


@lru_cache
def _stt(name: str, _loop: int) -> STT:
    s = get_settings()
    if name == "azure":
        from .azure import AzureSTT

        locales = [loc.strip() for loc in s.azure_stt_locales.split(",") if loc.strip()]
        return AzureSTT(s.azure_speech_key, s.azure_speech_region, locales, s.azure_speech_endpoint)
    if name == "groq":
        from .openai_compat import groq_stt

        return groq_stt(s.groq_api_key, s.groq_stt_model)
    if name == "whisper":
        from .whisper_local import WhisperSTT

        return WhisperSTT(s.whisper_model, s.whisper_device)
    from .gemini import GeminiSTT

    return GeminiSTT(s.gemini_stt_model, s.gemini_api_key, s.target_language, s.native_language)


@lru_cache
def _llm(name: str, _loop: int) -> LLM:
    s = get_settings()
    if name == "groq":
        from .openai_compat import groq_llm

        return groq_llm(s.groq_api_key, s.groq_llm_model)
    if name == "ollama":
        from .ollama import OllamaLLM

        return OllamaLLM(s.ollama_url, s.ollama_model)
    from .gemini import GeminiLLM

    return GeminiLLM(s.gemini_llm_model, s.gemini_api_key)


@lru_cache
def _tts(name: str, _loop: int) -> TTS:
    s = get_settings()
    if name == "azure":
        from .azure import AzureTTS

        return AzureTTS(
            s.azure_speech_key, s.azure_speech_region, s.azure_tts_voice, s.azure_tts_native_voice,
            s.azure_tts_native_locale, s.azure_tts_native_mode, s.azure_tts_rate,
        )
    if name == "deepgram":
        from .deepgram import DeepgramTTS

        return DeepgramTTS(s.deepgram_api_key, s.deepgram_tts_model)
    if name == "kokoro":
        from .kokoro_local import KokoroTTS

        return KokoroTTS(s.kokoro_voice, s.kokoro_lang)
    from .gemini import GeminiTTS

    return GeminiTTS(s.gemini_tts_model, s.gemini_api_key, s.gemini_tts_voice, s.gemini_tts_style)
