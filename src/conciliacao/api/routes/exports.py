"""``GET /exports/reconciliation-results.csv`` and ``GET /exports/audit-events.csv``
(RN-16, RN-30, RN-33, RN-41 to RN-43; ADR-0020).

Thin, read-only routes: each calls the use case of the matching JSON listing
(`ListReconciliationResults` or `ListAuditEvents`), so the rows and their order are the same,
and writes them with `conciliacao.api.csv_export` (RN-43). No query parameters (422), no
filters nor pagination, as the JSON listings; the ``Idempotency-Key`` is ignored.

The body is built whole before the response starts (no streaming): the use cases already
materialize every row, and an error while reading (such as `UnreadableStoredRecordError`, the
own 500 of ADR-0019) becomes a complete Problem Details response, never a cut 200.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from conciliacao.api.csv_export import audit_events_csv, reconciliation_results_csv
from conciliacao.api.dependencies import get_unit_of_work, reject_query_parameters
from conciliacao.api.schemas import ProblemDetails
from conciliacao.application.audit import ListAuditEvents
from conciliacao.application.ports import UnitOfWork
from conciliacao.application.reconciliation import ListReconciliationResults

router = APIRouter()

CSV_MEDIA_TYPE = "text/csv; charset=utf-8"
_PROBLEM = "application/problem+json"


def _responses(filename: str) -> dict[int | str, dict[str, object]]:
    return {
        status.HTTP_200_OK: {
            "description": f"CSV em UTF-8 com BOM, anexo {filename} (RN-43).",
            "content": {"text/csv": {"schema": {"type": "string"}}},
        },
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "description": "Parâmetro de query (RN-41).",
            "model": ProblemDetails,
            "content": {_PROBLEM: {}},
        },
        status.HTTP_500_INTERNAL_SERVER_ERROR: {
            "description": "Registro gravado ilegível (ADR-0019); nenhum CSV é enviado.",
            "model": ProblemDetails,
            "content": {_PROBLEM: {}},
        },
    }


def _attachment(body: bytes, filename: str) -> Response:
    return Response(
        content=body,
        media_type=CSV_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


_RESULTS_FILE = "reconciliation-results.csv"
_EVENTS_FILE = "audit-events.csv"


@router.get(
    f"/exports/{_RESULTS_FILE}",
    response_class=Response,
    dependencies=[Depends(reject_query_parameters)],
    summary="Exporta em CSV o resultado vigente de cada chave",
    responses=_responses(_RESULTS_FILE),
)
def export_reconciliation_results(
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
) -> Response:
    """The rows of ``GET /reconciliation-results`` (current results, key order) as CSV."""
    body = reconciliation_results_csv(ListReconciliationResults(uow).execute())
    return _attachment(body, _RESULTS_FILE)


@router.get(
    f"/exports/{_EVENTS_FILE}",
    response_class=Response,
    dependencies=[Depends(reject_query_parameters)],
    summary="Exporta em CSV a trilha de auditoria",
    responses=_responses(_EVENTS_FILE),
)
def export_audit_events(uow: Annotated[UnitOfWork, Depends(get_unit_of_work)]) -> Response:
    """The rows of ``GET /audit-events`` (insertion order, the chain order) as CSV."""
    return _attachment(audit_events_csv(ListAuditEvents(uow).execute()), _EVENTS_FILE)
