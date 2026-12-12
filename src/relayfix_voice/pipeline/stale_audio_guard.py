"""Turn fence for agent audio.

Placed between TTS and the transport output. When an ``InterruptionFrame`` passes
(a new user turn), the TTS context that was playing is marked cancelled, and any of
its audio that still arrives afterwards is dropped. Pipecat already cancels TTS and
flushes playback on interruption; this guard makes "late audio from the old turn is
never played" an explicit, tested property.
"""

from __future__ import annotations

from collections.abc import Callable

from pipecat.frames.frames import Frame, InterruptionFrame, TTSAudioRawFrame, TTSStartedFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


class StaleAudioGuard(FrameProcessor):
    def __init__(self, on_drop: Callable[[], None] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._on_drop = on_drop
        self._active_context: str | None = None
        self._cancelled: set[str] = set()
        self.dropped_frames = 0

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)

        if isinstance(frame, InterruptionFrame):
            if self._active_context is not None:
                self._cancelled.add(self._active_context)
                self._active_context = None
        elif isinstance(frame, TTSStartedFrame):
            if frame.context_id is not None and frame.context_id not in self._cancelled:
                self._active_context = frame.context_id
        elif isinstance(frame, TTSAudioRawFrame) and frame.context_id is not None:
            if frame.context_id in self._cancelled:
                self.dropped_frames += 1
                if self._on_drop is not None:
                    self._on_drop()
                return  # late audio from a cancelled turn: never played
            self._active_context = frame.context_id

        await self.push_frame(frame, direction)
