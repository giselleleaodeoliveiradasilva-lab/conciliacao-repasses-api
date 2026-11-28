"""Fixtures for integration tests against a real PostgreSQL 17 (testcontainers, pinned image).

When Docker is not available, every test that depends on the database is **skipped with an
explicit reason** (shown by ``-ra``); it never passes silently. With ``REQUIRE_DOCKER=1`` the
unavailability is a failure instead (see `tests.integration.docker_support`). The schema is created
only by ``alembic upgrade head`` (never ``metadata.create_all()``).
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from testcontainers.community.postgres import PostgresContainer

from conciliacao.infrastructure.db.session import create_database_engine, create_session_factory
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.integration.concurrency import ConcurrentUnitOfWork
from tests.integration.docker_support import (
    POSTGRES_IMAGE,
    docker_unavailable_reason,
    enforce_docker_policy,
)

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def alembic_config() -> Config:
    """Alembic configuration of the project (URL comes from ``DATABASE_URL``)."""
    return Config(str(ALEMBIC_INI))


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """URL of an empty PostgreSQL container; skip (or fail) when Docker is unavailable."""
    enforce_docker_policy(docker_unavailable_reason(), os.environ)
    with PostgresContainer(POSTGRES_IMAGE, driver="psycopg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture(scope="session")
def migrated_engine(database_url: str) -> Iterator[Engine]:
    """Engine on a database migrated once with ``alembic upgrade head``."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATABASE_URL", database_url)
        command.upgrade(alembic_config(), "head")
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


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
def engine(migrated_engine: Engine, database_url: str) -> Iterator[Engine]:
    """Engine built by the project factory on the migrated database; tables left empty.

    For tests that commit for real: every table is truncated when the test ends.
    """
    del migrated_engine  # requested only so that the schema exists
    database_engine = create_database_engine(database_url)
    try:
        yield database_engine
    finally:
        with database_engine.begin() as conn:
            conn.execute(
                text("TRUNCATE ledger_entries, settlements, contracts, batches RESTART IDENTITY")
            )
        database_engine.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    """Session factory of the project (`create_session_factory`) on `engine`."""
    return create_session_factory(engine)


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
