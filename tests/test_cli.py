from pathlib import Path

import pytest

from relayfix_voice.cli import main


@pytest.fixture(autouse=True)
def _in_project_root(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project_root)


def test_pricing_check_passes_for_committed_config(capsys) -> None:
    assert main(["--on", "2026-12-20", "pricing", "check"]) == 0
    out = capsys.readouterr().out
    assert "valid" in out
    assert "sarvam.stt.saaras-v4" in out
    assert "0.4900 per audio_minute  [verified]" in out
    assert "WARNING: sarvam.llm.sarvam-105b.input (introductory) ends on 2026-12-31" in out


def test_pricing_check_shows_unknown_in_2027(capsys) -> None:
    assert main(["--on", "2027-01-02", "pricing", "check"]) == 0
    assert "UNKNOWN (price_unknown)" in capsys.readouterr().out


def test_pricing_check_fails_for_unpriced_model(capsys, monkeypatch) -> None:
    monkeypatch.setenv("RELAYFIX_TTS__MODEL", "bulbul:v9")
    assert main(["--on", "2026-12-20", "pricing", "check"]) == 1
    assert "no rate in the registry" in capsys.readouterr().out


def test_project_cost_is_labelled_projected(capsys) -> None:
    assert main(["--on", "2026-12-20", "project-cost", "--scenario", "optimized"]) == 0
    out = capsys.readouterr().out
    assert "PROJECTED" in out
    assert "total            1.1120" in out


def test_project_cost_voice_api_route_and_volume(capsys) -> None:
    args = ["--on", "2026-12-20", "project-cost", "--scenario", "optimized", "--route", "voice-api"]
    assert main([*args, "--minutes", "100000"]) == 0
    out = capsys.readouterr().out
    assert "total            0.8920" in out
    assert "30-second pulses" in out


def test_missing_registry_is_clean_error(capsys, tmp_path: Path) -> None:
    code = main(["--registry", str(tmp_path / "none.yaml"), "pricing", "check"])
    assert code == 2
    assert "not found" in capsys.readouterr().err
