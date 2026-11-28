"""Fake `SettlementCalendar` that returns fixed answers and records its calls."""

from dataclasses import dataclass, field
from datetime import date


@dataclass
class FixedCalendar:
    """`SettlementCalendar` returning `add_days_result` / `days_between_result`.

    Lets tests prove that date arithmetic is routed through the calendar port (RN-17):
    a result that calendar-day arithmetic would never produce can only come from this fake.
    """

    add_days_result: date = date(2000, 1, 1)
    days_between_result: int = 0
    add_days_calls: list[tuple[date, int]] = field(default_factory=list)
    days_between_calls: list[tuple[date, date]] = field(default_factory=list)

    def add_days(self, start: date, days: int) -> date:
        self.add_days_calls.append((start, days))
        return self.add_days_result

    def days_between(self, start: date, end: date) -> int:
        self.days_between_calls.append((start, end))
        return self.days_between_result
