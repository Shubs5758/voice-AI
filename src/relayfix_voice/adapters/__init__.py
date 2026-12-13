"""Provider adapters. Choosing a provider is a config change: ``<role>.provider`` in app.yaml.

To add a provider, write a builder and register it in the map for its role.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pipecat.services.llm_service import LLMService
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService

from relayfix_voice.adapters.llm import build_sarvam_llm
from relayfix_voice.adapters.stt import BilledAudioCallback, build_sarvam_stt
from relayfix_voice.adapters.tts import build_sarvam_tts
from relayfix_voice.config import ConfigError, LLMConfig, Secrets, STTConfig, TTSConfig

STT_BUILDERS: dict[str, Callable[..., STTService]] = {"sarvam": build_sarvam_stt}
LLM_BUILDERS: dict[str, Callable[..., LLMService]] = {"sarvam": build_sarvam_llm}
TTS_BUILDERS: dict[str, Callable[..., TTSService]] = {"sarvam": build_sarvam_tts}


def _builder(
    role: str, builders: dict[str, Callable[..., Any]], provider: str
) -> Callable[..., Any]:
    try:
        return builders[provider]
    except KeyError:
        known = ", ".join(sorted(builders))
        raise ConfigError(f"No {role} adapter for provider {provider!r} (known: {known})") from None


def build_stt(
    cfg: STTConfig, secrets: Secrets, on_billed_audio: BilledAudioCallback | None = None
) -> STTService:
    return _builder("STT", STT_BUILDERS, cfg.provider)(cfg, secrets, on_billed_audio)


def build_llm(
    cfg: LLMConfig, secrets: Secrets, on_event: Callable[[str], None] | None = None
) -> LLMService:
    return _builder("LLM", LLM_BUILDERS, cfg.provider)(cfg, secrets, on_event)


def build_tts(cfg: TTSConfig, secrets: Secrets) -> TTSService:
    return _builder("TTS", TTS_BUILDERS, cfg.provider)(cfg, secrets)
