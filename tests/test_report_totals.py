"""relayfix report totals: per-SKU sums over a window, unknowns counted, not zeroed."""

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from relayfix_voice.cli import main
from relayfix_voice.reporting.totals import IST, compute_totals


def _report(session_id: str, started: str, seconds: str | None, lines: list[dict]) -> dict:
    return {
        "session_id": session_id,
        "started_at": started,
        "connected_seconds": {"value": seconds},
        "cost": {"api": {"lines": lines}},
    }


def _line(sku: str, unit: str, usage: str | None, amount: str | None) -> dict:
    return {
        "sku": sku,
        "rate": {"unit": unit},
        "usage": {"value": usage},
        "amount": {"value": amount},
    }


STT = "sarvam.stt.saaras-v4"
TTS = "sarvam.tts.bulbul-v4-flash"

REPORTS = [
    _report(
        "a",
        "2026-12-12T09:00:00+00:00",
        "60",
        [
            _line(STT, "audio_minute", "60", "0.49"),
            _line(TTS, "chars_1k", "500", "1.00"),
        ],
    ),
    _report(
        "b",
        "2026-12-12T10:00:00+00:00",
        "30",
        [
            _line(STT, "audio_minute", "30", "0.245"),
            _line(TTS, "chars_1k", None, None),
        ],
    ),
    # 2026-12-12 20:00 UTC is 2026-12-13 01:30 IST: outside the IST day of the 12th.
    _report("c", "2026-12-12T20:00:00+00:00", "60", [_line(STT, "audio_minute", "60", "0.49")]),
]


def test_totals_sum_per_sku_within_ist_window() -> None:
    t = compute_totals(
        REPORTS, datetime(2026, 12, 12, tzinfo=IST), datetime(2026, 12, 13, tzinfo=IST)
    )
    assert t.sessions == 2
    assert t.connected_seconds == Decimal(90)
    assert t.by_sku[STT].usage == Decimal(90) and t.by_sku[STT].cost == Decimal("0.735")
    assert t.by_sku[TTS].usage == Decimal(500) and t.by_sku[TTS].unknown_usage == 1
    assert t.api_cost == Decimal("1.735")
    assert t.partial


def test_naive_window_is_rejected() -> None:
    with pytest.raises(ValueError):
        compute_totals(REPORTS, datetime(2026, 12, 12), datetime(2026, 12, 13))  # noqa: DTZ001


def test_cli_prints_totals(tmp_path: Path, project_root: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(project_root)
    monkeypatch.setenv("RELAYFIX_REPORTS_DIR", str(tmp_path))
    for r in REPORTS:
        (tmp_path / f"{r['session_id']}.json").write_text(json.dumps(r), encoding="utf-8")
    assert main(["report", "totals", "--since", "2026-12-12"]) == 0
    out = capsys.readouterr().out
    assert "Sessions: 2" in out
    assert "1.500" in out  # 90 STT seconds shown as 1.5 audio minutes
    assert "PARTIAL" in out
