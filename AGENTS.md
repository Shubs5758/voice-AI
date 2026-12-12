# RelayFix Voice AI — engineering rules

Tool-neutral rules for anyone (human or coding agent) changing this repository.
Product goals, cost model and milestones: `docs/PRODUCT_CONTEXT.md`.
Architecture: `docs/architecture/HLD.excalidraw` and `docs/architecture/LLD.excalidraw`.

## Scope discipline
- Work one milestone at a time (M0–M7 in PRODUCT_CONTEXT.md). Do not start the next one without approval.
- Modular monolith. No Kubernetes, Kafka, microservices, vector DB or dashboards until a milestone needs them.
- Verify SDK versions, model IDs and API shapes against official docs or the installed source. Do not guess.

## Architecture
- Every external service (transport, STT, LLM, TTS, business tools) sits behind an adapter selected by
  config. Swapping a provider must be a config change, not a code change.
- Every turn has a turn ID. A new user turn (barge-in) cancels in-flight LLM/TTS work for the old turn
  and discards its late audio.
- The LLM never decides whether an irreversible action is allowed; policy checks are deterministic code.
  Business tools in the prototype are read-only. Do not add write operations.
- Keep agent replies short. TTS characters cost money.

## Cost metering
- Each session records: session ID, start/end, connected duration, providers and model IDs, STT audio
  seconds sent and provider-billed seconds, TTS characters requested / newly synthesized / served from
  cache, LLM input / cached / output tokens, retries, fallbacks, per-turn response latency
  (end of user speech → first agent audio) and interruption latency.
- Rates come from the versioned pricing registry (`config/pricing.yaml`). Never hard-code a rate.
- Missing usage is UNKNOWN, never 0. A total with any unknown component is marked partial.
- Label every number: observed, provider-reported, estimated or projected. Browser sessions have no
  phone bill; telephony is reported separately as projected.
- Aggregate cost/min = total cost ÷ total connected minutes (duration-weighted), never a mean of rates.

## Code conventions
- Python 3.12, uv, `src/` layout. Money is `decimal.Decimal`, never float.
- Timestamps are timezone-aware UTC.
- Configuration: secrets only from environment / `.env` (as secret types that never print);
  non-secret settings and model IDs in `config/*.yaml`.
- Tests run offline. A test fixture blocks non-loopback network access; no test may call a paid API.
- Run tests and lint after every change (commands in README.md / CLAUDE.md).

## Privacy and secrets
- Never read, print, log or commit `.env`. Variable names live in `.env.example`.
- Reports and logs contain no raw audio, transcripts, secrets or personal data.
- No live paid API calls or paid resources (phone numbers, GPUs, cloud) without explicit approval.
