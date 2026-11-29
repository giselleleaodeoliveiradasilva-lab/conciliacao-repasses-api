"""Fixtures for integration tests against a real PostgreSQL 17 (testcontainers, pinned image).

The container, the migrated schema, `engine` and `session_factory` come from the shared
plugin `tests.postgres_fixtures` (also used by `tests/e2e`), with the same Docker policy:
skipped with an explicit reason without Docker, a failure with ``REQUIRE_DOCKER=1``.
"""

from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.integration.concurrency import ConcurrentUnitOfWork


@pytest.fixture
def connection(migrated_engine: Engine) -> Iterator[Connection]:
    """Connection inside a transaction that is always rolled back (test isolation)."""
    with migrated_engine.connect() as conn:
        transaction = conn.begin()
        try:
            yield conn
        finally:
            transaction.rollback()


@pytest.fixture
def session(connection: Connection) -> Iterator[Session]:
    """ORM session joined to the rolled-back test transaction."""
    with Session(bind=connection, join_transaction_mode="create_savepoint") as orm_session:
        yield orm_session


@pytest.fixture
def concurrent(engine: Engine) -> Iterator[ConcurrentUnitOfWork]:
    """Second unit of work pinned to one connection, so its backend pid is known.

    Bound to a `Connection` instead of the engine only to learn the pid; the behavior under
    test (repositories and unit of work) is the same as with `create_session_factory`.
    """
    with engine.connect() as conn:
        pid = conn.execute(text("SELECT pg_backend_pid()")).scalar_one()
        conn.commit()
        factory = sessionmaker(bind=conn, close_resets_only=False)
        yield ConcurrentUnitOfWork(SqlAlchemyUnitOfWork(factory), pid)
