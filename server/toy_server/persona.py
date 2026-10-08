from .config import Settings


def load_persona(settings: Settings) -> str:
    template = settings.persona_path.read_text(encoding="utf-8")
    return template.format(
        toy_name=settings.toy_name,
        target_language=settings.target_language,
        native_language=settings.native_language,
    )
