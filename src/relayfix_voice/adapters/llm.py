"""LLM adapters."""

from __future__ import annotations

from typing import Any

from pipecat.services.llm_service import LLMService
from pipecat.services.sarvam.llm import SarvamLLMService

from relayfix_voice.config import LLMConfig, Secrets


def build_sarvam_llm(cfg: LLMConfig, secrets: Secrets) -> LLMService:
    settings: dict[str, Any] = {
        "model": cfg.model,
        "system_instruction": cfg.load_system_prompt(),
        "max_tokens": cfg.max_tokens,
    }
    if cfg.temperature is not None:
        settings["temperature"] = cfg.temperature
    if cfg.reasoning_effort is not None:
        settings["reasoning_effort"] = cfg.reasoning_effort
    return SarvamLLMService(
        api_key=secrets.require_sarvam_api_key().get_secret_value(),
        settings=SarvamLLMService.Settings(**settings),
    )
