"""``POST /reconciliations``, ``GET /reconciliation-results`` and
``GET /reconciliation-results/{result_id}`` (RN-16, RN-23, RN-30, RN-31, RN-40, RN-41;
ADR-0015, ADR-0016, ADR-0018).

Thin routes: each validates the request, calls one use case (`RunReconciliation`,
`ListReconciliationResults` or `GetReconciliationResult`) and maps the result. Errors leave
as exceptions and are mapped by `conciliacao.api.errors` (RN-42). No route takes query
parameters: any given is refused with 422, as in ``/contracts``. The manual actions on a
result are in `conciliacao.api.routes.manual_actions`.

The body of ``POST /reconciliations`` is read and validated as the body of
``POST /contracts`` (`read_json_body`, then `parse_json_body` in the endpoint), so the order
is 415 -> 413 -> 422 of the query -> 422 of the body. The route takes no
``Idempotency-Key`` (it is not among the routes of RN-22): the header is ignored, as in the
routes without idempotency, and a rerun is answered by RN-23 itself (ADR-0016). The reads
ignore it too.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status

from conciliacao.api.dependencies import (
    get_clock,
    get_id_generator,
    get_unit_of_work,
    parse_json_body,
    read_json_body,
    reject_query_parameters,
)
from conciliacao.api.errors import correlation_id_of
from conciliacao.api.mappers import (
    to_reconciled_key_response,
    to_reconciliation_result_response,
    to_reference_date,
)
from conciliacao.api.schemas import (
    ProblemDetails,
    ReconciledKeyResponse,
    ReconciliationIn,
    ReconciliationResultResponse,
)
from conciliacao.application.ports import Clock, IdGenerator, UnitOfWork
from conciliacao.application.reconciliation import (
    GetReconciliationResult,
    ListReconciliationResults,
    RunReconciliation,
)

router = APIRouter()

_PROBLEM = "application/problem+json"


def _problem(description: str) -> dict[str, object]:
    return {"description": description, "model": ProblemDetails, "content": {_PROBLEM: {}}}


@router.post(
    "/reconciliations",
    status_code=status.HTTP_200_OK,
    response_model=list[ReconciledKeyResponse],
    # Order matters: 415 and 413 (body read first) before any 422 of the query or the body.
    dependencies=[Depends(read_json_body), Depends(reject_query_parameters)],
    summary="Executa a conciliação para uma data de referência",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": ReconciliationIn.model_json_schema()}},
        }
    },
    responses={
        status.HTTP_409_CONFLICT: _problem(
            "Outra transação gravou um resultado durante a execução; nada foi gravado e a "
            "execução pode ser repetida (RN-30)."
        ),
        status.HTTP_413_CONTENT_TOO_LARGE: _problem("Corpo acima de 64 KiB (RN-41)."),
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: _problem(
            "Content-Type diferente de application/json."
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: _problem(
            "JSON inválido, chave repetida, reference_date ausente ou fora do formato "
            "AAAA-MM-DD, campo desconhecido ou parâmetro de query (RN-40, RN-41)."
        ),
    },
)
def run_reconciliation(
    request: Request,
    raw: Annotated[bytearray, Depends(read_json_body)],
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
    clock: Annotated[Clock, Depends(get_clock)],
    ids: Annotated[IdGenerator, Depends(get_id_generator)],
) -> list[ReconciledKeyResponse]:
    """Run the reconciliation at `reference_date` and answer the outcome of every key.

    One item per key, in key order (RN-16), with the status of the current result after the
    run and what the run did with the key; no aggregated summary. The events are stored with
    the correlation id of this request (RN-31).
    """
    reference_date = to_reference_date(parse_json_body(ReconciliationIn, raw))
    correlation_id = UUID(correlation_id_of(request.scope))
    outcome = RunReconciliation(uow, clock, ids).execute(reference_date, correlation_id)
    return [to_reconciled_key_response(reconciled) for reconciled in outcome]


@router.get(
    "/reconciliation-results",
    response_model=list[ReconciliationResultResponse],
    dependencies=[Depends(reject_query_parameters)],
    summary="Lista o resultado vigente de cada chave",
    responses={status.HTTP_422_UNPROCESSABLE_CONTENT: _problem("Parâmetro de query (RN-41).")},
)
def list_reconciliation_results(
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
) -> list[ReconciliationResultResponse]:
    """The current result of every key, in key order, without filters or pagination.

    The older results of a key stay stored (RN-30) and are not listed.
    """
    return [
        to_reconciliation_result_response(result)
        for result in ListReconciliationResults(uow).execute()
    ]


@router.get(
    "/reconciliation-results/{result_id}",
    response_model=ReconciliationResultResponse,
    dependencies=[Depends(reject_query_parameters)],
    summary="Consulta um resultado pelo id, vigente ou não",
    responses={
        status.HTTP_404_NOT_FOUND: _problem("Nenhum resultado com esse result_id."),
        status.HTTP_422_UNPROCESSABLE_CONTENT: _problem(
            "Parâmetro de query ou result_id que não é UUID (RN-41)."
        ),
    },
)
def get_reconciliation_result(
    result_id: UUID,
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
) -> ReconciliationResultResponse:
    """The stored result `result_id`, current or not (RN-30: corrected results stay
    preserved and consultable), in the format of the listing and without telling whether it
    is the current one (ADR-0018)."""
    return to_reconciliation_result_response(GetReconciliationResult(uow).execute(result_id))
