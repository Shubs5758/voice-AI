"""Business tools (read-only). Choosing a backend is a config change: ``tools.backend``."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from relayfix_voice.config import ConfigError, ToolsConfig
from relayfix_voice.tools.base import OrderBackend
from relayfix_voice.tools.mock_orders import MockOrderBackend

BACKENDS: dict[str, Callable[..., OrderBackend]] = {
    "mock": lambda cfg, today: MockOrderBackend(cfg.data_path, today=today),
}


def build_order_backend(cfg: ToolsConfig, today: Callable[[], date] = date.today) -> OrderBackend:
    try:
        builder = BACKENDS[cfg.backend]
    except KeyError:
        known = ", ".join(sorted(BACKENDS))
        raise ConfigError(f"No order backend {cfg.backend!r} (known: {known})") from None
    return builder(cfg, today)
