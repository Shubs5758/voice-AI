"""Turn Pipecat usage metrics into ledger events.

Pipecat reports usage in ``MetricsFrame``s (needs ``enable_usage_metrics=True``):

* ``LLMUsageMetricsData``: prompt / completion tokens; ``cache_read_input_tokens`` is
  mapped from the provider's ``cached_tokens``. Sarvam documents ``cached_tokens`` as
  null on a cache miss, so for Sarvam a null is recorded as an observed 0.
* ``TTSUsageMetricsData``: characters of text sent to TTS (no cache exists yet, so
  requested = synthesized).
* ``STTUsageMetricsData``: seconds of audio SENT (not billed; billed seconds come from
  ``BilledSarvamRealtimeSTTService``).

Observers see a frame once per pipeline hop, so event ids are derived from the frame
id and the ledger drops the repeats.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

from pipecat.frames.frames import LLMContextFrame, MetricsFrame
from pipecat.metrics.metrics import (
    LLMUsageMetricsData,
    STTUsageMetricsData,
    TTSUsageMetricsData,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.llm_service import LLMService

from relayfix_voice.metering.ledger import ProviderRef, SessionLedger, UsageEvent, UsageKind
from relayfix_voice.metering.quantities import Basis, Measured

# Pipeline event counts (observed). A session with no LLM request has known-zero LLM usage.
LLM_REQUESTS = "llm_requests"
LLM_SPECULATIVE_REQUESTS = "llm_speculative_requests"

# Providers documented to return a null cached-token count on a cache miss.
CACHED_NULL_MEANS_ZERO = frozenset({"sarvam"})


def _decimal(value: float | int) -> Decimal:
    return Decimal(str(value))


class MeteringObserver(BaseObserver):
    def __init__(
        self,
        ledger: SessionLedger,
        current_turn_id: Callable[[], str | None] = lambda: None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        super().__init__()
        self._ledger = ledger
        self._current_turn_id = current_turn_id
        self._clock = clock
        self._requests_seen: set[int] = set()

    def _ref(self, role: str, reported_model: str | None) -> ProviderRef:
        configured = self._ledger.providers[role]
        return ProviderRef(configured.provider, reported_model or configured.model)

    def _record(
        self,
        frame_id: int,
        index: int,
        kind: UsageKind,
        quantity: Measured,
        ref: ProviderRef,
    ) -> None:
        self._ledger.record(
            UsageEvent(
                session_id=self._ledger.session_id,
                kind=kind,
                quantity=quantity,
                provider=ref.provider,
                model=ref.model,
                ts=self._clock(),
                turn_id=self._current_turn_id(),
                event_id=f"metrics:{frame_id}:{index}:{kind.value}",
            )
        )

    async def on_push_frame(self, data: FramePushed) -> None:
        frame = data.frame
        if (
            isinstance(frame, LLMContextFrame)
            and isinstance(data.destination, LLMService)
            and data.direction == FrameDirection.DOWNSTREAM
            and frame.id not in self._requests_seen
        ):
            # Every context delivered to the LLM is a request, speculative ones included
            # (Pipecat may start one early and discard it; the provider still bills it).
            self._requests_seen.add(frame.id)
            self._ledger.count_event(LLM_REQUESTS)
            if getattr(frame, "speculation", False):
                self._ledger.count_event(LLM_SPECULATIVE_REQUESTS)
            return
        if not isinstance(frame, MetricsFrame):
            return
        for index, item in enumerate(frame.data):
            if isinstance(item, LLMUsageMetricsData):
                self._llm(frame.id, index, item)
            elif isinstance(item, TTSUsageMetricsData):
                ref = self._ref("tts", item.model)
                chars = Measured.known(item.value, Basis.OBSERVED, "pipecat.TTSUsageMetricsData")
                for kind in (UsageKind.TTS_CHARS_REQUESTED, UsageKind.TTS_CHARS_SYNTHESIZED):
                    self._record(frame.id, index, kind, chars, ref)
            elif isinstance(item, STTUsageMetricsData):
                ref = self._ref("stt", item.model)
                seconds = Measured.known(
                    _decimal(item.value.audio_seconds),
                    Basis.OBSERVED,
                    "pipecat.STTUsageMetricsData",
                )
                self._record(frame.id, index, UsageKind.STT_AUDIO_SENT_SECONDS, seconds, ref)

    def _llm(self, frame_id: int, index: int, item: LLMUsageMetricsData) -> None:
        ref = self._ref("llm", item.model)
        usage = item.value
        source = "pipecat.LLMUsageMetricsData"
        self._record(
            frame_id,
            index,
            UsageKind.LLM_INPUT_TOKENS,
            Measured.known(usage.prompt_tokens, Basis.OBSERVED, source),
            ref,
        )
        self._record(
            frame_id,
            index,
            UsageKind.LLM_OUTPUT_TOKENS,
            Measured.known(usage.completion_tokens, Basis.OBSERVED, source),
            ref,
        )
        cached = usage.cache_read_input_tokens
        if cached is not None:
            cached_q = Measured.known(cached, Basis.OBSERVED, source)
        elif ref.provider in CACHED_NULL_MEANS_ZERO:
            cached_q = Measured.known(0, Basis.OBSERVED, f"{source} (null = cache miss per docs)")
        else:
            cached_q = Measured.unknown("provider did not report cached tokens")
        self._record(frame_id, index, UsageKind.LLM_CACHED_INPUT_TOKENS, cached_q, ref)


def billed_audio_recorder(
    ledger: SessionLedger,
    current_turn_id: Callable[[], str | None] = lambda: None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    *,
    upper_bound: bool = False,
) -> Callable[[Decimal, str | None], None]:
    """Callback for ``BilledSarvamRealtimeSTTService``: records provider-billed seconds.

    ``session.end.audio_duration_s`` is the audio streamed. Reconciled with the dashboard:
    with server endpointing that is exactly what Sarvam bills (2026-12-12); with manual
    endpointing Sarvam bills only audio inside speech_start..speech_end (2026-12-13: 44 s
    billed vs 239 s reported). So when manual mode also streams silence the figure is an
    upper bound, recorded as an estimate rather than as the provider's bill.
    """
    counter = 0
    basis = Basis.ESTIMATED if upper_bound else Basis.PROVIDER_REPORTED
    source = (
        "sarvam.session.end.audio_duration_s.upper_bound"
        if upper_bound
        else "sarvam.session.end.audio_duration_s"
    )

    def record(seconds: Decimal, request_id: str | None) -> None:
        nonlocal counter
        counter += 1
        ref = ledger.providers["stt"]
        ledger.record(
            UsageEvent(
                session_id=ledger.session_id,
                kind=UsageKind.STT_BILLED_SECONDS,
                quantity=Measured.known(seconds, basis, source),
                provider=ref.provider,
                model=ref.model,
                ts=clock(),
                turn_id=current_turn_id(),
                event_id=f"stt-billed:{request_id or counter}",
                provider_request_id=request_id,
            )
        )

    return record
