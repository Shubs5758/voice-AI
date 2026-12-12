"""Builders for synthetic ledgers used across metering tests. No real data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from relayfix_voice.metering.ledger import ProviderRef, SessionLedger, UsageEvent, UsageKind
from relayfix_voice.metering.quantities import Basis, Measured

T0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
STT = ProviderRef("sarvam", "saaras:v4")
LLM = ProviderRef("sarvam", "sarvam-105b")
TTS = ProviderRef("sarvam", "bulbul:v4-flash")


def make_ledger(
    session_id: str = "s-0001", *, start: datetime = T0, connected_s: float | None = 120
) -> SessionLedger:
    ledger = SessionLedger(
        session_id, start, {"stt": STT, "llm": LLM, "tts": TTS}, plan_tier="payg"
    )
    if connected_s is not None:
        ledger.mark_connected(start)
        ledger.mark_ended(start + timedelta(seconds=connected_s), "client_disconnected")
    return ledger


def add(
    ledger: SessionLedger,
    kind: UsageKind,
    value: int | str | None,
    *,
    ref: ProviderRef | None = None,
    basis: Basis = Basis.OBSERVED,
    **kwargs,
) -> UsageEvent:
    role_ref = {"stt": STT, "llm": LLM, "tts": TTS}
    ref = ref or role_ref[kind.value.split("_")[0]]
    quantity = (
        Measured.unknown("provider omitted usage")
        if value is None
        else Measured.known(value, basis, "test")
    )
    event = UsageEvent(
        session_id=ledger.session_id,
        kind=kind,
        quantity=quantity,
        provider=ref.provider,
        model=ref.model,
        ts=ledger.started_at,
        **kwargs,
    )
    ledger.record(event)
    return event


def full_usage(ledger: SessionLedger, *, billed_stt: bool = True) -> SessionLedger:
    """50 s STT, 300 TTS chars, 4,000 input (1,000 cached) / 400 output LLM tokens."""
    add(ledger, UsageKind.STT_AUDIO_SENT_SECONDS, "50.4")
    if billed_stt:
        add(ledger, UsageKind.STT_BILLED_SECONDS, 50, basis=Basis.PROVIDER_REPORTED)
    add(ledger, UsageKind.TTS_CHARS_REQUESTED, 300)
    add(ledger, UsageKind.TTS_CHARS_SYNTHESIZED, 300)
    add(ledger, UsageKind.TTS_CHARS_CACHED, 0)
    add(ledger, UsageKind.LLM_INPUT_TOKENS, 4000)
    add(ledger, UsageKind.LLM_CACHED_INPUT_TOKENS, 1000)
    add(ledger, UsageKind.LLM_OUTPUT_TOKENS, 400)
    return ledger
