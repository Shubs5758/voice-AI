"""Never answer a caller with silence.

Placed between the LLM and TTS. If an LLM response finishes without any spoken text
(live test 2026-12-12: the reasoning model spent its whole token budget thinking), a
short fixed fallback is spoken instead. A response cut short by an interruption, or
one that calls a tool, is not empty: it gets no fallback.
"""

from __future__ import annotations

from collections.abc import Callable

from pipecat.frames.frames import (
    Frame,
    FunctionCallInProgressFrame,
    FunctionCallsStartedFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TTSSpeakFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


def is_speakable(text: str) -> bool:
    """Has a letter or digit. Live 2026-12-13 the LLM looped "[[ [[ ..." to max_tokens; TTS
    rejected it (and still counted 447 characters)."""
    return any(ch.isalnum() for ch in text)


class EmptyReplyGuard(FrameProcessor):
    def __init__(
        self,
        message: str | None,
        on_empty: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self._message = message
        self._on_empty = on_empty
        self._open = False
        self._spoke = False
        # Tool-call frames are system frames and can overtake the response-start frame,
        # so this flag is cleared only when a response ends, never when one starts.
        self._tool_called = False
        # Frame ids come from a global counter. An interruption is a system frame and can
        # overtake the start of the response it cancels (live 2026-12-13: the caller spoke
        # again 0.1 s into a reply and the fallback played). A response that started before
        # the latest interruption was cancelled, not empty.
        self._start_id = 0
        self._interrupt_id = -1

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        fallback = False

        if isinstance(frame, LLMFullResponseStartFrame):
            self._open, self._spoke = True, False
            self._start_id = frame.id
        elif isinstance(frame, LLMTextFrame):
            if is_speakable(frame.text):
                self._spoke = True
        elif isinstance(frame, FunctionCallsStartedFrame | FunctionCallInProgressFrame):
            self._tool_called = True  # a real response; its result is spoken later
        elif isinstance(frame, InterruptionFrame):
            self._open = False  # the caller moved on; nothing to cover
            self._tool_called = False
            self._interrupt_id = frame.id
        elif isinstance(frame, LLMFullResponseEndFrame):
            cancelled = self._start_id < self._interrupt_id
            fallback = self._open and not self._spoke and not self._tool_called and not cancelled
            self._open = False
            self._tool_called = False

        await self.push_frame(frame, direction)

        if fallback:
            if self._on_empty is not None:
                self._on_empty()
            if self._message:
                await self.push_frame(TTSSpeakFrame(self._message, append_to_context=False))
