"""Baseline summary: duration-weighted cost, nearest-rank percentiles, completeness counts."""

from datetime import datetime
from decimal import Decimal

from relayfix_voice.reporting.summary import percentile, summarize
from relayfix_voice.reporting.totals import IST


def _turn(latency: str | None, interrupted_ms: str | None = None) -> dict:
    return {
        "response_latency_ms": {"value": latency},
        "interrupted": interrupted_ms is not None,
        "interruption_latency_ms": interrupted_ms,
    }


def _report(sid: str, seconds: str, cost: str, turns: list[dict], partial: bool) -> dict:
    return {
        "session_id": sid,
        "started_at": "2026-12-12T09:00:00+00:00",
        "connected_seconds": {"value": seconds},
        "turns": turns,
        "usage": {
            "stt_billed_seconds": {"value": seconds, "basis": "provider_reported"},
            "llm_input_tokens": {"value": None if partial else "10", "basis": "observed"},
        },
        "pipeline_events": {"llm_requests": len(turns)},
        "errors": {},
        "cost": {
            "api": {
                "partial": partial,
                "lines": [
                    {
                        "sku": "x",
                        "rate": {"unit": "chars_1k"},
                        "usage": {"value": "1"},
                        "amount": {"value": cost},
                    }
                ],
            }
        },
    }


def test_percentile_nearest_rank() -> None:
    assert percentile([], 50) is None
    assert percentile([5], 95) == 5
    assert percentile([1, 2, 3, 4], 50) == 2
    assert percentile(list(range(1, 21)), 95) == 19


def test_summary_is_duration_weighted() -> None:
    reports = [
        _report("a", "60", "1.00", [_turn("1000"), _turn(None)], partial=False),
        _report("b", "180", "1.00", [_turn("2000", interrupted_ms="90")], partial=True),
    ]
    s = summarize(reports, datetime(2026, 12, 12, tzinfo=IST), datetime(2026, 12, 13, tzinfo=IST))
    # 2.00 over 4 minutes = 0.50/min; a mean of per-session rates would give 0.667.
    assert s.cost_per_minute == Decimal("0.5")
    assert s.response_ms == [1000, 2000] and s.interruption_ms == [90]
    assert s.partial_sessions == 1
    assert s.completeness["llm_input_tokens"] == {"observed": 1, "unknown": 1}
    assert s.completeness["stt_billed_seconds"] == {"provider_reported": 2}
    assert s.events["llm_requests"] == 3
