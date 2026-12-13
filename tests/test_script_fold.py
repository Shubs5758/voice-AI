"""Gujarati-script transcripts of Hindi speech are folded back to Devanagari (offline)."""

import pytest
from pipecat.frames.frames import InterimTranscriptionFrame, TextFrame, TranscriptionFrame
from pipecat.tests.utils import run_test

from relayfix_voice.pipeline.reply_language import Lang, classify
from relayfix_voice.pipeline.script_fold import GujaratiToDevanagari, fold_gujarati, has_gujarati

# Transcripts from the live call on 2026-12-13 (synthetic test speech by the developer).
LIVE = [
    ("મેરા order. 1004.", "मेरा order. 1004."),
    ("કબ આયેગા?", "कब आयेगा?"),
    ("મુજે કિસૈ ઇન્સાન સે બાત કરની હૈ.", "मुजे किसै इन्सान से बात करनी है."),
    ("order 5555 કા? ક્યા status છે ભાઈ?", "order 5555 का? क्या status छे भाई?"),
]


@pytest.mark.parametrize(("gujarati", "devanagari"), LIVE)
def test_fold_restores_hindi_spelling(gujarati: str, devanagari: str) -> None:
    assert fold_gujarati(gujarati) == devanagari
    assert not has_gujarati(fold_gujarati(gujarati))


def test_fold_leaves_english_hindi_and_digits_alone() -> None:
    for text in ("Where is my order 1001?", "मेरा ऑर्डर कब आएगा?", "Order 1002 cancel karo"):
        assert fold_gujarati(text) == text


def test_folded_text_gets_a_hindi_reply_language() -> None:
    # Before folding, the classifier saw no Devanagari and chose English for Hindi speech.
    assert classify("કબ આયેગા?") != Lang.HINDI
    assert classify(fold_gujarati("કબ આયેગા?")) == Lang.HINDI


async def test_processor_rewrites_transcripts_and_counts_finals() -> None:
    folds: list[int] = []
    processor = GujaratiToDevanagari(on_fold=lambda: folds.append(1))
    frames = [
        InterimTranscriptionFrame(text="કબ", user_id="u", timestamp="t"),
        TranscriptionFrame(text="કબ આયેગા?", user_id="u", timestamp="t"),
        TranscriptionFrame(text="Thank you.", user_id="u", timestamp="t"),
        TextFrame(text="કબ"),  # not a transcript: untouched
    ]
    (down, _up) = await run_test(
        processor,
        frames_to_send=frames,
        expected_down_frames=[
            InterimTranscriptionFrame,
            TranscriptionFrame,
            TranscriptionFrame,
            TextFrame,
        ],
    )
    assert [f.text for f in down] == ["कब", "कब आयेगा?", "Thank you.", "કબ"]
    assert folds == [1]
