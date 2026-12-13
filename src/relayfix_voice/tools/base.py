"""Business-tool backend interface. Read-only by construction: it has no write methods.

Write operations (cancel, refund, payment) need identity checks, deterministic policy,
explicit confirmation, idempotency and an audit trail (PRODUCT_CONTEXT §1). They are out of
scope for the prototype; do not add them here.
"""

from __future__ import annotations

from typing import Protocol

from relayfix_voice.tools.models import Order


class OrderBackend(Protocol):
    def get_order(self, order_id: str) -> Order | None:
        """Return the order, or None if no such order exists."""
        ...
