"""``alembic upgrade`` (online) opens its connection with a 5 s ``connect_timeout``
(ADR-0021, D7a).

No database is needed: a class-level ``do_connect`` listener (it applies to the engine that
`migrations/env.py` creates) captures the parameters handed to psycopg and stops before any
network access. A ``connect_timeout`` written in the URL is overridden by the fixed one.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, event

_ALEMBIC_INI = Path(__file__).resolve().parents[4] / "alembic.ini"
_URL = "postgresql+psycopg://user:secret@db.invalid:5432/conciliacao"


class _StopConnectError(Exception):
    """Raised by the listener so that no connection is attempted."""


@pytest.fixture
def received() -> Iterator[dict[str, Any]]:
    """Connection parameters of the next connection of any engine (listener removed after)."""
    captured: dict[str, Any] = {}

    def capture(_dialect: object, _record: object, _args: object, kwargs: dict[str, Any]) -> None:
        captured.update(kwargs)
        raise _StopConnectError

    event.listen(Engine, "do_connect", capture)
    yield captured
    event.remove(Engine, "do_connect", capture)


@pytest.mark.parametrize(
    "url",
    [pytest.param(_URL, id="plain"), pytest.param(f"{_URL}?connect_timeout=60", id="url-60s")],
)
def test_migration_connects_with_a_5_second_timeout(
    monkeypatch: pytest.MonkeyPatch, received: dict[str, Any], url: str
) -> None:
    # Arrange
    monkeypatch.setenv("DATABASE_URL", url)
    # Act
    with pytest.raises(_StopConnectError):
        command.upgrade(Config(str(_ALEMBIC_INI)), "head")
    # Assert
    assert received["connect_timeout"] == 5
