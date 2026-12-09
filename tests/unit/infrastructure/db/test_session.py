"""`create_database_engine` passes a 5 s ``connect_timeout`` to psycopg (ADR-0021).

Checked without a database: a ``do_connect`` listener receives the connection parameters
SQLAlchemy hands to the driver and stops before any network access.
"""

from typing import Any

import pytest
from sqlalchemy import event

from conciliacao.infrastructure.db.session import CONNECT_TIMEOUT_SECONDS, create_database_engine


class _StopConnectError(Exception):
    """Raised by the listener so that no connection is attempted."""


def test_engine_passes_a_5_second_connect_timeout_to_the_driver() -> None:
    # Arrange
    engine = create_database_engine("postgresql+psycopg://user:secret@db.invalid:5432/db")
    received: dict[str, Any] = {}

    @event.listens_for(engine, "do_connect")
    def capture(_dialect: object, _record: object, _args: object, kwargs: dict[str, Any]) -> None:
        received.update(kwargs)
        raise _StopConnectError

    # Act
    with pytest.raises(_StopConnectError):
        engine.connect()
    # Assert
    assert received["connect_timeout"] == 5
    assert CONNECT_TIMEOUT_SECONDS == 5
    engine.dispose()


def test_connect_timeout_in_the_url_is_overridden_by_the_fixed_5_seconds() -> None:
    # Arrange
    engine = create_database_engine(
        "postgresql+psycopg://user:secret@db.invalid:5432/db?connect_timeout=60"
    )
    received: dict[str, Any] = {}

    @event.listens_for(engine, "do_connect")
    def capture(_dialect: object, _record: object, _args: object, kwargs: dict[str, Any]) -> None:
        received.update(kwargs)
        raise _StopConnectError

    # Act
    with pytest.raises(_StopConnectError):
        engine.connect()
    # Assert
    assert received["connect_timeout"] == 5
    engine.dispose()
