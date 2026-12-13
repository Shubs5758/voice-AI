from decimal import Decimal

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    FunctionCallsStartedFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    MetricsFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSStartedFrame,
    UserStartedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import (
    LLMTokenUsage,
    LLMUsageMetricsData,
    STTUsage,
    STTUsageMetricsData,
    TTSUsageMetricsData,
)
from pipecat.observers.base_observer import FramePushed
from pipecat.processors.frame_processor import FrameDirection
from pipecat.tests.utils import SleepFrame, run_test

from relayfix_voice.metering.ledger import UsageKind
from relayfix_voice.metering.quantities import Basis
from relayfix_voice.pipeline.empty_reply_guard import EmptyReplyGuard
from relayfix_voice.pipeline.metering_observer import MeteringObserver, billed_audio_recorder
from relayfix_voice.pipeline.stale_audio_guard import StaleAudioGuard
from relayfix_voice.pipeline.turn_tracker import TurnTracker
from tests.factories import T0, make_ledger

MS = 1_000_000  # ns


def pushed(frame, t_ms: float) -> FramePushed:
    return FramePushed(
        source=None,
        destination=None,
        frame=frame,
        direction=FrameDirection.DOWNSTREAM,
        timestamp=int(t_ms * MS),
    )


# ------------------------------------------------------------------ metering observer


async def test_usage_metrics_become_ledger_events_once() -> None:
    ledger = make_ledger()
    observer = MeteringObserver(ledger, current_turn_id=lambda: "turn-1", clock=lambda: T0)
    frame = MetricsFrame(
        data=[
            LLMUsageMetricsData(
                processor="llm",
                model="sarvam-105b",
                value=LLMTokenUsage(prompt_tokens=900, completion_tokens=40, total_tokens=940),
            ),
            TTSUsageMetricsData(processor="tts", model="bulbul:v4-flash", value=57),
            STTUsageMetricsData(
                processor="stt", model="saaras:v4", value=STTUsage(audio_seconds=3.2)
            ),
        ]
    )
    for hop in range(3):  # observers see a frame on every hop
        await observer.on_push_frame(pushed(frame, hop))

    assert ledger.total(UsageKind.LLM_INPUT_TOKENS).value == 900
    assert ledger.total(UsageKind.LLM_OUTPUT_TOKENS).value == 40
    cached = ledger.total(UsageKind.LLM_CACHED_INPUT_TOKENS)
    assert cached.value == 0 and "cache miss" in cached.source  # Sarvam: null = miss
    assert ledger.total(UsageKind.TTS_CHARS_REQUESTED).value == 57
    assert ledger.total(UsageKind.TTS_CHARS_SYNTHESIZED).value == 57
    assert ledger.total(UsageKind.STT_AUDIO_SENT_SECONDS).value == Decimal("3.2")
    assert all(e.turn_id == "turn-1" for e in ledger.events)


async def test_reported_cached_tokens_are_used() -> None:
    ledger = make_ledger()
    observer = MeteringObserver(ledger)
    usage = LLMTokenUsage(
        prompt_tokens=900, completion_tokens=40, total_tokens=940, cache_read_input_tokens=512
    )
    frame = MetricsFrame(data=[LLMUsageMetricsData(processor="llm", model=None, value=usage)])
    await observer.on_push_frame(pushed(frame, 0))
    assert ledger.total(UsageKind.LLM_CACHED_INPUT_TOKENS).value == 512
    assert ledger.served_by("llm")[0].model == "sarvam-105b"  # falls back to configured model


async def test_null_cached_tokens_unknown_for_other_providers() -> None:
    ledger = make_ledger()
    from relayfix_voice.metering.ledger import ProviderRef

    ledger.providers["llm"] = ProviderRef("othervendor", "m1")
    observer = MeteringObserver(ledger)
    usage = LLMTokenUsage(prompt_tokens=10, completion_tokens=2, total_tokens=12)
    await observer.on_push_frame(
        pushed(MetricsFrame(data=[LLMUsageMetricsData(processor="llm", value=usage)]), 0)
    )
    assert not ledger.total(UsageKind.LLM_CACHED_INPUT_TOKENS).is_known


def test_billed_audio_recorder() -> None:
    ledger = make_ledger()
    record = billed_audio_recorder(ledger, clock=lambda: T0)
    record(Decimal("12.5"), "req-a")
    record(Decimal("12.5"), "req-a")  # same provider session reported twice
    record(Decimal("3"), None)
    billed = ledger.total(UsageKind.STT_BILLED_SECONDS)
    assert billed.value == Decimal("15.5")
    assert billed.basis is Basis.PROVIDER_REPORTED


# ------------------------------------------------------------------ turn tracker


def _tracker():
    ledger = make_ledger()
    ids = iter(["t1", "t2", "t3"])
    return ledger, TurnTracker(ledger, clock=lambda: T0, new_turn_id=lambda: next(ids))


async def test_response_latency_from_end_of_speech() -> None:
    ledger, tracker = _tracker()
    await tracker.on_push_frame(pushed(UserStartedSpeakingFrame(), 0))
    assert tracker.current_turn_id() == "t1"
    # VAD decides speech ended at 2,000 ms after waiting 200 ms of silence -> speech ended at 1,800.
    await tracker.on_push_frame(pushed(VADUserStoppedSpeakingFrame(stop_secs=0.2), 2000))
    await tracker.on_push_frame(pushed(BotStartedSpeakingFrame(), 2700))
    turn = ledger.turn("t1")
    assert turn.response_latency_ms.value == Decimal(900)
    assert not turn.interrupted


async def test_frames_counted_once_across_hops() -> None:
    ledger, tracker = _tracker()
    start = UserStartedSpeakingFrame()
    await tracker.on_push_frame(pushed(start, 0))
    await tracker.on_push_frame(pushed(start, 5))  # same frame, next hop
    assert len(ledger.turns) == 1


async def test_barge_in_marks_interruption_and_latency() -> None:
    ledger, tracker = _tracker()
    await tracker.on_push_frame(pushed(UserStartedSpeakingFrame(), 0))
    await tracker.on_push_frame(pushed(VADUserStoppedSpeakingFrame(stop_secs=0.2), 1000))
    await tracker.on_push_frame(pushed(BotStartedSpeakingFrame(), 1500))
    # User talks over the bot.
    await tracker.on_push_frame(pushed(VADUserStartedSpeakingFrame(), 3000))
    await tracker.on_push_frame(pushed(UserStartedSpeakingFrame(), 3010))
    await tracker.on_push_frame(pushed(BotStoppedSpeakingFrame(), 3150))

    first, second = ledger.turns
    assert first.interrupted
    assert first.cancelled_by_turn_id == "t2"
    assert first.interruption_latency_ms == Decimal(150)
    assert tracker.current_turn_id() == "t2"
    assert not second.interrupted


async def test_noise_while_bot_speaks_is_not_an_interruption() -> None:
    ledger, tracker = _tracker()
    await tracker.on_push_frame(pushed(UserStartedSpeakingFrame(), 0))
    await tracker.on_push_frame(pushed(VADUserStoppedSpeakingFrame(stop_secs=0.2), 1000))
    await tracker.on_push_frame(pushed(BotStartedSpeakingFrame(), 1500))
    await tracker.on_push_frame(pushed(VADUserStartedSpeakingFrame(), 2000))  # no turn follows
    await tracker.on_push_frame(pushed(BotStoppedSpeakingFrame(), 4000))
    (turn,) = ledger.turns
    assert not turn.interrupted
    assert turn.interruption_latency_ms is None


async def test_turn_abandoned_before_audio_is_marked_cancelled() -> None:
    ledger, tracker = _tracker()
    await tracker.on_push_frame(pushed(UserStartedSpeakingFrame(), 0))
    await tracker.on_push_frame(pushed(VADUserStoppedSpeakingFrame(stop_secs=0.2), 1000))
    await tracker.on_push_frame(pushed(UserStartedSpeakingFrame(), 1300))  # spoke again first
    first = ledger.turn("t1")
    assert first.cancelled_by_turn_id == "t2"
    assert not first.interrupted
    assert not first.response_latency_ms.is_known


# ------------------------------------------------------------------ stale audio guard


def _audio(context_id: str) -> TTSAudioRawFrame:
    return TTSAudioRawFrame(
        audio=b"\x00\x00" * 160, sample_rate=24000, num_channels=1, context_id=context_id
    )


async def test_guard_drops_late_audio_from_cancelled_turn() -> None:
    guard = StaleAudioGuard()
    down, _ = await run_test(
        guard,
        frames_to_send=[
            TTSStartedFrame(context_id="old"),
            _audio("old"),
            SleepFrame(0.05),
            InterruptionFrame(),
            SleepFrame(0.05),
            _audio("old"),  # late audio from the cancelled turn
            _audio("old"),
            TTSStartedFrame(context_id="new"),
            _audio("new"),
        ],
    )
    played = [f.context_id for f in down if isinstance(f, TTSAudioRawFrame)]
    assert played == ["old", "new"]
    assert guard.dropped_frames == 2


async def test_guard_passes_audio_without_interruption() -> None:
    guard = StaleAudioGuard()
    down, _ = await run_test(
        guard,
        frames_to_send=[TTSStartedFrame(context_id="a"), _audio("a"), _audio("a")],
    )
    assert [f.context_id for f in down if isinstance(f, TTSAudioRawFrame)] == ["a", "a"]
    assert guard.dropped_frames == 0


def _broadcast_pair(cls):
    down, up = cls(), cls()
    down.broadcast_sibling_id = up.id
    up.broadcast_sibling_id = down.id
    return down, up


async def test_broadcast_siblings_count_as_one_event() -> None:
    # Live test 2026-12-12: Pipecat broadcasts UserStartedSpeakingFrame up and down as two
    # frames with different ids; each user turn was being counted twice.
    ledger, tracker = _tracker()
    down, up = _broadcast_pair(UserStartedSpeakingFrame)
    await tracker.on_push_frame(pushed(down, 0))
    await tracker.on_push_frame(pushed(up, 0))
    await tracker.on_push_frame(pushed(VADUserStoppedSpeakingFrame(stop_secs=0.2), 1000))
    bot_down, bot_up = _broadcast_pair(BotStartedSpeakingFrame)
    await tracker.on_push_frame(pushed(bot_down, 1500))
    await tracker.on_push_frame(pushed(bot_up, 1600))
    (turn,) = ledger.turns
    assert turn.response_latency_ms.value == Decimal(700)  # first of the pair
    assert not turn.interrupted


# --------------------------------------------------------------- empty reply guard


async def _run_guard(frames, message="फिर से बोलिए?"):
    empties: list[int] = []
    guard = EmptyReplyGuard(message, on_empty=lambda: empties.append(1))
    down, _ = await run_test(guard, frames_to_send=frames)
    spoken = [f.text for f in down if isinstance(f, TTSSpeakFrame)]
    return spoken, len(empties)


async def test_empty_llm_reply_gets_spoken_fallback() -> None:
    spoken, empties = await _run_guard(
        [LLMFullResponseStartFrame(), LLMTextFrame("  "), LLMFullResponseEndFrame()]
    )
    assert spoken == ["फिर से बोलिए?"]
    assert empties == 1


async def test_reply_with_text_gets_no_fallback() -> None:
    spoken, empties = await _run_guard(
        [LLMFullResponseStartFrame(), LLMTextFrame("जी, बताइए।"), LLMFullResponseEndFrame()]
    )
    assert spoken == [] and empties == 0


async def test_tool_call_reply_is_not_empty() -> None:
    spoken, empties = await _run_guard(
        [
            LLMFullResponseStartFrame(),
            FunctionCallsStartedFrame(function_calls=[]),
            LLMFullResponseEndFrame(),
        ]
    )
    assert spoken == [] and empties == 0


async def test_empty_reply_counted_even_without_message() -> None:
    spoken, empties = await _run_guard(
        [LLMFullResponseStartFrame(), LLMFullResponseEndFrame()], message=None
    )
    assert spoken == [] and empties == 1


async def test_guard_reports_each_dropped_frame() -> None:
    drops: list[int] = []
    guard = StaleAudioGuard(on_drop=lambda: drops.append(1))
    await run_test(
        guard,
        frames_to_send=[
            TTSStartedFrame(context_id="old"),
            _audio("old"),
            SleepFrame(0.05),
            InterruptionFrame(),
            SleepFrame(0.05),
            _audio("old"),
        ],
    )
    assert drops == [1] and guard.dropped_frames == 1


async def test_observer_counts_llm_requests_delivered_to_the_llm() -> None:
    from pipecat.frames.frames import LLMContextFrame
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.services.sarvam.llm import SarvamLLMService

    ledger = make_ledger()
    observer = MeteringObserver(ledger)
    llm = SarvamLLMService(api_key="test-key-not-real")
    other = StaleAudioGuard()
    request = LLMContextFrame(context=LLMContext())
    speculative = LLMContextFrame(context=LLMContext(), speculation=True)
    for dest, frame in ((llm, request), (llm, request), (other, request), (llm, speculative)):
        await observer.on_push_frame(
            FramePushed(
                source=other,
                destination=dest,
                frame=frame,
                direction=FrameDirection.DOWNSTREAM,
                timestamp=0,
            )
        )
    assert ledger.event_counts == {"llm_requests": 2, "llm_speculative_requests": 1}


async def test_empty_reply_guard_skips_a_response_cancelled_by_an_interruption() -> None:
    """Live 2026-12-13: the caller spoke again 0.1 s into a reply; the interruption (a system
    frame) overtook the response start, and the cancelled response got the fallback."""
    from pipecat.frames.frames import (
        InterruptionFrame,
        LLMFullResponseEndFrame,
        LLMFullResponseStartFrame,
        TTSSpeakFrame,
    )
    from pipecat.tests.utils import run_test

    from relayfix_voice.pipeline.empty_reply_guard import EmptyReplyGuard

    empties: list[int] = []
    guard = EmptyReplyGuard("फिर से बोलिए", on_empty=lambda: empties.append(1))
    start = LLMFullResponseStartFrame()  # created before the interruption...
    end = LLMFullResponseEndFrame()
    interruption = InterruptionFrame()
    # ...but processed after it.
    down, _ = await run_test(guard, frames_to_send=[interruption, start, end])
    assert not any(isinstance(f, TTSSpeakFrame) for f in down)
    assert empties == []
