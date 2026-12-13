"""Reply-language hint and trailing-offer trimming."""

import pytest
from pipecat.frames.frames import (
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.tests.utils import run_test

from relayfix_voice.pipeline.offer_trimmer import OfferTrimmer, is_offer
from relayfix_voice.pipeline.reply_language import Lang, ReplyLanguageHint, classify


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("How to know my order details?", Lang.ENGLISH),  # live transcript, 2026-12-12
        ("No, thanks.", Lang.ENGLISH),
        ("भाई मेरा order कब तक आएगा?", Lang.HINDI),
        ("तो ना हो तो। Order details.", Lang.HINDI),  # live transcript, 2026-12-12
        ("Actually I want to know my order. ठीक।", Lang.ENGLISH),  # live, 2026-12-13
        ("Mera order 1001 kab tak deliver hoga?", Lang.HINGLISH),
        ("ok", None),
        ("हाँ", None),
    ],
)
def test_classify(text: str, lang: Lang | None) -> None:
    assert classify(text) == lang


def _context(*user_texts: str) -> LLMContext:
    ctx = LLMContext()
    ctx.add_message({"role": "assistant", "content": "नमस्ते!"})
    for text in user_texts:
        ctx.add_message({"role": "user", "content": text})
    return ctx


async def test_hint_added_to_latest_user_message_only() -> None:
    choices: list[Lang] = []
    hint = ReplyLanguageHint(on_choice=choices.append)
    ctx = _context("मेरा ऑर्डर कहाँ है?")
    await run_test(hint, frames_to_send=[LLMContextFrame(context=ctx)])
    ctx.add_message({"role": "assistant", "content": "अभी नहीं देख सकता।"})
    ctx.add_message({"role": "user", "content": "How to know my order details?"})
    await run_test(hint, frames_to_send=[LLMContextFrame(context=ctx)])
    users = [m["content"] for m in ctx.messages if m["role"] == "user"]
    assert users[0] == "मेरा ऑर्डर कहाँ है?"  # old hint removed
    assert users[1].endswith("[Language: Reply in English only.]")
    assert choices == [Lang.HINDI, Lang.ENGLISH]


async def test_short_turn_keeps_previous_language() -> None:
    hint = ReplyLanguageHint()
    ctx = _context("Where is my parcel right now?")
    await run_test(hint, frames_to_send=[LLMContextFrame(context=ctx)])
    ctx.add_message({"role": "user", "content": "ok"})
    await run_test(hint, frames_to_send=[LLMContextFrame(context=ctx)])
    assert ctx.messages[-1]["content"].endswith("[Language: Reply in English only.]")


@pytest.mark.parametrize(
    "sentence",
    [
        "क्या मैं आपकी किसी और चीज़ में मदद कर सकता हूँ?",  # live, 2026-12-12
        "मैं आपकी कोई और मदद कर सकता हूँ?",  # live, 2026-12-12
        "Is there anything else I can help you with?",
        "Kya main aapki kisi aur cheez mein madad kar sakta hoon?",  # live, 2026-12-12
    ],
)
def test_offer_detected(sentence: str) -> None:
    assert is_offer(sentence)


@pytest.mark.parametrize(
    "sentence",
    ["अभी order lookup connected नहीं है।", "I can help with returns and delivery questions."],
)
def test_normal_sentence_is_not_offer(sentence: str) -> None:
    assert not is_offer(sentence)


async def _trim(chunks: list[str]) -> tuple[str, list[int]]:
    trimmed: list[int] = []
    frames = [
        LLMFullResponseStartFrame(),
        *(LLMTextFrame(c) for c in chunks),
        LLMFullResponseEndFrame(),
    ]
    down, _ = await run_test(OfferTrimmer(on_trim=trimmed.append), frames_to_send=frames)
    return "".join(f.text for f in down if isinstance(f, LLMTextFrame)), trimmed


async def test_trailing_offer_is_dropped() -> None:
    text, trimmed = await _trim(
        ["अभी order lookup ", "connected नहीं है। ", "क्या मैं और कोई मदद कर सकता हूँ?"]
    )
    assert text == "अभी order lookup connected नहीं है। "
    assert trimmed == [len("क्या मैं और कोई मदद कर सकता हूँ?")]


async def test_offer_followed_by_more_text_is_kept() -> None:
    text, trimmed = await _trim(["Anything else I can help with? ", "Your return is open."])
    assert text == "Anything else I can help with? Your return is open."
    assert trimmed == []


async def test_unpunctuated_trailing_offer_is_dropped() -> None:
    text, trimmed = await _trim(["Okay. ", "Anything else I can help you with"])
    assert text == "Okay. "
    assert len(trimmed) == 1


async def test_unspeakable_text_never_reaches_tts() -> None:
    """Live 2026-12-13: "[[ [[ ..." to max_tokens; TTS rejected it and still billed it."""
    from pipecat.frames.frames import (
        LLMFullResponseEndFrame,
        LLMFullResponseStartFrame,
        LLMTextFrame,
    )
    from pipecat.tests.utils import run_test

    from relayfix_voice.pipeline.offer_trimmer import OfferTrimmer

    down, _ = await run_test(
        OfferTrimmer(),
        frames_to_send=[
            LLMFullResponseStartFrame(),
            LLMTextFrame("[["),
            LLMTextFrame(" [[ [["),
            LLMFullResponseEndFrame(),
        ],
    )
    assert not [f for f in down if isinstance(f, LLMTextFrame)]


async def test_unspeakable_reply_gets_the_spoken_fallback() -> None:
    from pipecat.frames.frames import (
        LLMFullResponseEndFrame,
        LLMFullResponseStartFrame,
        LLMTextFrame,
        TTSSpeakFrame,
    )
    from pipecat.tests.utils import run_test

    from relayfix_voice.pipeline.empty_reply_guard import EmptyReplyGuard

    down, _ = await run_test(
        EmptyReplyGuard("फिर से बोलिए"),
        frames_to_send=[
            LLMFullResponseStartFrame(),
            LLMTextFrame("[[ [["),
            LLMFullResponseEndFrame(),
        ],
    )
    assert [f.text for f in down if isinstance(f, TTSSpeakFrame)] == ["फिर से बोलिए"]


@pytest.mark.parametrize(
    "sentence",
    ["और कुछ?", "और कुछ जानना है?", "और कुछ जानकारी चाहिए?", "Aur kuch?", "Anything else?"],
)
def test_short_offer_questions_from_live_call_are_offers(sentence: str) -> None:
    from relayfix_voice.pipeline.offer_trimmer import is_offer

    assert is_offer(sentence)


@pytest.mark.parametrize(
    "sentence",
    [
        "और कुछ नहीं, बस इतना ही।",  # not a question
        "Tuesday तक BlueDart के through delivery हो जाएगी।",
        "कृपया order number check करके फिर से बताइए।",
    ],
)
def test_answers_are_not_offers(sentence: str) -> None:
    from relayfix_voice.pipeline.offer_trimmer import is_offer

    assert not is_offer(sentence)
