from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from relayfix_voice.metering.ledger import ProviderRef, UsageEvent, UsageKind
from relayfix_voice.metering.quantities import Basis, Measured
from tests.factories import T0, add, make_ledger


def test_duplicate_event_ids_are_ignored() -> None:
    ledger = make_ledger()
    event = add(ledger, UsageKind.TTS_CHARS_REQUESTED, 100)
    assert ledger.record(event) is False
    assert ledger.total(UsageKind.TTS_CHARS_REQUESTED).value == Decimal(100)


def test_no_events_means_unknown_not_zero() -> None:
    ledger = make_ledger()
    result = ledger.total(UsageKind.LLM_OUTPUT_TOKENS)
    assert result.value is None
    assert "no llm_output_tokens events" in result.source


def test_explicit_zero_is_known() -> None:
    ledger = make_ledger()
    add(ledger, UsageKind.TTS_CHARS_CACHED, 0)
    assert ledger.total(UsageKind.TTS_CHARS_CACHED).value == Decimal(0)


def test_one_unknown_event_makes_total_unknown() -> None:
    ledger = make_ledger()
    add(ledger, UsageKind.LLM_INPUT_TOKENS, 100)
    add(ledger, UsageKind.LLM_INPUT_TOKENS, None)
    assert not ledger.total(UsageKind.LLM_INPUT_TOKENS).is_known


def test_sent_and_billed_stt_are_separate() -> None:
    ledger = make_ledger()
    add(ledger, UsageKind.STT_AUDIO_SENT_SECONDS, 60)
    add(ledger, UsageKind.STT_BILLED_SECONDS, 42, basis=Basis.PROVIDER_REPORTED)
    assert ledger.total(UsageKind.STT_AUDIO_SENT_SECONDS).value == Decimal(60)
    billed = ledger.total(UsageKind.STT_BILLED_SECONDS)
    assert billed.value == Decimal(42)
    assert billed.basis is Basis.PROVIDER_REPORTED


def test_retries_and_fallbacks_counted_and_attributed() -> None:
    ledger = make_ledger()
    backup = ProviderRef("other", "stt-x")
    add(ledger, UsageKind.STT_AUDIO_SENT_SECONDS, 10)
    add(ledger, UsageKind.STT_AUDIO_SENT_SECONDS, 5, attempt=2)
    add(ledger, UsageKind.STT_AUDIO_SENT_SECONDS, 3, ref=backup, is_fallback=True)
    assert ledger.retries == 1
    assert ledger.fallbacks == 1
    assert ledger.served_by("stt") == [ProviderRef("sarvam", "saaras:v4"), backup]
    assert ledger.total(UsageKind.STT_AUDIO_SENT_SECONDS, provider="other").value == Decimal(3)


def test_naive_timestamps_rejected() -> None:
    ledger = make_ledger()
    with pytest.raises(ValueError, match="timezone-aware"):
        UsageEvent(
            session_id=ledger.session_id,
            kind=UsageKind.TTS_CHARS_REQUESTED,
            quantity=Measured.known(1, Basis.OBSERVED, "t"),
            provider="sarvam",
            model="bulbul:v4-flash",
            ts=datetime(2026, 12, 20, 10, 0),  # noqa: DTZ001 - deliberately naive
        )


def test_negative_usage_rejected() -> None:
    ledger = make_ledger()
    with pytest.raises(ValueError, match="negative"):
        add(ledger, UsageKind.TTS_CHARS_REQUESTED, -1)


def test_event_for_other_session_rejected() -> None:
    ledger = make_ledger()
    other = make_ledger("s-other")
    event = add(other, UsageKind.TTS_CHARS_REQUESTED, 1)
    with pytest.raises(ValueError, match="different session"):
        ledger.record(event)


def test_session_end_is_idempotent_and_duration_observed() -> None:
    ledger = make_ledger(connected_s=None)
    ledger.mark_connected(T0)
    assert ledger.mark_ended(T0 + timedelta(seconds=90, milliseconds=500), "hangup") is True
    assert ledger.mark_ended(T0 + timedelta(seconds=999), "timeout") is False
    assert ledger.end_reason == "hangup"
    seconds = ledger.connected_seconds
    assert seconds.value == Decimal("90.5")
    assert seconds.basis is Basis.OBSERVED


def test_duration_unknown_until_connected_and_ended() -> None:
    ledger = make_ledger(connected_s=None)
    assert not ledger.connected_seconds.is_known
    ledger.mark_connected(T0)
    assert not ledger.connected_seconds.is_known


def test_turn_latency_and_interruption() -> None:
    ledger = make_ledger()
    first = ledger.start_turn("t1", T0)
    assert not first.response_latency_ms.is_known
    first.user_speech_end_at = T0 + timedelta(seconds=2)
    first.first_bot_audio_at = T0 + timedelta(seconds=2, milliseconds=850)
    assert first.response_latency_ms.value == Decimal(850)

    second = ledger.start_turn("t2", T0 + timedelta(seconds=4))
    first.interrupted = True
    first.cancelled_by_turn_id = second.turn_id
    first.interruption_latency_ms = Decimal(180)
    assert [t.seq for t in ledger.turns] == [1, 2]
    with pytest.raises(ValueError, match="already started"):
        ledger.start_turn("t1", T0)
