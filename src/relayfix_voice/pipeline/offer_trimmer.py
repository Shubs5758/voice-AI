"""Drop a trailing "anything else?" from agent replies before they reach TTS.

Live tests 2026-12-12: the LLM ended most replies with an offer of more help (~15% of
TTS characters), and a prompt rule did not stop it. This processor sits after the LLM.
It passes text through sentence by sentence; a sentence that looks like an offer of help
is held back, released if the reply continues, and dropped if the reply ends with it.
TTS already waits for whole sentences, so holding one back adds no latency. Dropped
text never reaches TTS or the conversation context.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from pipecat.frames.frames import (
    Frame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from relayfix_voice.pipeline.empty_reply_guard import is_speakable

_OFFER = re.compile(
    r"(anything else|something else|help you with (anything|something)|any other help"
    r"|और (कोई|किसी)|किसी और|कोई और|और क्या"
    r"|aur (koi|kisi|kuch)|kisi aur|koi aur)",
    re.IGNORECASE,
)
_HELP = re.compile(r"(help|assist|मदद|सहायता|madad|sahayata)", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.?!।]+\s*")
# Short questions that open with "anything else" need no help word (live 2026-12-13:
# "और कुछ?", "और कुछ जानना है?", "और कुछ जानकारी चाहिए?").
_SHORT_OFFER = re.compile(
    r"^(और कुछ|aur kuch|aur kuchh|anything else|something else)[^.?!।]{0,30}\?$",
    re.IGNORECASE,
)


def is_offer(sentence: str) -> bool:
    """A short sentence offering more help, in English, Hindi or Hinglish."""
    if _SHORT_OFFER.match(sentence):
        return True
    return len(sentence) <= 90 and bool(_OFFER.search(sentence)) and bool(_HELP.search(sentence))


class OfferTrimmer(FrameProcessor):
    def __init__(self, on_trim: Callable[[int], None] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._on_trim = on_trim
        self._partial = ""  # text since the last sentence end
        self._held = ""  # a complete offer sentence, waiting to see what follows

    async def _emit(self, text: str) -> None:
        # Text with no letter or digit ("[[ [[", a stray "...") is never sent to TTS.
        if text and is_speakable(text):
            await self.push_frame(LLMTextFrame(text))

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)

        if isinstance(frame, LLMFullResponseStartFrame | InterruptionFrame):
            self._partial = self._held = ""
        elif isinstance(frame, LLMTextFrame) and direction == FrameDirection.DOWNSTREAM:
            await self._on_text(frame.text)
            return
        elif isinstance(frame, LLMFullResponseEndFrame):
            if self._held and self._on_trim is not None:
                self._on_trim(len(self._held.strip()))
            self._held = ""
            if self._partial:  # a final sentence without end punctuation
                tail, self._partial = self._partial, ""
                if is_offer(tail.strip()):
                    if self._on_trim is not None:
                        self._on_trim(len(tail.strip()))
                else:
                    await self._emit(tail)

        await self.push_frame(frame, direction)

    async def _on_text(self, text: str) -> None:
        self._partial += text
        while match := _SENTENCE_END.search(self._partial):
            sentence = self._partial[: match.end()]
            self._partial = self._partial[match.end() :]
            if is_offer(sentence.strip()):
                await self._emit(self._held)  # an earlier held offer was not the end
                self._held = sentence
            else:
                await self._emit(self._held + sentence)
                self._held = ""
