"""Browser voice demo (M1; read-only order tools from M3 when ``tools.enabled``).

Run from the project root (config paths are relative to it):

    uv run python -m relayfix_voice.bot -t webrtc

then open http://localhost:7860/client and allow the microphone. Every session writes
``reports/<session_id>.json``. This makes LIVE, PAID Sarvam API calls.
"""

from __future__ import annotations

import sys

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments, SmallWebRTCRunnerArguments
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

from relayfix_voice.adapters import build_llm, build_stt, build_tts
from relayfix_voice.config import ConfigError, Secrets, load_app_config
from relayfix_voice.pipeline.empty_reply_guard import EmptyReplyGuard
from relayfix_voice.pipeline.offer_trimmer import OfferTrimmer
from relayfix_voice.pipeline.order_tools import build_tools_schema
from relayfix_voice.pipeline.reply_language import ReplyLanguageHint
from relayfix_voice.pipeline.script_fold import GujaratiToDevanagari
from relayfix_voice.pipeline.stale_audio_guard import StaleAudioGuard
from relayfix_voice.pipeline.tool_gate import OrderNumberToolGate
from relayfix_voice.pipeline.turn_strategies import build_user_turn_strategies
from relayfix_voice.pricing import load_registry
from relayfix_voice.session import Services, VoiceSession
from relayfix_voice.tools import build_order_backend
from relayfix_voice.tools.service import OrderTools
from relayfix_voice.tools.verification import CallerVerifier


async def bot(runner_args: RunnerArguments) -> None:
    if not isinstance(runner_args, SmallWebRTCRunnerArguments):
        raise ConfigError("M1 supports the browser transport only: run with -t webrtc")

    cfg = load_app_config()
    secrets = Secrets()
    secrets.require_sarvam_api_key()  # fail before any connection is made
    registry = load_registry(cfg.pricing_registry_path)

    session = VoiceSession(cfg, registry)
    services = Services(
        stt=build_stt(cfg.stt, secrets, on_billed_audio=session.on_billed_audio),
        llm=build_llm(cfg.llm, secrets, on_event=session.on_tool_event),
        tts=build_tts(cfg.tts, secrets),
    )
    transport = SmallWebRTCTransport(
        webrtc_connection=runner_args.webrtc_connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )
    context = LLMContext()
    if cfg.tools.enabled:  # read-only order tools, one verifier per call
        order_tools = OrderTools(
            build_order_backend(cfg.tools),
            CallerVerifier(cfg.tools.max_verification_failures),
            on_event=session.on_tool_event,
        )
        context = LLMContext(tools=build_tools_schema(order_tools, session.on_tool_event))
    aggregators = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(),
            user_turn_strategies=build_user_turn_strategies(cfg),
        ),
    )
    script_fold = (
        [GujaratiToDevanagari(on_fold=session.on_script_folded)]
        if cfg.stt.fold_gujarati_to_devanagari
        else []
    )
    worker = session.build_worker(
        [
            transport.input(),
            services.stt,
            *script_fold,
            aggregators.user(),
            ReplyLanguageHint(on_choice=session.on_reply_language),
            *(
                [OrderNumberToolGate(on_required=session.on_tool_required)]
                if cfg.tools.enabled
                else []
            ),
            services.llm,
            EmptyReplyGuard(cfg.session.empty_reply_message, on_empty=session.on_empty_reply),
            OfferTrimmer(on_trim=session.on_offer_trimmed),
            services.tts,
            StaleAudioGuard(on_drop=session.on_stale_audio_dropped),
            transport.output(),
            aggregators.assistant(),
        ],
        services,
    )

    @transport.event_handler("on_client_connected")
    async def _on_connected(_transport, _client) -> None:
        await session.handle_client_connected()

    @transport.event_handler("on_client_disconnected")
    async def _on_disconnected(_transport, _client) -> None:
        await session.handle_client_disconnected()

    await session.run(worker, handle_sigint=runner_args.handle_sigint)


def _utf8_console() -> None:
    """Pipecat's dev-runner banner prints box-drawing characters; on Windows a cp1252
    stdout (e.g. when redirected to a file) raises UnicodeEncodeError at startup."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower() != "utf-8":
            stream.reconfigure(encoding="utf-8", errors="replace")


def main() -> None:
    from pipecat.runner.run import main as runner_main

    _utf8_console()
    runner_main()


if __name__ == "__main__":
    main()
