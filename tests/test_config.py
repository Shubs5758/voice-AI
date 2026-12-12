from pathlib import Path

import pytest
from pydantic import ValidationError

from relayfix_voice.config import (
    AppConfig,
    ConfigError,
    Secrets,
    load_app_config,
    resolve_config_path,
)


def test_committed_app_config_loads(project_root: Path) -> None:
    cfg = load_app_config(project_root / "config" / "app.yaml")
    assert cfg.stt.model == "saaras:v4"
    assert cfg.tts.model == "bulbul:v4-flash"
    assert cfg.llm.provider == "sarvam"
    assert cfg.plan_tier == "payg"
    assert cfg.tenant_id == "synthetic"


def test_env_overrides_nested_field_without_losing_siblings(
    project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RELAYFIX_LLM__MODEL", "sarvam-105b-conversations")
    monkeypatch.setenv("RELAYFIX_PLAN_TIER", "pro")
    cfg = load_app_config(project_root / "config" / "app.yaml")
    assert cfg.llm.model == "sarvam-105b-conversations"
    assert cfg.llm.max_tokens == 300  # sibling kept from YAML
    assert cfg.plan_tier == "pro"


def test_config_path_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELAYFIX_CONFIG", "elsewhere/app.yaml")
    assert resolve_config_path() == Path("elsewhere/app.yaml")
    assert resolve_config_path("explicit.yaml") == Path("explicit.yaml")


def test_missing_config_file_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_app_config(tmp_path / "nope.yaml")


def test_unknown_key_rejected(project_root: Path, tmp_path: Path) -> None:
    text = (project_root / "config" / "app.yaml").read_text(encoding="utf-8")
    bad = tmp_path / "app.yaml"
    bad.write_text(text + "\nsurprise_key: 1\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_app_config(bad)


def test_invalid_plan_tier_rejected(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELAYFIX_PLAN_TIER", "platinum")
    with pytest.raises(ValidationError):
        load_app_config(project_root / "config" / "app.yaml")


def test_app_config_ignores_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A RELAYFIX_* value in .env must not change app config: config lives in YAML.
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("RELAYFIX_PLAN_TIER=business\n", encoding="utf-8")
    raw = {
        "config_version": 1,
        "plan_tier": "payg",
        "pricing_registry_path": "config/pricing.yaml",
        "stt": {"provider": "x", "model": "m", "language": "hi-IN", "sample_rate": 16000},
        "llm": {"provider": "x", "model": "m", "system_prompt_path": "p.md", "max_tokens": 10},
        "tts": {"provider": "x", "model": "m", "language": "hi-IN", "sample_rate": 24000},
        "session": {"max_duration_s": 60, "idle_timeout_s": 10, "error_message": "sorry"},
    }
    assert AppConfig(**raw).plan_tier == "payg"


def test_secret_never_appears_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test-not-real-123")
    secrets = Secrets(_env_file=None)
    assert "sk-test-not-real-123" not in repr(secrets)
    assert "sk-test-not-real-123" not in str(secrets)
    assert secrets.require_sarvam_api_key().get_secret_value() == "sk-test-not-real-123"


def test_missing_secret_is_allowed_until_required() -> None:
    secrets = Secrets(_env_file=None)
    with pytest.raises(ConfigError, match="SARVAM_API_KEY"):
        secrets.require_sarvam_api_key()
