"""M3 domain layer: read-only order tools, verification and deterministic policy (offline)."""

import inspect
import json
from datetime import date
from pathlib import Path

import pytest

from relayfix_voice.config import ConfigError, ToolsConfig
from relayfix_voice.tools import build_order_backend
from relayfix_voice.tools.base import OrderBackend
from relayfix_voice.tools.mock_orders import MockOrderBackend
from relayfix_voice.tools.policy import cancellation_eligibility
from relayfix_voice.tools.service import TOOL_NAMES, OrderTools, describe_day
from relayfix_voice.tools.verification import CallerVerifier, digits_only

TODAY = date(2026, 12, 13)


@pytest.fixture
def backend(project_root: Path) -> MockOrderBackend:
    return MockOrderBackend(project_root / "data/orders.json", today=lambda: TODAY)


@pytest.fixture
def events() -> list[str]:
    return []


@pytest.fixture
def tools(backend, events) -> OrderTools:
    return OrderTools(backend, CallerVerifier(3), today=lambda: TODAY, on_event=events.append)


# ------------------------------------------------------------------ data + backend


def test_synthetic_data_loads_and_has_unique_ids(project_root: Path) -> None:
    raw = json.loads((project_root / "data/orders.json").read_text(encoding="utf-8"))["orders"]
    assert len({o["order_id"] for o in raw}) == len(raw) >= 10


def test_dates_are_relative_to_today(backend) -> None:
    order = backend.get_order("1001")
    assert order is not None
    assert order.placed_on == date(2026, 12, 10) and order.eta == date(2026, 12, 15)


def test_unknown_order_is_none(backend) -> None:
    assert backend.get_order("4040") is None


def test_backend_is_chosen_by_config(project_root: Path) -> None:
    cfg = ToolsConfig(backend="mock", data_path=project_root / "data/orders.json")
    assert build_order_backend(cfg).get_order("1002") is not None
    with pytest.raises(ConfigError, match="No order backend"):
        build_order_backend(ToolsConfig(backend="oms"))


# ------------------------------------------------------------------ read-only guarantee

_WRITE_WORDS = ("cancel_order", "refund", "pay", "update", "delete", "create", "set_", "write")


def test_backend_interface_has_only_reads() -> None:
    methods = [n for n, _ in inspect.getmembers(OrderBackend) if not n.startswith("_")]
    assert methods == ["get_order"]


def test_no_tool_can_write() -> None:
    for name in TOOL_NAMES:
        assert not any(w in name for w in _WRITE_WORDS), name
    assert set(TOOL_NAMES) == {
        "lookup_order",
        "get_eta",
        "check_cancellation_eligibility",
        "request_escalation",
    }


def test_checking_eligibility_does_not_change_the_order(tools, backend) -> None:
    before = backend.get_order("1002")
    tools.check_cancellation_eligibility("1002", "7310")
    assert backend.get_order("1002") == before


# ------------------------------------------------------------------ verification


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("ORD-1001", "1001"),
        ("१००१", "1001"),
        ("four eight two one", "4821"),
        ("चार आठ दो एक", "4821"),
        (" 48 21 ", "4821"),
        (1001, "1001"),
        (None, ""),
        ("", ""),
    ],
)
def test_digits_only(given, expected) -> None:
    assert digits_only(given) == expected


def test_no_order_data_without_phone_digits(tools, events) -> None:
    result = tools.lookup_order("1001")
    assert result == {"result": "phone_digits_needed", "order_id": "1001"}
    assert "items" not in result and "status" not in result


def test_wrong_digits_return_no_data_and_lock_after_three(tools, events) -> None:
    assert tools.lookup_order("1001", "0000")["result"] == "wrong_phone_digits"
    assert tools.get_eta("1001", "1111")["result"] == "wrong_phone_digits"
    third = tools.lookup_order("1001", "2222")
    assert third == {"result": "too_many_attempts", "order_id": "1001", "next_step": "offer_human"}
    # Even the right digits are refused once locked.
    assert tools.lookup_order("1001", "4821")["result"] == "too_many_attempts"
    assert events.count("tool_verification_wrong_phone_digits") == 2


def test_verified_order_needs_digits_only_once(tools) -> None:
    assert tools.lookup_order("1001", "4821")["result"] == "ok"
    assert tools.get_eta("1001")["result"] == "ok"
    # Verifying one order does not unlock another order with the same phone.
    assert tools.lookup_order("1011")["result"] == "phone_digits_needed"


def test_full_phone_number_is_accepted_by_its_last_four(tools) -> None:
    assert tools.lookup_order("1001", "+91 98765 44821")["result"] == "ok"


def test_unknown_order(tools, events) -> None:
    assert tools.lookup_order("4040", "1234") == {"result": "order_not_found", "order_id": "4040"}
    assert tools.lookup_order("", "1234") == {"result": "order_number_needed"}
    assert events == ["tool_order_not_found"]


def test_results_never_contain_the_phone_digits(tools) -> None:
    for name in ("lookup_order", "get_eta", "check_cancellation_eligibility"):
        result = getattr(tools, name)("1001", "4821")
        assert "4821" not in json.dumps(result), name


# ------------------------------------------------------------------ results


def test_lookup_dispatched_order(tools) -> None:
    result = tools.lookup_order("1001", "4821")
    assert result["status"] == "dispatched"
    assert result["items"] == ["Bluetooth earphones"]
    assert result["expected_delivery"] == {
        "date": "2026-12-15",
        "weekday": "Tuesday",
        "when": "in 2 days",
    }
    assert result["courier"] == "BlueDart"


def test_eta_by_status(tools) -> None:
    assert tools.get_eta("1003", "5566")["expected_delivery"]["when"] == "today"
    delivered = tools.get_eta("1004", "9012")
    assert delivered["delivered"]["when"] == "6 days ago"
    assert "expected_delivery" not in delivered
    cancelled = tools.get_eta("1006", "6677")
    assert cancelled["status"] == "cancelled" and "expected_delivery" not in cancelled
    delayed = tools.get_eta("1007", "1209")
    assert delayed["delay_reason"] == "weather"


@pytest.mark.parametrize(
    ("order_id", "phone", "cancellable", "reason"),
    [
        ("1002", "7310", True, "not_yet_dispatched"),  # placed
        ("1005", "3344", True, "not_yet_dispatched"),  # packed
        ("1001", "4821", False, "already_dispatched"),
        ("1003", "5566", False, "already_dispatched"),  # out for delivery
        ("1007", "1209", False, "already_dispatched"),  # delayed in transit
        ("1004", "9012", False, "already_delivered"),
        ("1008", "8080", False, "already_delivered"),  # returned
        ("1006", "6677", False, "already_cancelled"),
    ],
)
def test_cancellation_eligibility_is_deterministic(
    tools, order_id, phone, cancellable, reason
) -> None:
    result = tools.check_cancellation_eligibility(order_id, phone)
    assert (result["cancellable"], result["reason"]) == (cancellable, reason)
    assert result["how_to_cancel"] == ("in_app_or_website" if cancellable else None)


def test_policy_covers_every_status(backend) -> None:
    from relayfix_voice.tools.models import OrderStatus

    order = backend.get_order("1002")
    for status in OrderStatus:
        cancellation_eligibility(order.__class__(**{**_fields(order), "status": status}))


def _fields(order) -> dict:
    return {f: getattr(order, f) for f in order.__dataclass_fields__}


def test_escalation_is_honest_about_no_human_queue(tools, events) -> None:
    assert tools.request_escalation("wants a human") == {
        "result": "human_handoff_unavailable",
        "next_step": "support_in_app_or_email",
    }
    assert events == ["tool_escalation_requested"]


def test_dispatch_rejects_unknown_tools_and_bad_arguments(tools) -> None:
    assert tools.call("cancel_order", {"order_id": "1002"}) == {"result": "unknown_tool"}
    assert tools.call("lookup_order", {"orderId": "1002"}) == {"result": "bad_arguments"}
    assert tools.call("lookup_order", {"order_id": "1002", "phone_last4": "7310"})["result"] == "ok"


def test_describe_day_labels() -> None:
    assert describe_day(date(2026, 12, 14), TODAY)["when"] == "tomorrow"
    assert describe_day(date(2026, 12, 12), TODAY)["when"] == "yesterday"
    assert describe_day(date(2026, 12, 20), TODAY)["when"] == "in 7 days"


def test_digits_proven_for_another_order_are_not_an_attempt(tools, events) -> None:
    """Live 2026-12-13: the LLM passed order 1001's digits for order 1002."""
    assert tools.lookup_order("1001", "4821")["result"] == "ok"
    assert tools.check_cancellation_eligibility("1002", "4821") == {
        "result": "phone_digits_needed",
        "order_id": "1002",
    }
    assert "tool_verification_wrong_phone_digits" not in events
    assert tools.check_cancellation_eligibility("1002", "7310")["result"] == "ok"
    # 1011 shares 1001's phone: the same digits verify it.
    assert tools.lookup_order("1011", "4821")["result"] == "ok"
