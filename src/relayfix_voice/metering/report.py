"""Session reports as local JSON, with a privacy guard.

Reports carry identifiers, counts, durations and costs only: no raw audio, transcripts,
secrets or personal data. ``check_privacy`` enforces that on every report before it is
written; it rejects forbidden keys and values that look like keys, phone numbers, email
addresses or free text.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any

from relayfix_voice.metering.cost import CostLine, SessionCost
from relayfix_voice.metering.ledger import SessionLedger, UsageKind
from relayfix_voice.metering.quantities import Measured

REPORT_SCHEMA_VERSION = 1

FORBIDDEN_KEYS = frozenset(
    {
        "transcript",
        "transcripts",
        "text",
        "audio",
        "raw_audio",
        "utterance",
        "content",
        "message",
        "messages",
        "prompt",
        "phone",
        "phone_number",
        "caller_id",
        "email",
        "name",
        "address",
        "api_key",
        "secret",
        "password",
        "authorization",
    }
)

_SUSPICIOUS_VALUES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("secret-like token", re.compile(r"\b(?:sk|pk|api|key|bearer)[-_][A-Za-z0-9]{12,}", re.I)),
    # Indian mobile numbers. '.' is excluded on both sides so decimal fractions such as
    # "0.9800000000" in cost values are not mistaken for phone numbers.
    ("phone number", re.compile(r"(?<![\w.-])(?:\+?91[\s-]?)?[6-9]\d{9}(?![\w.-])")),
    ("email address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
)
_MAX_WORDS = 12  # longer strings are treated as free text (could be a transcript)


class PrivacyViolation(ValueError):
    """A report contains data it must not contain."""


def check_privacy(obj: Any, path: str = "$") -> None:
    """Raise ``PrivacyViolation`` if ``obj`` holds forbidden keys or suspicious values."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).lower() in FORBIDDEN_KEYS:
                raise PrivacyViolation(f"forbidden key {key!r} at {path}")
            check_privacy(value, f"{path}.{key}")
    elif isinstance(obj, list | tuple):
        for i, value in enumerate(obj):
            check_privacy(value, f"{path}[{i}]")
    elif isinstance(obj, str):
        for label, pattern in _SUSPICIOUS_VALUES:
            if pattern.search(obj):
                raise PrivacyViolation(f"{label} in value at {path}")
        if len(obj.split()) > _MAX_WORDS:
            raise PrivacyViolation(f"free text at {path}")


def _percentile(values: list[Decimal], pct: int) -> str | None:
    """Nearest-rank percentile."""
    if not values:
        return None
    ordered = sorted(values)
    rank = (Decimal(pct) / 100 * len(ordered)).to_integral_value(rounding=ROUND_CEILING)
    return str(ordered[max(int(rank), 1) - 1])


def _latency_summary(values: Iterable[Measured | Decimal | None]) -> dict[str, Any]:
    known: list[Decimal] = []
    missing = 0
    for v in values:
        value = v.value if isinstance(v, Measured) else v
        if value is None:
            missing += 1
        else:
            known.append(value)
    return {
        "unit": "ms",
        "basis": "observed",
        "count": len(known),
        "missing": missing,
        "p50": _percentile(known, 50),
        "p95": _percentile(known, 95),
        "max": str(max(known)) if known else None,
    }


def _line_json(line: CostLine) -> dict[str, Any]:
    q = line.rate
    return {
        "component": line.component,
        "sku": line.sku,
        "usage": line.usage.to_json(),
        "rate": {
            "price": None if q.price is None else str(q.price),
            "unit": q.unit,
            "status": q.status,
            "plan_tier": q.plan_tier,
            "unknown_reason": q.unknown_reason,
        },
        "amount": line.amount.to_json(),
        "notes": list(line.notes),
    }


def _iso(value: Any) -> str | None:
    return None if value is None else value.isoformat()


def build_session_report(ledger: SessionLedger, cost: SessionCost) -> dict[str, Any]:
    if cost.session_id != ledger.session_id:
        raise ValueError("cost and ledger are for different sessions")
    turns = ledger.turns
    report: dict[str, Any] = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "session_id": ledger.session_id,
        "tenant_id": ledger.tenant_id,
        "channel": ledger.channel,
        "started_at": _iso(ledger.started_at),
        "connected_at": _iso(ledger.connected_at),
        "ended_at": _iso(ledger.ended_at),
        "end_reason": ledger.end_reason,
        "connected_seconds": ledger.connected_seconds.to_json(),
        "providers": {
            role: {"provider": ref.provider, "model": ref.model}
            for role, ref in ledger.providers.items()
        },
        "providers_used": {
            role: [{"provider": r.provider, "model": r.model} for r in ledger.served_by(role)]
            for role in ("stt", "llm", "tts")
        },
        "plan_tier": ledger.plan_tier,
        "usage": {kind.value: ledger.total(kind).to_json() for kind in UsageKind},
        "retries": ledger.retries,
        "fallbacks": ledger.fallbacks,
        "errors": dict(ledger.error_counts),
        "pipeline_events": dict(ledger.event_counts),
        "turns": [
            {
                "turn_id": t.turn_id,
                "seq": t.seq,
                "response_latency_ms": t.response_latency_ms.to_json(),
                "interrupted": t.interrupted,
                "interruption_latency_ms": (
                    None if t.interruption_latency_ms is None else str(t.interruption_latency_ms)
                ),
                "cancelled_by_turn_id": t.cancelled_by_turn_id,
            }
            for t in turns
        ],
        "latency": {
            "response": _latency_summary(t.response_latency_ms for t in turns),
            "interruption": _latency_summary(
                t.interruption_latency_ms for t in turns if t.interrupted
            ),
        },
        "cost": {
            "currency": "INR",
            "tax": "excluded",
            "registry_version": cost.registry_version,
            "priced_on": cost.priced_on.isoformat(),
            "api": {
                "label": "estimated from metered usage x registry rates; not reconciled",
                "lines": [_line_json(line) for line in cost.lines],
                "total": cost.api_cost.to_json(),
                "partial": cost.partial,
                "unknown_components": list(cost.unknown_components),
                "per_connected_minute": cost.api_cost_per_connected_minute.to_json(),
            },
            "telephony_projected": {
                route: {
                    **_line_json(line),
                    "api_plus_telephony_per_connected_minute": (
                        cost.projected_total_per_connected_minute(route).to_json()
                    ),
                }
                for route, line in cost.telephony.items()
            },
        },
    }
    check_privacy(report)
    return report


def write_report(report: dict[str, Any], reports_dir: Path | str) -> Path:
    """Check privacy again and write ``<reports_dir>/<session_id>.json``."""
    check_privacy(report)
    session_id = str(report["session_id"])
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id):
        raise ValueError("session_id is not safe to use as a file name")
    directory = Path(reports_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{session_id}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
