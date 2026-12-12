# M2 — Cost & observability: baseline

Baseline configuration: Sarvam `saaras:v4` with **server-side endpointing** (`stt.endpointing:
vad`), `sarvam-105b` (`reasoning_effort: none`) / one `-conversations` session,
`bulbul:v4-flash`. 14 live browser sessions on 2026-12-12, one speaker, Windows + Chrome.

Generated with `uv run relayfix report summarize --since 2026-12-12` (reports priced under
registry `2026-12-12.1`). Costs are ESTIMATED; STT and TTS were then reconciled with the Sarvam
dashboard to the paisa, and LLM was not billed (docs/reports/M2_reconciliation.md).

```
Sessions: 14 (5 partial)   Connected: 8.08 min
API cost: INR 9.11 (ESTIMATED)   per connected minute: INR 1.128  (duration-weighted)

Latency (ms, server-side, nearest rank)   n     p50    p95    max
  response (speech end -> bot audio)      29    1607   2091   6340
  interruption (barge-in -> silence)      11      94    188    188

Usage completeness (sessions per basis)
  field                           provider_reported           observed          estimated            unknown
  llm_cached_input_tokens                         0                  9                  0                  5
  llm_input_tokens                                0                  9                  0                  5
  llm_output_tokens                               0                  9                  0                  5
  stt_audio_sent_seconds                          0                 10                  0                  4
  stt_billed_seconds                             14                  0                  0                  0
  tts_chars_cached                                0                 14                  0                  0
  tts_chars_requested                             0                 14                  0                  0
  tts_chars_synthesized                           0                 14                  0                  0
Errors: none
```

## Exit gate (PRODUCT_CONTEXT §8): usage completeness known, costs reproducible, estimates labelled

- **Completeness known:** the table above. STT billed seconds are provider-reported in all 14
  sessions; TTS characters observed in all 14. The 5 sessions with unknown LLM usage made no LLM
  call; they predate the known-zero fix, which now records those as observed 0.
  `stt_audio_sent_seconds` is unknown in 4 sessions where no mic audio reached the server;
  cost does not depend on it while billed seconds are present.
- **Reproducible:** `uv run relayfix report reprice` recomputes every line from the report's own
  usage. All 61 TTS/LLM lines reproduce exactly; the 9 non-zero STT lines differ only by the
  per-session whole-second rounding added in registry `2026-12-12.2` after reconciliation.
  A same-registry mismatch fails the command (exit 1).
- **Labelled:** every usage figure carries its basis and source; every cost is labelled
  estimated; telephony is reported separately as projected.

## Notes

- Percentiles are nearest-rank over all turns pooled; the M1 exit report's p95 (2.01 s) used a
  different rank rule. The 6.34 s maximum is one turn where Sarvam's STT never signalled the end
  of speech and Pipecat's 5 s fallback ended it.
- Latency p50 1.61 s misses the ≤ 1.0 s target on this baseline.

## Experiment: local endpointing (`stt.endpointing: manual`), 2026-12-12

Early M4 work, approved by the user. Local Silero VAD + Smart Turn v3 decide the end of the
user's turn; Pipecat then sends Sarvam `speech_end`. 2 sessions (Hindi, English), 9 turns,
headphones. `uv run relayfix report summarize --since 2026-12-12T23:50`:

| | Baseline (`vad`, 14 sessions) | `manual` (2 sessions) |
|---|---|---|
| Response latency p50 / p95 | 1.61 s / 2.09 s | **0.51 s / 0.86 s** |
| Sarvam final transcript after end of speech | (inside the 1.3–1.8 s wait) | 0.26–0.33 s |
| Errors, empty replies, partial reports | 0 | 0 |
| API cost per connected minute | ₹1.13 | ₹1.60 |

- Meets the ≤ 1.0 s p50 target on this small sample. Each final transcript arrived before the
  turn ended, so the LLM saw complete text.
- Cost per minute rose because faster turns mean more bot speech per minute (more TTS
  characters per minute); cost per turn did not rise. STT billing is unchanged: audio is still
  streamed continuously.
- Not yet tested: noisy rooms, long pauses mid-sentence, laptop speakers (echo).
- Found in the same sessions: the LLM replied in Hindi to English input (English reached it as
  English) and kept offering more help. The prompt was tightened afterwards; not yet re-tested.

