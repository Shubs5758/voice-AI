"""Offline command-line tools. Nothing here makes network calls.

relayfix pricing check        validate the registry and the configured models' SKUs
relayfix project-cost         scenario cost per connected minute (PROJECTED)
relayfix report totals        usage and estimated cost per SKU in a time window (reconciliation)
relayfix report reprice       recompute each report's API cost from its own usage (reproducibility)
relayfix report summarize     baseline: cost per minute, latency percentiles, usage completeness
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from relayfix_voice.config import AppConfig, ConfigError, load_app_config
from relayfix_voice.metering.cost import TELEPHONY_ROUTES, sku_for
from relayfix_voice.metering.ledger import ProviderRef
from relayfix_voice.pricing import PricingRegistry, PricingRegistryError, load_registry
from relayfix_voice.projection import SCENARIOS, ProjectionSkus, project
from relayfix_voice.reporting.reprice import format_reprice, reprice_report
from relayfix_voice.reporting.summary import format_summary, summarize
from relayfix_voice.reporting.totals import IST, compute_totals, format_totals, load_reports

ROUTE_CHOICES = {"sip": "plivo_sip", "voice-api": "plivo_voice_api"}
EXPIRY_WARNING_DAYS = 30


def _today() -> date:
    return datetime.now(UTC).date()


def _fmt(value: Decimal | None, places: str = "0.0001") -> str:
    return "UNKNOWN" if value is None else str(value.quantize(Decimal(places)))


def _configured_skus(cfg: AppConfig) -> dict[str, str]:
    stt = ProviderRef(cfg.stt.provider, cfg.stt.model)
    llm = ProviderRef(cfg.llm.provider, cfg.llm.model)
    tts = ProviderRef(cfg.tts.provider, cfg.tts.model)
    return {
        "stt": sku_for("stt", stt),
        "llm.input": sku_for("llm", llm, "input"),
        "llm.cached_input": sku_for("llm", llm, "cached_input"),
        "llm.output": sku_for("llm", llm, "output"),
        "tts": sku_for("tts", tts),
        **{f"telephony.{route}": sku for route, sku in TELEPHONY_ROUTES.items()},
    }


def _load(args: argparse.Namespace) -> tuple[AppConfig, PricingRegistry]:
    cfg = load_app_config(args.config)
    registry = load_registry(args.registry or cfg.pricing_registry_path)
    return cfg, registry


def cmd_pricing_check(args: argparse.Namespace) -> int:
    cfg, registry = _load(args)
    on: date = args.on or _today()
    tier = args.tier or cfg.plan_tier
    print(f"Pricing registry {registry.registry_version}: valid ({len(registry.entries)} entries)")
    print(f"Rates on {on} for plan tier '{tier}' (INR, GST excluded):")

    problems = 0
    for component, sku in _configured_skus(cfg).items():
        quote = registry.lookup(sku, on, tier)
        if quote.is_known:
            detail = f"{_fmt(quote.price)} per {quote.unit}  [{quote.status}]"
        else:
            detail = f"UNKNOWN ({quote.unknown_reason})"
            if quote.unknown_reason == "unknown_sku":
                problems += 1
        print(f"  {component:<26} {sku:<42} {detail}")

    horizon = on + timedelta(days=EXPIRY_WARNING_DAYS)
    for entry in registry.entries:
        if entry.covers(on) and entry.effective_to is not None and entry.effective_to <= horizon:
            print(f"  WARNING: {entry.sku} ({entry.status}) ends on {entry.effective_to}")

    if problems:
        print(f"ERROR: {problems} configured component(s) have no rate in the registry.")
        return 1
    return 0


def cmd_project_cost(args: argparse.Namespace) -> int:
    cfg, registry = _load(args)
    on: date = args.on or _today()
    tier = args.tier or cfg.plan_tier
    llm = ProviderRef(cfg.llm.provider, cfg.llm.model)
    skus = ProjectionSkus(
        telephony=TELEPHONY_ROUTES[ROUTE_CHOICES[args.route]],
        stt=sku_for("stt", ProviderRef(cfg.stt.provider, cfg.stt.model)),
        tts=sku_for("tts", ProviderRef(cfg.tts.provider, cfg.tts.model)),
        llm_input=sku_for("llm", llm, "input"),
        llm_output=sku_for("llm", llm, "output"),
    )
    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]

    print("PROJECTED cost per connected minute: workload assumptions x registry rates.")
    print(
        f"Registry {registry.registry_version}, rates on {on}, tier '{tier}', route {args.route}."
    )
    print("Not a measurement. INR, GST excluded.")
    for name in names:
        workload = SCENARIOS[name]
        if args.minutes is not None:
            workload = replace(workload, monthly_connected_minutes=Decimal(args.minutes))
        p = project(workload, registry, on, tier, skus)
        print(f"\n{name} ({workload.monthly_connected_minutes} connected minutes/month)")
        for component, value in p.components.items():
            print(f"  {component:<16} {_fmt(value.value)}")
        suffix = f"  PARTIAL: unknown {', '.join(p.unknown_components)}" if p.partial else ""
        print(f"  {'total':<16} {_fmt(p.total_per_min.value)}{suffix}")
        if args.route == "voice-api":
            print("  note: Voice API bills 30-second pulses; per-call rounding not modelled here")
    return 0


def _ist_time(text: str) -> datetime:
    """YYYY-MM-DD or YYYY-MM-DDTHH:MM; without an offset it is read as IST."""
    value = datetime.fromisoformat(text)
    return value if value.tzinfo else value.replace(tzinfo=IST)


def _window(args: argparse.Namespace) -> tuple[datetime, datetime]:
    since = _ist_time(args.since)
    whole_day = len(args.since) == len("YYYY-MM-DD")
    until = args.until or (since + timedelta(days=1) if whole_day else datetime.now(UTC))
    if until <= since:
        raise ConfigError("--until must be after --since")
    return since, until


def cmd_report_totals(args: argparse.Namespace) -> int:
    cfg = load_app_config(args.config)
    totals = compute_totals(load_reports(cfg.reports_dir), *_window(args))
    print(format_totals(totals))
    return 0


def cmd_report_summarize(args: argparse.Namespace) -> int:
    cfg = load_app_config(args.config)
    print(format_summary(summarize(load_reports(cfg.reports_dir), *_window(args))))
    return 0


def cmd_report_reprice(args: argparse.Namespace) -> int:
    cfg, registry = _load(args)
    paths = [Path(p) for p in args.reports] or sorted(Path(cfg.reports_dir).glob("*.json"))
    broken = 0
    for path in paths:
        result = reprice_report(json.loads(path.read_text(encoding="utf-8")), registry)
        print(format_reprice(result))
        if result.same_registry and not result.matches:
            broken += 1
    if broken:
        print(f"ERROR: {broken} report(s) do not reproduce under their own registry version")
        return 1
    print(f"{len(paths)} report(s) checked; every same-registry report reproduces exactly.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="relayfix", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--config", help="app config YAML (default: $RELAYFIX_CONFIG or config/app.yaml)"
    )
    parser.add_argument("--registry", help="pricing registry YAML (default: from app config)")
    parser.add_argument(
        "--on", type=date.fromisoformat, help="price date YYYY-MM-DD (default: today, UTC)"
    )
    parser.add_argument("--tier", choices=["payg", "pro", "growth", "business"])
    sub = parser.add_subparsers(dest="command", required=True)

    pricing = sub.add_parser("pricing", help="pricing registry tools")
    pricing_sub = pricing.add_subparsers(dest="pricing_command", required=True)
    pricing_sub.add_parser("check", help="validate registry and configured SKUs").set_defaults(
        func=cmd_pricing_check
    )

    proj = sub.add_parser("project-cost", help="scenario cost per connected minute (projected)")
    proj.add_argument("--scenario", choices=[*SCENARIOS, "all"], default="all")
    proj.add_argument("--minutes", type=int, help="override monthly connected minutes")
    proj.add_argument("--route", choices=list(ROUTE_CHOICES), default="sip")
    proj.set_defaults(func=cmd_project_cost)

    report = sub.add_parser("report", help="session report tools")
    report_sub = report.add_subparsers(dest="report_command", required=True)
    for name, func, help_text in (
        (
            "totals",
            cmd_report_totals,
            "usage and estimated cost per SKU, to compare with a dashboard",
        ),
        ("summarize", cmd_report_summarize, "cost per minute, latency percentiles, completeness"),
    ):
        windowed = report_sub.add_parser(name, help=help_text)
        windowed.add_argument(
            "--since",
            required=True,
            help="start, IST unless an offset is given: YYYY-MM-DD (whole day) or YYYY-MM-DDTHH:MM",
        )
        windowed.add_argument(
            "--until", type=_ist_time, help="end (default: a day after a bare date, else now)"
        )
        windowed.set_defaults(func=func)
    reprice = report_sub.add_parser(
        "reprice", help="recompute each report's API cost from its own usage and the registry"
    )
    reprice.add_argument("reports", nargs="*", help="report files (default: all in reports_dir)")
    reprice.set_defaults(func=cmd_report_reprice)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, PricingRegistryError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
