"""Choose the reply language in code, not in the model.

Live test 2026-12-12: English transcripts reached ``sarvam-105b`` as English, yet it kept
answering in Hindi despite the prompt rule. This processor sits between the user
aggregator and the LLM. On each request it classifies the latest user message by script
and common romanized-Hindi words, and appends a one-line reply-language hint to that
message. Earlier hints are removed first, so the context carries exactly one.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from enum import StrEnum

from pipecat.frames.frames import Frame, LLMContextFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


class Lang(StrEnum):
    ENGLISH = "en"
    HINDI = "hi"
    HINGLISH = "hinglish"


HINTS = {
    Lang.ENGLISH: "Reply in English only.",
    Lang.HINDI: "Reply in Hindi.",
    Lang.HINGLISH: "Reply in Hinglish: Hindi mixed with English words, as the customer speaks.",
}
_HINT_PREFIX = "\n\n[Language: "
_HINT_RE = re.compile(r"\n\n\[Language: [^\]]*\]$")

# Frequent romanized Hindi words. Words that are also English (to, han, hum) are left out:
# "How to know my order details?" must classify as English.
_ROMAN_HINDI = frozenset(
    [
        "hai",
        "hain",
        "ho",
        "hoga",
        "hogi",
        "tha",
        "thi",
        "mera",
        "meri",
        "mere",
        "mujhe",
        "mujhko",
        "aap",
        "aapka",
        "aapki",
        "kya",
        "kab",
        "kaise",
        "kyun",
        "kahan",
        "kitna",
        "kitne",
        "nahi",
        "nahin",
        "aur",
        "bhi",
        "toh",
        "bhai",
        "ji",
        "haan",
        "accha",
        "acha",
        "theek",
        "thik",
        "kar",
        "karo",
        "karna",
        "karke",
        "raha",
        "rahi",
        "rahe",
        "wala",
        "wali",
        "chahiye",
        "abhi",
        "kal",
        "batao",
        "bataiye",
        "bata",
        "hamara",
        "mein",
        "se",
        "ka",
        "ki",
        "ke",
        "ko",
        "liye",
    ]
)
_MIN_LETTERS = 4  # shorter turns ("ok", "हाँ") keep the previous language


_DEVANAGARI_WORD = re.compile(r"[\u0900-\u097f]+")
_LATIN_WORD = re.compile(r"[a-z]+")


def classify(text: str) -> Lang | None:
    """Language of a transcript, or None when it is too short to tell.

    Decided by share of words, not of letters: Sarvam's Hindi-mode STT sometimes adds a
    stray Devanagari word to English speech ("Actually I want to know my order. ठीक।",
    live 2026-12-13), which should still count as English.
    """
    if sum(c.isalpha() for c in text) < _MIN_LETTERS:
        return None
    hindi_words = _DEVANAGARI_WORD.findall(text)
    latin_words = _LATIN_WORD.findall(text.lower())
    total = len(hindi_words) + len(latin_words)
    if total == 0:
        return None
    if len(hindi_words) / total >= 0.6:
        return Lang.HINDI
    if any(w in _ROMAN_HINDI for w in latin_words):
        return Lang.HINGLISH
    if len(latin_words) / total >= 0.75:
        return Lang.ENGLISH
    return Lang.HINGLISH


def _strip_hint(content: str) -> str:
    return _HINT_RE.sub("", content)


class ReplyLanguageHint(FrameProcessor):
    def __init__(
        self,
        default: Lang = Lang.HINDI,
        on_choice: Callable[[Lang], None] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self._current = default
        self._on_choice = on_choice

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            self._apply(frame)
        await self.push_frame(frame, direction)

    def _apply(self, frame: LLMContextFrame) -> None:
        messages = frame.context.messages
        last_user = None
        for message in messages:
            if (
                isinstance(message, dict)
                and message.get("role") == "user"
                and isinstance(message.get("content"), str)
            ):
                message["content"] = _strip_hint(message["content"])
                last_user = message
        if last_user is None:
            return
        detected = classify(last_user["content"])
        if detected is not None:
            self._current = detected
        if self._on_choice is not None:
            self._on_choice(self._current)
        last_user["content"] += f"{_HINT_PREFIX}{HINTS[self._current]}]"
