"""Usage totals over a time window, for reconciling against a provider's usage dashboard.

Reads session reports (never raw audio or transcripts) and sums, per pricing SKU, the
metered usage and the estimated cost. A null value in any report makes that SKU's total
unknown-in-part: it is counted, not treated as 0.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

# India has no daylight saving, so a fixed offset is exact (and needs no tz database).
IST = timezone(timedelta(hours=5, minutes=30), "IST")


@dataclass
class SkuTotal:
    sku: str
    unit: str | None = None
    usage: Decimal = Decimal(0)
    cost: Decimal = Decimal(0)
    sessions: int = 0
    unknown_usage: int = 0  # sessions where this SKU's usage was null
    unknown_cost: int = 0  # sessions where its cost was null (e.g. rate unknown)


@dataclass
class Totals:
    since: datetime
    until: datetime
    sessions: int = 0
    connected_seconds: Decimal = Decimal(0)
    unknown_duration: int = 0
    by_sku: dict[str, SkuTotal] = field(default_factory=dict)

    @property
    def api_cost(self) -> Decimal:
        return sum((t.cost for t in self.by_sku.values()), Decimal(0))

    @property
    def partial(self) -> bool:
        return self.unknown_duration > 0 or any(
            t.unknown_usage or t.unknown_cost for t in self.by_sku.values()
        )


def _dec(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def load_reports(reports_dir: Path) -> Iterable[dict[str, Any]]:
    for path in sorted(Path(reports_dir).glob("*.json")):
        yield json.loads(path.read_text(encoding="utf-8"))


def compute_totals(reports: Iterable[dict[str, Any]], since: datetime, until: datetime) -> Totals:
    if since.tzinfo is None or until.tzinfo is None:
        raise ValueError("since/until must be timezone-aware")
    out = Totals(since=since, until=until)
    for report in reports:
        started = datetime.fromisoformat(report["started_at"])
        if not since <= started < until:
            continue
        out.sessions += 1
        seconds = _dec(report["connected_seconds"]["value"])
        if seconds is None:
            out.unknown_duration += 1
        else:
            out.connected_seconds += seconds
        for line in report["cost"]["api"]["lines"]:
            total = out.by_sku.setdefault(line["sku"], SkuTotal(sku=line["sku"]))
            total.sessions += 1
            total.unit = total.unit or line["rate"].get("unit")
            usage = _dec(line["usage"]["value"])
            cost = _dec(line["amount"]["value"])
            if usage is None:
                total.unknown_usage += 1
            else:
                total.usage += usage
            if cost is None:
                total.unknown_cost += 1
            else:
                total.cost += cost
    return out


def format_totals(t: Totals) -> str:
    def q(x: Decimal, places: str = "0.01") -> str:
        return str(x.quantize(Decimal(places)))

    lines = [
        f"Window (IST): {t.since.astimezone(IST):%Y-%m-%d %H:%M} to "
        f"{t.until.astimezone(IST):%Y-%m-%d %H:%M}",
        f"Sessions: {t.sessions}   Connected: {q(t.connected_seconds / 60)} min"
        + (f"   ({t.unknown_duration} with unknown duration)" if t.unknown_duration else ""),
        "",
        f"{'SKU':50} {'usage':>12} {'unit':14} {'est. cost INR':>13}  unknown",
    ]
    for total in sorted(t.by_sku.values(), key=lambda x: x.sku):
        usage = total.usage
        unit = total.unit or ""
        if unit == "audio_minute":  # reports hold STT usage in seconds
            usage, unit = usage / 60, "audio_minute"
        unknown = (
            f"{total.unknown_usage} usage / {total.unknown_cost} cost"
            if total.unknown_usage or total.unknown_cost
            else "-"
        )
        lines.append(
            f"{total.sku:50} {q(usage, '0.001'):>12} {unit:14} {q(total.cost):>13}  {unknown}"
        )
    lines += [
        "",
        f"Estimated API cost: INR {q(t.api_cost)}"
        + ("  (PARTIAL: some usage or rates unknown)" if t.partial else ""),
        "All costs are ESTIMATED (metered usage x registry rate), GST excluded.",
    ]
    return "\n".join(lines)
