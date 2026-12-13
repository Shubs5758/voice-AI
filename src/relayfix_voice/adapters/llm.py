"""LLM adapters."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

from loguru import logger
from openai.types.chat import ChatCompletionChunk
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.llm_service import LLMService
from pipecat.services.sarvam.llm import SarvamLLMService

from relayfix_voice.config import LLMConfig, Secrets


def split_tool_call_deltas(chunk: ChatCompletionChunk) -> list[ChatCompletionChunk]:
    """Give each chunk at most one tool-call delta, as Pipecat 1.18.0 expects.

    Pipecat reads only ``delta.tool_calls[0]``. With ``tool_choice: "required"`` Sarvam puts
    the call's name and the first piece of its arguments in one chunk as two entries with the
    same index (verified live 2026-12-13), so Pipecat dropped '{"order_id":"' and the call
    failed to parse. Entries with the same index are merged; different indices (parallel
    calls) become consecutive chunks.
    """
    if not chunk.choices or not chunk.choices[0].delta.tool_calls:
        return [chunk]
    calls = chunk.choices[0].delta.tool_calls
    if len(calls) == 1:
        return [chunk]
    merged: dict[int, object] = {}
    for call in calls:
        first = merged.get(call.index)
        if first is None:
            merged[call.index] = call.model_copy(deep=True)
            continue
        first.id = first.id or call.id
        if call.function is not None:
            if first.function is None:
                first.function = call.function.model_copy(deep=True)
            else:
                first.function.name = (first.function.name or "") + (
                    call.function.name or ""
                ) or None
                first.function.arguments = (first.function.arguments or "") + (
                    call.function.arguments or ""
                )
    out = []
    for call in merged.values():
        piece = chunk.model_copy(deep=True)
        piece.choices[0].delta.tool_calls = [call]
        out.append(piece)
    return out


class _ToolDeltaStream:
    """Wraps the provider stream; keeps close()/aclose() working for Pipecat's cleanup."""

    def __init__(self, stream, head: list[ChatCompletionChunk] | None = None, rest=None) -> None:
        self._stream = stream
        self._head = head or []  # chunks already read while peeking
        self._rest = rest  # the provider iterator the head was read from

    def __aiter__(self) -> AsyncIterator[ChatCompletionChunk]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[ChatCompletionChunk]:
        source = self._rest if self._rest is not None else self._stream.__aiter__()
        for chunk in self._head:
            for piece in split_tool_call_deltas(chunk):
                yield piece
        async for chunk in source:
            for piece in split_tool_call_deltas(chunk):
                yield piece

    async def close(self) -> None:
        await _close(self._stream)


def _starts_with_text(chunk: ChatCompletionChunk) -> bool | None:
    """True: text first. False: a tool call first. None: nothing decisive yet."""
    if not chunk.choices:
        return None
    delta = chunk.choices[0].delta
    if delta.tool_calls:
        return False
    if delta.content:
        return True
    return None


class RelayFixSarvamLLMService(SarvamLLMService):
    """Sarvam LLM with two stream fixes for Pipecat 1.18.0 (both seen live 2026-12-13).

    1. Tool-call deltas are split so Pipecat sees one per chunk (``split_tool_call_deltas``).
    2. ``tool_choice: "required"`` sometimes produced text instead of a call ("[[ [[ ..." to
       max_tokens, 2 of 10 forced turns). Text first under "required" breaks the contract,
       so that stream is dropped and the request is sent once more with "auto".
    """

    def __init__(self, *args, on_event: Callable[[str], None] | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._on_event = on_event or (lambda _name: None)

    async def get_chat_completions(self, context: LLMContext):  # type: ignore[override]
        stream = await super().get_chat_completions(context)
        if context.tool_choice != "required":
            return _ToolDeltaStream(stream)
        rest = stream.__aiter__()
        head: list[ChatCompletionChunk] = []
        async for chunk in rest:
            head.append(chunk)
            verdict = _starts_with_text(chunk)
            if verdict is False:
                return _ToolDeltaStream(stream, head, rest)
            if verdict is True:
                break
        else:  # stream ended without text or a call: let Pipecat see it as it was
            return _ToolDeltaStream(stream, head, rest)
        logger.warning(f"{self}: text instead of a required tool call; retrying with auto")
        self._on_event("llm_required_call_retried")
        await _close(stream)
        context.set_tool_choice("auto")
        return _ToolDeltaStream(await super().get_chat_completions(context))


async def _close(stream) -> None:
    close = getattr(stream, "close", None) or getattr(stream, "aclose", None)
    if close is not None:
        await close()


def build_sarvam_llm(
    cfg: LLMConfig, secrets: Secrets, on_event: Callable[[str], None] | None = None
) -> LLMService:
    settings: dict[str, Any] = {
        "model": cfg.model,
        "system_instruction": cfg.load_system_prompt(),
        "max_tokens": cfg.max_tokens,
    }
    if cfg.temperature is not None:
        settings["temperature"] = cfg.temperature
    if cfg.reasoning_effort is not None:
        settings["reasoning_effort"] = cfg.reasoning_effort
    return RelayFixSarvamLLMService(
        api_key=secrets.require_sarvam_api_key().get_secret_value(),
        settings=SarvamLLMService.Settings(**settings),
        on_event=on_event,
    )
