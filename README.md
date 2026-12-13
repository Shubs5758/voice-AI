# RelayFix Voice AI

Cost-optimized voice agent for Indian businesses (English, Hindi, Hinglish). The target is
≤ ₹1 direct cost per connected call minute, proven by measured usage. See
`docs/PRODUCT_CONTEXT.md` for goals and milestones, `AGENTS.md` for engineering rules.

**Status: M3 (read-only order tools) complete.** Browser mic → Sarvam STT (saaras:v4) →
Sarvam LLM with read-only synthetic order tools → Sarvam TTS (bulbul:v4-flash) → speaker,
with per-session metering and JSON reports. Exit reports: `docs/reports/M1_exit.md`,
`M2_baseline.md`, `M2_reconciliation.md`, `M3_exit.md`.

## Setup (Windows)

Requires Python 3.12 and uv. The virtual environment lives outside OneDrive so ~0.5 GB of
packages is never synced. Set this in every shell before running `uv`:

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$HOME\.venvs\relay-fix-voice"   # PowerShell
```

```bash
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/relay-fix-voice"   # Git Bash
```

Do not set it user-wide: every uv project would then share one environment. If you forget it,
uv creates `.venv` inside the project (and OneDrive syncs it).

Secrets: copy `.env.example` to `.env` and fill in `SARVAM_API_KEY`. M0 never needs it.

## Commands

```
uv sync                         # install (CI: uv sync --locked)
uv run pytest -q                # tests; offline, outbound network blocked
uv run ruff check .             # lint
uv run ruff format --check .    # format check
uv run relayfix pricing check   # validate the registry and the configured models' rates
uv run relayfix project-cost    # scenario cost per connected minute (PROJECTED)
uv run relayfix report totals --since 2026-12-12     # usage + est. cost per SKU (IST window)
uv run relayfix report summarize --since 2026-12-12  # cost/min, latency p50/p95, completeness
uv run relayfix report reprice                       # recompute report costs (reproducibility)
```

Browser demo (makes LIVE, PAID Sarvam API calls; needs `SARVAM_API_KEY` in `.env`):

```
uv run python -m relayfix_voice.bot -t webrtc     # run from the project root
```

Open http://localhost:7860/client, allow the microphone and talk. Each session writes
`reports/<session_id>.json` with usage, latency and estimated cost (no transcripts or audio).

Synthetic orders for the demo are in `data/orders.json` (order number + last four phone
digits, e.g. 1001 / 4821). LIVE, PAID text checks (ask first):
`uv run python scripts/live_tool_call_compare.py` and `uv run python scripts/live_order_dialogues.py`.

`relayfix` options: `--on YYYY-MM-DD` (price date), `--tier payg|pro|growth|business`;
`project-cost --scenario unoptimized|optimized|hybrid|all --route sip|voice-api --minutes N`.

## Layout

```
config/app.yaml          non-secret settings and model IDs (override: RELAYFIX_<FIELD>, nested "__")
config/pricing.yaml      versioned rates, INR excl. GST, with source and status per entry
src/relayfix_voice/
  config.py              AppConfig (YAML + env) and Secrets (.env, never printed)
  pricing/               registry schema, loader, lookup(sku, date, tier)
  metering/quantities.py Measured: value or UNKNOWN, with basis and source
  metering/ledger.py     UsageEvent, TurnRecord, SessionLedger
  metering/cost.py       session cost lines, projected telephony, duration-weighted aggregate
  metering/report.py     JSON session reports + privacy guard
  projection.py          PRODUCT_CONTEXT cost model, PROJECTED
  cli.py                 the relayfix command
  adapters/              provider builders (STT/LLM/TTS); provider = config change
  pipeline/              metering, turn tracker, stale-audio fence, reply shaping, tool gate
  tools/                 read-only order backend (mock), verification, policy, tool service
  session.py             one call: pipeline, limits, error policy, exactly-once report
  bot.py                 Pipecat runner entry point (browser / SmallWebRTC)
tests/                   offline tests; conftest.py blocks non-loopback network
```

## How numbers are labelled

- **provider_reported / observed**: usage the provider reported, or that we measured.
- **estimated**: derived. All API costs are estimated (usage × registry rate) until
  reconciled with the provider's dashboard or invoice.
- **projected**: scenarios that did not happen, including all telephony for browser sessions.
- **UNKNOWN**: missing usage or rate. Never 0. Totals with an unknown part are marked partial.
