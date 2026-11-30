"""PostgreSQL 17 fixtures shared by `tests/integration` and `tests/e2e` (testcontainers).

Loaded for the whole suite by ``pytest_plugins`` in ``tests/conftest.py``, so integration and
end-to-end tests share one session-scoped container. When Docker is not available, every
test that depends on the database is **skipped with an explicit reason** (shown by ``-ra``);
it never passes silently. With ``REQUIRE_DOCKER=1`` the unavailability is a failure instead
(see `tests.integration.docker_support`). The schema is created only by
``alembic upgrade head`` (never ``metadata.create_all()``).

Cleanup of committed data (`truncate_all_tables`, ADR-0014): ``reconciliation_results`` and
``audit_events`` have a trigger that refuses ``UPDATE``, ``DELETE`` and ``TRUNCATE``
(RN-32). The cleanup transaction runs ``SET LOCAL session_replication_role = replica``, which
makes PostgreSQL skip ordinary triggers, ``TRUNCATE`` ones included, **only in that
transaction**: the trigger is never disabled (no DDL) and every other transaction, production
included, stays protected. It requires a superuser, which the test container user is; the
behavior is checked in ``tests/integration/test_audit_schema.py``.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from testcontainers.community.postgres import PostgresContainer

from conciliacao.infrastructure.db.session import create_database_engine, create_session_factory
from tests.integration.docker_support import (
    POSTGRES_IMAGE,
    docker_unavailable_reason,
    enforce_docker_policy,
)

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"

_TABLES = (
    "ledger_entries",
    "settlements",
    "contracts",
    "batches",
    "idempotency_keys",
    "reconciliation_results",
    "audit_events",
)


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


def truncate_all_tables(engine: Engine) -> None:
    """Empty every table of the schema, append-only ones included, and restart identities.

    ``SET LOCAL`` limits the replica role to this transaction, so the append-only trigger is
    skipped here and nowhere else (RN-32 stays enforced for every other transaction).
    """
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(text(f"TRUNCATE {', '.join(_TABLES)} RESTART IDENTITY"))


@pytest.fixture
def engine(migrated_engine: Engine, database_url: str) -> Iterator[Engine]:
    """Engine built by the project factory on the migrated database; tables left empty.

    For tests that commit for real: every table is emptied when the test ends
    (`truncate_all_tables`).
    """
    del migrated_engine  # requested only so that the schema exists
    database_engine = create_database_engine(database_url)
    try:
        yield database_engine
    finally:
        truncate_all_tables(database_engine)
        database_engine.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    """Session factory of the project (`create_session_factory`) on `engine`."""
    return create_session_factory(engine)
