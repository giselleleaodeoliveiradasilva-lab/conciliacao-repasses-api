"""Tests for the `Money` value object (RN-01, RN-02, RN-03)."""

import dataclasses
from decimal import ROUND_UP, Decimal, localcontext
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from conciliacao.domain.errors import (
    CurrencyMismatchError,
    DomainError,
    InvalidAmountError,
    InvalidCurrencyError,
)
from conciliacao.domain.money import Money, round_half_even
from tests.builders import brl

# Two-place decimals, kept well inside realistic monetary ranges.
two_places = st.decimals(
    places=2,
    allow_nan=False,
    allow_infinity=False,
    min_value=Decimal("-1000000000000.00"),
    max_value=Decimal("1000000000000.00"),
)

# ---------------------------------------------------------------- RN-01


def test_rn01_accepts_decimal_with_two_places() -> None:
    # Act
    money = Money(Decimal("10.25"), "BRL")
    # Assert
    assert money.amount == Decimal("10.25")
    assert money.currency == "BRL"


@pytest.mark.parametrize(
    "amount",
    [
        pytest.param(10.25, id="float"),
        pytest.param(10, id="int"),
        pytest.param("10.25", id="str"),
        pytest.param(True, id="bool"),
        pytest.param(None, id="none"),
    ],
)
def test_rn01_rejects_non_decimal_amount(amount: Any) -> None:
    with pytest.raises(InvalidAmountError, match="must be a Decimal"):
        Money(amount, "BRL")


@pytest.mark.parametrize(
    "amount",
    [
        pytest.param(Decimal("0.125"), id="three-places"),
        pytest.param(Decimal("0.001"), id="one-thousandth"),
        pytest.param(Decimal("1E-3"), id="exponent-notation"),
        pytest.param(Decimal("-10.255"), id="negative-three-places"),
        pytest.param(Decimal("10.250"), id="trailing-zero-third-place"),
    ],
)
def test_rn01_rejects_more_than_two_decimal_places_without_rounding(amount: Decimal) -> None:
    with pytest.raises(InvalidAmountError, match="more than 2 decimal places"):
        Money(amount, "BRL")


@pytest.mark.parametrize(
    "amount",
    [
        pytest.param(Decimal("NaN"), id="nan"),
        pytest.param(Decimal("-NaN"), id="negative-nan"),
        pytest.param(Decimal("sNaN"), id="signaling-nan"),
        pytest.param(Decimal("Infinity"), id="infinity"),
        pytest.param(Decimal("-Infinity"), id="negative-infinity"),
    ],
)
def test_rn01_rejects_non_finite_decimal(amount: Decimal) -> None:
    with pytest.raises(InvalidAmountError, match="must be finite"):
        Money(amount, "BRL")


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        pytest.param(Decimal("1.0E+2"), Decimal("100.00"), id="positive-exponent"),
        pytest.param(Decimal("1E+2"), Decimal("100.00"), id="positive-exponent-no-fraction"),
        pytest.param(Decimal("5E-2"), Decimal("0.05"), id="negative-exponent-two-places"),
        pytest.param(Decimal("100"), Decimal("100.00"), id="integer-valued"),
        pytest.param(Decimal("10.5"), Decimal("10.50"), id="one-place"),
    ],
)
def test_rn01_accepts_exponent_or_fewer_places_and_normalizes_to_two_places(
    amount: Decimal, expected: Decimal
) -> None:
    # Act
    money = Money(amount, "BRL")
    # Assert: same value, always exactly two decimal places
    assert money.amount == expected
    assert money.amount.as_tuple().exponent == -2


def test_rn01_accepts_zero() -> None:
    assert str(Money(Decimal("0"), "BRL").amount) == "0.00"


def test_rn01_negative_zero_is_normalized_to_zero() -> None:
    # Act
    money = Money(Decimal("-0.00"), "BRL")
    # Assert
    assert str(money.amount) == "0.00"
    assert money == brl("0.00")


def test_rn01_accepts_negative_amount() -> None:
    assert str(Money(Decimal("-10.25"), "BRL").amount) == "-10.25"


def test_rn01_accepts_very_large_amount_without_precision_loss() -> None:
    # 40 integer digits: beyond the default 28-digit decimal context precision
    big = "1234567890123456789012345678901234567890.99"
    # Act
    money = Money(Decimal(big), "BRL")
    # Assert
    assert str(money.amount) == big


def test_rn01_addition_of_very_large_amounts_is_exact() -> None:
    # Arrange: exact result has 42 significant digits (> default precision of 28) and is
    # not a power of ten, so any rounding by the default context would change it.
    a = brl("1234567890123456789012345678901234567890.12")
    b = brl("0.01")
    # Act
    total = a + b
    # Assert: ...890.12 + 0.01 = ...890.13
    assert str(total.amount) == "1234567890123456789012345678901234567890.13"


def test_rn01_subtraction_of_very_large_amounts_is_exact() -> None:
    # Arrange
    a = brl("10000000000000000000000000000000000000000.00")
    b = brl("0.01")
    # Act
    diff = a - b
    # Assert
    assert str(diff.amount) == "9999999999999999999999999999999999999999.99"


def test_rn01_rn03_results_do_not_depend_on_global_decimal_context() -> None:
    # Arrange: a hostile global context (3 digits, ROUND_UP) would corrupt every result
    with localcontext() as ctx:
        ctx.prec = 3
        ctx.rounding = ROUND_UP
        a = brl("1234.56")
        b = brl("0.01")
        # Act
        total = a + b
        diff = a - b
        built = Money(Decimal("1234.5"), "BRL")
        rounded = round_half_even(Decimal("1234.565"))
    # Assert: values computed by hand
    assert str(total.amount) == "1234.57"  # 1234.56 + 0.01
    assert str(diff.amount) == "1234.55"  # 1234.56 - 0.01
    assert str(built.amount) == "1234.50"
    assert str(rounded) == "1234.56"  # tie, 6 is even


def test_rn01_rn42_rejects_amount_not_representable_with_two_places() -> None:
    # Exponent so large that 2 decimal places would exceed the maximum context precision
    with pytest.raises(InvalidAmountError, match="cannot be represented"):
        Money(Decimal("1E+999999999999999999"), "BRL")


def test_rn03_rn42_round_half_even_rejects_value_not_representable_with_two_places() -> None:
    with pytest.raises(InvalidAmountError, match="cannot be represented"):
        round_half_even(Decimal("1E+999999999999999999"))


def test_rn01_rn02_money_is_immutable() -> None:
    money = brl("10.00")
    with pytest.raises(dataclasses.FrozenInstanceError):
        money.amount = Decimal("20.00")  # type: ignore[misc]


def test_rn01_rn02_errors_are_domain_errors() -> None:
    assert issubclass(InvalidAmountError, DomainError)
    assert issubclass(InvalidCurrencyError, DomainError)
    assert issubclass(CurrencyMismatchError, DomainError)


# ---------------------------------------------------------------- RN-02


@pytest.mark.parametrize("currency", ["BRL", "USD", "EUR", "JPY"])
def test_rn02_accepts_iso_4217_currency_code(currency: str) -> None:
    assert Money(Decimal("1.00"), currency).currency == currency


@pytest.mark.parametrize(
    "currency",
    [
        pytest.param("brl", id="lowercase"),
        pytest.param("Brl", id="mixed-case"),
        pytest.param("BR", id="too-short"),
        pytest.param("BRLL", id="too-long"),
        pytest.param("", id="empty"),
        pytest.param(" BRL", id="leading-space"),
        pytest.param("BRL\n", id="trailing-newline"),
        pytest.param("R$1", id="symbols-and-digits"),
        pytest.param("986", id="numeric-code"),
        pytest.param("ÇÃO", id="non-ascii-letters"),
    ],
)
def test_rn02_rejects_currency_outside_iso_4217_format(currency: str) -> None:
    with pytest.raises(InvalidCurrencyError, match="ISO 4217"):
        Money(Decimal("1.00"), currency)


def test_rn02_rejects_non_str_currency() -> None:
    bad: Any = 986
    with pytest.raises(InvalidCurrencyError, match="ISO 4217"):
        Money(Decimal("1.00"), bad)


def test_rn02_adds_same_currency() -> None:
    assert brl("10.25") + brl("0.75") == brl("11.00")  # 10.25 + 0.75


def test_rn02_subtracts_same_currency() -> None:
    assert brl("10.25") - brl("0.26") == brl("9.99")  # 10.25 - 0.26


def test_rn02_subtraction_can_produce_negative_result() -> None:
    assert brl("1.00") - brl("1.50") == brl("-0.50")  # 1.00 - 1.50


@pytest.mark.parametrize(
    "operation",
    [
        pytest.param(lambda a, b: a + b, id="add"),
        pytest.param(lambda a, b: a - b, id="sub"),
        pytest.param(lambda a, b: a < b, id="lt"),
        pytest.param(lambda a, b: a <= b, id="le"),
        pytest.param(lambda a, b: a > b, id="gt"),
        pytest.param(lambda a, b: a >= b, id="ge"),
    ],
)
def test_rn02_operations_between_different_currencies_raise(operation: Any) -> None:
    # Arrange
    a = Money(Decimal("1.00"), "BRL")
    b = Money(Decimal("1.00"), "USD")
    # Act / Assert
    with pytest.raises(CurrencyMismatchError, match=r"BRL.*USD"):
        operation(a, b)


@pytest.mark.parametrize(
    "operation",
    [
        pytest.param(lambda a, b: a + b, id="add"),
        pytest.param(lambda a, b: a - b, id="sub"),
        pytest.param(lambda a, b: a < b, id="lt"),
        pytest.param(lambda a, b: a <= b, id="le"),
        pytest.param(lambda a, b: a > b, id="gt"),
        pytest.param(lambda a, b: a >= b, id="ge"),
        pytest.param(lambda a, b: b + a, id="radd"),
        pytest.param(lambda a, b: b - a, id="rsub"),
    ],
)
def test_rn01_rn02_operations_with_non_money_are_not_supported(operation: Any) -> None:
    with pytest.raises(TypeError):
        operation(brl("1.00"), Decimal("1.00"))


def test_rn02_money_never_equals_plain_decimal() -> None:
    assert brl("1.00") != Decimal("1.00")


def test_rn02_same_amount_different_currency_is_not_equal() -> None:
    assert Money(Decimal("1.00"), "BRL") != Money(Decimal("1.00"), "USD")


@pytest.mark.parametrize(
    ("smaller", "larger"),
    [
        pytest.param("9.99", "10.00", id="one-cent"),
        pytest.param("-0.01", "0.00", id="negative-vs-zero"),
    ],
)
def test_rn02_orders_same_currency_amounts(smaller: str, larger: str) -> None:
    # Arrange
    a, b = brl(smaller), brl(larger)
    # Assert
    assert a < b
    assert a <= b
    assert b > a
    assert b >= a
    assert not a > b
    assert not b < a


def test_rn02_equal_amounts_compare_equal_and_hash_equal() -> None:
    # Arrange: same value written differently
    a = Money(Decimal("10.5"), "BRL")
    b = Money(Decimal("1.050E+1"), "BRL")
    # Assert
    assert a == b
    assert hash(a) == hash(b)
    assert a <= b
    assert a >= b
    assert len({a, b}) == 1


@given(a=two_places, b=two_places)
def test_rn02_property_add_then_subtract_returns_original(a: Decimal, b: Decimal) -> None:
    assert Money(a, "BRL") + Money(b, "BRL") - Money(b, "BRL") == Money(a, "BRL")


@given(a=two_places, b=two_places)
def test_rn02_property_addition_is_commutative(a: Decimal, b: Decimal) -> None:
    assert Money(a, "BRL") + Money(b, "BRL") == Money(b, "BRL") + Money(a, "BRL")


@given(a=two_places, b=two_places)
def test_rn01_rn02_property_results_always_have_two_places(a: Decimal, b: Decimal) -> None:
    # Act
    total = Money(a, "BRL") + Money(b, "BRL")
    diff = Money(a, "BRL") - Money(b, "BRL")
    # Assert
    assert total.amount.as_tuple().exponent == -2
    assert diff.amount.as_tuple().exponent == -2


# ---------------------------------------------------------------- RN-03


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param("0.125", "0.12", id="tie-rounds-down-to-even"),
        pytest.param("0.135", "0.14", id="tie-rounds-up-to-even"),
        pytest.param("0.1251", "0.13", id="just-above-tie"),
        pytest.param("0.1249", "0.12", id="just-below-tie"),
        pytest.param("-0.125", "-0.12", id="negative-tie-to-even"),
        pytest.param("-0.135", "-0.14", id="negative-tie-away-to-even"),
        pytest.param("-0.1251", "-0.13", id="negative-just-above-tie"),
        pytest.param("0.12", "0.12", id="no-rounding-needed"),
        pytest.param("7", "7.00", id="integer"),
        pytest.param("1.99000000", "1.99", id="exact-with-trailing-zeros"),
    ],
)
def test_rn03_round_half_even_to_two_places(value: str, expected: str) -> None:
    # Act
    result = round_half_even(Decimal(value))
    # Assert: compare strings to also check the exponent (exactly two places)
    assert str(result) == expected


def test_rn03_round_half_even_keeps_precision_of_very_large_values() -> None:
    # 40 integer digits: default context (prec=28) would fail or lose digits
    value = Decimal("1234567890123456789012345678901234567890.125")
    assert str(round_half_even(value)) == "1234567890123456789012345678901234567890.12"


def test_rn03_round_half_even_negative_zero_result_is_zero() -> None:
    assert str(round_half_even(Decimal("-0.001"))) == "0.00"


def test_rn03_round_half_even_has_no_tie_bias() -> None:
    # ADR-0002: 0.125 + 0.135 = 0.26 exact; HALF_EVEN gives 0.12 + 0.14 = 0.26
    total = round_half_even(Decimal("0.125")) + round_half_even(Decimal("0.135"))
    assert total == Decimal("0.26")


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(Decimal("NaN"), id="nan"),
        pytest.param(Decimal("sNaN"), id="signaling-nan"),
        pytest.param(Decimal("Infinity"), id="infinity"),
    ],
)
def test_rn03_round_half_even_rejects_non_finite(value: Decimal) -> None:
    with pytest.raises(InvalidAmountError, match="must be finite"):
        round_half_even(value)


@pytest.mark.parametrize(
    "value",
    [pytest.param(0.125, id="float"), pytest.param(1, id="int")],
)
def test_rn01_rn03_round_half_even_rejects_non_decimal(value: Any) -> None:
    with pytest.raises(InvalidAmountError, match="must be a Decimal"):
        round_half_even(value)


def test_rn03_rounded_value_builds_valid_money() -> None:
    # Arrange: intermediate value with full precision (e.g. a future RN-04 fee)
    intermediate = Decimal("1.990050")
    # Act
    money = Money(round_half_even(intermediate), "BRL")
    # Assert
    assert money == brl("1.99")


@given(
    value=st.decimals(
        places=6,
        allow_nan=False,
        allow_infinity=False,
        min_value=Decimal("-1000000000.000000"),
        max_value=Decimal("1000000000.000000"),
    )
)
def test_rn03_property_rounding_is_within_half_cent_and_has_two_places(value: Decimal) -> None:
    # Act
    result = round_half_even(value)
    # Assert
    assert result.as_tuple().exponent == -2
    assert abs(result - value) <= Decimal("0.005")
