"""Price a session ledger with the pricing registry.

Labelling rules:

* Every API cost here is ESTIMATED: metered usage x registry rate. It becomes
  provider-reconciled only after comparison with the provider's usage dashboard or
  invoice (not done in code). Each line keeps the basis of the usage it priced.
* Telephony is PROJECTED: browser sessions have no phone bill. Both Plivo routes
  are projected from connected time.
* An unknown usage figure or rate makes that line UNKNOWN; the session total is then
  the sum of the known lines, flagged ``partial`` with the unknown components listed.
* Aggregate cost per minute is duration-weighted: total cost / total connected minutes.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, Decimal

from relayfix_voice.metering.ledger import ROLES, ProviderRef, SessionLedger, UsageKind
from relayfix_voice.metering.quantities import Basis, Measured
from relayfix_voice.pricing.registry import PricingRegistry, RateQuote

SIXTY = Decimal(60)

# Native usage unit -> how many native units make one registry rate unit.
_NATIVE_PER_RATE_UNIT: dict[str, Decimal] = {
    "audio_minute": SIXTY,  # seconds
    "call_minute": SIXTY,  # seconds
    "characters_1k": Decimal(1000),  # characters
    "tokens_1m": Decimal(1_000_000),  # tokens
}

TELEPHONY_ROUTES: dict[str, str] = {
    "plivo_sip": "plivo.sip.in.call_minute",
    "plivo_voice_api": "plivo.voiceapi.in.call_minute",
}


def sku_for(role: str, ref: ProviderRef, part: str | None = None) -> str:
    """Registry SKU naming: ``<provider>.<role>.<model with ':' -> '-'>[.<part>]``."""
    base = f"{ref.provider}.{role}.{ref.model.replace(':', '-')}"
    return f"{base}.{part}" if part else base


@dataclass(frozen=True, slots=True)
class CostLine:
    component: str  # e.g. "stt", "llm.output", "telephony.plivo_sip"
    sku: str
    usage: Measured  # in native units (seconds, characters, tokens), billing rounding applied
    rate: RateQuote
    amount: Measured
    notes: tuple[str, ...] = ()

    @property
    def is_known(self) -> bool:
        return self.amount.is_known


def _round_up(quantity: Decimal, increment: int) -> Decimal:
    size = Decimal(increment)
    return (quantity / size).to_integral_value(rounding=ROUND_CEILING) * size


def price_usage(
    component: str,
    usage: Measured,
    quote: RateQuote,
    *,
    cost_basis: Basis = Basis.ESTIMATED,
    apply_increment: bool = False,
    notes: tuple[str, ...] = (),
) -> CostLine:
    """Turn a usage figure and a rate quote into a cost line."""
    if not usage.is_known:
        amount = Measured.unknown(f"usage unknown: {usage.source}")
        return CostLine(component, quote.sku, usage, quote, amount, notes)
    if not quote.is_known:
        amount = Measured.unknown(f"rate unknown: {quote.unknown_reason}")
        return CostLine(component, quote.sku, usage, quote, amount, notes)
    assert usage.value is not None and quote.price is not None and quote.unit is not None

    divisor = _NATIVE_PER_RATE_UNIT.get(quote.unit)
    if divisor is None:
        amount = Measured.unknown(f"unit {quote.unit} is not usage-priced")
        return CostLine(component, quote.sku, usage, quote, amount, notes)

    billed = usage
    if apply_increment and quote.billing_increment is not None:
        rounded = _round_up(usage.value, quote.billing_increment.size)
        billed = Measured(rounded, usage.basis, usage.source)
    assert billed.value is not None
    # Multiply before dividing so a repeating fraction is rounded once, at the end.
    amount = Measured(billed.value * quote.price / divisor, billed.basis, billed.source)
    amount = amount.downgraded(cost_basis)
    return CostLine(component, quote.sku, billed, quote, amount, notes)


@dataclass(frozen=True, slots=True)
class SessionCost:
    session_id: str
    priced_on: date
    plan_tier: str
    registry_version: str
    connected_seconds: Measured
    lines: tuple[CostLine, ...]
    telephony: dict[str, CostLine]

    @property
    def unknown_components(self) -> tuple[str, ...]:
        return tuple(line.component for line in self.lines if not line.is_known)

    @property
    def partial(self) -> bool:
        return bool(self.unknown_components)

    @property
    def api_cost(self) -> Measured:
        """Sum of the known API cost lines. Check ``partial`` before trusting it as a total."""
        known = [line.amount for line in self.lines if line.is_known]
        if not known:
            return Measured.unknown("no API cost line could be priced")
        result = known[0]
        for amount in known[1:]:
            result = result + amount
        return result

    @property
    def api_cost_per_connected_minute(self) -> Measured:
        return per_minute(self.api_cost, self.connected_seconds)

    def projected_total_per_connected_minute(self, route: str) -> Measured:
        """API cost plus projected telephony for one route, per connected minute."""
        combined = self.api_cost + self.telephony[route].amount
        return per_minute(combined, self.connected_seconds).downgraded(Basis.PROJECTED)


def per_minute(amount: Measured, seconds: Measured) -> Measured:
    if not amount.is_known:
        return amount
    if not seconds.is_known:
        return Measured.unknown(f"duration unknown: {seconds.source}")
    assert seconds.value is not None and seconds.basis is not None
    if seconds.value == 0:
        return Measured.unknown("zero connected duration")
    return Measured(
        amount.value * SIXTY / seconds.value,  # type: ignore[operator]
        amount.basis,
        f"{amount.source}/{seconds.source}",
    )


# --------------------------------------------------------------------- per role


def _refs_for(ledger: SessionLedger, role: str) -> list[ProviderRef]:
    """Who to price for a role: whoever recorded usage, else the configured provider."""
    served = ledger.served_by(role)
    if served:
        return served
    configured = ledger.providers.get(role)
    return [configured] if configured else []


def _stt_lines(ledger: SessionLedger, registry: PricingRegistry, on: date) -> list[CostLine]:
    lines = []
    for ref in _refs_for(ledger, "stt"):
        quote = registry.lookup(sku_for("stt", ref), on, ledger.plan_tier)
        billed = ledger.total(UsageKind.STT_BILLED_SECONDS, provider=ref.provider, model=ref.model)
        if billed.is_known:
            # Sarvam bills each streaming session rounded up to its increment (whole
            # seconds): reconciled exactly with the usage dashboard on 2026-12-12.
            lines.append(price_usage("stt", billed, quote, apply_increment=True))
            continue
        sent = ledger.total(
            UsageKind.STT_AUDIO_SENT_SECONDS, provider=ref.provider, model=ref.model
        )
        note = ("provider-billed seconds unavailable; estimated from audio sent",)
        lines.append(
            price_usage(
                "stt", sent.downgraded(Basis.ESTIMATED), quote, apply_increment=True, notes=note
            )
        )
    return lines


def _tts_lines(ledger: SessionLedger, registry: PricingRegistry, on: date) -> list[CostLine]:
    lines = []
    for ref in _refs_for(ledger, "tts"):
        quote = registry.lookup(sku_for("tts", ref), on, ledger.plan_tier)
        synthesized = ledger.total(
            UsageKind.TTS_CHARS_SYNTHESIZED, provider=ref.provider, model=ref.model
        )
        lines.append(price_usage("tts", synthesized, quote))
    return lines


def _llm_lines(ledger: SessionLedger, registry: PricingRegistry, on: date) -> list[CostLine]:
    lines = []
    for ref in _refs_for(ledger, "llm"):

        def q(part: str, ref: ProviderRef = ref) -> RateQuote:
            return registry.lookup(sku_for("llm", ref, part), on, ledger.plan_tier)

        def t(kind: UsageKind, ref: ProviderRef = ref) -> Measured:
            return ledger.total(kind, provider=ref.provider, model=ref.model)

        all_input = t(UsageKind.LLM_INPUT_TOKENS)
        cached = t(UsageKind.LLM_CACHED_INPUT_TOKENS)
        uncached = all_input - cached  # UNKNOWN if the cached count is unknown
        lines.append(price_usage("llm.input", uncached, q("input")))
        lines.append(price_usage("llm.cached_input", cached, q("cached_input")))
        lines.append(price_usage("llm.output", t(UsageKind.LLM_OUTPUT_TOKENS), q("output")))
    return lines


def _telephony(ledger: SessionLedger, registry: PricingRegistry, on: date) -> dict[str, CostLine]:
    seconds = ledger.connected_seconds.downgraded(Basis.PROJECTED)
    result = {}
    for route, sku in TELEPHONY_ROUTES.items():
        quote = registry.lookup(sku, on, ledger.plan_tier)
        notes: tuple[str, ...] = ("browser session: no phone bill; projected",)
        if quote.is_known and quote.billing_increment is None:
            notes += ("billing increment unknown; billed per second",)
        result[route] = price_usage(
            f"telephony.{route}",
            seconds,
            quote,
            cost_basis=Basis.PROJECTED,
            apply_increment=True,
            notes=notes,
        )
    return result


def price_session(
    ledger: SessionLedger, registry: PricingRegistry, on: date | None = None
) -> SessionCost:
    """Price a session. Rates are looked up for ``on`` (default: the session's start date)."""
    priced_on = on or ledger.started_at.date()
    lines: list[CostLine] = []
    lines += _stt_lines(ledger, registry, priced_on)
    lines += _llm_lines(ledger, registry, priced_on)
    lines += _tts_lines(ledger, registry, priced_on)
    for role in ROLES:
        if not any(line.component.split(".")[0] == role for line in lines):
            missing = Measured.unknown(f"no {role} provider configured or recorded")
            quote = registry.lookup(f"unconfigured.{role}", priced_on, ledger.plan_tier)
            lines.append(price_usage(role, missing, quote))
    return SessionCost(
        session_id=ledger.session_id,
        priced_on=priced_on,
        plan_tier=ledger.plan_tier,
        registry_version=registry.registry_version,
        connected_seconds=ledger.connected_seconds,
        lines=tuple(lines),
        telephony=_telephony(ledger, registry, priced_on),
    )


# --------------------------------------------------------------------- aggregate


@dataclass(frozen=True, slots=True)
class AggregateCost:
    session_count: int
    sessions_included: int
    connected_seconds: Measured
    api_cost: Measured
    partial: bool
    excluded_session_ids: tuple[str, ...]

    @property
    def connected_minutes(self) -> Measured:
        if self.connected_seconds.value is None:
            return self.connected_seconds
        return Measured(
            self.connected_seconds.value / SIXTY,
            self.connected_seconds.basis,
            self.connected_seconds.source,
        )

    @property
    def api_cost_per_connected_minute(self) -> Measured:
        return per_minute(self.api_cost, self.connected_seconds)


def aggregate(costs: Iterable[SessionCost]) -> AggregateCost:
    """Duration-weighted: sum of costs / sum of connected minutes over the same sessions.

    Sessions without a known duration or any known cost are excluded from both numerator
    and denominator and the result is marked partial; so is any partial session.
    """
    included: list[SessionCost] = []
    excluded: list[str] = []
    count = 0
    for c in costs:
        count += 1
        if c.connected_seconds.is_known and c.api_cost.is_known:
            included.append(c)
        else:
            excluded.append(c.session_id)
    partial = bool(excluded) or any(c.partial for c in included)
    if not included:
        unknown = Measured.unknown("no session could be priced")
        return AggregateCost(count, 0, unknown, unknown, True, tuple(excluded))
    seconds = included[0].connected_seconds
    cost = included[0].api_cost
    for c in included[1:]:
        seconds = seconds + c.connected_seconds
        cost = cost + c.api_cost
    return AggregateCost(
        session_count=count,
        sessions_included=len(included),
        connected_seconds=seconds,
        api_cost=cost,
        partial=partial,
        excluded_session_ids=tuple(excluded),
    )
