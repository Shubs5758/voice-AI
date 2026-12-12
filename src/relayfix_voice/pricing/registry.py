"""Load the pricing registry and look up rates.

``lookup`` never raises for a missing rate and never returns 0 for one: it returns a
``RateQuote`` whose ``price`` is ``None`` (UNKNOWN) with a machine-readable ``reason``.
Callers (the cost calculator) then mark the affected totals partial.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import ValidationError

from relayfix_voice.pricing.models import (
    ALL_TIERS_KEY,
    BillingIncrement,
    PricingRegistryFile,
    RateEntry,
    Rounding,
    Status,
    Unit,
)

UnknownReason = Literal["unknown_sku", "no_rate_for_date", "tier_not_listed", "price_unknown"]


class PricingRegistryError(RuntimeError):
    """The registry file is missing or invalid."""


@dataclass(frozen=True, slots=True)
class RateQuote:
    """The rate that applies to one SKU, on one date, for one plan tier."""

    sku: str
    on: date
    plan_tier: str
    registry_version: str
    currency: str
    price: Decimal | None  # None = UNKNOWN, never 0
    unit: Unit | None = None
    status: Status | None = None
    billing_increment: BillingIncrement | None = None
    rounding: Rounding = "none"
    source: str | None = None
    unknown_reason: UnknownReason | None = None

    @property
    def is_known(self) -> bool:
        return self.price is not None


class PricingRegistry:
    def __init__(self, document: PricingRegistryFile) -> None:
        self._doc = document
        self._by_sku: dict[str, list[RateEntry]] = {}
        for entry in document.rates:
            self._by_sku.setdefault(entry.sku, []).append(entry)

    @property
    def registry_version(self) -> str:
        return self._doc.registry_version

    @property
    def currency(self) -> str:
        return self._doc.currency

    @property
    def default_plan_tier(self) -> str:
        return self._doc.default_plan_tier

    @property
    def skus(self) -> frozenset[str]:
        return frozenset(self._by_sku)

    @property
    def entries(self) -> tuple[RateEntry, ...]:
        return self._doc.rates

    def lookup(self, sku: str, on: date, plan_tier: str | None = None) -> RateQuote:
        tier = plan_tier or self.default_plan_tier
        base = {
            "sku": sku,
            "on": on,
            "plan_tier": tier,
            "registry_version": self.registry_version,
            "currency": self.currency,
        }
        entries = self._by_sku.get(sku)
        if not entries:
            return RateQuote(**base, price=None, unknown_reason="unknown_sku")
        entry = next((e for e in entries if e.covers(on)), None)
        if entry is None:
            return RateQuote(**base, price=None, unknown_reason="no_rate_for_date")

        details = {
            "unit": entry.unit,
            "status": entry.status,
            "billing_increment": entry.billing_increment,
            "rounding": entry.rounding,
            "source": entry.source,
        }
        if ALL_TIERS_KEY in entry.prices:
            price = entry.prices[ALL_TIERS_KEY]
        elif tier in entry.prices:
            price = entry.prices[tier]
        else:
            return RateQuote(**base, **details, price=None, unknown_reason="tier_not_listed")
        if price is None:
            return RateQuote(**base, **details, price=None, unknown_reason="price_unknown")
        return RateQuote(**base, **details, price=price)


def load_registry(path: Path | str) -> PricingRegistry:
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PricingRegistryError(f"Pricing registry not found: {path}") from exc
    try:
        document = PricingRegistryFile.model_validate(raw)
    except ValidationError as exc:
        raise PricingRegistryError(f"Invalid pricing registry {path}:\n{exc}") from exc
    return PricingRegistry(document)
