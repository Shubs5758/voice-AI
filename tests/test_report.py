import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from relayfix_voice.metering.cost import price_session
from relayfix_voice.metering.report import (
    PrivacyViolation,
    build_session_report,
    check_privacy,
    write_report,
)
from relayfix_voice.pricing import load_registry
from tests.factories import T0, full_usage, make_ledger


@pytest.fixture
def report(project_root: Path) -> dict:
    registry = load_registry(project_root / "config" / "pricing.yaml")
    ledger = full_usage(make_ledger("3f2b8c1e-6d4a-4b7e-9c11-912345678901"))
    turn = ledger.start_turn("turn-1", T0)
    turn.user_speech_end_at = T0 + timedelta(seconds=3)
    turn.first_bot_audio_at = T0 + timedelta(seconds=3, milliseconds=900)
    interrupted = ledger.start_turn("turn-2", T0 + timedelta(seconds=10))
    interrupted.interrupted = True
    interrupted.interruption_latency_ms = Decimal(150)
    return build_session_report(ledger, price_session(ledger, registry))


def test_report_has_required_fields(report: dict) -> None:
    usage = report["usage"]
    for field in (
        "stt_audio_sent_seconds",
        "stt_billed_seconds",
        "tts_chars_requested",
        "tts_chars_synthesized",
        "tts_chars_cached",
        "llm_input_tokens",
        "llm_cached_input_tokens",
        "llm_output_tokens",
    ):
        assert field in usage
    assert usage["stt_billed_seconds"]["basis"] == "provider_reported"
    assert report["providers"]["tts"]["model"] == "bulbul:v4-flash"
    assert report["retries"] == 0 and report["fallbacks"] == 0
    assert report["cost"]["registry_version"] == "2026-12-12.2"
    assert report["cost"]["api"]["partial"] is False
    assert set(report["cost"]["telephony_projected"]) == {"plivo_sip", "plivo_voice_api"}
    assert report["latency"]["response"]["count"] == 1
    assert report["latency"]["response"]["missing"] == 1
    assert report["latency"]["response"]["p50"] == "900"
    assert report["latency"]["interruption"]["p95"] == "150"


def test_report_round_trips_as_json(report: dict, tmp_path: Path) -> None:
    path = write_report(report, tmp_path / "reports")
    assert path.name == f"{report['session_id']}.json"
    assert json.loads(path.read_text(encoding="utf-8")) == report


def test_unsafe_session_id_rejected(report: dict, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="file name"):
        write_report({**report, "session_id": "../escape"}, tmp_path)


@pytest.mark.parametrize(
    "bad",
    [
        {"transcript": "anything"},
        {"nested": [{"Text": "x"}]},
        {"note": "call me on 9876543210"},
        {"note": "+91 9876543210"},
        {"note": "reach me at someone@example.com"},
        {"note": "sk-ABCDEFGHIJKLMNOP1234"},
        {"note": "mera order kab aayega bhai please check karo jaldi se abhi ke abhi"},
    ],
)
def test_privacy_guard_rejects(bad: dict) -> None:
    with pytest.raises(PrivacyViolation):
        check_privacy(bad)


@pytest.mark.parametrize(
    "fine",
    [
        {"value": "0.9800000000"},
        {"value": "1.0485833333333333333333333"},
        {"session_id": "3f2b8c1e-6d4a-4b7e-9c11-912345678901"},
        {"started_at": "2026-12-20T10:00:00+00:00"},
        {"sku": "sarvam.llm.sarvam-105b.cached_input"},
    ],
)
def test_privacy_guard_allows_normal_values(fine: dict) -> None:
    check_privacy(fine)
