"""Deterministic `Clock` for tests (RN-16): never reads the system clock."""

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass
class FakeClock:
    """`Clock` returning `instant`, then advancing it by `step` after each call.

    The instant is returned as given, naive values included, so tests can prove that the
    callers reject them (RN-40).
    """

    instant: datetime
    step: timedelta = timedelta(0)

    def now(self) -> datetime:
        current = self.instant
        self.instant = current + self.step
        return current
