from decimal import Decimal

import pytest

from relayfix_voice.metering.quantities import Basis, Measured, total, weakest


def test_unknown_propagates_through_arithmetic() -> None:
    known = Measured.known(5, Basis.OBSERVED, "a")
    unknown = Measured.unknown("missing")
    assert not (known + unknown).is_known
    assert not (unknown + known).is_known
    assert not (known - unknown).is_known
    assert (known + unknown).source == "missing"


def test_sum_takes_weakest_basis() -> None:
    a = Measured.known(1, Basis.PROVIDER_REPORTED, "a")
    b = Measured.known(2, Basis.ESTIMATED, "b")
    s = a + b
    assert s.value == Decimal(3)
    assert s.basis is Basis.ESTIMATED
    assert weakest(Basis.OBSERVED, Basis.PROJECTED) is Basis.PROJECTED


def test_empty_total_is_unknown_not_zero() -> None:
    result = total([], empty_reason="no events")
    assert result.value is None
    assert result.source == "no events"


def test_explicit_zero_is_known() -> None:
    result = total([Measured.known(0, Basis.OBSERVED, "x")], empty_reason="none")
    assert result.value == Decimal(0)


def test_float_rejected() -> None:
    with pytest.raises(TypeError):
        Measured.known(0.1, Basis.OBSERVED, "x")  # type: ignore[arg-type]


def test_known_needs_basis_and_unknown_has_none() -> None:
    with pytest.raises(ValueError):
        Measured(Decimal(1), None, "x")
    with pytest.raises(ValueError):
        Measured(None, Basis.OBSERVED, "x")


def test_downgrade_never_strengthens() -> None:
    est = Measured.known(1, Basis.ESTIMATED, "x")
    assert est.downgraded(Basis.PROVIDER_REPORTED).basis is Basis.ESTIMATED
    assert est.downgraded(Basis.PROJECTED).basis is Basis.PROJECTED


def test_json_keeps_exact_decimal_as_string() -> None:
    m = Measured.known("0.1", Basis.OBSERVED, "x")
    assert m.to_json() == {"value": "0.1", "basis": "observed", "source": "x"}


def test_running_total_names_each_source_once() -> None:
    a = Measured.known(1, Basis.OBSERVED, "a")
    b = Measured.known(1, Basis.OBSERVED, "b")
    total = a + b + a + b + a
    assert total.source == "a+b"
