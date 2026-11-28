"""Settlement calendar port, calendar-days implementation and expected date (RN-17).

The port lives in the domain (not in `application`) because the pure reconciliation engine
receives it as a parameter and the domain cannot import `application` (ADR-0001, ADR-0007).
"""

from datetime import date, timedelta
from typing import Protocol

from conciliacao.domain.contract import Contract
from conciliacao.domain.errors import DateOutOfRangeError


class SettlementCalendar(Protocol):
    """Port for every date computation of settlement terms and windows (RN-17).

    Implementations must keep ``days_between(start, add_days(start, n)) == n`` and
    ``add_days(start, days_between(start, end)) == end``.
    """

    def add_days(self, start: date, days: int) -> date:
        """Return the date `days` days after `start` (before it if `days` is negative).

        Raises:
            DateOutOfRangeError: If the result is outside the supported date range.
        """
        ...

    def days_between(self, start: date, end: date) -> int:
        """Return the number of days from `start` to `end`.

        The sign is ``end - start``: positive when `end` is after `start`, negative when it
        is before, ``0`` on the same day.
        """
        ...


class CalendarDaysCalendar:
    """`SettlementCalendar` counting calendar days (dias corridos), the MVP rule (RN-17).

    Weekends and holidays are ordinary days. Pure and stateless: no I/O, no system clock.
    """

    __slots__ = ()

    def add_days(self, start: date, days: int) -> date:
        """Return ``start + days`` calendar days (``days`` may be negative or zero).

        Raises:
            DateOutOfRangeError: If the result falls outside ``[date.min, date.max]`` or
                `days` exceeds the `timedelta` range (RN-42: no `OverflowError` leaks).
        """
        try:
            return start + timedelta(days=days)
        except OverflowError as error:
            raise DateOutOfRangeError(
                f"{start.isoformat()} plus {days} days is out of the supported date range"
            ) from error

    def days_between(self, start: date, end: date) -> int:
        """Return ``end - start`` in calendar days (negative when `end` precedes `start`).

        Cannot overflow: the difference of two valid dates always fits in a `timedelta`.
        """
        return (end - start).days


def expected_date(transaction_date: date, contract: Contract, calendar: SettlementCalendar) -> date:
    """Return the expected settlement date ``transaction_date + settlement_days`` (RN-17).

    The term D+N comes from `contract` (the contract active on the transaction date, RN-04,
    RN-06) and is always added through `calendar`, so the calendar rule can change (e.g. a
    business-days calendar) without changing the engine. `date_tolerance_days` does not
    move the expected date; it only widens the window around it (RN-11, RN-13).

    Raises:
        DateOutOfRangeError: If the expected date is outside the supported date range.
    """
    return calendar.add_days(transaction_date, contract.settlement_days)
