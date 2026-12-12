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

It overrides private methods (``_disconnect``, ``_handle_session_end``,
``_send_audio_chunk``) of the pinned pipecat-ai version; ``tests/test_adapters.py``
fails if they disappear.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from loguru import logger
from pipecat.frames.frames import Frame, VADUserStartedSpeakingFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService
from pipecat.services.stt_service import STTService
from pipecat.transcriptions.language import Language

from relayfix_voice.config import ConfigError, Secrets, STTConfig

BilledAudioCallback = Callable[[Decimal, str | None], None]
"""Called with (billed seconds, provider request id) once per Sarvam STT session."""

DEFAULT_SESSION_END_WAIT_S = 2.0


class BilledSarvamRealtimeSTTService(SarvamRealtimeSTTService):
    def __init__(
        self,
        *,
        on_billed_audio: BilledAudioCallback | None = None,
        session_end_wait_s: float = DEFAULT_SESSION_END_WAIT_S,
        preroll_ms: int = 0,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._preroll_ms = preroll_ms
        self._recent: deque[bytes] = deque()  # chunks sent, newest last
        self._recent_bytes = 0
        self._on_billed_audio = on_billed_audio
        self._session_end_wait_s = session_end_wait_s
        self._session_end_received = asyncio.Event()
        self._end_sent = False

    def _preroll_limit_bytes(self) -> int:
        return int(self.sample_rate * 2 * self._preroll_ms / 1000)  # 16-bit mono PCM

    async def _send_audio_chunk(self, chunk: bytes) -> None:
        await super()._send_audio_chunk(chunk)
        if self._preroll_ms <= 0 or self._endpointing != "manual":
            return
        self._recent.append(chunk)
        self._recent_bytes += len(chunk)
        limit = self._preroll_limit_bytes()
        while self._recent and self._recent_bytes - len(self._recent[0]) >= limit:
            self._recent_bytes -= len(self._recent.popleft())

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)  # sends speech_start in manual mode
        if isinstance(frame, VADUserStartedSpeakingFrame):
            await self._send_preroll()

    async def _send_preroll(self) -> None:
        """Resend recent audio inside the utterance that speech_start just opened."""
        if self._endpointing != "manual" or self._preroll_ms <= 0 or not self._recent:
            return
        preroll = b"".join(self._recent)
        self._recent.clear()
        self._recent_bytes = 0
        if not self._is_websocket_open():
            return
        try:
            # The parent's method: resent audio must not be buffered again.
            await SarvamRealtimeSTTService._send_audio_chunk(self, preroll)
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
        settings=SarvamRealtimeSTTService.Settings(**settings_kwargs),
        on_billed_audio=on_billed_audio,
    )
