from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from relayfix_voice.metering.cost import aggregate, price_session, sku_for
from relayfix_voice.metering.ledger import ProviderRef, UsageKind
from relayfix_voice.metering.quantities import Basis
from relayfix_voice.pricing import load_registry
from tests.factories import add, full_usage, make_ledger

D = Decimal


@pytest.fixture
def registry(project_root: Path):
    return load_registry(project_root / "config" / "pricing.yaml")


def _line(cost, component):
    return next(line for line in cost.lines if line.component == component)


def test_sku_naming_matches_registry(registry) -> None:
    assert sku_for("stt", ProviderRef("sarvam", "saaras:v4")) in registry.skus
    assert sku_for("tts", ProviderRef("sarvam", "bulbul:v4-flash")) in registry.skus
    assert sku_for("llm", ProviderRef("sarvam", "sarvam-105b"), "output") in registry.skus


def test_fully_metered_session(registry) -> None:
    cost = price_session(full_usage(make_ledger()), registry)
    assert not cost.partial

    stt = _line(cost, "stt")
    assert stt.usage.basis is Basis.PROVIDER_REPORTED  # billed seconds preferred over sent
    assert stt.amount.value == D(50) * D("0.49") / 60
    assert stt.amount.basis is Basis.ESTIMATED  # usage x rate, not reconciled

    assert _line(cost, "tts").amount.value == D("0.6")  # 300 chars x Rs 2 / 1k
    assert _line(cost, "llm.input").usage.value == D(3000)  # 4,000 - 1,000 cached
    assert _line(cost, "llm.input").amount.value == D("0.03")
    assert _line(cost, "llm.cached_input").amount.value == D("0.00025")
    assert _line(cost, "llm.output").amount.value == D("0.01")

    expected = D(50) * D("0.49") / 60 + D("0.6") + D("0.04025")
    assert cost.api_cost.value == expected
    assert cost.api_cost_per_connected_minute.value == expected / 2  # 120 s connected


def test_stt_falls_back_to_sent_audio_as_estimate(registry) -> None:
    cost = price_session(full_usage(make_ledger(), billed_stt=False), registry)
    stt = _line(cost, "stt")
    assert stt.usage.value == D(51)  # 50.4 s rounded up to the 1-second increment
    assert stt.usage.basis is Basis.ESTIMATED
    assert "estimated from audio sent" in stt.notes[0]


def test_missing_usage_makes_total_partial_not_zero(registry) -> None:
    ledger = make_ledger()
    add(ledger, UsageKind.STT_BILLED_SECONDS, 30, basis=Basis.PROVIDER_REPORTED)
    cost = price_session(ledger, registry)
    assert cost.partial
    assert set(cost.unknown_components) == {
        "tts",
        "llm.input",
        "llm.cached_input",
        "llm.output",
    }
    assert cost.api_cost.value == D(30) * D("0.49") / 60  # known lines only


def test_unknown_cached_count_makes_input_unknown(registry) -> None:
    ledger = full_usage(make_ledger())
    add(ledger, UsageKind.LLM_CACHED_INPUT_TOKENS, None)
    cost = price_session(ledger, registry)
    assert {"llm.input", "llm.cached_input"} <= set(cost.unknown_components)


def test_introductory_rate_expiry_makes_llm_unknown(registry) -> None:
    start = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)
    cost = price_session(full_usage(make_ledger(start=start)), registry)
    assert cost.partial
    line = _line(cost, "llm.output")
    assert line.rate.unknown_reason == "price_unknown"
    assert line.amount.value is None


def test_fallback_provider_priced_separately(registry) -> None:
    ledger = full_usage(make_ledger())
    add(
        ledger,
        UsageKind.STT_BILLED_SECONDS,
        5,
        ref=ProviderRef("othervendor", "stt-1"),
        is_fallback=True,
        basis=Basis.PROVIDER_REPORTED,
    )
    cost = price_session(ledger, registry)
    stt_lines = [line for line in cost.lines if line.component == "stt"]
    assert len(stt_lines) == 2
    assert stt_lines[1].rate.unknown_reason == "unknown_sku"  # no rate for that vendor
    assert cost.partial


@pytest.mark.parametrize(
    ("seconds", "sip", "voice_api"),
    [
        (120, D("1.2"), D("0.76")),  # 2:00 -> 4 pulses of 30 s
        (121, D(121) * D("0.6") / 60, D("0.95")),  # 2:01 -> SIP per second, 5 pulses
    ],
)
def test_telephony_projected_for_both_routes(registry, seconds, sip, voice_api) -> None:
    cost = price_session(full_usage(make_ledger(connected_s=seconds)), registry)
    sip_line = cost.telephony["plivo_sip"]
    api_line = cost.telephony["plivo_voice_api"]
    assert sip_line.amount.value == sip
    assert api_line.amount.value == voice_api
    assert sip_line.amount.basis is Basis.PROJECTED
    assert any("billing increment unknown" in n for n in sip_line.notes)
    assert "telephony.plivo_sip" not in cost.unknown_components  # never mixed into API cost
    combined = cost.projected_total_per_connected_minute("plivo_sip")
    assert combined.basis is Basis.PROJECTED


def test_unknown_duration_makes_per_minute_unknown(registry) -> None:
    cost = price_session(full_usage(make_ledger(connected_s=None)), registry)
    assert cost.api_cost.is_known
    assert not cost.api_cost_per_connected_minute.is_known
    assert not cost.telephony["plivo_sip"].amount.is_known


def test_aggregate_is_duration_weighted(registry) -> None:
    short = make_ledger("s-short", connected_s=60)
    add(short, UsageKind.TTS_CHARS_SYNTHESIZED, 1000)  # Rs 2.00 in 1 min
    long = make_ledger("s-long", connected_s=540)
    add(long, UsageKind.TTS_CHARS_SYNTHESIZED, 1000)  # Rs 2.00 in 9 min
    costs = [price_session(short, registry), price_session(long, registry)]

    agg = aggregate(costs)
    assert agg.api_cost_per_connected_minute.value == D("0.4")  # Rs 4 / 10 min
    naive_mean = sum(c.api_cost_per_connected_minute.value for c in costs) / 2
    assert naive_mean != D("0.4")  # (2.00 + 0.222...) / 2 would be wrong
    assert agg.connected_minutes.value == D(10)
    assert agg.partial  # STT and LLM usage unknown in these sessions


def test_aggregate_excludes_unknown_duration_from_both_sides(registry) -> None:
    good = price_session(full_usage(make_ledger("s-good")), registry)
    no_duration = price_session(full_usage(make_ledger("s-nodur", connected_s=None)), registry)
    agg = aggregate([good, no_duration])
    assert agg.sessions_included == 1
    assert agg.excluded_session_ids == ("s-nodur",)
    assert agg.partial
    assert agg.api_cost.value == good.api_cost.value


def test_aggregate_of_nothing_is_unknown() -> None:
    agg = aggregate([])
    assert not agg.api_cost_per_connected_minute.is_known
    assert agg.partial


def test_provider_billed_seconds_round_up_per_session(registry) -> None:
    # Reconciled 2026-12-12: the dashboard bills each session rounded up to a whole second.
    ledger = make_ledger()
    add(ledger, UsageKind.STT_BILLED_SECONDS, D("52.58"), basis=Basis.PROVIDER_REPORTED)
    (stt,) = [line for line in price_session(ledger, registry).lines if line.component == "stt"]
    assert stt.amount.value == D(53) * D("0.49") / 60
