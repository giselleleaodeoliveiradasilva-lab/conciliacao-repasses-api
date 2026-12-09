"""`SqlAlchemyDatabaseProbe` against a real PostgreSQL 17 (RN-42; ADR-0021).

``ping`` runs ``SELECT 1``; a database error becomes `DatabaseUnavailableError`, which keeps
only the type of the original error: neither its message (which may name the host, the user
or the SQL) nor the error itself is chained.
"""

from collections.abc import Iterator

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.application.ports import DatabaseUnavailableError
from conciliacao.infrastructure.db.health import SqlAlchemyDatabaseProbe
from conciliacao.infrastructure.db.session import create_database_engine, create_session_factory

pytestmark = pytest.mark.integration

WRONG_PASSWORD = "wr0ng-Pa55-7Q"  # noqa: S105 - fictitious, only checked for absence


@pytest.fixture
def refused_factory(database_url: str) -> Iterator[sessionmaker[Session]]:
    url = make_url(database_url).set(password=WRONG_PASSWORD)
    engine = create_database_engine(url.render_as_string(hide_password=False))
    yield create_session_factory(engine)
    engine.dispose()


def test_ping_succeeds_on_the_database(session_factory: sessionmaker[Session]) -> None:
    # Act / Assert: returns without raising
    SqlAlchemyDatabaseProbe(session_factory).ping()


def test_rn42_ping_turns_a_refused_connection_into_database_unavailable(
    refused_factory: sessionmaker[Session],
) -> None:
    # Act
    with pytest.raises(DatabaseUnavailableError) as caught:
        SqlAlchemyDatabaseProbe(refused_factory).ping()
    # Assert: only the type of the database error is kept
    assert caught.value.cause_type == "sqlalchemy.exc.OperationalError"
    assert str(caught.value) == "the database did not answer"
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True
    assert WRONG_PASSWORD not in repr(caught.value)
