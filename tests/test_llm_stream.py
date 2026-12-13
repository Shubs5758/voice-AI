"""Sarvam streams two tool-call entries in one chunk with tool_choice=required (live
2026-12-13); Pipecat 1.18.0 reads only the first. The adapter splits them (offline)."""

import json

import pytest
from openai.types.chat import ChatCompletionChunk
from pipecat.frames.frames import LLMContextFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.openai.base_llm import BaseOpenAILLMService
from pipecat.tests.utils import run_test

from relayfix_voice.adapters.llm import RelayFixSarvamLLMService, split_tool_call_deltas
from relayfix_voice.pipeline.order_tools import build_tools_schema


def _chunk(tool_calls=None, finish=None, content=None) -> ChatCompletionChunk:
    return ChatCompletionChunk.model_validate(
        {
            "id": "c",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "sarvam-105b",
            "choices": [
                {
                    "index": 0,
                    "delta": {"tool_calls": tool_calls, "content": content},
                    "finish_reason": finish,
                }
            ],
        }
    )


def _tc(index, args, name=None, id=None) -> dict:
    fn = {"arguments": args}
    if name:
        fn["name"] = name
    return {"index": index, "id": id, "type": "function" if id else None, "function": fn}


# The exact shape logged live with tool_choice=required.
REQUIRED_STREAM = [
    _chunk([_tc(0, "", "lookup_order", "call-1"), _tc(0, '{"order_id":"')], content=""),
    _chunk([_tc(0, '1001"')], content=""),
    _chunk([_tc(0, "}")], content=""),
    _chunk([], finish="tool_calls"),
]


def test_same_index_entries_are_merged() -> None:
    (merged,) = split_tool_call_deltas(REQUIRED_STREAM[0])
    (call,) = merged.choices[0].delta.tool_calls
    assert (call.id, call.function.name, call.function.arguments) == (
        "call-1",
        "lookup_order",
        '{"order_id":"',
    )


def test_parallel_calls_become_separate_chunks() -> None:
    chunk = _chunk([_tc(0, "{}", "get_eta", "a"), _tc(1, "{}", "lookup_order", "b")])
    pieces = split_tool_call_deltas(chunk)
    assert [p.choices[0].delta.tool_calls[0].function.name for p in pieces] == [
        "get_eta",
        "lookup_order",
    ]


def test_ordinary_chunks_pass_through_unchanged() -> None:
    text = _chunk(content="Hello")
    assert split_tool_call_deltas(text) == [text]
    single = REQUIRED_STREAM[1]
    assert split_tool_call_deltas(single) == [single]


class _FakeStream:
    def __init__(self, chunks) -> None:
        self._chunks = list(chunks)
        self.closed = False

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for chunk in self._chunks:
            yield chunk

    async def close(self) -> None:
        self.closed = True


async def test_pipecat_now_parses_the_live_required_stream(monkeypatch) -> None:
    calls: list[dict] = []
    fake = _FakeStream(REQUIRED_STREAM)

    async def fake_get(self, context):
        return fake

    monkeypatch.setattr(BaseOpenAILLMService, "get_chat_completions", fake_get)

    class Recorder:
        def call(self, name, arguments):
            calls.append({"name": name, **arguments})
            return {"result": "ok"}

    llm = RelayFixSarvamLLMService(
        api_key="test-key-not-real",
        settings=RelayFixSarvamLLMService.Settings(model="sarvam-105b"),
    )
    context = LLMContext(
        messages=[{"role": "user", "content": "Where is my order 1001?"}],
        tools=build_tools_schema(Recorder()),
    )
    context.set_tool_choice("required")
    await run_test(llm, frames_to_send=[LLMContextFrame(context=context)])
    assert calls == [{"name": "lookup_order", "order_id": "1001"}]
    assert fake.closed


@pytest.mark.parametrize("bad", ['":"1001"}'])
def test_the_old_failure_string_is_not_json(bad: str) -> None:
    with pytest.raises(json.JSONDecodeError):
        json.loads(bad)


# ------------------------------------------------------------------ "[[" under required

LOOP_STREAM = [_chunk(content="[["), _chunk(content=" [["), _chunk([], finish="length")]


async def test_text_under_required_is_retried_with_auto(monkeypatch) -> None:
    calls: list[dict] = []
    events: list[str] = []
    streams = [_FakeStream(LOOP_STREAM), _FakeStream(REQUIRED_STREAM)]
    seen_choices: list = []

    async def fake_get(self, context):
        seen_choices.append(context.tool_choice)
        return streams.pop(0)

    monkeypatch.setattr(BaseOpenAILLMService, "get_chat_completions", fake_get)

    class Recorder:
        def call(self, name, arguments):
            calls.append({"name": name, **arguments})
            return {"result": "ok"}

    llm = RelayFixSarvamLLMService(
        api_key="test-key-not-real",
        settings=RelayFixSarvamLLMService.Settings(model="sarvam-105b"),
        on_event=events.append,
    )
    context = LLMContext(
        messages=[{"role": "user", "content": "Order 5555 ka kya status hai?"}],
        tools=build_tools_schema(Recorder()),
    )
    context.set_tool_choice("required")
    down, _ = await run_test(llm, frames_to_send=[LLMContextFrame(context=context)])
    assert seen_choices == ["required", "auto"]
    assert events == ["llm_required_call_retried"]
    assert calls == [{"name": "lookup_order", "order_id": "1001"}]
    from pipecat.frames.frames import LLMTextFrame

    assert not [f for f in down if isinstance(f, LLMTextFrame)]  # "[[" never reached TTS


async def test_tool_call_first_under_required_is_not_retried(monkeypatch) -> None:
    fake = _FakeStream(REQUIRED_STREAM)
    gets: list[int] = []

    async def fake_get(self, context):
        gets.append(1)
        return fake

    monkeypatch.setattr(BaseOpenAILLMService, "get_chat_completions", fake_get)
    llm = RelayFixSarvamLLMService(
        api_key="test-key-not-real",
        settings=RelayFixSarvamLLMService.Settings(model="sarvam-105b"),
    )

    class Recorder:
        def call(self, name, arguments):
            return {"result": "ok"}

    context = LLMContext(
        messages=[{"role": "user", "content": "order 1001"}],
        tools=build_tools_schema(Recorder()),
    )
    context.set_tool_choice("required")
    await run_test(llm, frames_to_send=[LLMContextFrame(context=context)])
    assert gets == [1]
