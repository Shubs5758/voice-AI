"""User turn detection strategies, from config.

With ``stt.endpointing: manual`` the pipeline decides when the user has finished: Silero
VAD hears silence, then the local Smart Turn model judges whether the utterance is
complete. When it judges "incomplete", Pipecat waits up to ``stop_secs`` of silence
(default 3 s) before ending the turn anyway. Live 2026-12-13: "Yeah, okay. Thanks." was
judged incomplete and answered after 3.4 s, so the cap is configurable.

With ``stt.endpointing: vad`` the STT service recommends its own (external) strategies;
returning None here leaves them in place, since a bot's strategies replace a service's.
"""

from __future__ import annotations

from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from relayfix_voice.config import AppConfig


def build_user_turn_strategies(cfg: AppConfig) -> UserTurnStrategies | None:
    if cfg.stt.endpointing != "manual":
        return None
    analyzer = LocalSmartTurnAnalyzerV3(
        params=SmartTurnParams(stop_secs=cfg.turn.smart_turn_stop_secs)
    )
    # start=None keeps Pipecat's default start strategies (VAD, then transcription).
    return UserTurnStrategies(stop=[TurnAnalyzerUserTurnStopStrategy(turn_analyzer=analyzer)])
