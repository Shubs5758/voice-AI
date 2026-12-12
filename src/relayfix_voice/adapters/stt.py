"""Speech-to-text adapters.

``BilledSarvamRealtimeSTTService`` adds one thing to Pipecat's Sarvam realtime service:
it captures the billed audio duration Sarvam reports in ``session.end``
(``audio_duration_s``). Pipecat 1.18.0 sends ``{"event": "end"}`` and closes the socket
immediately, so ``session.end`` is normally lost; this subclass waits briefly for it
first. If it does not arrive, billed seconds stay UNKNOWN and cost falls back to an
estimate from audio sent.

With ``endpointing="manual"`` it also adds a pre-roll. Sarvam's own pre-roll
(``prefix_padding_ms``) applies only to server-side endpointing, and Pipecat sends
``speech_start`` only after local VAD has heard ~0.2 s of speech, so the first word of
every turn was lost (live 2026-12-13: "I want to know..." -> "Want to know...",
"When will it get fixed?" -> "We need. Fixed."). The last ``preroll_ms`` of audio sent
is kept and sent again right after ``speech_start``. That audio is billed twice
(~0.5 s per turn); billed seconds still come from Sarvam, so cost stays exact.

With ``stream_silence=False`` (manual mode only) audio is not streamed while no
utterance is open: it is held as pre-roll and sent when ``speech_start`` opens one.
Sarvam bills streamed audio, silence included (reconciled 2026-12-12), so this bills
roughly speech + pre-roll instead of the whole call. A Sarvam ``ping`` every
``keepalive_s`` keeps the socket open (Sarvam closes it after 60 s without audio).

It overrides private methods (``_disconnect``, ``_handle_session_end``,
``_send_audio_chunk``) of the pinned pipecat-ai version; ``tests/test_adapters.py``
fails if they disappear.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from loguru import logger
from pipecat.frames.frames import Frame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService
from pipecat.services.stt_service import STTService
from pipecat.transcriptions.language import Language

from relayfix_voice.config import ConfigError, Secrets, STTConfig

BilledAudioCallback = Callable[[Decimal, str | None], None]
"""Called with (billed seconds, provider request id) once per Sarvam STT session."""

DEFAULT_SESSION_END_WAIT_S = 2.0
# Sarvam closes a realtime socket after 60 s without audio; ping well inside that.
DEFAULT_KEEPALIVE_S = 20.0


class BilledSarvamRealtimeSTTService(SarvamRealtimeSTTService):
    def __init__(
        self,
        *,
        on_billed_audio: BilledAudioCallback | None = None,
        session_end_wait_s: float = DEFAULT_SESSION_END_WAIT_S,
        preroll_ms: int = 0,
        stream_silence: bool = True,
        keepalive_s: float = DEFAULT_KEEPALIVE_S,
        clock: Callable[[], float] = time.monotonic,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._preroll_ms = preroll_ms
        self._stream_silence = stream_silence
        self._keepalive_s = keepalive_s
        self._clock = clock
        self._recent: deque[bytes] = deque()  # pre-roll ring, newest last
        self._recent_bytes = 0
        self._turn_open = False  # between speech_start and speech_end (manual mode)
        self._last_sent = clock()
        self._on_billed_audio = on_billed_audio
        self._session_end_wait_s = session_end_wait_s
        self._session_end_received = asyncio.Event()
        self._end_sent = False

    @property
    def _holding_silence(self) -> bool:
        """Manual mode with silence suppression, and no utterance open."""
        return self._endpointing == "manual" and not self._stream_silence and not self._turn_open

    def _record_stt_audio_usage(self, audio: bytes | bytearray) -> None:
        """Pipecat counts audio when it reaches the service; we count it when sent.

        Held silence is never sent, and pre-roll is sent (and billed) again, so the
        ledger's "audio sent" must follow the socket, not the input.
        """

    def _count_sent(self, chunk: bytes) -> None:
        super()._record_stt_audio_usage(chunk)

    def _preroll_limit_bytes(self) -> int:
        return int(self.sample_rate * 2 * self._preroll_ms / 1000)  # 16-bit mono PCM

    def _remember(self, chunk: bytes) -> None:
        self._recent.append(chunk)
        self._recent_bytes += len(chunk)
        limit = self._preroll_limit_bytes()
        while self._recent and self._recent_bytes - len(self._recent[0]) >= limit:
            self._recent_bytes -= len(self._recent.popleft())

    async def _send_audio_chunk(self, chunk: bytes) -> None:
        if self._holding_silence:
            # Not streamed, so not billed. Kept only as pre-roll for the next utterance.
            if self._preroll_ms > 0:
                self._remember(chunk)
            if self._clock() - self._last_sent >= self._keepalive_s:
                await self._send_json({"event": "ping"})  # Sarvam's keepalive (Pipecat's choice)
                self._last_sent = self._clock()
            return
        await super()._send_audio_chunk(chunk)
        self._count_sent(chunk)
        self._last_sent = self._clock()
        if self._preroll_ms > 0 and self._endpointing == "manual" and not self._turn_open:
            self._remember(chunk)

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        # The parent sends speech_start / (flush + speech_end) for these in manual mode.
        await super().process_frame(frame, direction)
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._turn_open = True
            await self._send_preroll()
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._turn_open = False

    async def _send_preroll(self) -> None:
        """Send the audio just before speech_start inside the utterance it opened.

        Streaming silence: this audio was already sent once (billed twice).
        Holding silence: it was never sent (billed once).
        """
        if self._endpointing != "manual" or self._preroll_ms <= 0 or not self._recent:
            return
        preroll = b"".join(self._recent)
        self._recent.clear()
        self._recent_bytes = 0
        if not self._is_websocket_open():
            return
        try:
            # The parent's method: pre-roll must not be held or remembered again.
            await SarvamRealtimeSTTService._send_audio_chunk(self, preroll)
            self._count_sent(preroll)
            self._last_sent = self._clock()
        except Exception as exc:  # a lost pre-roll must not break the turn
            logger.warning(f"{self}: pre-roll not sent: {exc}")

    async def _connect_websocket(self) -> None:
        self._session_end_received.clear()
        self._end_sent = False
        await super()._connect_websocket()

    async def _handle_session_end(self, message: dict[str, Any]) -> None:
        seconds = message.get("audio_duration_s")
        if (
            self._on_billed_audio is not None
            and isinstance(seconds, int | float)
            and not isinstance(seconds, bool)
            and seconds >= 0
        ):
            self._on_billed_audio(Decimal(str(seconds)), message.get("request_id"))
        elif self._on_billed_audio is not None:
            logger.warning(f"{self}: session.end without a usable audio_duration_s")
        self._session_end_received.set()
        await super()._handle_session_end(message)

    async def _send_json(self, payload: dict[str, Any]) -> bool:
        # Pipecat's _disconnect sends "end" again after ours; send it only once.
        if payload.get("event") == "end":
            if self._end_sent:
                return False
            self._end_sent = True
        return await super()._send_json(payload)

    async def _disconnect(self) -> None:
        if self._is_websocket_open() and not self._end_sent:
            try:
                await self._flush_audio_buffer()
                await self._send_json({"event": "end"})
                await asyncio.wait_for(
                    self._session_end_received.wait(), timeout=self._session_end_wait_s
                )
            except TimeoutError:
                logger.warning(f"{self}: no session.end within {self._session_end_wait_s}s")
            except Exception as exc:  # never block shutdown on metering
                logger.warning(f"{self}: could not await session.end: {exc}")
        await super()._disconnect()


def _sarvam_language(code: str) -> Language | None:
    if code == "auto":
        return None  # Sarvam detects the language per utterance
    try:
        return Language(code)
    except ValueError as exc:
        raise ConfigError(f"Unsupported STT language code: {code!r}") from exc


def build_sarvam_stt(
    cfg: STTConfig, secrets: Secrets, on_billed_audio: BilledAudioCallback | None = None
) -> STTService:
    settings_kwargs: dict[str, Any] = {
        "model": cfg.model,
        "language": _sarvam_language(cfg.language),
    }
    if cfg.mode is not None:
        settings_kwargs["mode"] = cfg.mode
    return BilledSarvamRealtimeSTTService(
        api_key=secrets.require_sarvam_api_key().get_secret_value(),
        sample_rate=cfg.sample_rate,
        endpointing=cfg.endpointing,
        keyterms=cfg.keyterms,
        preroll_ms=cfg.preroll_ms,
        stream_silence=cfg.stream_silence,
        settings=SarvamRealtimeSTTService.Settings(**settings_kwargs),
        on_billed_audio=on_billed_audio,
    )
