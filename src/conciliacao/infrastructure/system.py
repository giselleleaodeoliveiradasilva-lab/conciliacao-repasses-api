"""System adapters of the `Clock` and `IdGenerator` ports (RN-16, RN-40).

The only code that reads the system clock and the random UUID generator. The domain never
does it, and the use cases receive these ports injected, so tests use deterministic fakes.
"""

import uuid
from datetime import UTC, datetime
from uuid import UUID


class SystemClock:
    """`Clock` reading the system clock, always in UTC (RN-40)."""

    def now(self) -> datetime:
        """Return the current instant, timezone-aware, in UTC."""
        return datetime.now(UTC)


class Uuid4Generator:
    """`IdGenerator` returning random UUID4 values."""

    def new_id(self) -> UUID:
        """Return a new random UUID4."""
        return uuid.uuid4()
