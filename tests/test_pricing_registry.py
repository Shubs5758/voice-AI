from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from relayfix_voice.config import load_app_config
from relayfix_voice.pricing import PricingRegistryError, load_registry

DEC_2026 = date(2026, 12, 20)
JAN_2027 = date(2027, 1, 1)


@pytest.fixture
def registry(project_root: Path):
    return load_registry(project_root / "config" / "pricing.yaml")


def _entry(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "sku": "test.sku",
        "provider": "test",
        "unit": "audio_minute",
        "prices": {"all": "1.00"},
        "effective_from": "2026-01-01",
        "status": "planning",
        "source": "unit test",
    }
    entry.update(overrides)
    return entry


def _write(tmp_path: Path, *rates: dict[str, Any]) -> Path:
    doc = {
        "schema_version": 1,
        "registry_version": "test.1",
        "currency": "INR",
        "tax": "excluded",
        "default_plan_tier": "payg",
        "rates": list(rates),
    }
    path = tmp_path / "pricing.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


# ------------------------------------------------------------------ committed registry


def test_committed_registry_loads(registry) -> None:
    assert registry.registry_version == "2026-12-12.2"
    assert registry.currency == "INR"
    assert all(entry.source for entry in registry.entries)


def test_app_config_points_at_committed_registry(project_root: Path, monkeypatch) -> None:
    monkeypatch.chdir(project_root)
    cfg = load_app_config()
    assert load_registry(cfg.pricing_registry_path).registry_version


@pytest.mark.parametrize(
    ("tier", "expected"),
    [("payg", "0.49"), ("pro", "0.45"), ("growth", "0.41"), ("business", "0.38")],
)
def test_stt_rate_by_plan_tier(registry, tier: str, expected: str) -> None:
    quote = registry.lookup("sarvam.stt.saaras-v4", DEC_2026, tier)
    assert quote.price == Decimal(expected)
    assert quote.unit == "audio_minute"
    assert quote.billing_increment is not None and quote.billing_increment.size == 1
    assert quote.status == "verified"
    assert quote.registry_version == "2026-12-12.2"


def test_default_tier_is_payg(registry) -> None:
    assert registry.lookup("sarvam.tts.bulbul-v4-flash", DEC_2026).price == Decimal("2.00")


def test_all_tier_price_applies_to_every_tier(registry) -> None:
    for tier in ("payg", "business"):
        quote = registry.lookup("sarvam.llm.sarvam-105b.output", DEC_2026, tier)
        assert quote.price == Decimal("25.00")
        assert quote.status == "introductory"


def test_introductory_llm_rate_becomes_unknown_in_2027(registry) -> None:
    assert registry.lookup("sarvam.llm.sarvam-105b.input", date(2026, 12, 31)).price == Decimal(
        "10.00"
    )
    quote = registry.lookup("sarvam.llm.sarvam-105b.input", JAN_2027)
    assert quote.price is None
    assert not quote.is_known
    assert quote.unknown_reason == "price_unknown"
    assert quote.status == "unknown"


def test_sip_and_voice_api_are_separate_routes(registry) -> None:
    sip = registry.lookup("plivo.sip.in.call_minute", DEC_2026)
    voice_api = registry.lookup("plivo.voiceapi.in.call_minute", DEC_2026)
    assert sip.price == Decimal("0.60")
    assert voice_api.price == Decimal("0.38")
    assert voice_api.billing_increment is not None and voice_api.billing_increment.size == 30
    assert sip.billing_increment is None  # not verified; cost code must treat as estimated


def test_unknown_sku_is_unknown_not_zero(registry) -> None:
    quote = registry.lookup("nobody.sells.this", DEC_2026)
    assert quote.price is None
    assert quote.unknown_reason == "unknown_sku"


def test_date_before_any_rate_is_unknown(registry) -> None:
    quote = registry.lookup("sarvam.stt.saaras-v4", date(2020, 1, 1))
    assert quote.price is None
    assert quote.unknown_reason == "no_rate_for_date"


def test_prices_are_exact_decimals(registry) -> None:
    for entry in registry.entries:
        for price in entry.prices.values():
            assert price is None or isinstance(price, Decimal)


# ------------------------------------------------------------------ validation rules


def test_tier_not_listed_is_unknown(tmp_path: Path) -> None:
    reg = load_registry(_write(tmp_path, _entry(prices={"payg": "1.00"})))
    quote = reg.lookup("test.sku", DEC_2026, "business")
    assert quote.price is None
    assert quote.unknown_reason == "tier_not_listed"


@pytest.mark.parametrize("bad_price", [0.49, 1])
def test_float_or_bare_number_price_rejected(tmp_path: Path, bad_price: float) -> None:
    with pytest.raises(PricingRegistryError, match="quoted decimal string"):
        load_registry(_write(tmp_path, _entry(prices={"all": bad_price})))


def test_negative_price_rejected(tmp_path: Path) -> None:
    with pytest.raises(PricingRegistryError, match="non-negative"):
        load_registry(_write(tmp_path, _entry(prices={"all": "-1"})))


def test_mixed_all_and_tier_prices_rejected(tmp_path: Path) -> None:
    with pytest.raises(PricingRegistryError, match="not both"):
        load_registry(_write(tmp_path, _entry(prices={"all": "1", "pro": "1"})))


def test_unknown_tier_rejected(tmp_path: Path) -> None:
    with pytest.raises(PricingRegistryError, match="unknown plan tier"):
        load_registry(_write(tmp_path, _entry(prices={"platinum": "1"})))


def test_null_price_requires_unknown_status(tmp_path: Path) -> None:
    with pytest.raises(PricingRegistryError, match="requires status 'unknown'"):
        load_registry(_write(tmp_path, _entry(prices={"all": None})))


def test_unknown_status_requires_null_prices(tmp_path: Path) -> None:
    with pytest.raises(PricingRegistryError, match="requires every price to be null"):
        load_registry(_write(tmp_path, _entry(status="unknown")))


def test_verified_requires_verified_on(tmp_path: Path) -> None:
    with pytest.raises(PricingRegistryError, match="verified_on"):
        load_registry(_write(tmp_path, _entry(status="verified")))


def test_source_required(tmp_path: Path) -> None:
    with pytest.raises(PricingRegistryError):
        load_registry(_write(tmp_path, _entry(source="")))


def test_inverted_window_rejected(tmp_path: Path) -> None:
    with pytest.raises(PricingRegistryError, match="before effective_from"):
        load_registry(
            _write(tmp_path, _entry(effective_from="2026-06-01", effective_to="2026-01-01"))
        )


def test_overlapping_windows_rejected(tmp_path: Path) -> None:
    first = _entry(effective_from="2026-01-01", effective_to="2026-06-30")
    second = _entry(effective_from="2026-06-30")
    with pytest.raises(PricingRegistryError, match="overlapping"):
        load_registry(_write(tmp_path, first, second))


def test_open_ended_entry_followed_by_another_rejected(tmp_path: Path) -> None:
    first = _entry(effective_from="2026-01-01")
    second = _entry(effective_from="2026-07-01")
    with pytest.raises(PricingRegistryError, match="overlapping"):
        load_registry(_write(tmp_path, first, second))


def test_adjacent_windows_allowed_and_selected_by_date(tmp_path: Path) -> None:
    first = _entry(effective_from="2026-01-01", effective_to="2026-06-30", prices={"all": "1"})
    second = _entry(effective_from="2026-07-01", prices={"all": "2"})
    reg = load_registry(_write(tmp_path, first, second))
    assert reg.lookup("test.sku", date(2026, 6, 30)).price == Decimal("1")
    assert reg.lookup("test.sku", date(2026, 7, 1)).price == Decimal("2")


def test_unknown_field_rejected(tmp_path: Path) -> None:
    with pytest.raises(PricingRegistryError):
        load_registry(_write(tmp_path, _entry(discount="10%")))


def test_missing_file_is_clear_error(tmp_path: Path) -> None:
    with pytest.raises(PricingRegistryError, match="not found"):
        load_registry(tmp_path / "missing.yaml")
