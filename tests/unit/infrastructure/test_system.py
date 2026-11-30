"""Production implementations of the `Clock` and `IdGenerator` ports (RN-16, RN-40).

The only place that reads the system clock and the random generator; the domain and the use
cases receive them injected.
"""

from datetime import UTC, datetime

from conciliacao.application.ports import Clock, IdGenerator
from conciliacao.infrastructure.system import SystemClock, Uuid4Generator


def test_rn40_system_clock_returns_an_aware_utc_instant() -> None:
    # Arrange
    clock: Clock = SystemClock()
    before = datetime.now(UTC)
    # Act
    instant = clock.now()
    # Assert
    after = datetime.now(UTC)
    assert instant.tzinfo is UTC
    assert before <= instant <= after


def test_rn31_identifier_generator_returns_new_uuid4_values() -> None:
    # Arrange
    ids: IdGenerator = Uuid4Generator()
    # Act
    first, second = ids.new_id(), ids.new_id()
    # Assert
    assert (first.version, second.version) == (4, 4)
    assert first != second
