"""Labelled quantities: a number or UNKNOWN, always with its basis and source.

UNKNOWN is never 0. Arithmetic with an UNKNOWN operand yields UNKNOWN, and a sum's
basis is the weakest of its parts (a sum including an estimate is an estimate).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class Basis(StrEnum):
    """How a number was obtained, strongest first."""

    PROVIDER_REPORTED = "provider_reported"  # the provider told us (e.g. billed audio seconds)
    OBSERVED = "observed"  # we measured it ourselves (e.g. audio bytes sent, characters sent)
    ESTIMATED = "estimated"  # derived from observations plus assumptions (e.g. usage x rate)
    PROJECTED = "projected"  # modelled for a scenario that did not happen (e.g. phone bill)


_STRENGTH = {
    Basis.PROVIDER_REPORTED: 3,
    Basis.OBSERVED: 2,
    Basis.ESTIMATED: 1,
    Basis.PROJECTED: 0,
}


def weakest(*bases: Basis) -> Basis:
    return min(bases, key=_STRENGTH.__getitem__)


def _join_sources(*sources: str) -> str:
    # Flatten earlier joins so a running total names each source once.
    return "+".join(sorted({part for source in sources for part in source.split("+")}))


@dataclass(frozen=True, slots=True)
class Measured:
    """A value with provenance. ``value is None`` means UNKNOWN; ``source`` then says why."""

    value: Decimal | None
    basis: Basis | None
    source: str

    def __post_init__(self) -> None:
        if self.value is None:
            if self.basis is not None:
                raise ValueError("an UNKNOWN quantity has no basis")
            return
        if not isinstance(self.value, Decimal):
            raise TypeError(f"Measured values must be Decimal, got {type(self.value).__name__}")
        if not self.value.is_finite():
            raise ValueError("Measured values must be finite")
        if self.basis is None:
            raise ValueError("a known quantity needs a basis")

    @classmethod
    def known(cls, value: Decimal | int | str, basis: Basis, source: str) -> Measured:
        if isinstance(value, float):
            raise TypeError("pass Decimal, int or str, never float")
        return cls(Decimal(value), basis, source)

    @classmethod
    def unknown(cls, reason: str) -> Measured:
        return cls(None, None, reason)

    @property
    def is_known(self) -> bool:
        return self.value is not None

    def __add__(self, other: Measured) -> Measured:
        if self.value is None:
            return self
        if other.value is None:
            return other
        assert self.basis is not None and other.basis is not None
        return Measured(
            self.value + other.value,
            weakest(self.basis, other.basis),
            _join_sources(self.source, other.source),
        )

    def __sub__(self, other: Measured) -> Measured:
        if self.value is None:
            return self
        if other.value is None:
            return other
        assert self.basis is not None and other.basis is not None
        return Measured(
            self.value - other.value,
            weakest(self.basis, other.basis),
            _join_sources(self.source, other.source),
        )

    def scaled(self, factor: Decimal) -> Measured:
        if self.value is None:
            return self
        return Measured(self.value * factor, self.basis, self.source)

    def downgraded(self, basis: Basis) -> Measured:
        """Same value, labelled no stronger than ``basis``."""
        if self.value is None or self.basis is None:
            return self
        return Measured(self.value, weakest(self.basis, basis), self.source)

    def to_json(self) -> dict[str, str | None]:
        return {
            "value": None if self.value is None else str(self.value),
            "basis": None if self.basis is None else self.basis.value,
            "source": self.source,
        }


def total(items: Iterable[Measured], *, empty_reason: str) -> Measured:
    """Sum; UNKNOWN if there are no items (no data is not zero) or any item is UNKNOWN."""
    result: Measured | None = None
    for item in items:
        result = item if result is None else result + item
    return Measured.unknown(empty_reason) if result is None else result
