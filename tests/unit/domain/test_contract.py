"""Tests for `Contract`, expected net amount, amount comparison and contract selection.

Rules: RN-04 (expected net amount), RN-05 (amount comparison), RN-06 (active contract).
"""

import dataclasses
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import ROUND_UP, Decimal, localcontext
from typing import Any

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from conciliacao.domain.contract import (
    Contract,
    expected_net_amount,
    net_amounts_match,
    select_active_contract,
)
from conciliacao.domain.errors import (
    AmbiguousContractError,
    ContractNotFoundError,
    CurrencyMismatchError,
    DomainError,
    InvalidContractError,
    InvalidCurrencyError,
    InvalidFeeRateError,
    NonPositiveNetAmountError,
)
from conciliacao.domain.money import Money
from tests.builders import brl, make_contract

# ================================================================ RN-04 — fee rate validation


@pytest.mark.parametrize(
    "fee_rate",
    [
        pytest.param(Decimal("0"), id="zero"),
        pytest.param(Decimal("0.0199"), id="typical"),
        pytest.param(Decimal("0.123456"), id="six-places"),
        pytest.param(Decimal("0.999999"), id="largest-below-one"),
        pytest.param(Decimal("1E-6"), id="exponent-six-places"),
    ],
)
def test_rn04_accepts_fee_rate_with_up_to_six_places_between_zero_and_one(
    fee_rate: Decimal,
) -> None:
    # Act
    contract = make_contract(fee_rate=fee_rate)
    # Assert
    assert contract.fee_rate == fee_rate


@pytest.mark.parametrize(
    "fee_rate",
    [
        pytest.param(Decimal("0.1234567"), id="seven-places"),
        pytest.param(Decimal("0.0199000"), id="trailing-zero-seventh-place"),
        pytest.param(Decimal("1E-7"), id="exponent-seven-places"),
    ],
)
def test_rn04_rejects_fee_rate_with_more_than_six_places(fee_rate: Decimal) -> None:
    with pytest.raises(InvalidFeeRateError, match="more than 6 decimal places"):
        make_contract(fee_rate=fee_rate)


@pytest.mark.parametrize(
    "fee_rate",
    [
        pytest.param(Decimal("1"), id="one"),
        pytest.param(Decimal("1.000000"), id="one-six-places"),
        pytest.param(Decimal("1.5"), id="above-one"),
        pytest.param(Decimal("-0.000001"), id="negative"),
    ],
)
def test_rn04_rejects_fee_rate_outside_zero_inclusive_one_exclusive(fee_rate: Decimal) -> None:
    with pytest.raises(InvalidFeeRateError, match=r"0 <= fee_rate < 1"):
        make_contract(fee_rate=fee_rate)


@pytest.mark.parametrize(
    "fee_rate",
    [
        pytest.param(0.0199, id="float"),
        pytest.param(0, id="int"),
        pytest.param("0.0199", id="str"),
        pytest.param(False, id="bool"),
        pytest.param(None, id="none"),
    ],
)
def test_rn01_rn04_rejects_non_decimal_fee_rate(fee_rate: Any) -> None:
    with pytest.raises(InvalidFeeRateError, match="must be a Decimal"):
        make_contract(fee_rate=fee_rate)


@pytest.mark.parametrize(
    "fee_rate",
    [
        pytest.param(Decimal("NaN"), id="nan"),
        pytest.param(Decimal("sNaN"), id="signaling-nan"),
        pytest.param(Decimal("Infinity"), id="infinity"),
    ],
)
def test_rn04_rejects_non_finite_fee_rate(fee_rate: Decimal) -> None:
    with pytest.raises(InvalidFeeRateError, match="must be finite"):
        make_contract(fee_rate=fee_rate)


# ================================================================ RN-04 — fixed fee validation


def test_rn04_accepts_zero_fixed_fee() -> None:
    # Act
    contract = make_contract(fixed_fee=brl("0.00"))
    # Assert
    assert contract.fixed_fee == brl("0.00")


def test_rn04_rejects_negative_fixed_fee() -> None:
    with pytest.raises(InvalidContractError, match="fixed_fee must be >= 0"):
        make_contract(fixed_fee=brl("-0.01"))


def test_rn04_rejects_fixed_fee_in_other_currency() -> None:
    with pytest.raises(CurrencyMismatchError, match="fixed_fee"):
        make_contract(currency="BRL", fixed_fee=Money(Decimal("0.50"), "USD"))


def test_rn04_rejects_fixed_fee_that_is_not_money() -> None:
    with pytest.raises(InvalidContractError, match="fixed_fee must be Money"):
        make_contract(fixed_fee=Decimal("0.50"))  # type: ignore[arg-type]


def test_rn02_rn04_rejects_contract_currency_outside_iso_4217_format() -> None:
    with pytest.raises(InvalidCurrencyError):
        Contract(
            source="ACQUIRER_A",
            currency="brl",
            fee_rate=Decimal("0.0199"),
            fixed_fee=brl("0.50"),
            settlement_days=2,
            date_tolerance_days=1,
            valid_from=date(2026, 1, 1),
            valid_until=None,
        )


# ================================================================ RN-04 — expected net amount


def test_rn04_net_amount_subtracts_rounded_fee_and_fixed_fee() -> None:
    # Arrange
    contract = make_contract(fee_rate=Decimal("0.0199"), fixed_fee=brl("0.50"))
    # Act
    net = expected_net_amount(brl("100.00"), contract)
    # Assert
    assert net == brl("97.51")  # 100.00 - 1.99 - 0.50


@pytest.mark.parametrize(
    ("gross", "fee_rate", "expected_net"),
    [
        # 12.50 x 0.01 = 0.125 (tie) -> 0.12 (even); 12.50 - 0.12 = 12.38 (HALF_UP: 12.37)
        pytest.param("12.50", "0.01", "12.38", id="tie-rounds-down-to-even"),
        # 13.50 x 0.01 = 0.135 (tie) -> 0.14 (even); 13.50 - 0.14 = 13.36
        pytest.param("13.50", "0.01", "13.36", id="tie-rounds-up-to-even"),
        # 12.51 x 0.01 = 0.1251 (above tie) -> 0.13; 12.51 - 0.13 = 12.38
        pytest.param("12.51", "0.01", "12.38", id="just-above-tie"),
        # 1000.00 x 0.000005 = 0.005 (tie) -> 0.00 (even); 1000.00 - 0.00 = 1000.00
        pytest.param("1000.00", "0.000005", "1000.00", id="tie-at-half-cent-to-zero"),
        # 100.00 x 0.0150 = 1.50 (no rounding needed); 100.00 - 1.50 = 98.50
        pytest.param("100.00", "0.0150", "98.50", id="no-rounding-needed"),
        # 100.01 x 0.012345 = 1.23462345 -> 1.23 (rate kept at full precision); 98.78
        pytest.param("100.01", "0.012345", "98.78", id="six-place-rate-full-precision"),
    ],
)
def test_rn03_rn04_fee_is_rounded_half_even_only_once(
    gross: str, fee_rate: str, expected_net: str
) -> None:
    # Arrange
    contract = make_contract(fee_rate=Decimal(fee_rate), fixed_fee=brl("0.00"))
    # Act
    net = expected_net_amount(brl(gross), contract)
    # Assert
    assert net == brl(expected_net)


def test_rn04_zero_fee_rate_subtracts_only_fixed_fee() -> None:
    # Arrange
    contract = make_contract(fee_rate=Decimal("0"), fixed_fee=brl("0.50"))
    # Act
    net = expected_net_amount(brl("100.00"), contract)
    # Assert
    assert net == brl("99.50")  # 100.00 - 0.00 - 0.50


def test_rn04_zero_fixed_fee_subtracts_only_fee() -> None:
    # Arrange
    contract = make_contract(fee_rate=Decimal("0.0199"), fixed_fee=brl("0.00"))
    # Act
    net = expected_net_amount(brl("100.00"), contract)
    # Assert
    assert net == brl("98.01")  # 100.00 - 1.99 - 0.00


def test_rn04_smallest_positive_net_amount_is_accepted() -> None:
    # Arrange
    contract = make_contract(fee_rate=Decimal("0"), fixed_fee=brl("0.99"))
    # Act
    net = expected_net_amount(brl("1.00"), contract)
    # Assert
    assert net == brl("0.01")  # 1.00 - 0.00 - 0.99


@pytest.mark.parametrize(
    ("gross", "fee_rate", "fixed_fee"),
    [
        # 1.00 - 0.00 - 1.00 = 0.00
        pytest.param("1.00", "0", "1.00", id="exactly-zero"),
        # 1.00 - 0.50 - 0.60 = -0.10
        pytest.param("1.00", "0.5", "0.60", id="negative"),
        # 0.01 x 0.5 = 0.005 -> 0.00; 0.01 - 0.00 - 0.01 = 0.00
        pytest.param("0.01", "0.5", "0.01", id="zero-after-rounding"),
    ],
)
def test_rn04_non_positive_net_amount_raises(gross: str, fee_rate: str, fixed_fee: str) -> None:
    # Arrange
    contract = make_contract(fee_rate=Decimal(fee_rate), fixed_fee=brl(fixed_fee))
    # Act / Assert
    with pytest.raises(NonPositiveNetAmountError, match="must be > 0"):
        expected_net_amount(brl(gross), contract)


def test_rn04_gross_in_other_currency_raises() -> None:
    # Arrange
    contract = make_contract(currency="BRL")
    # Act / Assert
    with pytest.raises(CurrencyMismatchError):
        expected_net_amount(Money(Decimal("100.00"), "USD"), contract)


def test_rn04_net_amount_is_in_contract_currency() -> None:
    # Arrange
    contract = make_contract(
        currency="USD", fee_rate=Decimal("0.02"), fixed_fee=Money(Decimal("0.30"), "USD")
    )
    # Act
    net = expected_net_amount(Money(Decimal("10.00"), "USD"), contract)
    # Assert
    assert net == Money(Decimal("9.50"), "USD")  # 10.00 - 0.20 - 0.30


def test_rn03_rn04_result_does_not_depend_on_global_decimal_context() -> None:
    # Arrange
    contract = make_contract(fee_rate=Decimal("0.0199"), fixed_fee=brl("0.50"))
    # Act
    with localcontext() as context:
        context.prec = 3
        context.rounding = ROUND_UP
        net = expected_net_amount(brl("123456.78"), contract)
    # Assert
    # 123456.78 x 0.0199 = 2456.789922 -> 2456.79; 123456.78 - 2456.79 - 0.50 = 120999.49
    assert net == brl("120999.49")


def test_rn04_very_large_gross_amount_is_computed_without_precision_loss() -> None:
    # Arrange
    contract = make_contract(fee_rate=Decimal("0.0199"), fixed_fee=brl("0.50"))
    # Act
    net = expected_net_amount(brl("123456789012345678901234567890.12"), contract)
    # Assert
    # fee = 123456789012345678901234567890.12 x 0.0199 = 2456790101345679010134567901.013388
    #     -> 2456790101345679010134567901.01
    # net = 123456789012345678901234567890.12 - 2456790101345679010134567901.01 - 0.50
    assert net == brl("120999998910999999891099999988.61")


# Hypothesis strategies for RN-04 properties.
gross_amounts = st.decimals(
    places=2,
    allow_nan=False,
    allow_infinity=False,
    min_value=Decimal("0.01"),
    max_value=Decimal("1000000000.00"),
)
fee_rates = st.decimals(
    places=6,
    allow_nan=False,
    allow_infinity=False,
    min_value=Decimal("0"),
    max_value=Decimal("0.999999"),
)
fixed_fees = st.decimals(
    places=2,
    allow_nan=False,
    allow_infinity=False,
    min_value=Decimal("0.00"),
    max_value=Decimal("100.00"),
)


@given(gross=gross_amounts, fee_rate=fee_rates, fixed_fee=fixed_fees)
def test_rn03_rn04_property_fee_is_within_half_cent_of_exact_fee(
    gross: Decimal, fee_rate: Decimal, fixed_fee: Decimal
) -> None:
    # Arrange
    contract = make_contract(fee_rate=fee_rate, fixed_fee=Money(fixed_fee, "BRL"))
    # The exact product has at most 18 significant digits: exact in the default context.
    exact_fee = gross * fee_rate
    assume(gross - exact_fee - fixed_fee > Decimal("0.005"))
    # Act
    net = expected_net_amount(Money(gross, "BRL"), contract)
    # Assert
    implied_fee = gross - fixed_fee - net.amount
    assert abs(implied_fee - exact_fee) <= Decimal("0.005")
    assert net.amount.as_tuple().exponent == -2


# ================================================================ RN-05 — amount comparison


def test_rn05_default_amount_tolerance_is_zero_in_contract_currency() -> None:
    # Act
    contract = make_contract(currency="USD", fixed_fee=Money(Decimal("0.30"), "USD"))
    # Assert
    assert contract.amount_tolerance == Money(Decimal("0.00"), "USD")


def test_rn05_default_tolerance_contract_equals_explicit_zero_tolerance_contract() -> None:
    # Act / Assert
    assert make_contract() == make_contract(amount_tolerance=brl("0.00"))


def test_rn05_rejects_negative_amount_tolerance() -> None:
    with pytest.raises(InvalidContractError, match="amount_tolerance must be >= 0"):
        make_contract(amount_tolerance=brl("-0.01"))


def test_rn05_rejects_amount_tolerance_in_other_currency() -> None:
    with pytest.raises(CurrencyMismatchError, match="amount_tolerance"):
        make_contract(currency="BRL", amount_tolerance=Money(Decimal("0.05"), "USD"))


def test_rn05_rejects_explicit_zero_tolerance_in_xxx_currency() -> None:
    # An explicit Money equal to the internal default sentinel must not be taken as "omitted".
    with pytest.raises(CurrencyMismatchError, match="amount_tolerance"):
        make_contract(currency="BRL", amount_tolerance=Money(Decimal("0.00"), "XXX"))


def test_rn05_rejects_amount_tolerance_that_is_not_money() -> None:
    with pytest.raises(InvalidContractError, match="amount_tolerance must be Money"):
        make_contract(amount_tolerance=Decimal("0.05"))  # type: ignore[arg-type]


def test_rn05_exact_comparison_by_default_matches_equal_amounts() -> None:
    # Arrange
    contract = make_contract()
    # Act / Assert
    assert net_amounts_match(brl("97.51"), brl("97.51"), contract) is True


@pytest.mark.parametrize(
    ("received", "expected"),
    [
        pytest.param("97.52", "97.51", id="one-cent-above"),
        pytest.param("97.50", "97.51", id="one-cent-below"),
    ],
)
def test_rn05_exact_comparison_by_default_rejects_one_cent_difference(
    received: str, expected: str
) -> None:
    # Arrange
    contract = make_contract()
    # Act / Assert
    assert net_amounts_match(brl(received), brl(expected), contract) is False


@pytest.mark.parametrize(
    ("received", "expected", "matches"),
    [
        pytest.param("97.56", "97.51", True, id="above-exactly-at-limit"),
        pytest.param("97.46", "97.51", True, id="below-exactly-at-limit"),
        pytest.param("97.53", "97.51", True, id="within-limit"),
        pytest.param("97.57", "97.51", False, id="above-one-cent-beyond-limit"),
        pytest.param("97.45", "97.51", False, id="below-one-cent-beyond-limit"),
    ],
)
def test_rn05_tolerance_includes_limit_and_excludes_one_cent_beyond(
    received: str, expected: str, matches: bool
) -> None:
    # Arrange
    contract = make_contract(amount_tolerance=brl("0.05"))
    # Act / Assert
    assert net_amounts_match(brl(received), brl(expected), contract) is matches


def test_rn05_comparison_between_different_currencies_raises() -> None:
    # Arrange
    contract = make_contract()
    # Act / Assert
    with pytest.raises(CurrencyMismatchError):
        net_amounts_match(Money(Decimal("97.51"), "USD"), brl("97.51"), contract)


def test_rn05_same_currency_amounts_in_currency_other_than_contract_raise() -> None:
    # Arrange
    contract = make_contract(currency="BRL")
    # Act / Assert
    with pytest.raises(CurrencyMismatchError):
        net_amounts_match(Money(Decimal("97.51"), "USD"), Money(Decimal("97.51"), "USD"), contract)


comparison_amounts = st.decimals(
    places=2,
    allow_nan=False,
    allow_infinity=False,
    min_value=Decimal("0.01"),
    max_value=Decimal("1000000.00"),
)
tolerances = st.decimals(
    places=2,
    allow_nan=False,
    allow_infinity=False,
    min_value=Decimal("0.00"),
    max_value=Decimal("10.00"),
)


@given(a=comparison_amounts, b=comparison_amounts, tolerance=tolerances)
def test_rn05_property_comparison_is_symmetric_and_follows_absolute_difference(
    a: Decimal, b: Decimal, tolerance: Decimal
) -> None:
    # Arrange
    contract = make_contract(amount_tolerance=Money(tolerance, "BRL"))
    # Act
    forward = net_amounts_match(Money(a, "BRL"), Money(b, "BRL"), contract)
    backward = net_amounts_match(Money(b, "BRL"), Money(a, "BRL"), contract)
    # Assert
    assert forward == backward == (abs(a - b) <= tolerance)


# ================================================================ RN-06 — contract entity


def test_rn30_contract_is_immutable() -> None:
    # Arrange
    contract = make_contract()
    # Act / Assert
    with pytest.raises(dataclasses.FrozenInstanceError):
        contract.fee_rate = Decimal("0.5")  # type: ignore[misc]


@pytest.mark.parametrize(
    ("day", "active"),
    [
        pytest.param(date(2025, 12, 31), False, id="day-before-start"),
        pytest.param(date(2026, 1, 1), True, id="start-inclusive"),
        pytest.param(date(2026, 3, 15), True, id="middle"),
        pytest.param(date(2026, 6, 30), True, id="end-inclusive"),
        pytest.param(date(2026, 7, 1), False, id="day-after-end"),
    ],
)
def test_rn06_validity_period_is_inclusive_on_both_ends(day: date, active: bool) -> None:
    # Arrange
    contract = make_contract(valid_from=date(2026, 1, 1), valid_until=date(2026, 6, 30))
    # Act / Assert
    assert contract.is_active_on(day) is active


@pytest.mark.parametrize(
    ("day", "active"),
    [
        pytest.param(date(2025, 12, 31), False, id="day-before-start"),
        pytest.param(date(2026, 1, 1), True, id="start-inclusive"),
        pytest.param(date(9999, 12, 31), True, id="far-future"),
    ],
)
def test_rn06_contract_without_end_date_is_active_indefinitely(day: date, active: bool) -> None:
    # Arrange
    contract = make_contract(valid_from=date(2026, 1, 1), valid_until=None)
    # Act / Assert
    assert contract.is_active_on(day) is active


# ================================================================ RN-06 — contract selection


def test_rn06_selects_the_single_active_contract_of_the_source() -> None:
    # Arrange
    contract = make_contract(source="ACQUIRER_A")
    # Act
    selected = select_active_contract((contract,), "ACQUIRER_A", date(2026, 3, 15))
    # Assert
    assert selected is contract


@pytest.mark.parametrize(
    ("day", "expected_index"),
    [
        pytest.param(date(2026, 6, 30), 0, id="last-day-of-first"),
        pytest.param(date(2026, 7, 1), 1, id="first-day-of-second"),
    ],
)
def test_rn06_selects_correct_contract_among_consecutive_periods(
    day: date, expected_index: int
) -> None:
    # Arrange
    contracts = (
        make_contract(
            fee_rate=Decimal("0.0199"), valid_from=date(2026, 1, 1), valid_until=date(2026, 6, 30)
        ),
        make_contract(fee_rate=Decimal("0.0150"), valid_from=date(2026, 7, 1), valid_until=None),
    )
    # Act
    selected = select_active_contract(contracts, "ACQUIRER_A", day)
    # Assert
    assert selected is contracts[expected_index]


def test_rn06_ignores_contracts_of_other_sources() -> None:
    # Arrange
    own = make_contract(source="ACQUIRER_A")
    other = make_contract(source="ACQUIRER_B")
    # Act
    selected = select_active_contract((other, own), "ACQUIRER_A", date(2026, 3, 15))
    # Assert
    assert selected is own


def test_rn06_accepts_any_iterable_of_contracts() -> None:
    # Arrange
    contract = make_contract()

    def contracts() -> Iterator[Contract]:
        yield contract

    # Act
    selected = select_active_contract(contracts(), "ACQUIRER_A", date(2026, 3, 15))
    # Assert
    assert selected is contract


def test_rn06_no_contracts_raises_contract_not_found() -> None:
    with pytest.raises(ContractNotFoundError, match="ACQUIRER_A"):
        select_active_contract((), "ACQUIRER_A", date(2026, 3, 15))


def test_rn06_only_other_source_contract_raises_contract_not_found() -> None:
    # Arrange
    contracts = (make_contract(source="ACQUIRER_B"),)
    # Act / Assert
    with pytest.raises(ContractNotFoundError, match="ACQUIRER_A"):
        select_active_contract(contracts, "ACQUIRER_A", date(2026, 3, 15))


@pytest.mark.parametrize(
    "day",
    [
        pytest.param(date(2025, 12, 31), id="before-start"),
        pytest.param(date(2026, 7, 1), id="after-end"),
    ],
)
def test_rn06_date_outside_every_validity_period_raises_contract_not_found(day: date) -> None:
    # Arrange
    contracts = (make_contract(valid_from=date(2026, 1, 1), valid_until=date(2026, 6, 30)),)
    # Act / Assert
    with pytest.raises(ContractNotFoundError, match=day.isoformat()):
        select_active_contract(contracts, "ACQUIRER_A", day)


def test_rn06_overlapping_contracts_raise_ambiguous_contract() -> None:
    # Arrange
    contracts = (
        make_contract(valid_from=date(2026, 1, 1), valid_until=None),
        make_contract(valid_from=date(2026, 3, 1), valid_until=date(2026, 3, 31)),
    )
    # Act / Assert
    with pytest.raises(AmbiguousContractError, match="ACQUIRER_A"):
        select_active_contract(contracts, "ACQUIRER_A", date(2026, 3, 15))


def test_rn06_contracts_sharing_a_boundary_day_are_ambiguous_on_that_day() -> None:
    # Arrange
    contracts = (
        make_contract(valid_from=date(2026, 1, 1), valid_until=date(2026, 6, 30)),
        make_contract(valid_from=date(2026, 6, 30), valid_until=None),
    )
    # Act / Assert
    with pytest.raises(AmbiguousContractError, match="2026-06-30"):
        select_active_contract(contracts, "ACQUIRER_A", date(2026, 6, 30))


def test_rn06_overlap_outside_transaction_date_is_not_ambiguous() -> None:
    # Arrange
    first = make_contract(valid_from=date(2026, 1, 1), valid_until=date(2026, 6, 30))
    second = make_contract(valid_from=date(2026, 6, 30), valid_until=None)
    # Act
    selected = select_active_contract((first, second), "ACQUIRER_A", date(2026, 3, 15))
    # Assert
    assert selected is first


def test_rn06_overlapping_contract_of_other_source_is_not_ambiguous() -> None:
    # Arrange
    own = make_contract(source="ACQUIRER_A")
    other = make_contract(source="ACQUIRER_B")
    # Act
    selected = select_active_contract((own, other), "ACQUIRER_A", date(2026, 3, 15))
    # Assert
    assert selected is own


# ================================================================ RN-40 / RN-41 — contract fields


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("", id="empty"),
        pytest.param("   ", id="spaces-only"),
        pytest.param("\t\n", id="whitespace-only"),
        pytest.param(None, id="none"),
        pytest.param(1, id="int"),
    ],
)
def test_rn41_rejects_empty_or_non_str_source(source: Any) -> None:
    with pytest.raises(InvalidContractError, match="source must be a non-empty str"):
        make_contract(source=source)


@pytest.mark.parametrize(
    "valid_from",
    [
        pytest.param(datetime(2026, 1, 1, tzinfo=UTC), id="aware-datetime"),
        pytest.param(datetime(2026, 1, 1), id="naive-datetime"),  # noqa: DTZ001
        pytest.param("2026-01-01", id="str"),
        pytest.param(None, id="none"),
    ],
)
def test_rn40_rejects_valid_from_that_is_not_plain_date(valid_from: Any) -> None:
    with pytest.raises(InvalidContractError, match="valid_from must be a date"):
        make_contract(valid_from=valid_from)


@pytest.mark.parametrize(
    "valid_until",
    [
        pytest.param(datetime(2026, 6, 30, tzinfo=UTC), id="aware-datetime"),
        pytest.param("2026-06-30", id="str"),
    ],
)
def test_rn40_rejects_valid_until_that_is_not_plain_date(valid_until: Any) -> None:
    with pytest.raises(InvalidContractError, match="valid_until must be a date or None"):
        make_contract(valid_until=valid_until)


def test_rn40_accepts_plain_dates_and_open_ended_validity() -> None:
    # Act
    contract = make_contract(valid_from=date(2026, 1, 1), valid_until=None)
    # Assert
    assert contract.valid_from == date(2026, 1, 1)
    assert contract.valid_until is None


# ================================================================ RN-17 — contract day counts


@pytest.mark.parametrize("days", [pytest.param(0, id="zero"), pytest.param(30, id="thirty")])
def test_rn17_contract_accepts_non_negative_settlement_days(days: int) -> None:
    # Act
    contract = make_contract(settlement_days=days)
    # Assert
    assert contract.settlement_days == days


@pytest.mark.parametrize("days", [pytest.param(0, id="zero"), pytest.param(5, id="five")])
def test_rn17_contract_accepts_non_negative_date_tolerance_days(days: int) -> None:
    # Act
    contract = make_contract(date_tolerance_days=days)
    # Assert
    assert contract.date_tolerance_days == days


@pytest.mark.parametrize("field", ["settlement_days", "date_tolerance_days"])
@pytest.mark.parametrize(
    "days", [pytest.param(-1, id="minus-one"), pytest.param(-30, id="minus-30")]
)
def test_rn17_contract_rejects_negative_day_counts(field: str, days: int) -> None:
    # Arrange
    overrides: dict[str, Any] = {field: days}
    # Act / Assert
    with pytest.raises(InvalidContractError, match=f"{field} must be >= 0"):
        make_contract(**overrides)


@pytest.mark.parametrize("field", ["settlement_days", "date_tolerance_days"])
@pytest.mark.parametrize(
    "days",
    [
        pytest.param(True, id="bool-true"),
        pytest.param(False, id="bool-false"),
        pytest.param(2.0, id="float"),
        pytest.param(Decimal("2"), id="decimal"),
        pytest.param("2", id="str"),
        pytest.param(None, id="none"),
    ],
)
def test_rn17_contract_rejects_day_counts_that_are_not_int(field: str, days: Any) -> None:
    with pytest.raises(InvalidContractError, match=f"{field} must be an int"):
        make_contract(**{field: days})


# ================================================================ RN-42 — error hierarchy


@pytest.mark.parametrize(
    "error_type",
    [
        InvalidContractError,
        InvalidFeeRateError,
        NonPositiveNetAmountError,
        ContractNotFoundError,
        AmbiguousContractError,
    ],
)
def test_rn42_contract_errors_are_domain_errors(error_type: type[Exception]) -> None:
    assert issubclass(error_type, DomainError)


def test_rn42_invalid_fee_rate_is_an_invalid_contract_error() -> None:
    assert issubclass(InvalidFeeRateError, InvalidContractError)
