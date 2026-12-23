"""Fold misdetected Gujarati-script transcripts back to Devanagari.

With ``stt.language: auto`` Sarvam sometimes labels Hindi speech as Gujarati and writes it in
Gujarati script (live 2026-12-13: "મેરા order", "કબ આયેગા?"). Sarvam cannot restrict auto
detection to a set of languages (docs checked 2026-12-13). This product speaks English, Hindi
and Hinglish only, so Gujarati script here means misdetected Hindi. The Gujarati Unicode block
mirrors Devanagari letter for letter (both follow the ISCII layout), so a fixed offset restores
the Hindi spelling: "મેરા" -> "मेरा". Latin text and digits are untouched.
"""

from __future__ import annotations

from collections.abc import Callable

from pipecat.frames.frames import Frame, InterimTranscriptionFrame, TranscriptionFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

_GUJARATI = range(0x0A80, 0x0B00)
_TO_DEVANAGARI = 0x0A80 - 0x0900
_TABLE = {cp: cp - _TO_DEVANAGARI for cp in _GUJARATI}


def fold_gujarati(text: str) -> str:
    return text.translate(_TABLE)


def has_gujarati(text: str) -> bool:
    return any(ord(c) in _GUJARATI for c in text)


class GujaratiToDevanagari(FrameProcessor):
    """Rewrites transcription frames in place; counts final transcripts it changed."""

    def __init__(self, on_fold: Callable[[], None] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._on_fold = on_fold or (lambda: None)

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame | InterimTranscriptionFrame) and has_gujarati(
            frame.text
        ):
            frame.text = fold_gujarati(frame.text)
            if isinstance(frame, TranscriptionFrame):
                self._on_fold()
        await self.push_frame(frame, direction)
