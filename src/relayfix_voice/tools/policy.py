"""Deterministic order policy. The LLM reports these outcomes; it never decides them."""

from __future__ import annotations

from dataclasses import dataclass

from relayfix_voice.tools.models import Order, OrderStatus

CANCELLABLE = frozenset({OrderStatus.PLACED, OrderStatus.PACKED})


@dataclass(frozen=True, slots=True)
class Eligibility:
    eligible: bool
    reason: str  # a code, explained to the customer by the LLM


def cancellation_eligibility(order: Order) -> Eligibility:
    if order.status in CANCELLABLE:
        return Eligibility(True, "not_yet_dispatched")
    if order.status is OrderStatus.CANCELLED:
        return Eligibility(False, "already_cancelled")
    if order.status in {OrderStatus.DELIVERED, OrderStatus.RETURNED}:
        return Eligibility(False, "already_delivered")
    return Eligibility(False, "already_dispatched")
