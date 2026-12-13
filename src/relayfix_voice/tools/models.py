"""Order domain types. Read-only: nothing here can change an order."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum


class OrderStatus(StrEnum):
    PLACED = "placed"
    PACKED = "packed"
    DISPATCHED = "dispatched"
    OUT_FOR_DELIVERY = "out_for_delivery"
    DELAYED = "delayed"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    RETURNED = "returned"


@dataclass(frozen=True, slots=True)
class Order:
    order_id: str
    phone_last4: str  # verification only; never returned to the LLM
    status: OrderStatus
    items: tuple[str, ...]
    placed_on: date
    eta: date | None = None
    dispatched_on: date | None = None
    delivered_on: date | None = None
    cancelled_on: date | None = None
    returned_on: date | None = None
    courier: str | None = None
    delay_reason: str | None = None
    extra: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_offsets(cls, raw: dict, today: date) -> Order:
        """Build from the synthetic JSON, whose dates are day offsets from ``today``."""

        def day(key: str) -> date | None:
            offset = raw.get(f"{key}_day")
            return None if offset is None else today + timedelta(days=int(offset))

        placed = day("placed")
        if placed is None:
            raise ValueError(f"order {raw.get('order_id')}: placed_day is required")
        return cls(
            order_id=str(raw["order_id"]),
            phone_last4=str(raw["phone_last4"]),
            status=OrderStatus(raw["status"]),
            items=tuple(raw["items"]),
            placed_on=placed,
            eta=day("eta"),
            dispatched_on=day("dispatched"),
            delivered_on=day("delivered"),
            cancelled_on=day("cancelled"),
            returned_on=day("returned"),
            courier=raw.get("courier"),
            delay_reason=raw.get("delay_reason"),
        )
