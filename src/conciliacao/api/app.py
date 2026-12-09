"""Composition root of the API; with `conciliacao.api.main`, the only modules of `api`
that import the infrastructure.

`create_app` wires the concrete implementations (SQLAlchemy unit of work, CSV parser and
its size limit, system clock and UUID4 generator) into the app; routes depend only on
`conciliacao.api.dependencies`.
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
    manual_actions,
    reconciliations,
)
from conciliacao.infrastructure.csv.batch_reader import DEFAULT_MAX_BYTES, parse_batch_csv
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from conciliacao.infrastructure.system import SystemClock, Uuid4Generator


def create_app(session_factory: sessionmaker[Session]) -> FastAPI:
    """Build the API on `session_factory` (see `create_session_factory`).

    Each request gets its own `SqlAlchemyUnitOfWork`; the instant of the audit events comes
    from `SystemClock` and the identifiers from `Uuid4Generator` (RN-16). The CSV body size
    limit is the CSV reader's `DEFAULT_MAX_BYTES` (RN-41), the same value the parser checks;
    the JSON body limit (64 KiB) is `MAX_JSON_BODY_BYTES`, in `conciliacao.api.dependencies`.
    """
    app = FastAPI(
        title="Conciliação e Auditoria de Repasses Financeiros",
        version="0.1.0",
        description="Sem autenticação (MVP): não exponha publicamente sem uma camada à frente.",
    )
    app.state.wiring = Wiring(
        unit_of_work_factory=partial(SqlAlchemyUnitOfWork, session_factory),
        parse_batch=parse_batch_csv,
        max_body_bytes=DEFAULT_MAX_BYTES,
        clock=SystemClock(),
        ids=Uuid4Generator(),
    )
    register_error_handlers(app)
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(batches.router)
    app.include_router(contracts.router)
    app.include_router(reconciliations.router)
    app.include_router(manual_actions.router)
    app.include_router(audit.router)
    app.include_router(exports.router)
    return app
