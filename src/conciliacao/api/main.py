"""ASGI entry point: ``uv run uvicorn conciliacao.api.main:app``.

The configuration is read from the environment when the app starts (`load_settings`,
ADR-0021): ``DATABASE_URL`` (required, e.g. ``postgresql+psycopg://user:password@host:5432/db``)
and ``CONCILIACAO_MAX_UPLOAD_BYTES`` (optional, default 10 MiB, RN-41). Without a valid
configuration the start fails with a clear message that never shows the URL nor its password.
The only module that imports `conciliacao.api.settings`.
"""

from fastapi import FastAPI

from conciliacao.api.app import create_app
from conciliacao.api.logs import configure_logging
from conciliacao.api.settings import load_settings
from conciliacao.infrastructure.db.session import create_database_engine, create_session_factory


def _build_app() -> FastAPI:
    settings = load_settings()
    configure_logging()
    engine = create_database_engine(settings.database_url.get_secret_value())
    return create_app(create_session_factory(engine), max_upload_bytes=settings.max_upload_bytes)


app = _build_app()
