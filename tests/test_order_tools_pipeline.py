"""M3 Pipecat wiring: function schemas, handlers and the OpenAI-format tools Sarvam receives."""

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from pipecat.adapters.llm.services.open_ai_adapter import OpenAILLMAdapter

from relayfix_voice.pipeline.order_tools import build_tools_schema
from relayfix_voice.tools.mock_orders import MockOrderBackend
from relayfix_voice.tools.service import TOOL_NAMES, OrderTools
from relayfix_voice.tools.verification import CallerVerifier

TODAY = date(2026, 12, 13)


@pytest.fixture
def events() -> list[str]:
    return []


@pytest.fixture
def schema(project_root: Path, events):
    backend = MockOrderBackend(project_root / "data/orders.json", today=lambda: TODAY)
    tools = OrderTools(backend, CallerVerifier(3), today=lambda: TODAY, on_event=events.append)
    return build_tools_schema(tools, events.append)


def _by_name(schema):
    return {f.name: f for f in schema.standard_tools}


async def _call(schema, name: str, arguments: dict) -> dict:
    results: list[dict] = []

    async def result_callback(result, **_kwargs) -> None:
        results.append(result)

    params = SimpleNamespace(
        function_name=name, arguments=arguments, result_callback=result_callback
    )
    await _by_name(schema)[name].handler(params)
    (result,) = results
    return result


def test_every_tool_is_advertised_with_a_handler(schema) -> None:
    assert set(_by_name(schema)) == set(TOOL_NAMES)
    assert all(f.handler is not None for f in schema.standard_tools)


def test_openai_tools_format_sent_to_sarvam(schema) -> None:
    tools = OpenAILLMAdapter().to_provider_tools_format(schema)
    lookup = next(t for t in tools if t["function"]["name"] == "lookup_order")
    assert lookup["type"] == "function"
    params = lookup["function"]["parameters"]
    assert params["required"] == ["order_id"]
    assert set(params["properties"]) == {"order_id", "phone_last4"}


async def test_handler_returns_the_tool_result_and_counts_the_call(schema, events) -> None:
    result = await _call(schema, "get_eta", {"order_id": "1001", "phone_last4": "4821"})
    assert result["expected_delivery"]["when"] == "in 2 days"
    assert events == ["tool_calls"]


async def test_handler_refuses_data_before_verification(schema, events) -> None:
    assert await _call(schema, "lookup_order", {"order_id": "1001"}) == {
        "result": "phone_digits_needed",
        "order_id": "1001",
    }
    assert events == ["tool_calls", "tool_verification_phone_digits_needed"]


async def test_handler_survives_bad_arguments_from_the_llm(schema) -> None:
    assert await _call(schema, "lookup_order", {"order": "1001"}) == {"result": "bad_arguments"}


async def test_tool_bug_becomes_an_error_result_not_a_crash(project_root: Path, events) -> None:
    class Broken:
        def get_order(self, order_id):
            raise RuntimeError("backend down")

    tools = OrderTools(Broken(), CallerVerifier(3), on_event=events.append)
    schema = build_tools_schema(tools, events.append)
    assert await _call(schema, "lookup_order", {"order_id": "1001"}) == {"result": "tool_error"}
    assert events == ["tool_calls", "tool_errors"]


# ------------------------------------------------------------------ tool gate (code decides)

from pipecat.frames.frames import LLMContextFrame  # noqa: E402
from pipecat.processors.aggregators.llm_context import LLMContext  # noqa: E402
from pipecat.tests.utils import run_test  # noqa: E402

from relayfix_voice.pipeline.tool_gate import (  # noqa: E402
    OrderNumberToolGate,
    mentions_number,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("There is no order 1001.", True),  # the live mis-hearing
        ("It's 4821.", True),
        ("Order १००४ कब आएगा?", True),
        ("48 21", True),
        ("Thank you.", False),
        ("Order kab aayega?", False),
        ("I ordered 2 phones", False),
    ],
)
def test_mentions_number(text: str, expected: bool) -> None:
    assert mentions_number(text) is expected


async def _gate(user_text: str) -> tuple[LLMContext, list[int]]:
    marks: list[int] = []
    context = LLMContext(messages=[{"role": "user", "content": user_text}])
    await run_test(
        OrderNumberToolGate(on_required=lambda: marks.append(1)),
        frames_to_send=[LLMContextFrame(context=context)],
        expected_down_frames=[LLMContextFrame],
    )
    return context, marks


async def test_gate_requires_a_tool_when_an_order_number_is_mentioned() -> None:
    context, marks = await _gate("There is no order 1001.\n\n[Language: Reply in English only.]")
    assert context.tool_choice == "required"
    assert marks == [1]


async def test_gate_leaves_other_turns_free() -> None:
    context, marks = await _gate("Thank you.\n\n[Language: Reply in English only.]")
    assert context.tool_choice == "auto"
    assert marks == []


async def test_tool_result_releases_the_gate(schema) -> None:
    context = LLMContext(messages=[{"role": "user", "content": "order 1001"}])
    context.set_tool_choice("required")
    results: list[dict] = []

    async def result_callback(result, **_kwargs) -> None:
        assert context.tool_choice == "auto"  # released before the LLM reruns
        results.append(result)

    params = SimpleNamespace(
        function_name="lookup_order",
        arguments={"order_id": "1001"},
        result_callback=result_callback,
        context=context,
    )
    await _by_name(schema)["lookup_order"].handler(params)
    assert results and context.tool_choice == "auto"
