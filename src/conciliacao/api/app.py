"""Composition root of the API; with `conciliacao.api.main`, the only modules of `api`
that import the infrastructure.

`create_app` wires the concrete implementations (SQLAlchemy unit of work, CSV parser and
its size limit, system clock, UUID4 generator and database probe) into the app; routes depend
only on `conciliacao.api.dependencies`. It also mounts the web interface (``/`` and ``/ui``,
`conciliacao.api.routes.ui`, ADR-0023), a static client of these same routes.
"""

from functools import partial

from fastapi import FastAPI
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.api.correlation import CorrelationIdMiddleware
from conciliacao.api.dependencies import Wiring
from conciliacao.api.errors import register_error_handlers
from conciliacao.api.routes import (
    audit,
    batches,
    contracts,
    exports,
    health,
    manual_actions,
    reconciliations,
    ui,
)
from conciliacao.infrastructure.csv.batch_reader import (
    DEFAULT_MAX_BYTES,
    MAX_ALLOWED_BYTES,
    parse_batch_csv,
)
from conciliacao.infrastructure.db.health import SqlAlchemyDatabaseProbe
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from conciliacao.infrastructure.system import SystemClock, Uuid4Generator


def create_app(
    session_factory: sessionmaker[Session], *, max_upload_bytes: int = DEFAULT_MAX_BYTES
) -> FastAPI:
    """Build the API on `session_factory` (see `create_session_factory`).

    Each request gets its own `SqlAlchemyUnitOfWork`; the instant of the audit events comes
    from `SystemClock` and the identifiers from `Uuid4Generator` (RN-16); the readiness check
    pings the database through `SqlAlchemyDatabaseProbe` on the same factory (ADR-0021).

    `max_upload_bytes` is the size limit of the import files (RN-41; from
    ``CONCILIACAO_MAX_UPLOAD_BYTES`` in `conciliacao.api.main`, default the CSV reader's
    `DEFAULT_MAX_BYTES`, 10 MiB). It is used both by the streaming read of the body (413) and
    by the CSV reader, so a limit above 10 MiB is not refused by the reader's own default. The
    JSON body limit (64 KiB) is fixed: `MAX_JSON_BODY_BYTES`, in `conciliacao.api.dependencies`.

    Raises:
        ValueError: `max_upload_bytes` is outside 1 to `MAX_ALLOWED_BYTES` (100 MiB), the
            range `Settings` also enforces (defense for other callers).
    """
    if not 1 <= max_upload_bytes <= MAX_ALLOWED_BYTES:
        raise ValueError(f"max_upload_bytes must be between 1 and {MAX_ALLOWED_BYTES}")
    app = FastAPI(
        title="Conciliação e Auditoria de Repasses Financeiros",
        version="1.0.0",
        description="Sem autenticação (MVP): não exponha publicamente sem uma camada à frente.",
    )
    app.state.wiring = Wiring(
        unit_of_work_factory=partial(SqlAlchemyUnitOfWork, session_factory),
        parse_batch=partial(parse_batch_csv, max_bytes=max_upload_bytes),
        max_body_bytes=max_upload_bytes,
        clock=SystemClock(),
        ids=Uuid4Generator(),
        database_probe=SqlAlchemyDatabaseProbe(session_factory),
    )
    register_error_handlers(app)
    # Inside the correlation middleware: the interface's errors also get the headers.
    app.add_middleware(ui.UiSecurityHeadersMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(batches.router)
    app.include_router(contracts.router)
    app.include_router(reconciliations.router)
    app.include_router(manual_actions.router)
    app.include_router(audit.router)
    app.include_router(exports.router)
    app.include_router(health.router)
    app.include_router(ui.router)
    return app
