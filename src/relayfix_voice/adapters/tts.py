"""Text-to-speech adapters."""

from __future__ import annotations

from typing import Any

from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.services.tts_service import TTSService
from pipecat.transcriptions.language import Language

from relayfix_voice.config import ConfigError, Secrets, TTSConfig


def build_sarvam_tts(cfg: TTSConfig, secrets: Secrets) -> TTSService:
    try:
        language = Language(cfg.language)
    except ValueError as exc:
        raise ConfigError(f"Unsupported TTS language code: {cfg.language!r}") from exc
    settings: dict[str, Any] = {"model": cfg.model, "language": language}
    if cfg.voice is not None:  # otherwise the model's documented default speaker
        settings["voice"] = cfg.voice
    return SarvamTTSService(
        api_key=secrets.require_sarvam_api_key().get_secret_value(),
        sample_rate=cfg.sample_rate,
        settings=SarvamTTSService.Settings(**settings),
    )
