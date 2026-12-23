# RelayFix Voice AI — instructions for Claude Code

@AGENTS.md

## What this project is
A cost-optimized voice agent for Indian businesses (English, Hindi, Hinglish).
First product: an order-management assistant. Target: ≤ ₹1 direct cost per connected call minute,
proven by measured usage, not by estimates.

Read these before planning any milestone (they are long, so read them when needed, not every turn):
- `docs/PRODUCT_CONTEXT.md` — goals, cost model, milestones M0–M7, exit gates
- `docs/architecture/HLD.excalidraw` and `docs/architecture/LLD.excalidraw` — architecture (JSON; read the `text` fields)
- `docs/OPTIMIZATION.md` — every cost/latency lever, its measured effect and the cost breakdown.
  Update it in the same change that adds, tunes or removes a lever.

## Stack (prototype)
Python 3.12, uv, Pipecat, SmallWebRTC (browser), Sarvam STT (Saaras) / LLM / TTS (Bulbul v4 Flash),
synthetic read-only order tools, in-memory state, local JSON reports.
Verify SDK versions and model IDs against official docs before using them. Do not guess APIs.

## Commands
The venv lives outside OneDrive: `UV_PROJECT_ENVIRONMENT` must point to it (Claude Code gets it from
`.claude/settings.local.json`; for other shells see README). One command per line: Windows
PowerShell 5.1 has no `&&`.
- Install: `uv sync` (CI uses `uv sync --locked`)
- Tests (offline, network-guarded): `uv run pytest -q`
- Lint: `uv run ruff check .`
- Format check: `uv run ruff format --check .`
- Pricing registry check: `uv run relayfix pricing check`
- Scenario cost projection (projected, not measured): `uv run relayfix project-cost`
- Report tools (offline): `uv run relayfix report totals --since YYYY-MM-DD` (reconcile with the
  Sarvam dashboard), `uv run relayfix report summarize --since YYYY-MM-DD`, `uv run relayfix report reprice`
- Run the browser demo (LIVE, PAID Sarvam calls; ask first): from the project root,
  `uv run python -m relayfix_voice.bot -t webrtc`, then open http://localhost:7860/client
  (live calls verified 2026-12-12, see docs/reports/M1_exit.md). Reports go to `reports/`.
- Live text checks of tool calling (PAID, ask first): `uv run python scripts/live_tool_call_compare.py`,
  `uv run python scripts/live_order_dialogues.py`.

If any command here is wrong, fix this file in the same change.

## How we work
- One milestone at a time. Never start the next milestone without my explicit approval.
- Plan first: propose a file-level plan, wait for approval, then implement.
- Small increments. After each increment: run tests and lint, then report what changed,
  exact commands, results, known limitations and cost implications.
- There is no prototype code. PRODUCT_CONTEXT.md mentions `RelayFix_Voice_Prototype_v0.1.zip` and
  11 passing tests; that code is not available. Build from scratch and do not assume M1–M3 exist.
- Modular monolith. No Kubernetes, Kafka, microservices, vector DB or dashboards until a milestone requires them.

## Architecture rules
- Every external service sits behind an adapter interface: transport, STT, LLM, TTS, business tools.
  Swapping a provider must be a config change.
- Every turn has a turn ID. A new user turn (barge-in) cancels in-flight LLM/TTS for the old turn
  and discards its late audio.
- The LLM never decides whether an irreversible action is allowed. Policy checks are deterministic code.
  The prototype's tools are read-only; do not add write operations.
- Keep agent replies short and natural (system prompt). TTS characters cost money.

## Cost metering (required from the first working call)
Each session records: session ID, start/end, connected duration, providers and model IDs,
STT audio seconds sent (and provider-billed seconds if available), TTS characters requested /
newly synthesized / served from cache, LLM input / cached / output tokens, retries, fallbacks,
per-turn latency (end of user speech → first agent audio) and interruption latency.
- Rates live in a versioned pricing registry (config file), never hard-coded.
- Missing usage is `unknown`, never 0. Mark totals partial when anything is unknown.
- Label every number: observed, estimated, or projected. Browser sessions have no phone bill;
  report projected telephony separately.
- Aggregate cost/min = total cost ÷ total connected minutes (duration-weighted).
- Reports contain no raw audio, transcripts, secrets or personal data.

## Known corrections to PRODUCT_CONTEXT.md (verified 11–12 Dec 2026)
- Plivo SIP trunking for India is ₹0.60/min. ₹0.38/min is Plivo's Voice API (WebSocket audio
  streaming, 30-second billing pulses), which is a different integration from LiveKit SIP.
  Model both telephony routes; do not use ₹0.38 for the SIP path.
- Sarvam lists lower STT/TTS rates on Pro/Growth/Business plans. Keep plan tier in the registry.
- `sarvam-105b` pricing is introductory until end of 2026. Treat its 2027 rate as unknown.
- Reconciled with the usage dashboard (docs/reports/M2_reconciliation.md), TTS characters
  match exactly. STT, each session rounded up to a whole second:
  - `endpointing: vad` (server): bills all audio streamed, silence included (2026-12-12).
  - `endpointing: manual`: bills only audio inside speech_start..speech_end, although
    `session.end.audio_duration_s` still reports everything streamed (2026-12-13: 44 s billed
    vs 239 s reported). Reports label that figure an upper-bound estimate unless
    `stream_silence: false`, which sends only speech + pre-roll so reported = billed.

## Secrets and spending
- API keys live only in `.env` (gitignored). Never read, print, log or commit `.env`.
  Use `.env.example` for variable names.
- Do not make live paid API calls without asking me first. Discretionary test budget: ₹500 total.
- Do not provision paid resources (phone numbers, GPUs, cloud services).

## Done means
Tests pass, lint passes, the milestone's exit gate in PRODUCT_CONTEXT.md is met or the gap is
written down, and the report says what was measured versus assumed.