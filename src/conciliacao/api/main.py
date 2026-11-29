"""ASGI entry point: ``uv run uvicorn conciliacao.api.main:app``.

``DATABASE_URL`` (e.g. ``postgresql+psycopg://user:password@host:5432/db``) is read from the
environment when the app starts; without it, the start fails with a clear message.
Configuration through ``pydantic-settings`` is planned for a later increment.
"""

import os

from fastapi import FastAPI

from conciliacao.api.app import create_app
from conciliacao.api.logs import configure_logging
from conciliacao.infrastructure.db.session import create_database_engine, create_session_factory


def _database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set: export it before starting the API, "
            "e.g. DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/conciliacao"
        )
    return url


def _build_app() -> FastAPI:
    database_url = _database_url()
    configure_logging()
    return create_app(create_session_factory(create_database_engine(database_url)))


app = _build_app()
