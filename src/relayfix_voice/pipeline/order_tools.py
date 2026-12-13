"""Expose the read-only ``OrderTools`` to the LLM as Pipecat function schemas.

Each schema carries its handler, so the LLM service registers it for the context that
advertises it. The handler only dispatches to deterministic code and returns its result.
"""

from __future__ import annotations

from typing import Any

from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.services.llm_service import FunctionCallParams

from relayfix_voice.pipeline.tool_gate import release
from relayfix_voice.tools.service import EventCallback, OrderTools

_ORDER_ID = {
    "type": "string",
    "description": "The order number the customer said, digits only, e.g. 1001.",
}
_PHONE = {
    "type": "string",
    "description": "Last four digits of the phone number on the order, if the customer gave "
    "them. Leave out if not given yet.",
}
_ORDER_ARGS = {"order_id": _ORDER_ID, "phone_last4": _PHONE}

DESCRIPTIONS: dict[str, tuple[str, dict[str, Any], list[str]]] = {
    "lookup_order": (
        "Get an order's status, items, dates and courier.",
        _ORDER_ARGS,
        ["order_id"],
    ),
    "get_eta": ("Get when an order will be (or was) delivered.", _ORDER_ARGS, ["order_id"]),
    "check_cancellation_eligibility": (
        "Check whether an order can still be cancelled. It does not cancel anything.",
        _ORDER_ARGS,
        ["order_id"],
    ),
    "request_escalation": (
        "The customer wants a human agent.",
        {"reason": {"type": "string", "description": "Short reason, in English."}},
        ["reason"],
    ),
}


def build_tools_schema(tools: OrderTools, on_event: EventCallback | None = None) -> ToolsSchema:
    count = on_event or (lambda _name: None)

    def handler_for(name: str):
        async def handler(params: FunctionCallParams) -> None:
            count("tool_calls")
            try:
                result = tools.call(name, dict(params.arguments or {}))
            except Exception as exc:  # a tool bug must not end the call
                logger.warning(f"tool {name} failed: {type(exc).__name__}")
                count("tool_errors")
                result = {"result": "tool_error"}
            context = getattr(params, "context", None)
            if context is not None:
                release(context)  # the reply after a tool result is free text
            await params.result_callback(result)

        return handler

    return ToolsSchema(
        standard_tools=[
            FunctionSchema(
                name=name,
                description=desc,
                properties=props,
                required=required,
                handler=handler_for(name),
            )
            for name, (desc, props, required) in DESCRIPTIONS.items()
        ]
    )
