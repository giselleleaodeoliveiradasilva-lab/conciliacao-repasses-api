"""Helpers for tests with two concurrent transactions on a real PostgreSQL (RN-20, RN-21)."""

import time
from dataclasses import dataclass

import pytest
from sqlalchemy import Engine, text

from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork

LOCK_WAIT_TIMEOUT_SECONDS = 10.0
RESULT_TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True)
class ConcurrentUnitOfWork:
    """Unit of work whose sessions all use one known connection (backend `pid`)."""

    uow: SqlAlchemyUnitOfWork
    pid: int


def wait_until_backend_waits_on_a_lock(engine: Engine, pid: int) -> None:
    """Block until the backend `pid` (the second transaction) is waiting on a lock.

    Proves the second transaction really reached the database and is blocked by the first
    one's uncommitted row, instead of running after the first one finished.
    """
    deadline = time.monotonic() + LOCK_WAIT_TIMEOUT_SECONDS
    query = text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid")
    while time.monotonic() < deadline:
        # A new connection per poll: pg_stat_activity is a per-transaction snapshot.
        with engine.connect() as conn:
            if conn.execute(query, {"pid": pid}).scalar_one_or_none() == "Lock":
                return
        time.sleep(0.05)
    pytest.fail("the concurrent transaction never blocked on the first one")
