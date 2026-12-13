# M3 step 1: does sarvam-105b call tools reliably? (2026-12-13, live)

**Question.** Pipecat 1.18.0's Sarvam LLM notes say that with `reasoning_effort: "none"`,
`sarvam-105b` "calls tools less reliably on some Hindi and Hinglish requests". We run with
reasoning off (reasoning on burned `max_tokens` and made the bot silent, M1). Sarvam's docs
document `tools` / `tool_calls` but say nothing about reasoning-off or Indic tool calling.

**Method.** `scripts/live_tool_call_compare.py` (live, approved): 14 synthetic utterances
(5 EN, 5 HI incl. an order number spoken as words, 4 Hinglish) × 2 runs × 3 configs, one
request each (first-hop decision only), 4 read-only tools, the production language hint, V2 API.
Correct = the expected tool with the right `order_id`, or no tool where none applies
(no order number, thanks, a policy question).

| Config | Correct | EN | HI | Hinglish | p50 latency (full reply) | Output tokens (mean) |
|---|---|---|---|---|---|---|
| `sarvam-105b`, reasoning `none` | **28/28** | 10/10 | 10/10 | 8/8 | 121 ms | 24 |
| `sarvam-105b`, reasoning `low` | 26/28 | 10/10 | 10/10 | 6/8 | 372 ms | 182 |
| `sarvam-105b-conversations` | 28/28 | 10/10 | 10/10 | 8/8 | 95 ms | 23 |

With `low`: both "Mujhe kisi insaan se baat karni hai" runs failed to escalate (one empty reply),
one policy question returned an empty reply, and one **invented a policy** ("We deliver on
Sundays in many areas"). Reasoning-off models declined to guess.

**Decision.** Keep `sarvam-105b` with `reasoning_effort: none`. No deterministic intent routing
is needed for tool selection; policy outcomes (eligibility, escalation) stay in code as planned.

**Limits.** Single-turn, clean text (no STT errors), small set, first hop only (the reply after
a tool result is not tested here; M3's live exit test covers it). The Pipecat warning may
apply to phrasings not covered; re-run the script when the prompt or tools change.
