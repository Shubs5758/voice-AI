from pathlib import Path

import pytest
from pipecat.runner.types import RunnerArguments, SmallWebRTCRunnerArguments

from relayfix_voice import bot as bot_module
from relayfix_voice.config import ConfigError, Secrets


@pytest.fixture(autouse=True)
def _in_project_root(project_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project_root)
    # Never read the developer's real .env in tests.
    monkeypatch.setattr(bot_module, "Secrets", lambda: Secrets(_env_file=None))


def test_bot_entry_point_is_discoverable_by_pipecat_runner() -> None:
    assert callable(bot_module.bot)
    assert callable(bot_module.main)


async def test_rejects_non_webrtc_transport() -> None:
    with pytest.raises(ConfigError, match="-t webrtc"):
        await bot_module.bot(RunnerArguments())


async def test_refuses_to_start_without_api_key() -> None:
    args = SmallWebRTCRunnerArguments(webrtc_connection=object())
    with pytest.raises(ConfigError, match="SARVAM_API_KEY"):
        await bot_module.bot(args)


def test_utf8_console_survives_cp1252_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import sys

    raw = io.BytesIO()
    cp1252 = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", cp1252)
    bot_module._utf8_console()
    print("\u256d\u2500\u256e")  # the dev-runner banner characters
    sys.stdout.flush()
    assert raw.getvalue().decode("utf-8").strip() == "\u256d\u2500\u256e"
