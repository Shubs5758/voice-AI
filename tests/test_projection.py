"""Reproduce the PRODUCT_CONTEXT.md section 4 cost model, then apply verified rates."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from relayfix_voice.pricing import load_registry
from relayfix_voice.projection import (
    HYBRID,
    OPTIMIZED,
    UNOPTIMIZED,
    ProjectionSkus,
    project,
)

D = Decimal
ON = date(2026, 12, 20)

PLANNING_SKUS = ProjectionSkus(
    telephony="plan.telephony",
    stt="plan.stt",
    tts="plan.tts",
    llm_input="plan.llm.input",
    llm_output="plan.llm.output",
    phone_number="plan.number",
    shared_infra="plan.infra",
    speech_fallback="plan.fallback",
    gpu="plan.gpu",
)


@pytest.fixture
def planning_registry(tmp_path: Path):
    """The prior planning rates exactly as PRODUCT_CONTEXT.md section 4 lists them."""
    rates = {
        "plan.telephony": ("call_minute", "0.40"),
        "plan.stt": ("audio_minute", "0.49"),
        "plan.tts": ("characters_1k", "2.00"),
        "plan.llm.input": ("tokens_1m", "13.50"),
        "plan.llm.output": ("tokens_1m", "45.00"),
        "plan.number": ("month", "200"),
        "plan.infra": ("month", "4000"),
        "plan.fallback": ("connected_minute", "0.08"),
        "plan.gpu": ("hour", "44.86"),
    }
    doc = {
        "schema_version": 1,
        "registry_version": "planning-model",
        "currency": "INR",
        "tax": "excluded",
        "default_plan_tier": "payg",
        "rates": [
            {
                "sku": sku,
                "provider": "plan",
                "unit": unit,
                "prices": {"all": price},
                "effective_from": "2026-01-01",
                "status": "planning",
                "source": "docs/PRODUCT_CONTEXT.md section 4",
            }
            for sku, (unit, price) in rates.items()
        ],
    }
    path = tmp_path / "planning.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return load_registry(path)


@pytest.fixture
def registry(project_root: Path):
    return load_registry(project_root / "config" / "pricing.yaml")


def _c(projection, name):
    return projection.components[name].value


def test_unoptimized_components_match_document(planning_registry) -> None:
    p = project(UNOPTIMIZED, planning_registry, ON, skus=PLANNING_SKUS)
    assert _c(p, "telephony") == D("0.40")
    assert _c(p, "stt") == D("0.49")
    assert _c(p, "tts") == D("0.8")
    assert _c(p, "llm") == D("0.036")  # the document rounds this to 0.04
    assert _c(p, "fixed") == D("0.042")
    # Document: Rs 1.772 with LLM rounded up by Rs 0.004.
    assert p.total_per_min.value == D("1.768")
    assert p.total_per_min.value + D("0.004") == D("1.772")
    assert not p.partial


def test_optimized_matches_document(planning_registry) -> None:
    p = project(OPTIMIZED, planning_registry, ON, skus=PLANNING_SKUS)
    assert _c(p, "stt") == D("0.245")
    assert _c(p, "tts") == D("0.2")
    assert p.total_per_min.value + D("0.004") == D("0.927")


def test_hybrid_matches_document(planning_registry) -> None:
    p = project(HYBRID, planning_registry, ON, skus=PLANNING_SKUS)
    assert "stt" not in p.components and "tts" not in p.components
    assert _c(p, "gpu") == D("0.322992")
    assert _c(p, "speech_fallback") == D("0.08")
    # Document: Rs 0.885, from LLM 0.04 and GPU 0.323 both rounded.
    assert p.total_per_min.value == D("0.880992")


@pytest.mark.parametrize(
    ("minutes", "document_value"),
    [(5_000, "2.570"), (25_000, "1.898"), (200_000, "1.751")],
)
def test_monthly_volume_table(planning_registry, minutes: int, document_value: str) -> None:
    workload = replace(UNOPTIMIZED, monthly_connected_minutes=D(minutes))
    p = project(workload, planning_registry, ON, skus=PLANNING_SKUS)
    assert p.total_per_min.value + D("0.004") == D(document_value)


def test_verified_rates_sip_route(registry) -> None:
    """Same workloads with the rates verified on 2026-12-12: SIP Rs 0.60, sarvam-105b."""
    unopt = project(UNOPTIMIZED, registry, ON)
    assert _c(unopt, "telephony") == D("0.60")
    assert _c(unopt, "llm") == D("0.025")  # 2,000 x Rs 10/M + 200 x Rs 25/M
    assert unopt.total_per_min.value == D("1.957")

    opt = project(OPTIMIZED, registry, ON)
    assert opt.total_per_min.value == D("1.112")  # above Rs 1 on the SIP route
    assert opt.rate_statuses["plivo.number.in.month"] == "planning"
    assert opt.rate_statuses["sarvam.llm.sarvam-105b.input"] == "introductory"


def test_verified_rates_voice_api_route(registry) -> None:
    skus = ProjectionSkus(telephony="plivo.voiceapi.in.call_minute")
    opt = project(OPTIMIZED, registry, ON, skus=skus)
    assert opt.total_per_min.value == D("0.892")  # before 30-second pulse rounding


def test_2027_projection_is_partial(registry) -> None:
    p = project(OPTIMIZED, registry, date(2027, 1, 1))
    assert p.partial
    assert p.unknown_components == ("llm",)


def test_cache_hit_validation() -> None:
    with pytest.raises(ValueError):
        replace(UNOPTIMIZED, tts_cache_hit=D("1.5"))
