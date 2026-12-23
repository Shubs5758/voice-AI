# How RelayFix Voice is optimized

A running log of every cost and latency lever: what it does, why, what it was measured to do,
and what it costs in quality. Update this file in the same change that adds, tunes or removes
a lever. Detailed evidence lives in `docs/reports/`; this file is the index.

Labels: **observed** (measured in our sessions), **provider-reported** (Sarvam's numbers or
dashboard), **estimated** (usage × registry rate), **projected** (a model, not a measurement).

## 1. Where the money goes (as of 2026-12-15)

The target is **≤ ₹1 per connected minute, telephony included** (PRODUCT_CONTEXT §2).

| Component | ₹ / connected min | Basis | Source |
|---|---:|---|---|
| TTS `bulbul:v4-flash` (₹2.00 / 1k chars, payg) | 1.11 | estimated, chars observed | M3 final call, ~555 chars/min |
| STT `saaras:v4` (manual endpointing, no silence sent) | 0.17 | estimated, seconds observed | M3 final call |
| LLM `sarvam-105b` | 0.06 | estimated; **not billed** on the dashboard so far | M3 final call |
| **API subtotal** | **1.23** | estimated | 12 sessions on 2026-12-13: ₹1.216 |
| Telephony, Plivo SIP / Plivo Voice API | 0.60 / 0.38 | projected (browser calls have no phone bill) | pricing registry |
| **All-in** | **≈ 1.83 / 1.61** | projected | |

TTS is about 90% of the API cost, so most remaining work targets TTS. With STT and LLM as
they are, ₹1 all-in leaves for new TTS synthesis roughly:

- Plivo SIP (₹0.60): ₹0.17/min ≈ **85 new characters per minute** (−85% from today).
- Plivo Voice API (₹0.38): ₹0.39/min ≈ **195 new characters per minute** (−65%).

A lower Sarvam plan tier (₹1.60–1.85 / 1k chars) helps a little. It is a commercial choice,
not an engineering one, and the registry already models it (`plan_tier`). Sample size is
small: one speaker, synthetic orders.

### Is ₹1 reachable? (projected, 2026-12-15)

Fixed parts per minute: STT ₹0.17 (observed usage), LLM ₹0.06 (estimated, after the
introductory period), infrastructure + one number ₹0.042 (PRODUCT_CONTEXT, at 100,000
min/month). Whatever is left under ₹1 is the TTS budget. The share of TTS characters that must
come from cache:

| Telephony | TTS budget | Payg, 555 chars/min | Payg, 400 chars/min | Business tier, 400 chars/min |
|---|---:|---:|---:|---:|
| Plivo Voice API ₹0.38 | ₹0.35 (174 new chars) | 69% | 57% | 46% |
| Plivo SIP ₹0.60 | ₹0.13 (64 new chars) | 88% | 84% | 80% |

- **Voice API route: reachable if** templates and the cache serve about 55–70% of characters.
  That is plausible for scripted order flows; open-ended questions are unknown until measured.
- **SIP route: not realistic** with Sarvam APIs at today's rates.
- **Volume matters.** Fixed costs of ₹4,200/month are ₹0.04/min at 100,000 minutes but
  ₹0.42/min at 10,000. In the planning model, optimized APIs cross ₹1 only at about
  36,500 min/month (PRODUCT_CONTEXT §4); the exact point moves with the measured cache share.
- Voice API bills in 30-second pulses; a 2-minute average call adds about 12% to telephony.
- ₹/min rewards long calls. Also track **cost per resolved call**; never lengthen calls or
  slow the voice to improve ₹/min.

## 2. Levers in place

### Speech-to-text (billable audio)

| Lever | Config | Effect | Basis |
|---|---|---|---|
| Local end-of-turn detection: Silero VAD + Smart Turn v3 decide, Pipecat sends Sarvam `speech_end` | `stt.endpointing: manual` | Sarvam bills only audio inside `speech_start..speech_end`: 44 s billed vs 239 s streamed (2026-12-13). Response p50 1.61 s → 0.51 s | provider-reported (dashboard CSV), observed |
| Send no silence: only speech plus a 0.5 s pre-roll, with a ping every 20 s | `stt.stream_silence: false`, `stt.preroll_ms: 500` | What we send equals what is billed, so we don't depend on undocumented billing behaviour | observed, consistent with the dashboard total |
| Cap the wait when Smart Turn judges a turn incomplete | `turn.smart_turn_stop_secs: 1.5` | Slow turn 3.4 s → 2.0 s; no cut-in on a mid-sentence pause | observed |

Trade-off: we rely on local VAD for barge-in and end of turn. Noisy rooms and laptop speakers
(echo) are not tested yet.

### Text-to-speech (characters synthesized)

| Lever | Where | Effect | Basis |
|---|---|---|---|
| Short replies in the system prompt; `llm.max_tokens: 300` | `config/prompts/`, `config/app.yaml` | ~70 chars per reply (M2) | observed |
| Drop a trailing "anything else?" offer | `pipeline/offer_trimmer.py` | The offer was ~15% of TTS characters; a prompt rule did not stop it | observed |
| Text with no letter or digit never reaches TTS | `pipeline/empty_reply_guard.py` | Stops paying for "[[ [[" loops (one cost 447 chars) | observed |
| A cheaper model, set explicitly | `tts.model: bulbul:v4-flash` | ₹2.00 vs ₹3.00 / 1k chars for `bulbul:v3` (Pipecat's default) | registry |

### LLM (tokens, latency)

| Lever | Where | Effect | Basis |
|---|---|---|---|
| Reasoning off | `llm.reasoning_effort: none` | With reasoning on, a turn spent 299 of 300 tokens thinking and said nothing. Off: 28/28 correct tool decisions | observed |
| Code decides when a tool result is needed | `pipeline/tool_gate.py` | Forces a lookup instead of a made-up answer; no extra tokens when it isn't needed | observed |
| Reply language chosen in code | `pipeline/reply_language.py` | A one-line hint instead of prompt rules that the model ignored | observed |
| Policy and verification in code, not in the model | `tools/policy.py`, `tools/verification.py` | No reasoning tokens spent on rules; deterministic results | by design |

### Measurement (so savings are real)

- Every session writes a report with usage by basis; unknown is never 0 (`metering/`).
- `relayfix report reprice` recomputes costs from usage; `report totals` reconciles with the
  Sarvam dashboard. TTS characters match exactly; STT matches after per-session rounding up to
  a whole second (`docs/reports/M2_reconciliation.md`).
- Cost per minute is duration-weighted: faster turns can *raise* ₹/min (more bot speech per
  minute) while cost per turn stays flat, so read both.

## 3. Planned (M4, not yet measured)

Ordered by expected saving. Each one is measured against the same scripted calls, one change
at a time (PRODUCT_CONTEXT §7 benchmark protocol), and is accepted only if quality and latency
hold.

1. **TTS audio cache.** Exact match per sentence; the key includes tenant, provider, model,
   voice, language, sample rate and normalized text. Fixed phrases (greeting, fallbacks,
   verification prompts) are synthesized once. A sentence is cached only if it carries no
   order facts or caller data. Measured in characters avoided.
2. **Fixed replies for deterministic tool outcomes.** For outcomes like "need phone digits",
   "wrong digits", "order not found" and "no human available", code speaks a fixed sentence
   and skips the second LLM call. That saves LLM tokens and about one LLM round trip of
   latency, and the sentence becomes cacheable.
3. **Whole-sentence status templates.** The set of status × weekday × language is finite, so
   full sentences can be cached; no splicing of audio fragments.
4. **Shorter replies.** Track characters per turn and per minute; tighten the prompt and
   sentence limits without losing clarity.
5. **LLM context trimming.** Low priority: the LLM is ~5% of cost and currently unbilled.

### Other options, not yet in a milestone (prices unverified unless noted)

| Option | Saves | Catch |
|---|---|---|
| Keypad (DTMF) entry of order number and phone digits on phone calls | STT seconds, failed verifications, "say again" TTS | Telephony only (M5); a worse experience for some callers |
| Send long details (tracking link, address) by SMS/WhatsApp instead of speaking them | TTS characters | The message has its own price; needs consent |
| Pre-recorded human voice for fixed phrases | One-time cost instead of synthesis | Voice must match the TTS voice, or the switch is jarring |
| Sarvam Business plan tier (₹1.60 vs ₹2.00 / 1k chars) | 20% of TTS | Commercial commitment |
| Another TTS or telephony provider | Unknown | Needs price and quality research; adapters already allow the swap |
| Cheaper LLM (e.g. GLM Flash via Sarvam) | ≤ ₹0.03/min | Tool-calling quality must be re-tested |
| Self-hosted TTS on a shared GPU | Most of the TTS cost at high volume | Cheaper than APIs only beyond ~90,000 min/month (PRODUCT_CONTEXT §4) |
| Pre-roll 0.5 s → 0.3 s | ~0.2 s STT per turn | Risk of clipping first words |

### Provider price research (2026-12-15)

**How reliable these are:** each row says where its price comes from. "Official" means read
on the vendor's pricing page today; everything else comes from third-party or vendor blogs and
must be confirmed before use. US-dollar prices are converted at an **assumed ₹95/USD** (the
latest dated rate found is ₹96.5, July 2026), before GST and card/forex fees. Hindi
availability per tier and voice quality are **not verified** for any provider except Sarvam.

**Text-to-speech, per 1,000 characters**

| Provider / tier | Price | ₹ / 1k chars | Source | Notes |
|---|---:|---:|---|---|
| Sarvam Bulbul v4 Flash, payg (current) | ₹2.00 | 2.00 | official; matches our dashboard | Pro ₹1.85, Growth ₹1.70, Business ₹1.60 (monthly fees ₹9,999 / ₹49,999 / ₹1,99,999) |
| Google Cloud TTS Standard | $4 / 1M | 0.38 | third-party | Older, less natural voices; Hinglish handling unknown |
| Amazon Polly Standard / Neural | $4 / $16 per 1M | 0.38 / 1.52 | official page (via search) | Which Hindi voices are on which engine: to verify |
| Azure neural (payg / commitment) | $15–16 / $7.5–12 per 1M | 1.43–1.52 / 0.71–1.14 | third-party | Commitment starts at $960/month for 80M chars |
| Google Neural2 / Chirp 3 HD | $16 / $30 per 1M | 1.52 / 2.85 | third-party | |
| Smallest.ai Lightning v3.1 / v3.1 Pro | $0.175 / $0.195 per 10k | 1.66 / 1.85 | official | The page says Pro (English, Hindi) is the curated pool |
| ElevenLabs Flash v2.5 | ~$40 / 1M | ~3.80 | third-party | More expensive |
| Cartesia Sonic | ~$20–50 / 1M | 1.90–4.75 | third-party | Sources disagree |
| Vartaloop | ₹0.10 + GST | 0.10 | vendor claim only | 20× cheaper if true; unknown company and quality |
| Self-hosted Indic Parler-TTS (Apache-2.0) / IndicF5 (license disputed) | GPU time | depends on volume | model cards (via search) | Appear batch-only, not streaming; GPU pays off only at high volume |

**Telephony, India, per minute**

| Provider | ₹ / min | Source | Notes |
|---|---:|---|---|
| Plivo Voice API (WebSocket) | 0.38 | registry, verified 2026-12-11 | 30-second pulses |
| Plivo SIP | 0.60 | registry, verified 2026-12-11 | |
| Edesy SIP + Indian numbers | 0.50 | vendor page | 60-second pulses |
| Vobiz SIP | 0.65 | one review | |
| Exotel | ~0.30–0.50 inbound, 0.60–1.50 outbound | third-party estimates | Audio streaming for AI (AgentStream) is priced on request |
| FreJun Teler, Tata Tele, Ozonetel | not published | | Quote needed |

**LLM:** Sarvam's prices for `sarvam-105b` (₹10 input, ₹0.25 cached, ₹25 output per 1M tokens)
are introductory **until 2026-12-31**, and no 2027 price is published. This is the one cost
that may rise soon.

**What this changes** (Voice API ₹0.38, 400 chars/min):

| TTS rate (₹ / 1k chars) | Example | Cache share needed for ₹1 |
|---:|---|---:|
| 2.00 | Sarvam payg (today) | 57% |
| 1.60 | Sarvam Business | 46% |
| 1.52 | Polly / Google neural | 43% |
| 0.38 | Google / Polly standard | 0% (TTS ≈ ₹0.15/min) |

No neural provider closes the gap without the cache. A standard-voice provider would, if its
Hindi/Hinglish quality is acceptable. That takes a small listening test (a few ₹), not a
migration.

## 4. Rejected or deferred

- **Self-hosted STT/TTS on GPUs:** deferred until API levers are measured (PRODUCT_CONTEXT §5.7).
- **Splicing cached audio fragments around live values:** risks prosody; whole-sentence
  templates first.
- **Caching LLM sentences that contain order facts:** never. Stale or another caller's data.
