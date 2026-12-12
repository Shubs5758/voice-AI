# RelayFix Voice AI — Product Vision, Cost Targets & Execution Strategy

**Version:** 1.0 | **Context date:** 12 December 2026 | **Status:** Prototype / pre-validation

This document provides the product and business context for developers and AI coding assistants. It explains what we are building, why we are building it, what numbers we are targeting, and how we intend to reach them. Read it alongside `AGENTS.md` (engineering rules), the HLD and the LLD in `docs/architecture/`, and the existing prototype code. If a planning assumption conflicts with measured results or verified provider documentation, use the measured results and record the change.

## 1. What we are building

RelayFix Voice AI is a cost-optimized, business-configurable conversational voice agent platform. Businesses should be able to deploy natural, open-ended voice conversations grounded in their own knowledge, operational policies, workflows and business systems, rather than relying on rigid IVR menus or scripted chatbots.

The initial product is an order-management voice assistant. The underlying voice agent harness must be reusable across businesses and domains without rebuilding the speech pipeline for every customer.

- **Initial market:** India; initial languages: English, Hindi and Hinglish.
- **Expansion market:** Middle East; Arabic and local telephony, compliance and language coverage require separate validation.
- **Initial channel:** Browser microphone and speaker using WebRTC.
- **Production channel:** Domestic telephone calls over SIP; browser channel remains supported.
- **Target customers:** Businesses with repetitive customer conversations and existing order-management or service APIs; SMB and enterprise configurations should be supported over time.
- **Future domains:** Customer support, appointment booking, lead qualification and other business-specific workflows.

### Example customer journey

A caller says, “Where is my order 1001? If it hasn't been dispatched, can I cancel it?” The voice agent understands the natural-language request, retrieves the real order from an authorized business tool, checks the applicable policy, and responds naturally. It asks for clarification when needed and escalates when it cannot help. The model does not fabricate an order status or decide independently whether an irreversible operation is permitted.

In the prototype, all data is synthetic and the tools are read-only. Real order creation, cancellation, payments and refunds are not enabled. Future write operations require identity/authorization checks, deterministic policy validation, explicit confirmation, idempotency and an audit trail.

## 2. What we are trying to achieve

### Primary objective

Achieve **₹1 or less in direct operating cost per connected call minute** for an Indian telephone voice agent, without materially compromising natural conversational quality, response time, business accuracy or security.

The target includes telephony, speech-to-text (STT), large language model (LLM) inference, text-to-speech (TTS), and allocated infrastructure, storage and cache costs. It is a target, not a proven result. The proposed longer-term engineering aspiration is **₹0.50–₹0.75/minute**, contingent on cheaper speech inference, negotiated rates and sufficient utilization. At the modelled ₹0.40/min telephony cost, the ₹0.50 lower bound is particularly challenging.

The target is a direct service cost, not the customer selling price or a fully loaded company expense. GST, employee costs, customer acquisition, sales, support, and unmodelled production redundancy are excluded from the numerical scenarios below; include applicable incremental infrastructure and redundancy when evaluating production readiness. International and Middle Eastern call rates must be calculated separately.

### Proposed quality and performance targets

| Metric | Target |
|---|---:|
| End-to-end response latency, P50 | ≤ 1.0 s |
| End-to-end response latency, P95 | ≤ 1.8 s |
| Barge-in / interruption latency | ≤ 200 ms |
| Intent recognition accuracy | ≥ 95% |
| Critical entity extraction accuracy | ≥ 98% |
| Business task completion rate | ≥ 95% |
| Direct operating cost | ≤ ₹1 / connected call minute |
| Shared GPU concurrency | 8 simultaneous calls per L4 GPU, hypothesis only |

Measure response latency from the end of the user's utterance to the beginning of audible agent speech. Measure interruption latency from detected user speech onset to stopped agent playback. Report measured values, sample counts and test conditions separately from these targets. No live benchmark has established these targets yet.

## 3. Where we started: cost evolution

Three distinct scenarios were discussed; do not confuse the original historical estimate with the later planning model or with actual billed usage.

| Scenario | Cost / minute | Meaning |
|---|---:|---|
| Original preliminary estimate | ₹6.46 | Twilio ₹4.46 + STT ₹0.50 + TTS ₹1.50 + assumed free-tier LLM ₹0.00; excluded explicit infra allocation |
| Revised unoptimized API baseline | ₹1.772 | Lower-cost domestic SIP and paid speech/LLM APIs, modelled at 100,000 minutes/month |
| Optimized API scenario | ₹0.927 | Conditional on reducing billable STT audio and achieving substantial TTS cache reuse |
| Self-hosted hybrid scenario | ₹0.885 | Rounded; conditional on one shared GPU handling the required workload and budgeted API fallback |

The revised scenarios represent about 47.7% and 50.1% reductions versus the revised unoptimized baseline, respectively, and about 85.7% and 86.3% versus the historical ₹6.46 estimate. The original estimate is not an apples-to-apples production comparison and should not be used to claim measured savings. The earlier free-tier LLM assumption is not a sustainable production strategy.

## 4. Cost assumptions and pricing registry

The following rates were used in our prior planning discussion. They are not newly verified quotes, locked commercial rates, or guaranteed billing terms. Before any paid integration, verify the current tariff, model availability, commercial terms, minimum billing increments, number rental, taxes, region, and any promotional expiry. Make rates configurable and versioned rather than embedding them in code.

| Component | Prior planning rate / assumption |
|---|---:|
| Plivo domestic SIP | ₹0.38/min quoted in prior discussion; model uses ₹0.40/min allowance |
| Phone number rental | ₹200/month, one number |
| Sarvam Saaras v4 STT | ₹0.49/billable audio minute |
| Sarvam Bulbul v3 TTS | ₹3 / 1,000 characters (older alternative) |
| Sarvam Bulbul v4 Flash TTS | ₹2 / 1,000 characters |
| GLM-5.3 Flash input via Sarvam | ₹13.50 / million input tokens |
| GLM-5.3 Flash output via Sarvam | ₹45 / million output tokens |
| NVIDIA L4 (IndiaAI) | ₹44.86/hour; 720 hours/month assumed |
| Reserved L4 rate discussed | ₹24/hour, 12-month commitment; not used in base model |
| Shared non-GPU infrastructure | ₹4,000/month planning allowance |
| Hybrid speech API fallback | ₹0.08/connected call minute planning allowance |

The prototype may begin with a different supported Sarvam LLM (e.g. `sarvam-105b`) for integration compatibility. It must report costs using the actual selected model's rate, not GLM pricing. Do not assume any introductory model tariff continues after its stated expiry.

Reference sources to recheck:
- [Sarvam API pricing](https://docs.sarvam.ai/api/getting-started/pricing)
- [Plivo India SIP pricing](https://www.plivo.com/sip-trunking/pricing/in/)
- [IndiaAI compute pricing](https://compute.indiaai.gov.in/pricelist)

### Workload model per connected minute

Assume approximately 24 seconds of customer speech, 30 seconds of agent speech and 6 seconds of silence/processing (illustrative; overlap is possible). The unoptimized baseline bills 60 seconds of STT and synthesizes 400 characters. Assume cumulative LLM usage of 2,000 input tokens and 200 output tokens per connected minute, including all turns and context, giving ₹0.036 at the planning GLM tariff, rounded to ₹0.04 in the cost model.

Optimized API targets: bill no more than 30 STT seconds per connected minute (including padding); serve 75% of TTS characters from reusable audio, leaving 100 new characters/minute. Neither target is measured. Local silence filtering only saves money if the provider bills less audio; a streaming session billed by wall time may show no savings. A 75% character-level audio cache hit is aggressive for an open-ended agent.

### Detailed calculation at 100,000 monthly connected minutes

| Cost component | Unoptimized API | Optimized API | Self-hosted hybrid |
|---|---:|---:|---:|
| Telephony allowance | ₹0.400 | ₹0.400 | ₹0.400 |
| STT API | ₹0.490 | ₹0.245 | Included in GPU/fallback |
| TTS API | ₹0.800 | ₹0.200 | Included in GPU/fallback |
| LLM API (rounded allowance) | ₹0.040 | ₹0.040 | ₹0.040 |
| Speech API fallback | — | — | ₹0.080 |
| Non-GPU infrastructure + number | ₹0.042 | ₹0.042 | ₹0.042 |
| Shared GPU allocation | — | — | ₹0.323 |
| **Total per connected minute** | **₹1.772** | **₹0.927** | **₹0.885** |

### Formulas

Let M = connected minutes/month, B = billable STT seconds per connected minute, C = TTS characters requested per connected minute, H = fraction of characters served from audio cache, and G = number of continuously provisioned L4 GPUs.

```text
STT cost/min = (B / 60) × STT rate per billable minute
TTS cost/min = C × (1 − H) × TTS rate per character
LLM cost/min = (input tokens × input rate + output tokens × output rate) / 1,000,000
Non-GPU fixed cost/min = (4,000 + 200) / M
GPU fixed cost/min = G × 44.86 × 720 / M

Unoptimized API cost/min = 1.730 + 4,200 / M
Optimized API cost/min   = 0.885 + 4,200 / M
Hybrid cost/min          = 0.520 + (4,200 + G × 32,299.20) / M
```

The simplified equations use rounded LLM cost, one phone number, no dedicated redundancy and constant workload assumptions. Real billing may involve token categories, per-request minimums, speech rounding, cache generation, model retries, connection fees, storage and network charges; account for those when evidence is available.

### Monthly-volume scenarios

| Connected minutes / month | Unoptimized API | Optimized API | Hybrid (one L4) |
|---:|---:|---:|---:|
| 5,000 | ₹2.570 | ₹1.725 | ₹7.820 |
| 10,000 | ₹2.150 | ₹1.305 | ₹4.170 |
| 25,000 | ₹1.898 | ₹1.053 | ₹1.980 |
| 50,000 | ₹1.814 | ₹0.969 | ₹1.250 |
| 100,000 | ₹1.772 | ₹0.927 | ₹0.885 |
| 200,000 | ₹1.751 | ₹0.906 | ₹0.702 |

At these rates, optimized API operation crosses ₹1/min at approximately **36,522 monthly minutes**; the one-GPU hybrid crosses ₹1/min at approximately **76,040 monthly minutes** and becomes cheaper than optimized APIs at approximately **88,500 monthly minutes**. These are mathematical break-even estimates, not guaranteed thresholds. Recalculate whenever workload, pricing, redundancy or GPU count changes.

At eight concurrent calls, a single GPU has 8 × 60 × 720 = 345,600 theoretical connected minutes/month. A 65% average occupancy planning cap gives 224,640 minutes/month. Average occupancy does not guarantee peak capacity or latency; use load testing, arrival distributions, measured inference throughput and a fallback strategy to size deployment. A second GPU changes the economics materially.

### Sensitivity to the key hypotheses at 100,000 minutes/month

| Billable STT fraction | TTS cache hit (characters) | Estimated API cost/min |
|---:|---:|---:|
| 100% | 0% | ₹1.772 |
| 50% | 0% | ₹1.527 |
| 100% | 75% | ₹1.172 |
| 50% | 50% | ₹1.127 |
| 50% | 75% | ₹0.927 |

This shows why both speech optimizations matter. At 50% billable STT and 100,000 minutes/month, the minimum cache hit required to reach ₹1 is approximately 65.9%, holding everything else fixed. If STT remains fully billable, the target is not feasible at 75% cache hit using these assumptions. Do not force unnatural responses or suppress necessary audio simply to satisfy the cost target.

## 5. Strategy to achieve the target

### 5.1 Start API-first and measure the baseline

Use browser WebRTC, Pipecat, streaming Sarvam speech APIs and a configurable LLM. Avoid GPU rental, paid telephony, distributed infrastructure and custom frontend development in the initial sprint. Build an end-to-end conversational loop, record latency and usage, and establish a repeatable baseline with synthetic order-management tasks.

Measure speech usage and LLM tokens as soon as the pipeline works. A browser-only session has no actual phone bill: report observed API cost separately from projected production telephone cost. No live credentials or paid resources should be used without approval.

### 5.2 Reduce telephony cost

Replace the original expensive Twilio planning route with a lower-cost domestic SIP route such as Plivo, integrated through self-hosted LiveKit and LiveKit SIP. Verify call direction, India KYC and regulatory requirements, phone-number rental, routing, billing increments, connection quality, call consent and any extra charges. Keep telephony independent of the voice harness. Do not assume the India rate applies to international calls.

### 5.3 Reduce billable speech-to-text duration

Establish provider-side endpointing as the baseline. Experiment with local Silero VAD to avoid transmitting unnecessary silence and audio while retaining pre-roll, hangover and barge-in support. Compare VAD/endpointing settings one at a time, including optional Smart Turn; avoid stacking mechanisms without understanding their interaction. Preserve the actual utterance and streaming protocol semantics. Compare provider-reported billable seconds, word/entity error rate, turn latency and interruption performance before enabling an optimization.

### 5.4 Reduce text-to-speech generation

Use lower-cost streaming TTS, concise natural responses, exact-match audio caching and pre-generated common phrases such as greetings, clarification prompts and acknowledgements. Cache reusable audio by tenant, language, voice, model/version, normalized text and audio format; include generation parameters where relevant. Preserve tenant isolation, protect personal data, validate commercial reuse rights, and account for storage and cache warming costs.

Cache hits should bypass synthesis. Measure cache reuse by **characters avoided**, not merely by count of requests. Avoid caching private or personalized responses across customers. Do not cache or replay stale order facts; retrieve live data and compose the response. Dynamic templates may help but must not damage prosody, latency or intelligibility.

### 5.5 Reduce LLM usage without sacrificing open-ended conversations

Use a lightweight, configurable LLM for language understanding, ambiguity handling, intent extraction and tool selection. Execute routine business policies and calculations in deterministic code. Keep prompts concise, limit repeated conversation history, and summarize long sessions only when safe. Use structured tool responses and prevent retries from multiplying token costs. Route routine prompts through fixed responses when appropriate, but retain an LLM path for novel requests. The LLM is not the primary cost driver in our current model, so do not prioritize GPU hosting for LLMs prematurely.

### 5.6 Build a cost-aware voice agent harness

The harness is the proposed reusable differentiator, not simply a wrapper around STT, LLM and TTS APIs. Over time it should provide provider adapters, conversation/session state, business tool registry, deterministic policy enforcement, audio caching, a pricing registry and usage ledger, model performance registry, cost budgets, latency/quality-aware routing, fallbacks and observability.

At runtime, select an eligible execution path based on language, required capabilities, quality evidence, latency, cost, available inference capacity, tenant policy and SLA. A budget must never override authorization or safety rules. If a cheap route fails quality or capacity requirements, use an approved fallback or gracefully escalate. Prevent retry storms and log routing decisions without recording sensitive customer data.

### 5.7 Benchmark self-hosted speech inference before migrating

Evaluate candidates against managed providers on realistic Indian telephone audio (including 8 kHz telephony, accents, noise, Hinglish, order IDs, product names and barge-in). Candidate STT models: Faster Whisper, AI4Bharat IndicConformer, SraVaani streaming variants. Candidate TTS models: Kokoro, Indic Parler TTS, Maya 2 Native and DhVaani. These are candidates, not guaranteed compatible or commercially approved choices. Verify model availability, exact variant, licensing, language coverage and streaming behavior before use.

Benchmark quality, time to first audio/transcript, real-time factor, GPU memory, concurrency, tail latency, warm-up, model loading, uptime and cost. Compare CPU inference for compact models where viable. Keep the LLM managed initially. Introduce shared speech inference and API fallback only when load and quality measurements support it. Dedicated GPUs at low usage are likely more expensive than APIs; avoid commitments based only on theoretical concurrency.

### 5.8 Scale shared infrastructure safely

Move from a single-process prototype toward a modular, multi-tenant platform with shared inference pools, tenant-scoped business tools/configuration, separate conversation state, quotas, metering, audit controls and usage-based billing. Self-hosting media transport may reduce managed-platform fees, but operating cost, reliability and security still need to be accounted for. Add horizontal scaling and redundancy based on actual demand, not speculative architecture.

## 6. Architecture and technology direction

```text
Browser (prototype) / PSTN (production)
  ↕ SmallWebRTC / LiveKit + SIP
  ↕ real-time audio transport
  → endpointing / optional local VAD
  → streaming STT
  → conversation state + intent/tool routing
      ↔ LLM provider
      ↔ authorized business tools + deterministic policy engine
  → cached audio OR streaming TTS
  → user playback (interruptible)

Cross-cutting: session lifecycle, provider adapters, usage ledger,
pricing registry, cost/quality routing, observability, privacy and security.
```

| Layer | Prototype / initial choice | Later evolution |
|---|---|---|
| Runtime | Python 3.12, uv | Same, containerized |
| Orchestration | Pipecat | RelayFix reusable harness on top |
| Audio transport | SmallWebRTC | Self-hosted LiveKit + SIP |
| Speech recognition | Sarvam Saaras v4 | Local/managed routing |
| Speech synthesis | Sarvam Bulbul v4 Flash | Audio cache + local/managed routing |
| LLM | Sarvam API; supported configurable model | Low-cost validated models and fallback |
| Turn detection | Provider endpointing | Silero VAD / Smart Turn experiments |
| Business logic | Synthetic read-only order tools | Tenant-scoped APIs and policy engine |
| Backend / persistence | Python; in-memory state / local JSON reports | FastAPI, PostgreSQL |
| Cache / audio storage | Local as needed | Redis, MinIO or S3-compatible storage |
| Observability | Structured logs and per-session metrics | OpenTelemetry, Prometheus, Grafana |
| Telephony | None | Plivo domestic SIP candidate |
| Inference hosting | Managed APIs | Benchmarked CPU/GPU serving, optionally Triton |

Use official documentation to validate SDK versions, model identifiers and transport compatibility. The technology list is a direction, not a mandate to install all dependencies now. Use a modular monolith initially; defer Kubernetes, Kafka, distributed microservices, full dashboard, vector search for simple order lookup and custom model training until a demonstrated requirement exists.

## 7. Cost observability and evaluation

### Per-session metering

Capture session ID, tenant (synthetic/default initially), connect/disconnect timestamps and duration, selected providers/models, STT submitted audio duration and provider-billed duration if available, TTS requested and newly synthesized characters, cached characters, LLM input/output/cached tokens as applicable, retries, fallback activity, and any telephone billing record. Record service latencies, end-to-end latency, interruptions and outcomes. Keep pricing version, unit, currency and source alongside usage.

Separate observed usage, estimated usage, estimated cost, provider-reconciled cost and projected production cost. Missing usage is **unknown**, never silently zero. Mark cost totals partial when a component is unknown. Deduplicate usage events and account for unsuccessful or retried billable operations. Store reports without raw audio, transcripts, secrets or personal data by default.

Calculate aggregate cost/min as total relevant cost divided by total connected minutes over the same period; do not average per-session rates without duration weighting. Allocate shared fixed costs transparently at the selected volume. Reconcile estimates with actual vendor invoices and call detail records before claiming unit economics.

### Benchmark protocol

1. Establish the unoptimized baseline on a repeatable corpus of synthetic or consented conversations.
2. Include English, Hindi, Hinglish, background noise, Indian accents, critical entities, interrupted speech, unknown orders, ambiguous requests and provider failures.
3. Record task success, intent/entity accuracy, speech quality, latency distributions, usage and errors. Use a sufficiently diverse corpus and report sample size.
4. Enable one cost optimization at a time; compare against identical scenarios and record regressions.
5. Test the combined optimized pipeline and peak concurrency; reconcile billing.
6. Accept an optimization only when its savings are demonstrated and quality/security requirements are met. Keep rollback/fallback available.

## 8. Milestones and delivery gates

| Milestone | What to build | Exit gate |
|---|---|---|
| M0 — Foundation | Review HLD/LLD and existing prototype; project setup, dependencies, configuration, tests, CI | Reproducible project and passing offline checks |
| M1 — Voice pipeline | Browser mic → streaming STT → contextual LLM → streaming TTS → speaker; session lifecycle and interruptions | Successful live multi-turn browser demo, verified disconnect cleanup and error handling |
| M2 — Cost & observability | Usage ledger, pricing registry, latency metrics, baseline reports | Usage completeness known, costs reproducible and estimates clearly labelled |
| M3 — Order management | Read-only synthetic order lookup, tracking, ETA, cancellation eligibility and escalation | Correct tool-grounded results, unknown-order handling and no unauthorized writes |
| M4 — Optimization | Audio caching, VAD/billable-duration experiments, context optimization and deterministic routes | Measured savings with quality/latency comparison; ₹1 scenario validated or gap documented |
| M5 — Telephony | LiveKit SIP + Plivo, telephone codec handling and call lifecycle | Approved domestic calls work; real billing and telephone quality measured |
| M6 — Self-hosted inference | Benchmark local speech models, concurrency, routing/fallback, cost trade-offs | Measured capacity, quality, cost and break-even support hosting decision |
| M7 — Multi-tenant platform | Isolation, business configuration, auth, quotas, dashboards, deployment and reliability | Tenant/security/load tests, SLA and reconciled production unit economics |

The previous prototype includes initial M1/M2/M3 code and 11 reported passing offline tests. Live Sarvam API calls, dependency installation in the target environment and WebRTC connectivity were not yet verified. Inspect and retest existing code; do not assume the milestone gates are complete. Implement missing pieces in sequence rather than duplicating working modules.

### Immediate next steps for the coding assistant

- Read this document, `AGENTS.md`, the HLD/LLD and the prototype. Inspect the actual workspace and identify gaps.
- Verify the selected SDK versions and provider configurations using official documentation. Present an M0 file-level implementation plan for approval.
- Use the existing synthetic data and baseline configuration. Keep the development environment inexpensive; the prior proposed discretionary API testing budget was ₹500, not authorization to spend.
- Deliver working increments with tests, exact commands, measured results, known limitations and cost implications. Do not advance automatically to later milestones or provision paid resources without explicit approval.

## 9. Key risks and unresolved decisions

| Risk / uncertainty | How to resolve |
|---|---|
| Local VAD may not reduce billed audio | Inspect provider usage events and reconcile a controlled test with actual billing |
| 75% TTS character-cache hit may be unrealistic | Measure repeatable responses in representative open-ended dialogues; evaluate naturalness |
| GPU concurrency and utilization are unverified | Benchmark actual STT/TTS workloads and peak traffic; revise server count and costs |
| Provider pricing may change or be promotional | Maintain a dated rate registry and scenario sensitivity; verify commercial contracts |
| Browser audio differs from telephone audio | Repeat quality and latency benchmarks after SIP integration |
| High availability and production overhead may exceed budget | Include replicas, monitoring, storage, network and operational requirements in final model |
| Open-weight models may lack language quality or commercial rights | Verify licenses and run language-specific benchmarks before deployment |
| Tenant data and business transactions need protection | Apply isolation, access control, policy enforcement, consent and retention requirements |
| Middle East pricing and compliance are not yet researched for this model | Treat as separate market validation workstream |

## 10. Supporting resources

- Engineering instructions: `AGENTS.md` in the repository root.
- Architecture: `docs/architecture/HLD.excalidraw` and `docs/architecture/LLD.excalidraw` (rename the supplied RelayFix files if necessary).
- Prototype: previously supplied `RelayFix_Voice_Prototype_v0.1.zip`; extract and inspect before incorporating into the repository.
- [Pipecat docs](https://docs.pipecat.ai/) and [examples](https://github.com/pipecat-ai/pipecat-examples)
- [Sarvam docs](https://docs.sarvam.ai/)
- [LiveKit docs](https://docs.livekit.io/) and [LiveKit SIP](https://github.com/livekit/sip)
- [Silero VAD](https://github.com/snakers4/silero-vad) and [Smart Turn](https://github.com/pipecat-ai/smart-turn)
- [Plivo docs](https://docs.plivo.com/)
- [Faster Whisper](https://github.com/SYSTRAN/faster-whisper), [AI4Bharat](https://huggingface.co/ai4bharat), [Project Vaani](https://vaani.iisc.ac.in/models)
- [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) and [Indic Parler TTS](https://huggingface.co/ai4bharat/indic-parler-tts)

## 11. Guiding principle

**Business outcome first. Solution second. Technology third.**

Build → Measure → Benchmark → Optimize → Scale.

The product succeeds if businesses can deliver accurate, natural, reliable conversations at sustainable unit economics. Reaching a spreadsheet target alone is not success. The ₹1/minute goal must be demonstrated with measured production-equivalent usage, quality and actual billing, not assumed from architecture or promotional pricing.
