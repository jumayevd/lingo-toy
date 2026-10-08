from ..config import Settings
from ..persona import load_persona
from .base import OutputSink, VoiceEngine


def create_engine(settings: Settings, sink: OutputSink) -> VoiceEngine:
    persona = load_persona(settings)

    if settings.engine == "live":
        from .gemini_live import GeminiLiveEngine

        lessons = None
        if settings.toy_lessons:
            from ..progress_store import for_device
            from ..toy_lessons import ToyLessons

            device_id = str(getattr(sink, "device_id", "unknown"))
            lessons = ToyLessons(for_device(device_id, settings.progress_path))
        return GeminiLiveEngine(sink, persona, settings, lessons=lessons, autostart=settings.toy_autostart)

    from ..providers import create_llm, create_stt, create_tts
    from .pipeline import PipelineEngine

    return PipelineEngine(
        sink,
        persona,
        stt=create_stt(settings),
        llm=create_llm(settings),
        tts=create_tts(settings),
        max_history_turns=settings.max_history_turns,
        log_transcripts=settings.log_transcripts,
    )
