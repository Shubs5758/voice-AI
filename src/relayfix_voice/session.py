"""One voice session: pipeline, metering, limits, and exactly-once finalization.

Lifecycle (LLD "session lifecycle"): CONNECTING -> LISTENING/THINKING/SPEAKING (Pipecat)
-> ENDING -> CLOSED. Whatever ends the session (client disconnect, permanent provider
error, max duration, idle timeout, normal end, crash), ``finalize`` runs once: close the
ledger, price it, write the JSON report.

Error policy:
* Transient provider errors are counted; Pipecat's services retry/reconnect themselves.
* A call-ending STT or LLM error (bad key, no credits, rejected model): speak the configured
  safe message once, then end gracefully.
* A call-ending TTS error: nothing can be spoken, so cancel immediately.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger
from pipecat.frames.frames import EndFrame, ErrorFrame, TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.utils.errors import ErrorCategory
from pipecat.workers.runner import WorkerRunner

from relayfix_voice.config import AppConfig
from relayfix_voice.metering.cost import price_session
from relayfix_voice.metering.ledger import (
    ProviderRef,
    SessionLedger,
    UsageEvent,
    UsageKind,
    new_id,
)
from relayfix_voice.metering.quantities import Basis, Measured
from relayfix_voice.metering.report import build_session_report, write_report
from relayfix_voice.pipeline.metering_observer import (
    LLM_REQUESTS,
    LLM_SPECULATIVE_REQUESTS,
    MeteringObserver,
    billed_audio_recorder,
)
from relayfix_voice.pipeline.reply_language import Lang
from relayfix_voice.pipeline.turn_tracker import TurnTracker
from relayfix_voice.pricing import PricingRegistry
from relayfix_voice.tools.service import TOOL_EVENTS

# Errors that end the call: Pipecat's permanent categories (bad key, forbidden, malformed)
# plus QUOTA, because Sarvam's 402 means prepaid credits are exhausted, which will not
# clear during a call. RATE_LIMIT, CONNECTIVITY and SERVER stay transient.
STALE_AUDIO_DROPPED = "stale_audio_frames_dropped"
EMPTY_LLM_REPLIES = "empty_llm_replies"
OFFERS_TRIMMED = "offer_sentences_trimmed"
OFFER_CHARS_TRIMMED = "offer_chars_trimmed"
REPLY_LANGUAGE = "reply_language_{}"
STT_SCRIPT_FOLDED = "stt_gujarati_folded_to_devanagari"
TOOL_REQUIRED_TURNS = "tool_required_turns"
LLM_REQUIRED_RETRIED = "llm_required_call_retried"
# An identifier, not a phrase: sources are joined into totals, and the report privacy
# check treats long strings as free text (live 2026-12-13: a 2 s session lost its report).
NO_LLM_REQUEST_SOURCE = "session.no_llm_request"

CALL_ENDING_CATEGORIES = frozenset(
    {
        ErrorCategory.AUTHENTICATION,
        ErrorCategory.AUTHORIZATION,
        ErrorCategory.INVALID_REQUEST,
        ErrorCategory.QUOTA,
    }
)


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Services:
    stt: FrameProcessor
    llm: FrameProcessor
    tts: FrameProcessor


class VoiceSession:
    def __init__(
        self,
        cfg: AppConfig,
        registry: PricingRegistry,
        *,
        session_id: str | None = None,
        channel: str = "browser",
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.cfg = cfg
        self.registry = registry
        self._clock = clock
        self.ledger = SessionLedger(
            session_id or new_id(),
            clock(),
            {
                "stt": ProviderRef(cfg.stt.provider, cfg.stt.model),
                "llm": ProviderRef(cfg.llm.provider, cfg.llm.model),
                "tts": ProviderRef(cfg.tts.provider, cfg.tts.model),
            },
            cfg.plan_tier,
            tenant_id=cfg.tenant_id,
            channel=channel,
        )
        # No audio cache exists before M4: cached characters are a known 0, not unknown.
        self.ledger.record(
            UsageEvent(
                session_id=self.ledger.session_id,
                kind=UsageKind.TTS_CHARS_CACHED,
                quantity=Measured.known(0, Basis.OBSERVED, "no audio cache (M1)"),
                provider=cfg.tts.provider,
                model=cfg.tts.model,
                ts=self.ledger.started_at,
                event_id="tts-cache-none",
            )
        )
        # Known zeros: a missing count would read as unknown.
        for event in (
            STALE_AUDIO_DROPPED,
            EMPTY_LLM_REPLIES,
            LLM_REQUESTS,
            LLM_SPECULATIVE_REQUESTS,
            OFFERS_TRIMMED,
            OFFER_CHARS_TRIMMED,
            *(REPLY_LANGUAGE.format(lang.value) for lang in Lang),
            *(
                (*TOOL_EVENTS, TOOL_REQUIRED_TURNS, LLM_REQUIRED_RETRIED)
                if cfg.tools.enabled
                else ()
            ),
            STT_SCRIPT_FOLDED,
        ):
            self.ledger.count_event(event, 0)
        self.turns = TurnTracker(self.ledger, clock=clock)
        self.metering = MeteringObserver(self.ledger, self.turns.current_turn_id, clock)
        self.on_billed_audio = billed_audio_recorder(
            self.ledger,
            self.turns.current_turn_id,
            clock,
            upper_bound=cfg.stt.endpointing == "manual" and cfg.stt.stream_silence,
        )
        self.worker: PipelineWorker | None = None
        self.services: Services | None = None
        self.report_path: Path | None = None
        self._end_reason: str | None = None
        self._error_handled = False
        self._finalized = False

    @property
    def session_id(self) -> str:
        return self.ledger.session_id

    # ------------------------------------------------------------------ build

    def build_worker(
        self, processors: Sequence[FrameProcessor], services: Services | None = None
    ) -> PipelineWorker:
        self.services = services
        worker = PipelineWorker(
            Pipeline(list(processors)),
            params=PipelineParams(
                audio_in_sample_rate=self.cfg.stt.sample_rate,
                audio_out_sample_rate=self.cfg.tts.sample_rate,
                enable_metrics=True,  # 1.18.0 default is False
                enable_usage_metrics=True,  # needed for token/character/audio usage
            ),
            observers=[self.metering, self.turns],
            idle_timeout_secs=self.cfg.session.idle_timeout_s,
            cancel_on_idle_timeout=True,
            processor_unusable_policy=ProcessorUnusablePolicy.CONTINUE,  # handled below
        )

        @worker.event_handler("on_pipeline_error")
        async def _on_error(_worker: PipelineWorker, frame: ErrorFrame) -> None:
            await self.handle_error(frame)

        @worker.event_handler("on_idle_timeout")
        async def _on_idle(_worker: PipelineWorker) -> None:
            self._set_end_reason("idle_timeout")

        self.worker = worker
        return worker

    # ------------------------------------------------------------------ events

    def _set_end_reason(self, reason: str) -> None:
        if self._end_reason is None:
            self._end_reason = reason

    async def handle_client_connected(self) -> None:
        self.ledger.mark_connected(self._clock())
        if self.cfg.session.greeting and self.worker is not None:
            await self.worker.queue_frame(TTSSpeakFrame(self.cfg.session.greeting))

    async def handle_client_disconnected(self) -> None:
        self._set_end_reason("client_disconnected")
        self.ledger.mark_ended(self._clock(), "client_disconnected")
        if self.worker is not None:
            await self.worker.cancel(reason="client disconnected")

    async def handle_error(self, frame: ErrorFrame) -> None:
        category = frame.category.value if frame.category is not None else "unknown"
        self.ledger.record_error(category)
        permanent = frame.fatal or frame.category in CALL_ENDING_CATEGORIES
        if not permanent or self._error_handled or self.worker is None:
            return
        self._error_handled = True
        self._set_end_reason(f"provider_error:{category}")
        logger.error(f"Session {self.session_id}: permanent error ({category}); ending call")
        tts = self.services.tts if self.services else None
        if frame.processor is not None and frame.processor is tts:
            await self.worker.cancel(reason=f"TTS unusable: {category}")
            return
        await self.worker.queue_frames(
            [TTSSpeakFrame(self.cfg.session.error_message, append_to_context=False), EndFrame()]
        )

    # ------------------------------------------------------------------ run

    async def run(self, worker: PipelineWorker, *, handle_sigint: bool = False) -> Path | None:
        """Run until the session ends, enforce max duration, then finalize exactly once."""
        runner = WorkerRunner(handle_sigint=handle_sigint)
        watchdog = asyncio.create_task(self._max_duration_watchdog(worker))
        try:
            await runner.add_workers(worker)
            await runner.run()
        except Exception:
            self._set_end_reason("crashed")
            logger.exception(f"Session {self.session_id} crashed")
            raise
        finally:
            watchdog.cancel()
            self.finalize()
        return self.report_path

    async def _max_duration_watchdog(self, worker: PipelineWorker) -> None:
        await asyncio.sleep(self.cfg.session.max_duration_s)
        self._set_end_reason("max_duration")
        logger.info(f"Session {self.session_id}: max duration reached")
        await worker.cancel(reason="max duration")

    def _record_llm_known_zero(self) -> None:
        """No LLM request reached the LLM: its usage is a known 0, not unknown.

        Only when nothing was recorded either; a request with lost metrics stays unknown.
        """
        if self.ledger.event_counts.get(LLM_REQUESTS, 0) != 0:
            return
        if self.ledger.total(UsageKind.LLM_INPUT_TOKENS).is_known:
            return
        for kind in (
            UsageKind.LLM_INPUT_TOKENS,
            UsageKind.LLM_CACHED_INPUT_TOKENS,
            UsageKind.LLM_OUTPUT_TOKENS,
        ):
            self.ledger.record(
                UsageEvent(
                    session_id=self.ledger.session_id,
                    kind=kind,
                    quantity=Measured.known(0, Basis.OBSERVED, NO_LLM_REQUEST_SOURCE),
                    provider=self.cfg.llm.provider,
                    model=self.cfg.llm.model,
                    ts=self._clock(),
                    event_id=f"llm-none:{kind.value}",
                )
            )

    def on_stale_audio_dropped(self) -> None:
        self.ledger.count_event(STALE_AUDIO_DROPPED)

    def on_empty_reply(self) -> None:
        self.ledger.count_event(EMPTY_LLM_REPLIES)

    def on_offer_trimmed(self, chars: int) -> None:
        self.ledger.count_event(OFFERS_TRIMMED)
        self.ledger.count_event(OFFER_CHARS_TRIMMED, chars)

    def on_script_folded(self) -> None:
        self.ledger.count_event(STT_SCRIPT_FOLDED)

    def on_tool_required(self) -> None:
        self.ledger.count_event(TOOL_REQUIRED_TURNS)

    def on_tool_event(self, name: str) -> None:
        self.ledger.count_event(name)

    def on_reply_language(self, lang: Lang) -> None:
        self.ledger.count_event(REPLY_LANGUAGE.format(lang.value))

    def finalize(self) -> Path | None:
        """Close, price and report the session. Safe to call more than once."""
        if self._finalized:
            return self.report_path
        self._finalized = True
        self.ledger.mark_ended(self._clock(), self._end_reason or "pipeline_finished")
        self._record_llm_known_zero()
        cost = price_session(self.ledger, self.registry)
        report = build_session_report(self.ledger, cost)
        self.report_path = write_report(report, self.cfg.reports_dir)
        summary = cost.api_cost_per_connected_minute
        logger.info(
            f"Session {self.session_id} report: {self.report_path} "
            f"(API cost/min {summary.value} [{summary.basis}], partial={cost.partial})"
        )
        return self.report_path
