"""M3 text-level check (LIVE and PAID: ask before running) of the full tool loop.

Scripted synthetic dialogues go through the production prompt, language hint, tool schemas
and deterministic OrderTools, with the real LLM (no audio). Prints the synthetic dialogue so a
human can check every reply against the tool results. From the project root:

    uv run python scripts/live_order_dialogues.py
"""

from __future__ import annotations

import json
import sys
import time

from openai import OpenAI
from pipecat.adapters.llm.services.open_ai_adapter import OpenAILLMAdapter

from relayfix_voice.config import Secrets, load_app_config
from relayfix_voice.pipeline.order_tools import build_tools_schema
from relayfix_voice.pipeline.reply_language import HINTS, Lang, classify
from relayfix_voice.pipeline.tool_gate import mentions_number
from relayfix_voice.tools import build_order_backend
from relayfix_voice.tools.service import OrderTools
from relayfix_voice.tools.verification import CallerVerifier

DIALOGUES = {
    # Live 2026-12-13: STT turned "Where is my order 1001?" into this; the LLM said "not found"
    # without calling a tool.
    "misheard claim": ["There is no order 1001."],
    "folded gujarati": ["मेरा order. 1004.", "कब आयेगा?", "9012"],
    "en status": ["Where is my order 1001?", "It's 4821."],
    "hi cancel": ["क्या मेरा ऑर्डर 1002 कैंसल हो सकता है?", "सात तीन एक शून्य"],
    "hinglish wrong digits": ["Order 1004 kab aayega?", "1111", "Sorry, 9012."],
    "en unknown order": ["What's the status of order 5555? Last digits 1234."],
    "hinglish human": ["Mujhe kisi insaan se baat karni hai."],
    "en cancel dispatched": ["Can I cancel order 1001? My number ends in 4821."],
}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = load_app_config()
    key = Secrets().require_sarvam_api_key().get_secret_value()
    client = OpenAI(api_key=key, base_url="https://api.sarvam.ai/v2", timeout=30)
    system = cfg.llm.load_system_prompt()
    for title, turns in DIALOGUES.items():
        print(f"\n=== {title}")
        events: list[str] = []
        tools = OrderTools(
            build_order_backend(cfg.tools),
            CallerVerifier(cfg.tools.max_verification_failures),
            on_event=events.append,
        )
        schema = OpenAILLMAdapter().to_provider_tools_format(build_tools_schema(tools))
        messages: list[dict] = [{"role": "system", "content": system}]
        lang = Lang.HINDI
        for text in turns:
            lang = classify(text) or lang
            messages.append({"role": "user", "content": f"{text}\n\n[Language: {HINTS[lang]}]"})
            print(f"user : {text}")
            # As OrderNumberToolGate: a number in the turn requires a tool; a result releases it.
            choice = "required" if mentions_number(text) else "auto"
            for _hop in range(3):  # model -> tool -> model, bounded
                t0 = time.perf_counter()
                resp = client.chat.completions.create(
                    model=cfg.llm.model,
                    messages=messages,
                    tools=schema,
                    tool_choice=choice,
                    max_tokens=cfg.llm.max_tokens,
                    extra_body={"reasoning_effort": cfg.llm.reasoning_effort},
                )
                ms = int((time.perf_counter() - t0) * 1000)
                msg = resp.choices[0].message
                if not msg.tool_calls:
                    messages.append({"role": "assistant", "content": msg.content or ""})
                    print(f"bot  : {msg.content!r}  ({ms} ms)")
                    break
                messages.append(msg.model_dump(exclude_none=True))
                choice = "auto"
                for call in msg.tool_calls:
                    args = json.loads(call.function.arguments or "{}")
                    result = tools.call(call.function.name, args)
                    print(f"tool : {call.function.name}({args}) -> {result}  ({ms} ms)")
                    messages.append(
                        {"role": "tool", "tool_call_id": call.id, "content": json.dumps(result)}
                    )
        print(f"events: {events}")


if __name__ == "__main__":
    main()
