"""Install smoke test: the M1 building blocks import offline at the pinned versions."""

import importlib
import importlib.metadata

import pytest


def test_pinned_pipecat_version() -> None:
    assert importlib.metadata.version("pipecat-ai") == "1.18.0"


@pytest.mark.parametrize(
    ("module", "attribute"),
    [
        ("pipecat.transports.smallwebrtc.transport", "SmallWebRTCTransport"),
        ("pipecat.services.sarvam.stt", "SarvamRealtimeSTTService"),
        ("pipecat.services.sarvam.tts", "SarvamTTSService"),
        ("pipecat.services.sarvam.llm", "SarvamLLMService"),
        ("pipecat.pipeline.worker", "PipelineWorker"),
        ("pipecat.observers.user_bot_latency_observer", "UserBotLatencyObserver"),
        ("pipecat.runner.run", "main"),
    ],
)
def test_m1_building_blocks_import(module: str, attribute: str) -> None:
    assert hasattr(importlib.import_module(module), attribute)
