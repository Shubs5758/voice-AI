"""Reproduce a report's API cost from its own usage and the pricing registry.

A report stores, per cost line, the usage that was priced, plus the registry version,
price date and plan tier. Repricing looks each line up again and recomputes it. With the
same registry version the result must match exactly; a mismatch is a bug. With a newer
registry, differences are expected and show what the registry change did.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from relayfix_voice.metering.cost import price_usage
from relayfix_voice.metering.quantities import Basis, Measured
from relayfix_voice.pricing import PricingRegistry


@dataclass(frozen=True)
class LineCheck:
    component: str
    sku: str
    stored: Decimal | None
    repriced: Decimal | None

    @property
    def matches(self) -> bool:
        return self.stored == self.repriced


@dataclass(frozen=True)
class RepriceResult:
    session_id: str
    stored_registry: str
    current_registry: str
    lines: tuple[LineCheck, ...]

    @property
    def same_registry(self) -> bool:
        return self.stored_registry == self.current_registry

    @property
    def matches(self) -> bool:
        return all(line.matches for line in self.lines)


def _dec(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def reprice_report(report: dict[str, Any], registry: PricingRegistry) -> RepriceResult:
    cost = report["cost"]
    on = date.fromisoformat(cost["priced_on"])
    checks = []
    for line in cost["api"]["lines"]:
        quote = registry.lookup(line["sku"], on, report["plan_tier"])
        value = _dec(line["usage"]["value"])
        usage = (
            Measured.known(value, Basis(line["usage"]["basis"]), line["usage"]["source"] or "")
            if value is not None
            else Measured.unknown(line["usage"]["source"] or "unknown")
        )
        # Lines store usage after any rounding, so applying the increment again is a no-op
        # for reports priced under the same registry.
        repriced = price_usage(line["component"], usage, quote, apply_increment=True)
        checks.append(
            LineCheck(
                line["component"], line["sku"], _dec(line["amount"]["value"]), repriced.amount.value
            )
        )
    return RepriceResult(
        session_id=report["session_id"],
        stored_registry=cost["registry_version"],
        current_registry=registry.registry_version,
        lines=tuple(checks),
    )


def format_reprice(result: RepriceResult) -> str:
    out = [
        f"{result.session_id}: registry {result.stored_registry} -> {result.current_registry}"
        + ("" if result.same_registry else "  (registry changed: differences expected)")
    ]
    for line in result.lines:
        status = "ok" if line.matches else "DIFF"
        out.append(f"  {status:4} {line.sku:50} stored={line.stored} repriced={line.repriced}")
    return "\n".join(out)
