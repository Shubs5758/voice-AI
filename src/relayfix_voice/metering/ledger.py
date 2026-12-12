"""Usage ledger: immutable usage events plus session and turn records.

Contract for producers (the M1 pipeline):

* Record usage as ``UsageEvent``s with the provider/model that actually served it
  (a fallback provider gets its own events, flagged ``is_fallback``).
* Zero usage must be recorded explicitly as an observed 0. No events of a kind means
  UNKNOWN, never 0.
* ``event_id`` is the dedup key: re-recording the same event is ignored.
* All timestamps are timezone-aware.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from relayfix_voice.metering.quantities import Basis, Measured, total


class UsageKind(StrEnum):
    STT_AUDIO_SENT_SECONDS = "stt_audio_sent_seconds"
    STT_BILLED_SECONDS = "stt_billed_seconds"
    TTS_CHARS_REQUESTED = "tts_chars_requested"
    TTS_CHARS_SYNTHESIZED = "tts_chars_synthesized"
    TTS_CHARS_CACHED = "tts_chars_cached"
    LLM_INPUT_TOKENS = "llm_input_tokens"  # all prompt tokens, cached ones included
    LLM_CACHED_INPUT_TOKENS = "llm_cached_input_tokens"
    LLM_OUTPUT_TOKENS = "llm_output_tokens"  # reasoning tokens included


ROLE_OF_KIND: dict[UsageKind, str] = {
    UsageKind.STT_AUDIO_SENT_SECONDS: "stt",
    UsageKind.STT_BILLED_SECONDS: "stt",
    UsageKind.TTS_CHARS_REQUESTED: "tts",
    UsageKind.TTS_CHARS_SYNTHESIZED: "tts",
    UsageKind.TTS_CHARS_CACHED: "tts",
    UsageKind.LLM_INPUT_TOKENS: "llm",
    UsageKind.LLM_CACHED_INPUT_TOKENS: "llm",
    UsageKind.LLM_OUTPUT_TOKENS: "llm",
}

ROLES: tuple[str, ...] = ("stt", "llm", "tts")


def _require_aware(name: str, value: datetime | None) -> None:
    if value is not None and value.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")


def _ms(delta: timedelta) -> Decimal:
    return Decimal(delta // timedelta(microseconds=1)) / 1000


def new_id() -> str:
    return str(uuid.uuid4())


@dataclass(frozen=True, slots=True)
class ProviderRef:
    provider: str
    model: str


@dataclass(frozen=True, slots=True)
class UsageEvent:
    session_id: str
    kind: UsageKind
    quantity: Measured
    provider: str
    model: str
    ts: datetime
    turn_id: str | None = None
    event_id: str = field(default_factory=new_id)
    provider_request_id: str | None = None
    attempt: int = 1  # >1 means a retry of a billable operation
    is_fallback: bool = False

    def __post_init__(self) -> None:
        _require_aware("ts", self.ts)
        if self.attempt < 1:
            raise ValueError("attempt starts at 1")
        if self.quantity.value is not None and self.quantity.value < 0:
            raise ValueError("usage quantities cannot be negative")

    @property
    def role(self) -> str:
        return ROLE_OF_KIND[self.kind]


@dataclass(slots=True)
class TurnRecord:
    turn_id: str
    seq: int
    started_at: datetime
    user_speech_end_at: datetime | None = None
    first_bot_audio_at: datetime | None = None
    interrupted: bool = False
    interruption_latency_ms: Decimal | None = None  # user speech onset -> agent playback stopped
    cancelled_by_turn_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("started_at", "user_speech_end_at", "first_bot_audio_at"):
            _require_aware(name, getattr(self, name))

    @property
    def response_latency_ms(self) -> Measured:
        """End of user speech -> first agent audio."""
        if self.user_speech_end_at is None or self.first_bot_audio_at is None:
            return Measured.unknown("turn timing not recorded")
        delta = self.first_bot_audio_at - self.user_speech_end_at
        return Measured.known(_ms(delta), Basis.OBSERVED, "turn.timestamps")


class SessionLedger:
    """Everything metered for one session. Not thread-safe; one ledger per session task."""

    def __init__(
        self,
        session_id: str,
        started_at: datetime,
        providers: dict[str, ProviderRef],
        plan_tier: str,
        *,
        tenant_id: str = "synthetic",
        channel: str = "browser",
    ) -> None:
        _require_aware("started_at", started_at)
        self.session_id = session_id
        self.tenant_id = tenant_id
        self.channel = channel
        self.started_at = started_at
        self.providers = dict(providers)
        self.plan_tier = plan_tier
        self.connected_at: datetime | None = None
        self.ended_at: datetime | None = None
        self.end_reason: str | None = None
        self._events: dict[str, UsageEvent] = {}
        self._turns: dict[str, TurnRecord] = {}
        self.error_counts: dict[str, int] = {}  # error category -> count (no messages)
        self.event_counts: dict[str, int] = {}  # pipeline event -> count (observed)

    def record_error(self, category: str) -> None:
        self.error_counts[category] = self.error_counts.get(category, 0) + 1

    def count_event(self, name: str, n: int = 1) -> None:
        """Count a pipeline event (observed). Seed a name with n=0 to report a known zero."""
        if n < 0:
            raise ValueError("event counts only go up")
        self.event_counts[name] = self.event_counts.get(name, 0) + n

    # ---------------------------------------------------------------- lifecycle

    def mark_connected(self, at: datetime) -> None:
        _require_aware("connected_at", at)
        if self.connected_at is None:
            self.connected_at = at

    def mark_ended(self, at: datetime, reason: str) -> bool:
        """Close the session. Idempotent: returns False if it was already ended."""
        _require_aware("ended_at", at)
        if self.ended_at is not None:
            return False
        self.ended_at = at
        self.end_reason = reason
        return True

    @property
    def connected_seconds(self) -> Measured:
        if self.connected_at is None or self.ended_at is None:
            return Measured.unknown("session connect/end time not recorded")
        delta = max(self.ended_at - self.connected_at, timedelta(0))
        return Measured.known(_ms(delta) / 1000, Basis.OBSERVED, "session.timestamps")

    # ---------------------------------------------------------------- usage

    def record(self, event: UsageEvent) -> bool:
        """Add an event. Returns False if ``event_id`` was already recorded."""
        if event.session_id != self.session_id:
            raise ValueError("event belongs to a different session")
        if event.event_id in self._events:
            return False
        self._events[event.event_id] = event
        return True

    @property
    def events(self) -> tuple[UsageEvent, ...]:
        return tuple(self._events.values())

    def total(
        self, kind: UsageKind, *, provider: str | None = None, model: str | None = None
    ) -> Measured:
        selected = [
            e.quantity
            for e in self._events.values()
            if e.kind == kind
            and (provider is None or e.provider == provider)
            and (model is None or e.model == model)
        ]
        return total(selected, empty_reason=f"no {kind.value} events recorded")

    def served_by(self, role: str) -> list[ProviderRef]:
        """Distinct provider/model pairs that recorded usage for a role, in first-seen order."""
        refs: dict[ProviderRef, None] = {}
        for e in self._events.values():
            if e.role == role:
                refs.setdefault(ProviderRef(e.provider, e.model), None)
        return list(refs)

    @property
    def retries(self) -> int:
        return sum(1 for e in self._events.values() if e.attempt > 1)

    @property
    def fallbacks(self) -> int:
        return sum(1 for e in self._events.values() if e.is_fallback)

    # ---------------------------------------------------------------- turns

    def start_turn(self, turn_id: str, at: datetime) -> TurnRecord:
        if turn_id in self._turns:
            raise ValueError(f"turn {turn_id} already started")
        turn = TurnRecord(turn_id=turn_id, seq=len(self._turns) + 1, started_at=at)
        self._turns[turn_id] = turn
        return turn

    def turn(self, turn_id: str) -> TurnRecord:
        return self._turns[turn_id]

    @property
    def turns(self) -> tuple[TurnRecord, ...]:
        return tuple(self._turns.values())
