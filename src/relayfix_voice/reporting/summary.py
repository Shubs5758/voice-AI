"""Baseline summary over session reports: cost per minute, latency, usage completeness.

Cost per minute is duration-weighted (total cost / total connected minutes), never a mean
of per-session rates. Percentiles use the nearest-rank method over all turns pooled.
Completeness counts, for each usage field, how many sessions measured it on each basis
(provider_reported, observed, estimated) and how many left it unknown.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from relayfix_voice.reporting.totals import Totals, compute_totals


def percentile(values: list[int], p: int) -> int | None:
    """Nearest-rank percentile; None for no data."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


@dataclass
class Summary:
    totals: Totals
    partial_sessions: int = 0
    response_ms: list[int] = field(default_factory=list)
    interruption_ms: list[int] = field(default_factory=list)
    completeness: dict[str, Counter] = field(default_factory=dict)
    events: Counter = field(default_factory=Counter)
    errors: Counter = field(default_factory=Counter)

    @property
    def cost_per_minute(self) -> Decimal | None:
        if self.totals.connected_seconds == 0:
            return None
        return self.totals.api_cost / (self.totals.connected_seconds / 60)


def summarize(reports: Iterable[dict[str, Any]], since: datetime, until: datetime) -> Summary:
    selected = [r for r in reports if since <= datetime.fromisoformat(r["started_at"]) < until]
    out = Summary(totals=compute_totals(selected, since, until))
    for r in selected:
        out.partial_sessions += bool(r["cost"]["api"]["partial"])
        for turn in r["turns"]:
            value = turn["response_latency_ms"]["value"]
            if value is not None:
                out.response_ms.append(int(Decimal(value)))
            if turn["interrupted"] and turn["interruption_latency_ms"] is not None:
                out.interruption_ms.append(int(Decimal(turn["interruption_latency_ms"])))
        for kind, measured in r["usage"].items():
            basis = measured["basis"] if measured["value"] is not None else "unknown"
            out.completeness.setdefault(kind, Counter())[basis] += 1
        out.events.update(r.get("pipeline_events") or {})
        out.errors.update(r.get("errors") or {})
    return out


def format_summary(s: Summary) -> str:
    t = s.totals
    cpm = s.cost_per_minute
    lines = [
        f"Sessions: {t.sessions} ({s.partial_sessions} partial)   "
        f"Connected: {(t.connected_seconds / 60).quantize(Decimal('0.01'))} min",
        f"API cost: INR {t.api_cost.quantize(Decimal('0.01'))} (ESTIMATED)   "
        f"per connected minute: "
        + ("n/a" if cpm is None else f"INR {cpm.quantize(Decimal('0.001'))}")
        + "  (duration-weighted)",
        "",
        "Latency (ms, server-side, nearest rank)   n     p50    p95    max",
    ]
    for name, values in (
        ("response (speech end -> bot audio)", s.response_ms),
        ("interruption (barge-in -> silence)", s.interruption_ms),
    ):
        lines.append(
            f"  {name:38} {len(values):3} {percentile(values, 50) or '-':>7} "
            f"{percentile(values, 95) or '-':>6} {max(values) if values else '-':>6}"
        )
    lines += ["", "Usage completeness (sessions per basis)"]
    bases = ("provider_reported", "observed", "estimated", "unknown")
    lines.append(f"  {'field':30}" + "".join(f"{b:>19}" for b in bases))
    for kind in sorted(s.completeness):
        counts = s.completeness[kind]
        lines.append(f"  {kind:30}" + "".join(f"{counts.get(b, 0):>19}" for b in bases))
    if s.events:
        lines += [
            "",
            "Pipeline events: " + ", ".join(f"{k}={v}" for k, v in sorted(s.events.items())),
        ]
    lines.append(
        "Errors: " + (", ".join(f"{k}={v}" for k, v in sorted(s.errors.items())) or "none")
    )
    return "\n".join(lines)
