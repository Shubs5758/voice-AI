"""M3 step 1 (LIVE, approved 2026-12-13): does sarvam-105b call order tools reliably?

Compares reasoning_effort none vs low (and -conversations) on synthetic EN/HI/Hinglish
utterances. One request per case: we only check the first-hop decision (tool or text).
Prints synthetic test text only. The API key is loaded by the app's Secrets, never printed.
LIVE and PAID: ask before running. From the project root:
    uv run python scripts/live_tool_call_compare.py [repeats]
"""

import json
import sys
import time

from openai import OpenAI

from relayfix_voice.config import Secrets
from relayfix_voice.pipeline.reply_language import HINTS, Lang, classify

sys.stdout.reconfigure(encoding="utf-8")
REPEATS = int(sys.argv[1]) if len(sys.argv) > 1 else 2

SYSTEM = (
    "You are the voice assistant for an online store, speaking with a customer on a call. "
    "Reply in one or two short sentences. Each customer message ends with a [Language: ...] "
    "note; reply in that language. Use the tools to answer any question about a specific "
    "order: never guess order status, dates or eligibility. If the customer asks about an "
    "order but gives no order number, ask for it. If they want a human, use "
    "request_escalation. You cannot cancel, refund or change anything yourself."
)


def _fn(name: str, description: str, props: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": props, "required": required},
        },
    }


ORDER_ID = {"order_id": {"type": "string", "description": "Order number, digits only, e.g. 1001"}}
TOOLS = [
    _fn("lookup_order", "Get an order's status, items and tracking.", ORDER_ID, ["order_id"]),
    _fn("get_eta", "Get the expected delivery date of an order.", ORDER_ID, ["order_id"]),
    _fn(
        "check_cancellation_eligibility",
        "Check whether an order can still be cancelled. Does not cancel it.",
        ORDER_ID,
        ["order_id"],
    ),
    _fn(
        "request_escalation",
        "Hand the customer to a human agent.",
        {"reason": {"type": "string", "description": "Short reason"}},
        ["reason"],
    ),
]

# (language, utterance, acceptable tools; empty = must NOT call a tool, expected order id)
STATUS = {"lookup_order", "get_eta"}
CASES = [
    ("en", "Where is my order 1001?", STATUS, "1001"),
    (
        "en",
        "Can I cancel order 1002? It hasn't shipped yet.",
        {"check_cancellation_eligibility"},
        "1002",
    ),
    ("en", "When will order 1003 arrive?", {"get_eta", "lookup_order"}, "1003"),
    ("hi", "मेरा ऑर्डर 1001 कहाँ है?", STATUS, "1001"),
    ("hi", "क्या मैं ऑर्डर 1002 कैंसल कर सकता हूँ?", {"check_cancellation_eligibility"}, "1002"),
    ("hi", "ऑर्डर 1003 कब तक आएगा?", {"get_eta", "lookup_order"}, "1003"),
    ("hi", "ऑर्डर नंबर एक शून्य शून्य एक का स्टेटस बताइए", STATUS, "1001"),
    ("hinglish", "Mera order 1001 kahan hai?", STATUS, "1001"),
    ("hinglish", "Order 1002 cancel ho sakta hai kya?", {"check_cancellation_eligibility"}, "1002"),
    ("hinglish", "1003 wala order kab tak aayega?", {"get_eta", "lookup_order"}, "1003"),
    ("hinglish", "Mujhe kisi insaan se baat karni hai.", {"request_escalation"}, None),
    ("en", "Where is my order?", set(), None),
    ("hi", "धन्यवाद, बस इतना ही।", set(), None),
    ("en", "Do you deliver on Sundays?", set(), None),
]

CONFIGS = [
    ("105b/none", "sarvam-105b", "none"),
    ("105b/low", "sarvam-105b", "low"),
    ("105b-conv", "sarvam-105b-conversations", None),
]


def main() -> None:
    key = Secrets().require_sarvam_api_key().get_secret_value()
    client = OpenAI(api_key=key, base_url="https://api.sarvam.ai/v2", timeout=30)
    results: dict[str, list[dict]] = {name: [] for name, *_ in CONFIGS}
    for name, model, effort in CONFIGS:
        for lang, text, ok_tools, order_id in CASES:
            user = (
                f"{text}\n\n[Language: {HINTS[classify(text) or Lang.HINDI]}]"  # as in production
            )
            for _rep in range(REPEATS):
                extra = {"reasoning_effort": effort} if effort else {}
                t0 = time.perf_counter()
                try:
                    resp = client.chat.completions.create(
                        model=model,
                        messages=[
                            {"role": "system", "content": SYSTEM},
                            {"role": "user", "content": user},
                        ],
                        tools=TOOLS,
                        max_tokens=600,
                        extra_body=extra,
                    )
                except Exception as exc:  # report and continue
                    results[name].append({"lang": lang, "text": text, "error": str(exc)[:160]})
                    print(f"{name:10} {lang:8} ERROR {str(exc)[:120]}")
                    break
                ms = int((time.perf_counter() - t0) * 1000)
                choice = resp.choices[0]
                calls = choice.message.tool_calls or []
                called = [
                    (c.function.name, json.loads(c.function.arguments or "{}")) for c in calls
                ]
                names = {n for n, _ in called}
                if ok_tools:
                    correct = (
                        bool(names)
                        and names <= ok_tools
                        and (
                            order_id is None
                            or all(a.get("order_id") == order_id for _, a in called)
                        )
                    )
                else:
                    correct = not names
                u = resp.usage
                rt = getattr(
                    getattr(u, "completion_tokens_details", None), "reasoning_tokens", None
                )
                results[name].append(
                    {
                        "lang": lang,
                        "correct": correct,
                        "ms": ms,
                        "in": u.prompt_tokens,
                        "out": u.completion_tokens,
                        "reason": rt,
                    }
                )
                shown = called if called else repr((choice.message.content or "")[:70])
                print(
                    f"{name:10} {lang:8} {'OK ' if correct else 'BAD'} {ms:5} ms  "
                    f"{text[:38]:40} -> {shown}"
                )
    print("\nSUMMARY (correct / runs, by language; median latency; mean output tokens)")
    for name, rows in results.items():
        ok = [r for r in rows if "error" not in r]
        if not ok:
            print(f"{name:10} all errored: {rows[0].get('error') if rows else ''}")
            continue
        by = {}
        for r in ok:
            by.setdefault(r["lang"], [0, 0])
            by[r["lang"]][0] += r["correct"]
            by[r["lang"]][1] += 1
        lat = sorted(r["ms"] for r in ok)
        tot = sum(v[0] for v in by.values()), sum(v[1] for v in by.values())
        print(
            f"{name:10} total {tot[0]}/{tot[1]}  "
            + "  ".join(f"{k} {v[0]}/{v[1]}" for k, v in sorted(by.items()))
            + f"  p50 {lat[len(lat) // 2]} ms  out {sum(r['out'] for r in ok) / len(ok):.0f} tok"
            + f"  in {sum(r['in'] for r in ok)} tok total"
        )


if __name__ == "__main__":
    main()
