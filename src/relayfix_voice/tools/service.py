"""The read-only order tools the LLM may call, as plain functions returning JSON-able dicts.

Every order tool checks the caller first (``CallerVerifier``) and returns no order data
until the order is verified. Outcomes (eligibility, escalation) come from ``policy``; the
LLM only phrases them. Results carry codes, not prose, so the LLM replies in the caller's
language. Nothing here changes an order.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from relayfix_voice.tools.base import OrderBackend
from relayfix_voice.tools.models import Order, OrderStatus
from relayfix_voice.tools.policy import cancellation_eligibility
from relayfix_voice.tools.verification import CallerVerifier, Check, digits_only

ORDER_TOOLS = ("lookup_order", "get_eta", "check_cancellation_eligibility")
TOOL_NAMES = (*ORDER_TOOLS, "request_escalation")

EventCallback = Callable[[str], None]

# Every event this module reports; sessions seed them as known zeros.
TOOL_EVENTS = (
    "tool_calls",
    "tool_order_not_found",
    "tool_verification_phone_digits_needed",
    "tool_verification_wrong_phone_digits",
    "tool_verification_too_many_attempts",
    "tool_verification_locked",
    "tool_cancellation_checked",
    "tool_escalation_requested",
    "tool_errors",
)


def describe_day(day: date, today: date) -> dict[str, str]:
    """ISO date plus a spoken-style label, e.g. {"date": "2026-12-15", "when": "in 2 days"}."""
    delta = (day - today).days
    when = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(delta)
    if when is None:
        when = f"in {delta} days" if delta > 0 else f"{-delta} days ago"
    return {"date": day.isoformat(), "weekday": day.strftime("%A"), "when": when}


class OrderTools:
    def __init__(
        self,
        backend: OrderBackend,
        verifier: CallerVerifier,
        today: Callable[[], date] = date.today,
        on_event: EventCallback | None = None,
    ) -> None:
        self._backend = backend
        self._verifier = verifier
        self._today = today
        self._on_event = on_event or (lambda _name: None)

    # ------------------------------------------------------------------ gate
    def _verified_order(
        self, order_id: Any, phone_last4: Any
    ) -> tuple[Order | None, dict[str, Any] | None]:
        """Return (order, None) when the caller may see it, else (None, result to return)."""
        oid = digits_only(order_id)
        if not oid:
            return None, {"result": "order_number_needed"}
        if self._verifier.locked:
            self._on_event("tool_verification_locked")
            return None, {"result": Check.LOCKED.value, "next_step": "offer_human"}
        order = self._backend.get_order(oid)
        if order is None:
            self._on_event("tool_order_not_found")
            return None, {"result": "order_not_found", "order_id": oid}
        check = self._verifier.check(oid, order.phone_last4, phone_last4)
        if check is Check.VERIFIED:
            return order, None
        self._on_event(f"tool_verification_{check.value}")
        result: dict[str, Any] = {"result": check.value, "order_id": oid}
        if check is Check.LOCKED:
            result["next_step"] = "offer_human"
        return None, result

    # ------------------------------------------------------------------ tools
    def lookup_order(self, order_id: Any, phone_last4: Any = None) -> dict[str, Any]:
        order, refusal = self._verified_order(order_id, phone_last4)
        if refusal is not None:
            return refusal
        assert order is not None
        today = self._today()
        result: dict[str, Any] = {
            "result": "ok",
            "order_id": order.order_id,
            "status": order.status.value,
            "items": list(order.items),
            "placed": describe_day(order.placed_on, today),
        }
        for key, day in (
            ("dispatched", order.dispatched_on),
            ("expected_delivery", order.eta if order.status not in _DONE else None),
            ("delivered", order.delivered_on),
            ("cancelled", order.cancelled_on),
            ("returned", order.returned_on),
        ):
            if day is not None:
                result[key] = describe_day(day, today)
        if order.courier:
            result["courier"] = order.courier
        if order.delay_reason:
            result["delay_reason"] = order.delay_reason
        return result

    def get_eta(self, order_id: Any, phone_last4: Any = None) -> dict[str, Any]:
        order, refusal = self._verified_order(order_id, phone_last4)
        if refusal is not None:
            return refusal
        assert order is not None
        today = self._today()
        result: dict[str, Any] = {
            "result": "ok",
            "order_id": order.order_id,
            "status": order.status.value,
        }
        if order.status is OrderStatus.DELIVERED and order.delivered_on:
            result["delivered"] = describe_day(order.delivered_on, today)
        elif order.status in _DONE:
            pass  # cancelled / returned: no delivery expected
        elif order.eta is not None:
            result["expected_delivery"] = describe_day(order.eta, today)
            if order.delay_reason:
                result["delay_reason"] = order.delay_reason
        else:
            result["expected_delivery"] = "unknown"
        return result

    def check_cancellation_eligibility(
        self, order_id: Any, phone_last4: Any = None
    ) -> dict[str, Any]:
        order, refusal = self._verified_order(order_id, phone_last4)
        if refusal is not None:
            return refusal
        assert order is not None
        decision = cancellation_eligibility(order)
        self._on_event("tool_cancellation_checked")
        return {
            "result": "ok",
            "order_id": order.order_id,
            "status": order.status.value,
            "cancellable": decision.eligible,
            "reason": decision.reason,
            # This assistant is read-only: it never cancels. Say how the customer can.
            "how_to_cancel": "in_app_or_website" if decision.eligible else None,
        }

    def request_escalation(self, reason: Any = None) -> dict[str, Any]:
        self._on_event("tool_escalation_requested")
        # No human queue in the prototype: be honest instead of promising a callback.
        return {"result": "human_handoff_unavailable", "next_step": "support_in_app_or_email"}

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch by tool name; unknown names and bad arguments return an error code."""
        if name not in TOOL_NAMES:
            return {"result": "unknown_tool"}
        try:
            return getattr(self, name)(**arguments)
        except TypeError:
            return {"result": "bad_arguments"}


_DONE = frozenset({OrderStatus.DELIVERED, OrderStatus.CANCELLED, OrderStatus.RETURNED})
