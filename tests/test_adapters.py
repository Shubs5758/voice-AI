import asyncio
import json
from decimal import Decimal
from pathlib import Path

import pytest
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transcriptions.language import Language
from websockets.protocol import State

from relayfix_voice.adapters import build_llm, build_stt, build_tts
from relayfix_voice.adapters.stt import BilledSarvamRealtimeSTTService
from relayfix_voice.config import ConfigError, Secrets, load_app_config

FAKE_KEY = "test-key-not-real"


@pytest.fixture
def cfg(project_root: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(project_root)
    return load_app_config()


@pytest.fixture
def secrets(monkeypatch: pytest.MonkeyPatch) -> Secrets:
    monkeypatch.setenv("SARVAM_API_KEY", FAKE_KEY)
    return Secrets(_env_file=None)


def test_builders_construct_offline_with_configured_models(cfg, secrets) -> None:
    stt = build_stt(cfg.stt, secrets)
    llm = build_llm(cfg.llm, secrets)
    tts = build_tts(cfg.tts, secrets)
    assert isinstance(stt, BilledSarvamRealtimeSTTService)
    assert stt._settings.model == "saaras:v4"
    expected = None if cfg.stt.language == "auto" else Language(cfg.stt.language)
    assert stt._settings.language == expected  # None = Sarvam auto-detects per utterance
    assert stt._settings.mode == "codemix"
    assert llm._settings.model == "sarvam-105b"
    assert llm._settings.max_tokens == 300
    assert "never guess or invent" in llm._settings.system_instruction.lower()
    assert isinstance(tts, SarvamTTSService)
    assert tts._settings.model == "bulbul:v4-flash"  # not Pipecat's bulbul:v3 default


def test_stt_auto_language_means_detection(cfg, secrets) -> None:
    stt = build_stt(cfg.stt.model_copy(update={"language": "auto"}), secrets)
    assert stt._settings.language is None


def test_explicit_voice_is_passed(cfg, secrets) -> None:
    tts = build_tts(cfg.tts.model_copy(update={"voice": "simran_en_customer"}), secrets)
    assert tts._settings.voice == "simran_en_customer"


def test_unknown_provider_is_config_error(cfg, secrets) -> None:
    with pytest.raises(ConfigError, match="No LLM adapter for provider 'acme'"):
        build_llm(cfg.llm.model_copy(update={"provider": "acme"}), secrets)


def test_bad_language_is_config_error(cfg, secrets) -> None:
    with pytest.raises(ConfigError, match="language"):
        build_tts(cfg.tts.model_copy(update={"language": "xx-YY"}), secrets)


def test_missing_key_fails_before_any_connection(cfg) -> None:
    with pytest.raises(ConfigError, match="SARVAM_API_KEY"):
        build_stt(cfg.stt, Secrets(_env_file=None))


def test_overridden_private_methods_still_exist() -> None:
    # The billed-seconds subclass depends on these pipecat-ai 1.18.0 internals.
    for name in (
        "_disconnect",
        "_handle_session_end",
        "_send_json",
        "_flush_audio_buffer",
        "_send_audio_chunk",
    ):
        assert callable(getattr(SarvamRealtimeSTTService, name, None)), name


# ----------------------------------------------------------- billed seconds capture


class FakeWebSocket:
    def __init__(self) -> None:
        self.state = State.OPEN
        self.sent: list[dict] = []

    async def send(self, data: str) -> None:
        self.sent.append(json.loads(data))

    async def close(self) -> None:
        self.state = State.CLOSED


def _service(**kwargs) -> BilledSarvamRealtimeSTTService:
    return BilledSarvamRealtimeSTTService(api_key=FAKE_KEY, sample_rate=16000, **kwargs)


@pytest.fixture
def quiet_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the parent's session.end handling, which needs a running pipeline."""

    async def noop(self, message):
        return None

    monkeypatch.setattr(SarvamRealtimeSTTService, "_handle_session_end", noop)


async def test_session_end_reports_billed_seconds(quiet_parent) -> None:
    seen: list[tuple[Decimal, str | None]] = []
    svc = _service(on_billed_audio=lambda s, rid: seen.append((s, rid)))
    await svc._handle_session_end({"audio_duration_s": 42.5, "request_id": "req-1"})
    assert seen == [(Decimal("42.5"), "req-1")]


@pytest.mark.parametrize("bad", [None, "12", True, -1])
async def test_unusable_duration_is_not_reported(quiet_parent, bad) -> None:
    seen: list = []
    svc = _service(on_billed_audio=lambda s, rid: seen.append(s))
    await svc._handle_session_end({"audio_duration_s": bad})
    assert seen == []


async def test_disconnect_waits_for_session_end_and_sends_end_once(quiet_parent) -> None:
    seen: list[Decimal] = []
    svc = _service(on_billed_audio=lambda s, rid: seen.append(s), session_end_wait_s=2.0)
    ws = FakeWebSocket()
    svc._websocket = ws

    async def server_replies() -> None:
        while not ws.sent:
            await asyncio.sleep(0.01)
        await svc._handle_session_end({"audio_duration_s": 7, "request_id": "r"})

    reply = asyncio.create_task(server_replies())
    await svc._disconnect()
    await reply
    assert seen == [Decimal(7)]
    assert [m for m in ws.sent if m.get("event") == "end"] == [{"event": "end"}]
    assert ws.state is State.CLOSED


async def test_disconnect_gives_up_after_timeout(quiet_parent) -> None:
    seen: list = []
    svc = _service(on_billed_audio=lambda s, rid: seen.append(s), session_end_wait_s=0.05)
    svc._websocket = FakeWebSocket()
    await asyncio.wait_for(svc._disconnect(), timeout=2)  # must not hang
    assert seen == []  # billed seconds stay UNKNOWN; cost falls back to an estimate


@pytest.mark.parametrize("mode", ["vad", "manual"])
def test_stt_endpointing_comes_from_config(cfg, secrets, mode) -> None:
    stt = build_stt(cfg.stt.model_copy(update={"endpointing": mode}), secrets)
    assert stt._endpointing == mode


def test_configured_endpointing_is_a_known_mode(cfg) -> None:
    # Baseline was "vad" (M1); "manual" is the approved latency experiment.
    assert cfg.stt.endpointing in {"vad", "manual"}


def test_keyterms_reach_the_stt_service(cfg, secrets) -> None:
    stt = build_stt(cfg.stt.model_copy(update={"keyterms": ["order", "refund"]}), secrets)
    assert stt._keyterms == ["order", "refund"]


def test_configured_keyterms_fit_sarvam_limits(cfg) -> None:
    terms = cfg.stt.keyterms or []
    assert len(terms) <= 50 and all(0 < len(t) <= 64 for t in terms)


# ------------------------------------------------------------------ manual pre-roll

CHUNK_50MS = b"\x01\x00" * 800  # 50 ms of 16 kHz 16-bit mono


def _audio_messages(ws: FakeWebSocket) -> list[bytes]:
    import base64

    return [base64.b64decode(m["audio"]) for m in ws.sent if m.get("event") == "audio_input"]


async def test_preroll_resends_last_half_second_once() -> None:
    svc = _service(endpointing="manual", preroll_ms=500)
    svc._sample_rate = 16000
    ws = FakeWebSocket()
    svc._websocket = ws
    for _ in range(20):  # one second of audio
        await svc._send_audio_chunk(CHUNK_50MS)
    await svc._send_preroll()
    *live, preroll = _audio_messages(ws)
    assert len(live) == 20
    assert len(preroll) == 10 * len(CHUNK_50MS)  # the last 0.5 s
    await svc._send_preroll()  # nothing new buffered: no second resend
    assert len(_audio_messages(ws)) == 21


async def test_no_preroll_with_server_endpointing() -> None:
    svc = _service(endpointing="vad", preroll_ms=500)
    svc._sample_rate = 16000
    ws = FakeWebSocket()
    svc._websocket = ws
    for _ in range(20):
        await svc._send_audio_chunk(CHUNK_50MS)
    await svc._send_preroll()
    assert len(_audio_messages(ws)) == 20


def test_configured_preroll_reaches_the_service(cfg, secrets) -> None:
    stt = build_stt(cfg.stt, secrets)
    assert stt._preroll_ms == cfg.stt.preroll_ms


# ------------------------------------------------------- silence suppression (M4 experiment)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _holding_service(clock: FakeClock) -> tuple[BilledSarvamRealtimeSTTService, FakeWebSocket]:
    svc = _service(endpointing="manual", preroll_ms=500, stream_silence=False, clock=clock)
    svc._sample_rate = 16000
    ws = FakeWebSocket()
    svc._websocket = ws
    return svc, ws


async def test_silence_is_held_not_streamed() -> None:
    svc, ws = _holding_service(FakeClock())
    for _ in range(40):  # two seconds with no utterance open
        await svc._send_audio_chunk(CHUNK_50MS)
    assert _audio_messages(ws) == []


async def test_utterance_gets_preroll_once_then_live_audio() -> None:
    svc, ws = _holding_service(FakeClock())
    for _ in range(40):
        await svc._send_audio_chunk(CHUNK_50MS)
    svc._turn_open = True  # what VADUserStartedSpeakingFrame does after speech_start
    await svc._send_preroll()
    for _ in range(4):
        await svc._send_audio_chunk(CHUNK_50MS)
    preroll, *live = _audio_messages(ws)
    assert len(preroll) == 10 * len(CHUNK_50MS)  # only the last 0.5 s, sent once
    assert len(live) == 4
    svc._turn_open = False  # VADUserStoppedSpeakingFrame
    await svc._send_audio_chunk(CHUNK_50MS)
    assert len(_audio_messages(ws)) == 5  # held again


async def test_keepalive_ping_while_holding_silence() -> None:
    clock = FakeClock()
    svc, ws = _holding_service(clock)
    await svc._send_audio_chunk(CHUNK_50MS)
    assert not [m for m in ws.sent if m.get("event") == "ping"]
    clock.now += 21
    await svc._send_audio_chunk(CHUNK_50MS)
    await svc._send_audio_chunk(CHUNK_50MS)
    assert [m["event"] for m in ws.sent] == ["ping"]  # one ping, no audio


async def test_streaming_mode_still_streams_everything() -> None:
    svc = _service(endpointing="manual", preroll_ms=500, stream_silence=True)
    svc._sample_rate = 16000
    ws = FakeWebSocket()
    svc._websocket = ws
    for _ in range(10):
        await svc._send_audio_chunk(CHUNK_50MS)
    assert len(_audio_messages(ws)) == 10


def test_configured_stream_silence_reaches_the_service(cfg, secrets) -> None:
    stt = build_stt(cfg.stt, secrets)
    assert stt._stream_silence == cfg.stt.stream_silence


async def test_audio_sent_counts_what_reaches_the_socket() -> None:
    svc, _ = _holding_service(FakeClock())
    svc._record_stt_audio_usage(CHUNK_50MS * 40)  # Pipecat's input-side count: ignored
    for _ in range(40):
        await svc._send_audio_chunk(CHUNK_50MS)  # held
    assert svc._stt_usage_pending_seconds == 0
    svc._turn_open = True
    await svc._send_preroll()
    await svc._send_audio_chunk(CHUNK_50MS)
    assert svc._stt_usage_pending_seconds == pytest.approx(0.55)
