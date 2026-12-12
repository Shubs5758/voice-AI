"""Pricing registry data model.

A registry is a dated, versioned list of rate entries. Rules enforced here:

* Prices are decimal strings in the YAML (parsed to ``Decimal``). Floats and bare
  integers are rejected so no rate is ever subject to binary rounding.
* ``null`` means the price is UNKNOWN. It is allowed only with ``status: unknown``,
  and an ``unknown`` entry must have only null prices. A price is never silently 0.
* Each entry is valid on ``[effective_from, effective_to]`` (both inclusive;
  ``effective_to: null`` means open-ended). Windows for one SKU may not overlap.
* Every entry names its ``source``; ``verified`` entries also carry ``verified_on``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PLAN_TIERS: tuple[str, ...] = ("payg", "pro", "growth", "business")
ALL_TIERS_KEY = "all"

Unit = Literal[
    "audio_minute",  # speech-to-text audio
    "characters_1k",  # text-to-speech characters
    "tokens_1m",  # LLM tokens
    "call_minute",  # telephony connected time
    "month",  # fixed monthly charges
    "hour",  # compute rental
    "connected_minute",  # planning allowances expressed per connected call minute
]
Status = Literal["verified", "planning", "introductory", "unknown"]
Rounding = Literal["none", "nearest_character"]


class BillingIncrement(BaseModel):
    """Billing granularity, e.g. per second, or 30-second pulses."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    unit: Literal["second"]
    size: int = Field(gt=0)


class RateEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sku: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    models: tuple[str, ...] = ()
    unit: Unit
    prices: dict[str, Decimal | None]
    billing_increment: BillingIncrement | None = None
    rounding: Rounding = "none"
    effective_from: date
    effective_to: date | None = None
    status: Status
    source: str = Field(min_length=1)
    verified_on: date | None = None
    notes: str | None = None

    @field_validator("prices", mode="before")
    @classmethod
    def _prices_are_strings_or_null(cls, value: object) -> object:
        if not isinstance(value, dict) or not value:
            raise ValueError("prices must be a non-empty mapping of tier -> decimal string")
        for tier, price in value.items():
            if price is not None and not isinstance(price, str):
                raise ValueError(
                    f"price for tier {tier!r} must be a quoted decimal string or null, "
                    f"got {type(price).__name__} {price!r}"
                )
        return value

    @field_validator("prices")
    @classmethod
    def _prices_valid(cls, value: dict[str, Decimal | None]) -> dict[str, Decimal | None]:
        keys = set(value)
        if ALL_TIERS_KEY in keys and len(keys) > 1:
            raise ValueError(f"use either {ALL_TIERS_KEY!r} or per-tier prices, not both")
        unknown = keys - {ALL_TIERS_KEY, *PLAN_TIERS}
        if unknown:
            raise ValueError(f"unknown plan tier(s): {sorted(unknown)}")
        for tier, price in value.items():
            if price is not None and (not price.is_finite() or price < 0):
                raise ValueError(f"price for tier {tier!r} must be a finite non-negative number")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> RateEntry:
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError(f"{self.sku}: effective_to is before effective_from")
        all_null = all(p is None for p in self.prices.values())
        any_null = any(p is None for p in self.prices.values())
        if self.status == "unknown" and not all_null:
            raise ValueError(f"{self.sku}: status 'unknown' requires every price to be null")
        if any_null and self.status != "unknown":
            raise ValueError(f"{self.sku}: a null (unknown) price requires status 'unknown'")
        if self.status == "verified" and self.verified_on is None:
            raise ValueError(f"{self.sku}: status 'verified' requires verified_on")
        return self

    def covers(self, on: date) -> bool:
        return self.effective_from <= on and (self.effective_to is None or on <= self.effective_to)


class PricingRegistryFile(BaseModel):
    """The whole ``pricing.yaml`` document."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    registry_version: str = Field(min_length=1)
    currency: Literal["INR"]
    tax: Literal["excluded"]
    default_plan_tier: Literal["payg", "pro", "growth", "business"]
    rates: tuple[RateEntry, ...]

    @model_validator(mode="after")
    def _no_overlapping_windows(self) -> PricingRegistryFile:
        by_sku: dict[str, list[RateEntry]] = {}
        for entry in self.rates:
            by_sku.setdefault(entry.sku, []).append(entry)
        for sku, entries in by_sku.items():
            ordered = sorted(entries, key=lambda e: e.effective_from)
            for earlier, later in zip(ordered, ordered[1:], strict=False):
                if earlier.effective_to is None or later.effective_from <= earlier.effective_to:
                    raise ValueError(f"{sku}: overlapping effective windows")
        return self
