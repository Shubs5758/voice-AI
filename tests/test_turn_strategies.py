"""Turn-stop strategy comes from config, and only in manual endpointing."""

from pathlib import Path

import pytest

from relayfix_voice.config import load_app_config
from relayfix_voice.pipeline.turn_strategies import build_user_turn_strategies


@pytest.fixture
def cfg(project_root: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(project_root)
    return load_app_config()


def test_manual_endpointing_uses_configured_smart_turn_cap(cfg) -> None:
    cfg = cfg.model_copy(
        update={
            "stt": cfg.stt.model_copy(update={"endpointing": "manual"}),
            "turn": cfg.turn.model_copy(update={"smart_turn_stop_secs": 1.5}),
        }
    )
    strategies = build_user_turn_strategies(cfg)
    assert strategies is not None
    (stop,) = strategies.stop
    assert stop._turn_analyzer.params.stop_secs == 1.5
    assert strategies.start  # Pipecat's default start strategies are kept


def test_server_endpointing_keeps_the_stt_service_strategies(cfg) -> None:
    cfg = cfg.model_copy(update={"stt": cfg.stt.model_copy(update={"endpointing": "vad"})})
    assert build_user_turn_strategies(cfg) is None


def test_configured_cap_is_lower_than_pipecat_default(cfg) -> None:
    assert cfg.turn.smart_turn_stop_secs < 3.0
