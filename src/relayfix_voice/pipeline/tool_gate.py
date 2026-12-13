"""Code, not the LLM, decides that a turn mentioning an order number needs a tool result.

Live 2026-12-13: STT turned "Where is my order 1001?" into "There is no order 1001." and the
LLM answered "I could not find that order number" without calling a tool. A prompt rule did
not stop it (re-tested), so when the caller's latest message contains a number of 3+ digits
the request goes out with ``tool_choice: "required"`` (Sarvam: none / auto / required). The LLM
still chooses which tool; deterministic code produces the result. ``release`` sets it back to
"auto" when a tool result comes in, so the follow-up reply is free text and cannot loop.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from pipecat.frames.frames import Frame, LLMContextFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from relayfix_voice.pipeline.reply_language import strip_hint

_NUMBER = re.compile(r"[0-9०-९]{3,}")


def mentions_number(text: str) -> bool:
    return bool(_NUMBER.search(text.replace(" ", "")))


def latest_user_text(context: LLMContext) -> str | None:
    for message in reversed(context.messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            return strip_hint(content) if isinstance(content, str) else None
    return None


def release(context: LLMContext) -> None:
    """A tool result arrived: let the LLM reply in words."""
    context.set_tool_choice("auto")


class OrderNumberToolGate(FrameProcessor):
    """Place right before the LLM, after ReplyLanguageHint."""

    def __init__(self, on_required: Callable[[], None] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._on_required = on_required or (lambda: None)

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            text = latest_user_text(frame.context)
            if text is not None and mentions_number(text):
                frame.context.set_tool_choice("required")
                self._on_required()
            else:
                frame.context.set_tool_choice("auto")
        await self.push_frame(frame, direction)
