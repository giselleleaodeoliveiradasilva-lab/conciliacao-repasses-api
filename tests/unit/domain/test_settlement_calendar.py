"""Tests for the `SettlementCalendar` port, `CalendarDaysCalendar` and `expected_date`.

Rule: RN-17 (deadlines in calendar days, through an abstract settlement calendar).
"""

from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from conciliacao.domain.errors import DateOutOfRangeError, DomainError
from conciliacao.domain.settlement_calendar import (
    CalendarDaysCalendar,
    SettlementCalendar,
    expected_date,
)
from tests.builders import make_contract
from tests.fakes.calendar import FixedCalendar

# Keeps generated dates and offsets far from `date.min` / `date.max`.
_DATES = st.dates(min_value=date(1900, 1, 1), max_value=date(2100, 12, 31))
_OFFSETS = st.integers(min_value=-36_500, max_value=36_500)

# ================================================================ RN-17 — add_days


@pytest.mark.parametrize(
    ("start", "days", "expected"),
    [
        pytest.param(date(2026, 3, 10), 0, date(2026, 3, 10), id="d-plus-zero"),
        pytest.param(date(2026, 3, 10), 1, date(2026, 3, 11), id="d-plus-one"),
        pytest.param(date(2026, 3, 10), 30, date(2026, 4, 9), id="d-plus-thirty"),
        # Saturday 2026-03-14 + 2 = Monday: calendar days ignore weekends.
        pytest.param(date(2026, 3, 14), 2, date(2026, 3, 16), id="crosses-weekend"),
        pytest.param(date(2026, 1, 31), 1, date(2026, 2, 1), id="end-of-month"),
        pytest.param(date(2026, 12, 31), 1, date(2027, 1, 1), id="end-of-year"),
        # 2028 is a leap year: Feb 28 + 1 = Feb 29; 2026 is not: Feb 28 + 1 = Mar 1.
        pytest.param(date(2028, 2, 28), 1, date(2028, 2, 29), id="leap-year-feb-29"),
        pytest.param(date(2026, 2, 28), 1, date(2026, 3, 1), id="non-leap-year-mar-1"),
        # 2028-02-29 + 365 = 2029-02-28 (Feb 29 is day 60 of 366; 2029 is not leap).
        pytest.param(date(2028, 2, 29), 365, date(2029, 2, 28), id="from-leap-day-plus-year"),
        pytest.param(date(2026, 3, 1), -1, date(2026, 2, 28), id="negative-crosses-month"),
        pytest.param(date(2027, 1, 1), -1, date(2026, 12, 31), id="negative-crosses-year"),
    ],
)
def test_rn17_add_days_counts_calendar_days(start: date, days: int, expected: date) -> None:
    # Act
    result = CalendarDaysCalendar().add_days(start, days)
    # Assert
    assert result == expected


@pytest.mark.parametrize(
    ("start", "days"),
    [
        pytest.param(date.max, 1, id="after-date-max"),
        pytest.param(date.min, -1, id="before-date-min"),
        # 10**9 days exceeds even the timedelta range (|days| <= 999_999_999).
        pytest.param(date(2026, 3, 10), 10**9, id="beyond-timedelta-range"),
    ],
)
def test_rn17_rn42_add_days_out_of_date_range_raises_domain_error(start: date, days: int) -> None:
    with pytest.raises(DateOutOfRangeError, match="out of the supported date range"):
        CalendarDaysCalendar().add_days(start, days)


def test_rn17_rn42_add_days_out_of_range_chains_the_original_overflow() -> None:
    with pytest.raises(DateOutOfRangeError) as raised:
        CalendarDaysCalendar().add_days(date.max, 1)
    assert isinstance(raised.value.__cause__, OverflowError)


def test_rn17_add_days_reaching_date_max_exactly_is_valid() -> None:
    assert CalendarDaysCalendar().add_days(date(9999, 12, 30), 1) == date.max


def test_rn42_date_out_of_range_error_is_a_domain_error() -> None:
    assert issubclass(DateOutOfRangeError, DomainError)


# ================================================================ RN-17 — days_between sign


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        pytest.param(date(2026, 3, 10), date(2026, 3, 10), 0, id="same-day"),
        pytest.param(date(2026, 3, 10), date(2026, 3, 12), 2, id="end-after-start-positive"),
        pytest.param(date(2026, 3, 12), date(2026, 3, 10), -2, id="end-before-start-negative"),
        pytest.param(date(2026, 12, 31), date(2027, 1, 1), 1, id="across-year"),
        # 2028-02-28 -> 2028-03-01 spans Feb 29 (leap year): 2 days; in 2026 only 1.
        pytest.param(date(2028, 2, 28), date(2028, 3, 1), 2, id="across-leap-day"),
        pytest.param(date(2026, 2, 28), date(2026, 3, 1), 1, id="across-non-leap-february"),
    ],
)
def test_rn17_days_between_is_end_minus_start_in_calendar_days(
    start: date, end: date, expected: int
) -> None:
    # Act
    result = CalendarDaysCalendar().days_between(start, end)
    # Assert
    assert result == expected


@given(start=_DATES, days=_OFFSETS)
def test_rn17_days_between_inverts_add_days(start: date, days: int) -> None:
    calendar = CalendarDaysCalendar()
    assert calendar.days_between(start, calendar.add_days(start, days)) == days


@given(start=_DATES, end=_DATES)
def test_rn17_add_days_inverts_days_between(start: date, end: date) -> None:
    calendar = CalendarDaysCalendar()
    assert calendar.add_days(start, calendar.days_between(start, end)) == end


@given(start=_DATES, end=_DATES)
def test_rn17_days_between_is_antisymmetric(start: date, end: date) -> None:
    calendar = CalendarDaysCalendar()
    assert calendar.days_between(start, end) == -calendar.days_between(end, start)


def test_rn17_calendar_days_calendar_satisfies_settlement_calendar_port() -> None:
    # Static check (mypy) plus a runtime sanity check of the structural port.
    calendar: SettlementCalendar = CalendarDaysCalendar()
    assert calendar.add_days(date(2026, 3, 10), 2) == date(2026, 3, 12)


# ================================================================ RN-17 — expected_date


@pytest.mark.parametrize(
    ("transaction_date", "settlement_days", "expected"),
    [
        pytest.param(date(2026, 3, 10), 0, date(2026, 3, 10), id="d-plus-zero"),
        pytest.param(date(2026, 3, 10), 2, date(2026, 3, 12), id="d-plus-two"),
        pytest.param(date(2026, 3, 31), 1, date(2026, 4, 1), id="end-of-month"),
        pytest.param(date(2026, 12, 31), 2, date(2027, 1, 2), id="end-of-year"),
        pytest.param(date(2028, 2, 28), 1, date(2028, 2, 29), id="leap-year"),
        pytest.param(date(2026, 3, 10), 30, date(2026, 4, 9), id="d-plus-thirty"),
    ],
)
def test_rn17_expected_date_is_transaction_date_plus_settlement_days(
    transaction_date: date, settlement_days: int, expected: date
) -> None:
    # Arrange
    contract = make_contract(settlement_days=settlement_days)
    # Act
    result = expected_date(transaction_date, contract, CalendarDaysCalendar())
    # Assert
    assert result == expected


def test_rn17_expected_date_is_computed_through_the_calendar_port() -> None:
    # Arrange: a fake answer no calendar-day arithmetic would give for D+2.
    calendar = FixedCalendar(add_days_result=date(2026, 3, 16))
    contract = make_contract(settlement_days=2)
    # Act
    result = expected_date(date(2026, 3, 10), contract, calendar)
    # Assert
    assert result == date(2026, 3, 16)
    assert calendar.add_days_calls == [(date(2026, 3, 10), 2)]


def test_rn17_rn42_expected_date_with_absurd_settlement_days_raises_domain_error() -> None:
    # Arrange: no upper bound on settlement_days; the calendar reports the overflow.
    contract = make_contract(settlement_days=10**9)
    # Act / Assert
    with pytest.raises(DateOutOfRangeError):
        expected_date(date(2026, 3, 10), contract, CalendarDaysCalendar())


def test_rn17_expected_date_ignores_date_tolerance_days() -> None:
    # Arrange: the tolerance widens the window (RN-11/RN-13), it never moves the date.
    contract = make_contract(settlement_days=2, date_tolerance_days=5)
    # Act
    result = expected_date(date(2026, 3, 10), contract, CalendarDaysCalendar())
    # Assert
    assert result == date(2026, 3, 12)
