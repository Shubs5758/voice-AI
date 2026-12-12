"""Report costs reproduce exactly from the report's own usage under its registry version."""

import json
from pathlib import Path

import pytest

from relayfix_voice.cli import main
from relayfix_voice.config import load_app_config
from relayfix_voice.pricing import load_registry
from relayfix_voice.reporting.reprice import reprice_report
from relayfix_voice.session import VoiceSession
from tests.factories import full_usage


@pytest.fixture
def cfg(project_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(project_root)
    monkeypatch.setenv("RELAYFIX_REPORTS_DIR", str(tmp_path / "reports"))
    return load_app_config()


def _session_report(cfg) -> dict:
    registry = load_registry(cfg.pricing_registry_path)
    session = VoiceSession(cfg, registry, session_id="s-reprice")
    full_usage(session.ledger)
    return json.loads(session.finalize().read_text(encoding="utf-8"))


def test_fresh_report_reproduces_exactly(cfg) -> None:
    report = _session_report(cfg)
    result = reprice_report(report, load_registry(cfg.pricing_registry_path))
    assert result.same_registry and result.matches
    assert any(line.stored is not None for line in result.lines)


def test_tampered_amount_is_caught(cfg) -> None:
    report = _session_report(cfg)
    report["cost"]["api"]["lines"][0]["amount"]["value"] = "999"
    result = reprice_report(report, load_registry(cfg.pricing_registry_path))
    assert not result.matches


def test_cli_fails_only_on_same_registry_mismatch(cfg, capsys) -> None:
    report = _session_report(cfg)
    path = Path(cfg.reports_dir) / "s-reprice.json"
    assert main(["report", "reprice"]) == 0
    report["cost"]["api"]["lines"][0]["amount"]["value"] = "999"
    report["cost"]["registry_version"] = "old"
    path.write_text(json.dumps(report), encoding="utf-8")
    assert main(["report", "reprice"]) == 0  # older registry: difference expected, reported
    assert "registry changed" in capsys.readouterr().out
    report["cost"]["registry_version"] = load_registry(cfg.pricing_registry_path).registry_version
    path.write_text(json.dumps(report), encoding="utf-8")
    assert main(["report", "reprice"]) == 1
