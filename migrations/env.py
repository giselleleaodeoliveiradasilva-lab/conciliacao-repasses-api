"""Alembic environment: the database URL comes from the ``DATABASE_URL`` variable (ADR-0003).

No URL or secret is stored in ``alembic.ini`` or in the repository. The URL must use the
psycopg 3 driver, e.g. ``postgresql+psycopg://user:password@localhost:5432/conciliacao``.
The connection is opened with the same 5 s ``connect_timeout`` as the API (ADR-0021, D7a);
a ``connect_timeout`` in the URL is overridden.
"""

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from conciliacao.infrastructure.db.models import Base
from conciliacao.infrastructure.db.session import CONNECT_TIMEOUT_SECONDS

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set; export it before running Alembic, e.g. "
            "DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/conciliacao"
        )
    return url


def run_migrations_offline() -> None:
    """Render the migration SQL without connecting (``alembic upgrade head --sql``)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run the migrations against the database, in a single transaction."""
    engine = create_engine(
        _database_url(),
        poolclass=pool.NullPool,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
