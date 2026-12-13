"""Configuration loading.

Two sources, kept apart on purpose:

* ``Secrets`` -- API keys, read only from the environment or ``.env``. Held as
  ``SecretStr`` so they never appear in ``repr``, logs or reports.
* ``AppConfig`` -- non-secret settings and model IDs, read from ``config/app.yaml``.
  Any field can be overridden by an environment variable with the ``RELAYFIX_``
  prefix, using ``__`` for nesting (e.g. ``RELAYFIX_LLM__MODEL``). ``.env`` is not
  read for these, so a provider or model swap is a reviewed change to the YAML.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

DEFAULT_CONFIG_PATH = Path("config/app.yaml")
CONFIG_PATH_ENV = "RELAYFIX_CONFIG"

PlanTier = Literal["payg", "pro", "growth", "business"]


class ConfigError(RuntimeError):
    """Raised when configuration is missing or invalid."""


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class STTConfig(_Section):
    provider: str
    model: str
    language: str
    mode: str | None = None
    sample_rate: PositiveInt
    # Who decides the user stopped speaking: "vad" = the provider's server-side detection,
    # "manual" = the pipeline's local VAD + turn model, which then tells the provider.
    endpointing: Literal["vad", "manual"] = "vad"
    # Recognition hints sent at connection time (Sarvam saaras:v4: at most 50, 64 chars each).
    keyterms: list[str] | None = Field(default=None, max_length=50)
    # Manual endpointing only: audio resent after speech_start so the first word is kept.
    preroll_ms: int = Field(default=0, ge=0, le=2000)
    # Manual endpointing only: False = send audio to the provider only during user speech
    # (plus pre-roll). The provider bills streamed audio, silence included.
    stream_silence: bool = True
    # language auto sometimes writes Hindi in Gujarati script; fold it back to Devanagari.
    fold_gujarati_to_devanagari: bool = False


class LLMConfig(_Section):
    provider: str
    model: str
    system_prompt_path: Path
    max_tokens: PositiveInt
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    # None = provider default (sarvam-105b reasons by default; reasoning tokens bill as output)
    reasoning_effort: Literal["none", "low", "medium", "high", "max"] | None = None

    def load_system_prompt(self) -> str:
        try:
            text = self.system_prompt_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError as exc:
            raise ConfigError(f"System prompt not found: {self.system_prompt_path}") from exc
        if not text:
            raise ConfigError(f"System prompt is empty: {self.system_prompt_path}")
        return text


class TTSConfig(_Section):
    provider: str
    model: str
    language: str
    voice: str | None = None  # None = the adapter's documented default
    sample_rate: PositiveInt


class SessionConfig(_Section):
    max_duration_s: PositiveInt
    idle_timeout_s: PositiveInt
    greeting: str | None = None  # fixed text spoken on connect (costs TTS characters)
    error_message: str  # spoken once if STT or LLM fails permanently, then the call ends
    # Spoken when the LLM finishes a turn with no text, so the caller never hears silence.
    empty_reply_message: str | None = None


class TurnConfig(_Section):
    # Manual endpointing: longest silence before a turn the Smart Turn model judged
    # "incomplete" is ended anyway (Pipecat default 3 s).
    smart_turn_stop_secs: float = Field(default=3.0, gt=0, le=10)


class ToolsConfig(_Section):
    enabled: bool = False
    backend: str = "mock"
    data_path: Path = Path("data/orders.json")
    # Wrong phone digits allowed per session before order tools lock (then: offer a human).
    max_verification_failures: PositiveInt = 3


class AppConfig(BaseSettings):
    """Non-secret application configuration."""

    model_config = SettingsConfigDict(
        env_prefix="RELAYFIX_",
        env_nested_delimiter="__",
        extra="forbid",
        frozen=True,
    )

    config_version: PositiveInt
    tenant_id: str = "synthetic"
    plan_tier: PlanTier
    pricing_registry_path: Path
    reports_dir: Path = Path("reports")
    stt: STTConfig
    llm: LLMConfig
    tts: TTSConfig
    session: SessionConfig
    turn: TurnConfig = TurnConfig()
    tools: ToolsConfig = ToolsConfig()

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Environment overrides YAML (passed as init kwargs). .env is deliberately excluded.
        return (env_settings, init_settings)


class Secrets(BaseSettings):
    """API keys. Missing keys are allowed at load time; callers check before use."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    sarvam_api_key: SecretStr | None = None

    def require_sarvam_api_key(self) -> SecretStr:
        if self.sarvam_api_key is None or not self.sarvam_api_key.get_secret_value():
            raise ConfigError(
                "SARVAM_API_KEY is not set. Copy .env.example to .env and fill it in."
            )
        return self.sarvam_api_key


def resolve_config_path(path: Path | str | None = None) -> Path:
    """Explicit path, else ``RELAYFIX_CONFIG``, else ``config/app.yaml``."""
    if path is not None:
        return Path(path)
    return Path(os.environ.get(CONFIG_PATH_ENV, DEFAULT_CONFIG_PATH))


def load_app_config(path: Path | str | None = None) -> AppConfig:
    """Load ``AppConfig`` from YAML, with ``RELAYFIX_*`` environment overrides applied."""
    config_path = resolve_config_path(path)
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"Config file not found: {config_path}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"Config file must contain a mapping: {config_path}")
    return AppConfig(**raw)
