"""Mock order backend over the synthetic ``data/orders.json``."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

from relayfix_voice.tools.models import Order


class MockOrderBackend:
    def __init__(self, data_path: Path, today: Callable[[], date] = date.today) -> None:
        self._raw = {
            str(o["order_id"]): o
            for o in json.loads(Path(data_path).read_text(encoding="utf-8"))["orders"]
        }
        self._today = today
        for raw in self._raw.values():  # fail fast on bad data
            Order.from_offsets(raw, self._today())

    def get_order(self, order_id: str) -> Order | None:
        raw = self._raw.get(order_id)
        return None if raw is None else Order.from_offsets(raw, self._today())
