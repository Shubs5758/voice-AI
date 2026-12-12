# M1 — Voice pipeline: exit report

Date: 2026-12-12. Stack: Pipecat 1.18.0, SmallWebRTC (browser), Sarvam `saaras:v4` (STT,
codemix, `hi-IN`), `sarvam-105b` (LLM, `reasoning_effort: none`), `bulbul:v4-flash` (TTS).

**Exit gate (PRODUCT_CONTEXT §8):** successful live multi-turn browser demo, verified disconnect
cleanup and error handling. **Status: met, with the gaps listed below.**

## What was measured (14 live browser sessions, one user, Windows + Chrome)

All figures come from `reports/*.json`. Costs are **estimated** (metered usage × registry
`2026-12-12.1` rates) and not yet reconciled with Sarvam's usage dashboard. Browser sessions
have no phone bill; telephony is not included.

| Measure | Value | Basis |
|---|---|---|
| Connected time | 8.08 min across 14 sessions | observed |
| API cost | ₹9.11, i.e. ₹1.13 per connected minute (duration-weighted) | estimated |
| STT billed | 426.1 s | provider-reported (`session.end`) |
| TTS characters | 2,779 | observed (Pipecat usage metrics) |
| Response latency (end of speech → first bot audio, server-side) | n=29, p50 1.61 s, p95 2.01 s, max 6.34 s | observed |
| Interruption latency (caller starts → bot audio stops) | n=11, p50 94 ms, max 188 ms | observed |
| Provider errors | 0 | observed |

Per-session cost ranged ₹0.58–1.75 per connected minute; it rises with how much the bot
says (TTS ≈ ₹2 per 1,000 characters is the largest variable cost).

## Exit-gate evidence

- **Multi-turn demo:** sessions of 5–8 turns in Hindi/Hinglish with no silent turns after the
  reasoning fix (below).
- **Barge-in:** 4 deliberate interruptions; the bot stopped in 78–125 ms and no audio from the
  cancelled reply played (event order in the log; the per-session dropped-frame count was added
  afterwards and has not run live yet).
- **Disconnect cleanup:** every one of the 14 sessions ended `client_disconnected` with exactly
  one report and no hung tasks, including tab closes and a session whose mic stopped mid-call.
- **Error handling:** tested offline only (bad key, quota/402, transient errors, max duration,
  idle timeout); no live provider error occurred.

## Problems found and fixed during M1

1. Default reasoning on `sarvam-105b` used 299 of 300 output tokens thinking → silent turn.
   Fixed: `reasoning_effort: none`; plus a spoken fallback for any empty LLM reply.
2. Pipecat never waited for Sarvam's `session.end`, so billed seconds were always lost. Fixed in
   the STT adapter (waits up to 2 s, else falls back to an estimate from audio sent).
3. Pipecat treats QUOTA as retryable; for Sarvam a 402 means credits are exhausted. Now call-ending.
4. Pipecat broadcasts each speaking event as two linked frames; turns were double-counted. Fixed.
5. Pipecat's dev-runner banner crashed on a cp1252 Windows console. Fixed in `bot.main`.
6. The prompt made the bot end most replies with "कोई और मदद चाहिए?" (~15% of TTS characters).
   Prompt changed.

## Gaps (written down, not closed)

- **Not run live on the final code:** an English-language session, a tab close while TTS is
  still in flight, the empty-reply fallback, the prompt change and the dropped-frame counter.
  The user judged these working; the server was stopped (low memory) before they were recorded.
- **Costs not reconciled** with Sarvam's usage dashboard (STT seconds, TTS characters, tokens).
- **5 of 14 reports are partial:** sessions with no LLM call report LLM usage as unknown rather
  than a known zero. M2 item.
- **Latency target missed:** p50 1.61 s vs ≤ 1.0 s target. About 1.3–1.8 s of each turn is
  Sarvam's server-side end-of-speech decision. `stt.endpointing: manual` exists but stays off:
  endpointing experiments are M4 (PRODUCT_CONTEXT §5.3, baseline first).
- **Echo:** on laptop speakers the bot's own voice cut it off; headphones avoided it. Browser
  echo cancellation was not tuned.
- **Sample:** one speaker, one laptop, mostly Hindi; latency is server-side and excludes browser
  playout. `sarvam-105b-conversations` measured equal to `sarvam-105b` (kept 105b for M3).

## Spend

About ₹9.3 of the ₹500 discretionary budget (estimated from reports).
