"""Scenario cost projection per connected minute (docs/PRODUCT_CONTEXT.md section 4).

Everything here is PROJECTED: a workload assumption times registry rates. It is a
planning tool, never evidence of achieved cost. Formulas:

    telephony/min = telephony rate per call minute
    STT/min       = (B / 60) x STT rate per audio minute
    TTS/min       = C x (1 - H) x TTS rate per 1,000 characters / 1,000
    LLM/min       = (input tokens x input rate + output tokens x output rate) / 1,000,000
    fixed/min     = (shared infra + phone numbers x number rental) / M
    GPU/min       = G x GPU hourly rate x GPU hours per month / M
    fallback/min  = speech-API fallback allowance (hybrid only)
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from relayfix_voice.metering.quantities import Basis, Measured
from relayfix_voice.pricing.registry import PricingRegistry

D = Decimal


@dataclass(frozen=True, slots=True)
class Workload:
    """Assumptions for one connected minute plus monthly volume."""

    monthly_connected_minutes: Decimal
    stt_billable_seconds_per_min: Decimal  # B
    tts_chars_per_min: Decimal  # C
    tts_cache_hit: Decimal  # H, fraction of characters served from cache
    llm_input_tokens_per_min: Decimal
    llm_output_tokens_per_min: Decimal
    phone_numbers: int = 1
    gpus: int = 0  # G
    gpu_hours_per_month: Decimal = D(720)
    speech_on_api: bool = True  # False = hybrid: STT/TTS served by the GPU pool
    speech_fallback_allowance: bool = False

    def __post_init__(self) -> None:
        if self.monthly_connected_minutes <= 0:
            raise ValueError("monthly_connected_minutes must be positive")
        if not D(0) <= self.tts_cache_hit <= D(1):
            raise ValueError("tts_cache_hit must be between 0 and 1")


# PRODUCT_CONTEXT.md section 4 workload scenarios at 100,000 minutes/month.
UNOPTIMIZED = Workload(D(100_000), D(60), D(400), D(0), D(2000), D(200))
OPTIMIZED = replace(UNOPTIMIZED, stt_billable_seconds_per_min=D(30), tts_cache_hit=D("0.75"))
HYBRID = replace(UNOPTIMIZED, gpus=1, speech_on_api=False, speech_fallback_allowance=True)
SCENARIOS: dict[str, Workload] = {
    "unoptimized": UNOPTIMIZED,
    "optimized": OPTIMIZED,
    "hybrid": HYBRID,
}


@dataclass(frozen=True, slots=True)
class ProjectionSkus:
    telephony: str = "plivo.sip.in.call_minute"
    stt: str = "sarvam.stt.saaras-v4"
    tts: str = "sarvam.tts.bulbul-v4-flash"
    llm_input: str = "sarvam.llm.sarvam-105b.input"
    llm_output: str = "sarvam.llm.sarvam-105b.output"
    phone_number: str = "plivo.number.in.month"
    shared_infra: str = "infra.shared.month"
    speech_fallback: str = "infra.speech_fallback.connected_minute"
    gpu: str = "indiaai.gpu.l4.hour"


@dataclass(frozen=True, slots=True)
class Projection:
    workload: Workload
    on: date
    plan_tier: str
    registry_version: str
    components: dict[str, Measured]
    rate_statuses: dict[str, str | None]  # sku -> verified / planning / introductory / unknown

    @property
    def unknown_components(self) -> tuple[str, ...]:
        return tuple(name for name, m in self.components.items() if not m.is_known)

    @property
    def partial(self) -> bool:
        return bool(self.unknown_components)

    @property
    def total_per_min(self) -> Measured:
        """Sum of the known components; check ``partial``."""
        known = [m for m in self.components.values() if m.is_known]
        result = Measured.known(0, Basis.PROJECTED, "projection")
        for m in known:
            result = result + m
        return result


def project(
    workload: Workload,
    registry: PricingRegistry,
    on: date,
    plan_tier: str | None = None,
    skus: ProjectionSkus | None = None,
) -> Projection:
    skus = skus or ProjectionSkus()
    tier = plan_tier or registry.default_plan_tier
    statuses: dict[str, str | None] = {}

    def rate(sku: str) -> Decimal | None:
        quote = registry.lookup(sku, on, tier)
        statuses[sku] = quote.status if quote.is_known else "unknown"
        return quote.price

    def comp(value: Decimal | None, source: str) -> Measured:
        if value is None:
            return Measured.unknown(f"rate unknown: {source}")
        return Measured.known(value, Basis.PROJECTED, source)

    def times(r: Decimal | None, factor: Decimal) -> Decimal | None:
        return None if r is None else r * factor

    w = workload
    m = w.monthly_connected_minutes
    components: dict[str, Measured] = {
        "telephony": comp(rate(skus.telephony), skus.telephony),
    }
    if w.speech_on_api:
        components["stt"] = comp(
            times(rate(skus.stt), w.stt_billable_seconds_per_min / 60), skus.stt
        )
        tts_factor = w.tts_chars_per_min * (1 - w.tts_cache_hit) / 1000
        components["tts"] = comp(times(rate(skus.tts), tts_factor), skus.tts)

    llm_in, llm_out = rate(skus.llm_input), rate(skus.llm_output)
    llm = (
        None
        if llm_in is None or llm_out is None
        else (w.llm_input_tokens_per_min * llm_in + w.llm_output_tokens_per_min * llm_out)
        / 1_000_000
    )
    components["llm"] = comp(llm, f"{skus.llm_input}+{skus.llm_output}")

    infra, number = rate(skus.shared_infra), rate(skus.phone_number)
    fixed = None if infra is None or number is None else (infra + w.phone_numbers * number) / m
    components["fixed"] = comp(fixed, f"{skus.shared_infra}+{skus.phone_number}")

    if w.speech_fallback_allowance:
        components["speech_fallback"] = comp(rate(skus.speech_fallback), skus.speech_fallback)
    if w.gpus:
        gpu = times(rate(skus.gpu), w.gpus * w.gpu_hours_per_month / m)
        components["gpu"] = comp(gpu, skus.gpu)

    return Projection(w, on, tier, registry.registry_version, components, statuses)
