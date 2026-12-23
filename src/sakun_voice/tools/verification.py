"""Caller verification: no order data is returned before the caller proves the order is theirs.

The caller gives the order number and the last 4 digits of the phone number on the order.
Deterministic code checks them; after ``max_failures`` wrong attempts in a session, every
further check fails and the customer is offered a human.
"""

from __future__ import annotations

import re
from enum import StrEnum

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_WORD_DIGITS = {
    # English and Hindi words an LLM may pass through from speech.
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "शून्य": "0", "एक": "1", "दो": "2", "तीन": "3", "चार": "4",
    "पांच": "5", "पाँच": "5", "छह": "6", "छः": "6", "सात": "7", "आठ": "8", "नौ": "9",
}  # fmt: skip


def digits_only(value: str | int | None) -> str:
    """'ORD-1001' -> '1001', '१००१' -> '1001', 'four eight two one' -> '4821'."""
    if value is None:
        return ""
    text = str(value).translate(_DEVANAGARI_DIGITS).lower()
    # Split on spaces and punctuation, not \W: Devanagari vowel signs are not \w.
    words = [w for w in re.split(r"[\s,.\-+/()]+", text) if w]
    if words and all(w.isdigit() or w in _WORD_DIGITS for w in words):
        return "".join(w if w.isdigit() else _WORD_DIGITS[w] for w in words)
    return re.sub(r"\D", "", text)


class Check(StrEnum):
    VERIFIED = "verified"
    WRONG = "wrong_phone_digits"
    MISSING = "phone_digits_needed"
    LOCKED = "too_many_attempts"


class CallerVerifier:
    """Per-session state: which orders this caller has proven, and failed attempts."""

    def __init__(self, max_failures: int = 3) -> None:
        self._max_failures = max_failures
        self.failures = 0
        self._verified: set[str] = set()
        self._proven_digits: set[str] = set()  # last-4s already proven on this call

    @property
    def locked(self) -> bool:
        return self.failures >= self._max_failures

    def check(self, order_id: str, expected_last4: str, given: str | None) -> Check:
        if self.locked:
            return Check.LOCKED
        if order_id in self._verified:
            return Check.VERIFIED
        digits = digits_only(given)
        if not digits:
            return Check.MISSING
        if digits[-4:] == expected_last4 and len(digits) >= 4:
            self._verified.add(order_id)
            self._proven_digits.add(expected_last4)
            return Check.VERIFIED
        if digits[-4:] in self._proven_digits:
            # The LLM reused digits the caller gave for another order (live 2026-12-13).
            # The caller did not say them for this order: ask, do not count an attempt.
            return Check.MISSING
        self.failures += 1
        return Check.LOCKED if self.locked else Check.WRONG
