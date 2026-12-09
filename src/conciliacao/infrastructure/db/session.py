"""Engine and session factories; the database URL is always a parameter.

Configuration loading (``pydantic-settings``) is not done here: callers pass the URL.
"""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

CONNECT_TIMEOUT_SECONDS = 5
"""Maximum wait to open a database connection, in seconds (decision of the user, ADR-0021).

Passed to psycopg as ``connect_timeout``: without it, an unreachable database that drops
packets holds a request (the readiness check included) until the operating system gives up.
"""


def create_database_engine(database_url: str) -> Engine:
    """Create the engine for `database_url` (e.g. ``postgresql+psycopg://...``).

    The isolation level is pinned to ``READ COMMITTED`` (also the PostgreSQL default)
    because the repositories rely on it for RN-21 under concurrency: after an
    ``INSERT ... ON CONFLICT DO NOTHING`` skips a row committed by a concurrent transaction,
    the next statement must see that row to compare it. Under ``REPEATABLE READ`` the
    database would raise a serialization failure instead.

    Every connection is opened with ``connect_timeout`` = `CONNECT_TIMEOUT_SECONDS` (5 s);
    ``connect_args`` take precedence over the URL query, so a ``connect_timeout`` written in
    the URL is ignored. `migrations/env.py` uses the same constant.
    """
    return create_engine(
        database_url,
        isolation_level="READ COMMITTED",
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create the session factory handed to `SqlAlchemyUnitOfWork`.

    ``close_resets_only=False``: a closed session is closed for good and raises instead of
    silently starting a new transaction. Otherwise a stray reference used after the unit of
    work ended would open a transaction nobody commits or rolls back ("idle in transaction"),
    holding row locks on business keys.
    """
    return sessionmaker(bind=engine, close_resets_only=False)
