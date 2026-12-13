# M3 exit: read-only order management (2026-12-13)

**Gate (PRODUCT_CONTEXT §8):** correct tool-grounded results, unknown-order handling and no
unauthorized writes. **Met**, with the limits below.

## What was built

- Synthetic orders `data/orders.json` (12 orders, every status; dates are offsets from today).
- `tools/`: read-only `OrderBackend` (one method, `get_order`), mock backend chosen by
  `tools.backend`, `CallerVerifier` (order number + last four phone digits; numerals,
  Devanagari digits and spoken EN/HI digit words; 3 wrong attempts lock the order tools),
  deterministic policy (cancellable only while `placed`/`packed`; the assistant never cancels),
  honest escalation (no human queue in the prototype).
- `pipeline/order_tools.py`: four Pipecat function schemas with handlers. `pipeline/tool_gate.py`:
  a turn whose text contains a 3+ digit number is sent with `tool_choice: "required"`; the tool
  handler sets it back to `auto`.
- Prompt `config/prompts/assistant_orders.md` (`tools.enabled: false` → `assistant.md`).
- Report events: tool calls, not-found, verification outcomes, escalations, required turns,
  retries.

## Evidence

**Offline:** 286 tests. Read-only guarantee: the backend interface has only `get_order`; no tool
name can write; checking eligibility leaves the order unchanged; unknown tool names return
`unknown_tool`. Every live failure below has a regression test that fails without its fix.

**Live tool-choice comparison** (`M3_tool_calling.md`): `sarvam-105b`, reasoning off, 28/28
correct first-hop tool decisions across EN/HI/Hinglish.

**Live voice calls (browser), 2026-12-13.** The final call (session `0aca1a61`, 112 s, 10 turns,
Hinglish/Hindi/English, two orders in one call):

| Step | Tool result | Reply grounded? |
|---|---|---|
| Order 1001, then 4821 | phone digits needed → ok (dispatched, ETA Tuesday) | yes |
| Order 1004 (forced call retried, see below), 1111, 9012 | needed → wrong digits → delivered Monday | yes |
| Order 1002 cancel, then 7310 | digits needed (not reused from 1001) → cancellable, in app | yes |
| Order 5555 | order_not_found | yes |
| Wants a human | human_handoff_unavailable | yes |

9 tool calls, 0 parse failures, 0 errors, cost not partial. Response latency p50 825 ms, p95
2.6 s (the retried turn); tool turns make two LLM calls, so p50 is above M2's 0.51 s.
Estimated cost ₹1.23 per connected minute: TTS ₹2.07 of ₹2.30 (90%); STT ₹0.17; LLM ₹0.06
(estimated at published rates; no LLM charge has appeared on the dashboard).

## Live failures found and fixed on the way

| Seen live | Cause | Fix |
|---|---|---|
| "I could not find that order" with no tool call (STT heard "There is no order 1001") | LLM echoed the caller; prompt rule did not hold | `tool_choice: required` when the turn has a number |
| Every order question got "say again" | With `required`, Sarvam streams the call name and first argument piece as two entries in one chunk; Pipecat 1.18.0 reads only `tool_calls[0]` | adapter merges same-index entries |
| Silence after Hinglish order questions | Under `required`, 2 of 10 turns looped "[[ [[" to max_tokens; TTS rejected and still counted 447 chars | adapter retries once with `auto` when text arrives first; text with no letter/digit never reaches TTS and gets the spoken fallback |
| Fallback spoken after the caller kept talking | the interruption (a system frame) overtook the cancelled response's start frame | guard ignores responses that started before the latest interruption (frame ids) |
| Hindi transcribed in Gujarati script, English replies | `language: auto` misdetects; Sarvam cannot restrict auto (docs checked) | fold Gujarati block to Devanagari (`stt.fold_gujarati_to_devanagari`) |
| Order 1001's digits passed for order 1002 (burned an attempt) | LLM reused earlier digits | digits proven for another order ask again instead of counting a failure |
| "और कुछ?" spoken after answers | offer filter needed a "help" word | short questions opening with और कुछ / anything else are trimmed |

## Limits and open items

- Order numbers spoken as words ("एक हज़ार एक") rely on the LLM converting them; the 3+ digit
  gate does not fire for them. Phone digits as words are parsed in code.
- The "[[" degeneration is intermittent and not reproduced offline; the retry is verified in
  one live occurrence. Watch `llm_required_call_retried` in reports.
- `sarvam-105b` sometimes adds advice not in the tool result ("try the app for further
  options"); factual order fields come only from tools.
- No human handoff exists; escalation says so. Write operations remain out of scope.
- Hindi replies are written in Devanagari with English words in Latin (codemix), spoken by the
  hi-IN voice; not separately evaluated for pronunciation.
- A one-person test with synthetic orders; no accuracy rate across speakers or noise.
