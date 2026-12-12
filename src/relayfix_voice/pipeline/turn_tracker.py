"""Turn IDs and per-turn latency, measured server-side from pipeline frames.

* A user turn starts at ``UserStartedSpeakingFrame`` and gets a new turn ID.
* Response latency = end of user speech -> ``BotStartedSpeakingFrame``. End of speech
  is the ``VADUserStoppedSpeakingFrame`` push time minus the VAD's ``stop_secs`` (the
  silence it waited for before deciding speech had stopped).
* Interruption latency = detected user speech onset while the bot is speaking
  (``VADUserStartedSpeakingFrame``) -> ``BotStoppedSpeakingFrame``.
* Times are pipeline-clock push times (``FramePushed.timestamp``, ns), so queueing
  in the observer does not distort them. Both measures are SERVER-SIDE: browser
  network and playout delay are not included.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    UserStartedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed

from relayfix_voice.metering.ledger import SessionLedger, TurnRecord, new_id

_WATCHED = (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    UserStartedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
_MAX_SEEN = 10_000


def event_key(frame: Frame) -> int:
    """One key per logical event.

    A frame is seen once per pipeline hop (same id), and a broadcast frame is two
    frames, one per direction, linked by ``broadcast_sibling_id``. Both collapse to
    the smaller id of the pair. (Live test 2026-12-12: without this, every user turn
    was counted twice.)
    """
    sibling = frame.broadcast_sibling_id
    return frame.id if sibling is None else min(frame.id, sibling)


class TurnTracker(BaseObserver):
    def __init__(
        self,
        ledger: SessionLedger,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        new_turn_id: Callable[[], str] = new_id,
    ) -> None:
        super().__init__()
        self._ledger = ledger
        self._clock = clock
        self._new_turn_id = new_turn_id
        self._anchor: tuple[datetime, int] | None = None  # (wall time, pipeline ns)
        self._seen: set[int] = set()
        self._current: TurnRecord | None = None
        self._bot_speaking = False
        self._onset_ns: int | None = None  # VAD onset while the bot was speaking
        self._pending: tuple[TurnRecord, int] | None = None  # interrupted turn, onset

    def current_turn_id(self) -> str | None:
        return None if self._current is None else self._current.turn_id

    def _at(self, ns: int) -> datetime:
        assert self._anchor is not None
        wall, base_ns = self._anchor
        return wall + timedelta(microseconds=(ns - base_ns) / 1000)

    async def on_push_frame(self, data: FramePushed) -> None:
        frame = data.frame
        if not isinstance(frame, _WATCHED):
            return
        key = event_key(frame)
        if key in self._seen:
            return  # each event counts once: at its first push, in either direction
        if len(self._seen) > _MAX_SEEN:
            self._seen.clear()
        self._seen.add(key)
        ns = data.timestamp
        if self._anchor is None:
            self._anchor = (self._clock(), ns)

        if isinstance(frame, VADUserStartedSpeakingFrame):
            if self._bot_speaking and self._onset_ns is None:
                self._onset_ns = ns
        elif isinstance(frame, UserStartedSpeakingFrame):
            self._start_turn(ns)
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            turn = self._current
            if turn is not None and turn.first_bot_audio_at is None:
                end_ns = ns - int(Decimal(str(frame.stop_secs)) * 1_000_000_000)
                turn.user_speech_end_at = self._at(end_ns)
        elif isinstance(frame, BotStartedSpeakingFrame):
            self._bot_speaking = True
            turn = self._current
            if turn is not None and turn.first_bot_audio_at is None and turn.user_speech_end_at:
                turn.first_bot_audio_at = self._at(ns)
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False
            self._onset_ns = None
            if self._pending is not None:
                turn, onset = self._pending
                turn.interruption_latency_ms = Decimal(ns - onset) / 1_000_000
                self._pending = None

    def _start_turn(self, ns: int) -> None:
        previous = self._current
        turn = self._ledger.start_turn(self._new_turn_id(), self._at(ns))
        if previous is not None:
            if self._bot_speaking:
                previous.interrupted = True
                previous.cancelled_by_turn_id = turn.turn_id
                self._pending = (previous, self._onset_ns if self._onset_ns is not None else ns)
            elif previous.first_bot_audio_at is None:
                previous.cancelled_by_turn_id = turn.turn_id  # abandoned before any audio
        self._onset_ns = None
        self._current = turn
