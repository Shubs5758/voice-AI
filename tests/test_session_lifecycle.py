"""Session lifecycle with fake processors: every ending writes exactly one report."""

import asyncio
import json
from pathlib import Path

import pytest
from pipecat.frames.frames import EndFrame, Frame, StartFrame, TTSSpeakFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.utils.errors import ErrorCategory

from relayfix_voice.config import load_app_config
from relayfix_voice.pricing import load_registry
from relayfix_voice.session import Services, VoiceSession
from relayfix_voice.tools.service import TOOL_EVENTS


class Recorder(FrameProcessor):
    """Passes frames on and remembers the ones it saw."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.seen: list[Frame] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        self.seen.append(frame)
        await self.push_frame(frame, direction)


class FailsAfterStart(Recorder):
    """Reports an error shortly after the pipeline starts."""

    def __init__(self, category: ErrorCategory, **kwargs) -> None:
        super().__init__(**kwargs)
        self._category = category

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            self.create_task(self._fail())

    async def _fail(self) -> None:
        await asyncio.sleep(0.05)
        await self.push_error(error_msg="simulated provider failure", category=self._category)


@pytest.fixture
def cfg(project_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(project_root)
    base = load_app_config()
    return base.model_copy(update={"reports_dir": tmp_path / "reports"})


@pytest.fixture
def registry(cfg):
    return load_registry(cfg.pricing_registry_path)


def _reports(cfg) -> list[dict]:
    files = sorted(Path(cfg.reports_dir).glob("*.json"))
    return [json.loads(f.read_text(encoding="utf-8")) for f in files]


async def _run(session: VoiceSession, worker, timeout: float = 10) -> None:
    await asyncio.wait_for(session.run(worker), timeout=timeout)


async def test_normal_end_writes_one_report(cfg, registry) -> None:
    session = VoiceSession(cfg, registry, session_id="s-normal")
    worker = session.build_worker([Recorder()])

    async def end_soon() -> None:
        await asyncio.sleep(0.1)
        await worker.queue_frame(EndFrame())

    asyncio.create_task(end_soon())
    await _run(session, worker)
    (report,) = _reports(cfg)
    assert report["session_id"] == "s-normal"
    assert report["end_reason"] == "pipeline_finished"
    assert report["usage"]["tts_chars_cached"]["value"] == "0"
    assert session.finalize() == session.report_path  # idempotent, no second file
    assert len(_reports(cfg)) == 1


async def test_client_disconnect_cancels_and_reports(cfg, registry) -> None:
    session = VoiceSession(
        cfg.model_copy(update={"session": cfg.session.model_copy(update={"greeting": None})}),
        registry,
        session_id="s-disc",
    )
    worker = session.build_worker([Recorder()])

    async def connect_then_leave() -> None:
        await asyncio.sleep(0.1)
        await session.handle_client_connected()
        await asyncio.sleep(0.2)
        await session.handle_client_disconnected()

    asyncio.create_task(connect_then_leave())
    await _run(session, worker)
    (report,) = _reports(cfg)
    assert report["end_reason"] == "client_disconnected"
    assert report["connected_seconds"]["basis"] == "observed"
    assert float(report["connected_seconds"]["value"]) == pytest.approx(0.2, abs=0.15)


async def test_greeting_is_spoken_on_connect(cfg, registry) -> None:
    tts = Recorder()
    session = VoiceSession(cfg, registry, session_id="s-greet")
    worker = session.build_worker([tts])

    async def connect_then_end() -> None:
        await asyncio.sleep(0.1)
        await session.handle_client_connected()
        await asyncio.sleep(0.1)
        await worker.queue_frame(EndFrame())

    asyncio.create_task(connect_then_end())
    await _run(session, worker)
    spoken = [f.text for f in tts.seen if isinstance(f, TTSSpeakFrame)]
    assert spoken == [cfg.session.greeting]


async def test_permanent_llm_error_speaks_safe_message_then_ends(cfg, registry) -> None:
    llm = FailsAfterStart(ErrorCategory.AUTHENTICATION)
    tts = Recorder()
    session = VoiceSession(cfg, registry, session_id="s-llmfail")
    worker = session.build_worker([llm, tts], Services(stt=Recorder(), llm=llm, tts=tts))
    await _run(session, worker)

    spoken = [f.text for f in tts.seen if isinstance(f, TTSSpeakFrame)]
    assert spoken == [cfg.session.error_message]
    (report,) = _reports(cfg)
    assert report["end_reason"] == "provider_error:authentication"
    assert report["errors"] == {"authentication": 1}


async def test_permanent_tts_error_cancels_without_speaking(cfg, registry) -> None:
    tts = FailsAfterStart(ErrorCategory.QUOTA)
    session = VoiceSession(cfg, registry, session_id="s-ttsfail")
    worker = session.build_worker([tts], Services(stt=Recorder(), llm=Recorder(), tts=tts))
    await _run(session, worker)
    assert not [f for f in tts.seen if isinstance(f, TTSSpeakFrame)]
    (report,) = _reports(cfg)
    assert report["end_reason"] == "provider_error:quota"


async def test_transient_error_is_counted_and_session_continues(cfg, registry) -> None:
    flaky = FailsAfterStart(ErrorCategory.CONNECTIVITY)
    session = VoiceSession(cfg, registry, session_id="s-flaky")
    worker = session.build_worker([flaky], Services(stt=flaky, llm=Recorder(), tts=Recorder()))

    async def end_later() -> None:
        await asyncio.sleep(0.3)
        await worker.queue_frame(EndFrame())

    asyncio.create_task(end_later())
    await _run(session, worker)
    (report,) = _reports(cfg)
    assert report["errors"] == {"connectivity": 1}
    assert report["end_reason"] == "pipeline_finished"


async def test_max_duration_ends_session(cfg, registry) -> None:
    short = cfg.model_copy(update={"session": cfg.session.model_copy(update={"max_duration_s": 1})})
    session = VoiceSession(short, registry, session_id="s-max")
    worker = session.build_worker([Recorder()])
    await _run(session, worker, timeout=5)
    (report,) = _reports(cfg)
    assert report["end_reason"] == "max_duration"


def test_report_counts_pipeline_events_from_known_zero(cfg, registry) -> None:
    quiet = VoiceSession(cfg, registry, session_id="s-quiet")
    busy = VoiceSession(cfg, registry, session_id="s-busy")
    busy.on_stale_audio_dropped()
    busy.on_empty_reply()
    busy.on_empty_reply()
    quiet.finalize()
    busy.finalize()
    by_id = {r["session_id"]: r["pipeline_events"] for r in _reports(cfg)}
    zeros = {
        "llm_requests": 0,
        "llm_speculative_requests": 0,
        "offer_sentences_trimmed": 0,
        "offer_chars_trimmed": 0,
        "reply_language_en": 0,
        "reply_language_hi": 0,
        "reply_language_hinglish": 0,
        **dict.fromkeys(TOOL_EVENTS, 0),  # tools.enabled in app.yaml
        "stt_gujarati_folded_to_devanagari": 0,
        "tool_required_turns": 0,
        "llm_required_call_retried": 0,
    }
    assert by_id["s-quiet"] == {"stale_audio_frames_dropped": 0, "empty_llm_replies": 0, **zeros}
    assert by_id["s-busy"] == {"stale_audio_frames_dropped": 1, "empty_llm_replies": 2, **zeros}


def test_session_without_llm_request_has_known_zero_llm_usage(cfg, registry) -> None:
    session = VoiceSession(cfg, registry, session_id="s-no-llm")
    session.finalize()
    (report,) = _reports(cfg)
    for kind in ("llm_input_tokens", "llm_cached_input_tokens", "llm_output_tokens"):
        assert report["usage"][kind]["value"] == "0"
        assert report["usage"][kind]["source"] == "session.no_llm_request"
    assert report["pipeline_events"]["llm_requests"] == 0
    assert "llm.input" not in (report["cost"]["api"]["unknown_components"] or [])


def test_llm_request_with_lost_metrics_stays_unknown(cfg, registry) -> None:
    session = VoiceSession(cfg, registry, session_id="s-lost")
    session.ledger.count_event("llm_requests")
    session.finalize()
    (report,) = _reports(cfg)
    assert report["usage"]["llm_input_tokens"]["value"] is None
    assert report["cost"]["api"]["partial"] is True


def test_short_session_with_stt_and_tts_but_no_llm_still_writes_its_report(cfg, registry) -> None:
    """Live 2026-12-13: greeting only, then hang-up. The report must pass the privacy check."""
    from datetime import UTC, datetime

    from relayfix_voice.metering.ledger import UsageEvent, UsageKind
    from relayfix_voice.metering.quantities import Basis, Measured

    session = VoiceSession(cfg, registry, session_id="s-greeting-only")
    stt_src = "sarvam.session.end.audio_duration_s"
    tts_src = "pipecat.TTSUsageMetricsData"
    for kind, value, basis, source, svc in (
        (UsageKind.STT_BILLED_SECONDS, 1, Basis.PROVIDER_REPORTED, stt_src, cfg.stt),
        (UsageKind.TTS_CHARS_REQUESTED, 38, Basis.OBSERVED, tts_src, cfg.tts),
        (UsageKind.TTS_CHARS_SYNTHESIZED, 38, Basis.OBSERVED, tts_src, cfg.tts),
    ):
        session.ledger.record(
            UsageEvent(
                session_id="s-greeting-only",
                kind=kind,
                quantity=Measured.known(value, basis, source),
                provider=svc.provider,
                model=svc.model,
                ts=datetime.now(UTC),
            )
        )
    session.finalize()
    (report,) = _reports(cfg)
    api = report["cost"]["api"]
    assert not api["unknown_components"]  # STT, LLM (known zero) and TTS all priced
    assert api["total"]["value"] is not None


@pytest.mark.parametrize(
    ("endpointing", "stream_silence", "basis"),
    [
        ("vad", True, "provider_reported"),  # dashboard matched 2026-12-12
        ("manual", False, "provider_reported"),  # only speech is streamed
        ("manual", True, "estimated"),  # dashboard billed far less 2026-12-13
    ],
)
def test_billed_stt_basis_follows_what_sarvam_actually_bills(
    cfg, registry, endpointing, stream_silence, basis
) -> None:
    from decimal import Decimal

    stt = cfg.stt.model_copy(update={"endpointing": endpointing, "stream_silence": stream_silence})
    session = VoiceSession(cfg.model_copy(update={"stt": stt}), registry, session_id="s-basis")
    session.on_billed_audio(Decimal("12.5"), "req-1")
    session.finalize()
    (report,) = _reports(cfg)
    assert report["usage"]["stt_billed_seconds"]["basis"] == basis
