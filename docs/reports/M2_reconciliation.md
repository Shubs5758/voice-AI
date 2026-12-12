# Reconciliation: metered usage vs Sarvam usage dashboard

## 2026-12-12 (IST day), 14 live browser sessions

Source: Sarvam usage CSV for 2026-12-12, product `sarvam-api-platform`, all models (exported
by the user). Ours: `uv run relayfix report totals --since 2026-12-12`, registry `2026-12-12.1`.

| Service | Dashboard | Ours (before fix) | Result |
|---|---|---|---|
| STT `saaras:v4`, realtime streaming | 429 s, ₹3.50 | 426.14 s, ₹3.48 | Explained, fixed (below) |
| TTS `bulbul:v4-flash`, WebSocket | 2,779 characters, ₹5.56 | 2,779 characters, ₹5.56 | Exact match |
| LLM `sarvam-105b` / `-conversations` | not billed | 12,785 input (incl. cached) / 2,010 output tokens, ₹0.07 est. | Not billed (below) |

**STT:** the dashboard bills each streaming session rounded **up** to a whole second. Rounding
each session's provider-reported `audio_duration_s` up gives exactly 429 s (plain rounding gives
428). The cost code now applies the registry's 1-second increment to provider-reported seconds
too (registry `2026-12-12.2`). Rate check: 429 s × ₹0.49/min = ₹3.5035, shown as ₹3.50.

This also settles silence billing: `audio_duration_s` equals the audio streamed, silence
included, and the dashboard bills it. A session whose browser mic stopped was billed only the
13.8 s it streamed, not its 46 s connected.

**TTS:** Pipecat's metered characters match Sarvam's count exactly, Devanagari included.

**LLM: not billed.** The dashboard's usage breakdown (checked by the user, all services) lists
only STT and TTS, although 9 of the 14 sessions made LLM calls (`sarvam-105b` and
`-conversations`). So no LLM charge appeared on 2026-12-12. Sarvam's pricing page lists
introductory LLM rates, and the reason for the missing charge is not documented, so the
registry keeps those rates and reports stay conservative: LLM cost is an **estimate that
overstates the observed bill** by ₹0.07 of ₹9.14 today (under 1%). Re-check on each
reconciliation, and before relying on it after the introductory period ends (2026-12-31).

**Totals:** STT + TTS after the rounding fix: ₹3.5035 + ₹5.5580 = ₹9.0615, dashboard ₹9.06
(₹3.50 + ₹5.56): **matches to the paisa**. Our full estimate is ₹9.14 including ₹0.07 of LLM
that the dashboard does not show (₹9.11 before the fix).

## Follow-up 2026-12-13: manual endpointing changes what is billed

Dashboard CSVs for 2026-12-12 and 2026-12-13 (IST days), compared with `relayfix report totals`.

| Window (IST) | Endpointing | Sessions | Turns | `session.end` total | Dashboard |
|---|---|---|---|---|---|
| 12-12, 15:07–15:41 | vad (server) | 14 | – | 429 s (ceil per session) | 429 s ✓ |
| 12-12, 23:50–23:56 | manual, silence streamed | 3 | 12 | 111 s | 24 s |
| 12-13, 00:04–01:57 | manual (6 streamed silence, 2 `stream_silence: false`) | 8 | 29 | 239 s | 44 s |

**Finding:** with `endpointing: manual` Sarvam bills only the audio between `speech_start` and
`speech_end`, about the caller's speaking time (≈1.5–2 s per short turn here), not the audio
streamed. `session.end.audio_duration_s` still reports everything streamed, so it overstates
the bill in that mode. Sarvam's docs do not describe this; it is observed on two days' CSVs.

Consequences:
- Most of the STT saving came from switching to manual endpointing (done for latency), before
  silence suppression. Observed STT on 2026-12-13: ₹0.36 for about 6.5 connected minutes.
- `stt.stream_silence: false` (send only speech + 0.5 s pre-roll) makes what we send equal what
  is billed: the two suppression sessions reported 9.9 s and 7.03 s. It also stops depending on
  undocumented provider behaviour. Kept on.
- With manual endpointing and silence streamed, reports now record `session.end` seconds as
  `estimated` (`...audio_duration_s.upper_bound`), not `provider_reported`.
- The per-session split of the 44 s is not visible on the dashboard (daily totals only), so the
  suppression sessions are consistent with the total, not individually verified.

**TTS on 2026-12-13:** dashboard 2,162 characters, reports 2,048. The difference is 114 = 3 ×
the 38-character greeting: three connections synthesized the greeting but wrote no report. One
is confirmed (a 2 s reconnect at 01:51 whose report the privacy check rejected; bug fixed:
repeated source labels made the total's source exceed the free-text limit). The other two are
probably the same bug on the earlier server run, whose log was deleted. Not verified.

**LLM:** still no LLM rows on either day.

