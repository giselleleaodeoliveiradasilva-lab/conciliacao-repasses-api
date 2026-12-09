"""Manual actions on a reconciliation result (RN-11 to RN-14, RN-22, RN-30, RN-31, RN-41,
RN-42; ADR-0017, ADR-0018):

- ``POST /reconciliation-results/{result_id}/adjustments`` -> `AdjustResult`;
- ``POST /reconciliation-results/{result_id}/resolutions`` -> `ResolveDuplicate`;
- ``POST /reconciliation-results/{result_id}/reversals`` -> `ReverseResult`.

Thin routes: each validates the request, calls one use case and maps the new result, answered
with 201 in the format of ``GET /reconciliation-results`` and without ``Location`` (a stored
RN-22 response has only status, media type and body). The audit event is not answered; it is
in ``GET /audit-events``, with the correlation id of this request (RN-31). Errors leave as
exceptions and are mapped by `conciliacao.api.errors` (404 unknown id, 409 transition RN-30
forbids or result no longer current, 422 input the domain refuses).

Order of the checks, as in ``POST /contracts``: 415 -> 413 (body read in streaming by
`read_json_body`) -> 422 of the query -> 422 of ``result_id`` (validated by FastAPI after the
route dependencies) -> 422 of the ``Idempotency-Key`` -> 422 of the body (`parse_json_body`)
-> 422 of the domain (`ManualCorrection`, built before any claim or lock) -> claim of the key,
locks, read and effect.

The optional ``Idempotency-Key`` (RN-22) is scoped by method and concrete path, with the id
in canonical form (`run_idempotently`). Only the 201 is stored: 404, 409 and 422 roll back
the claim, so a retry with the same key is evaluated again. Locks, in this order: the row of
the key (with a key), the run lock (``RECONRUN``) and the audit chain lock (``AUDITCHN``).
There is no authentication in the MVP: the author is the one stated in the body.
"""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel

from conciliacao.api.dependencies import (
    get_clock,
    get_id_generator,
    get_unit_of_work,
    idempotency_key,
    parse_json_body,
    read_json_body,
    reject_query_parameters,
)
from conciliacao.api.errors import correlation_id_of
from conciliacao.api.idempotency import IDEMPOTENCY_KEY_OPENAPI, run_idempotently, stored_json
from conciliacao.api.mappers import to_reconciliation_result_response
from conciliacao.api.schemas import (
    ManualActionIn,
    ProblemDetails,
    ReconciliationResultResponse,
    ResolutionIn,
)
from conciliacao.application.manual_actions import AdjustResult, ResolveDuplicate, ReverseResult
from conciliacao.application.ports import Clock, IdGenerator, StoredResponse, UnitOfWork
from conciliacao.domain.reconciliation import ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult

router = APIRouter()

_PROBLEM = "application/problem+json"


def _problem(description: str) -> dict[str, object]:
    return {"description": description, "model": ProblemDetails, "content": {_PROBLEM: {}}}


def _openapi(body: type[BaseModel]) -> dict[str, object]:
    """Request body (read by a dependency, so described here) and the ``Idempotency-Key``.

    The enums of the body point to the components FastAPI already publishes for
    `ReconciliationResultResponse`, instead of Pydantic's local ``$defs``.
    """
    schema = body.model_json_schema(ref_template="#/components/schemas/{model}")
    schema.pop("$defs", None)
    return {
        "requestBody": {"required": True, "content": {"application/json": {"schema": schema}}},
        **IDEMPOTENCY_KEY_OPENAPI,
    }


_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_404_NOT_FOUND: _problem("Nenhum resultado com esse result_id."),
    status.HTTP_409_CONFLICT: _problem(
        "Transição proibida pela RN-30, resultado que não é o vigente da chave, ou "
        "Idempotency-Key já usada neste método e caminho com outra requisição (RN-22)."
    ),
    status.HTTP_413_CONTENT_TOO_LARGE: _problem("Corpo acima de 64 KiB (RN-41)."),
    status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: _problem("Content-Type diferente de application/json."),
    status.HTTP_422_UNPROCESSABLE_CONTENT: _problem(
        "result_id que não é UUID, parâmetro de query, Idempotency-Key inválida ou repetida, "
        "JSON inválido, chave repetida, corpo inválido, ou motivo, autor ou divergências "
        "recusados pelo domínio (RN-30, RN-41)."
    ),
}

# Order matters: 415 and 413 (body read first) before any 422 of the query, the path or the
# body.
_DEPENDENCIES = [Depends(read_json_body), Depends(reject_query_parameters)]


def _with_key(
    request: Request,
    uow: UnitOfWork,
    key: str,
    raw: bytearray,
    result_id: UUID,
    apply: Callable[[UnitOfWork], StoredReconciliationResult],
) -> Response:
    """Run `apply` inside `RunIdempotently` (RN-22): only its 201 is stored for the key.

    The `ManualCorrection` used by `apply` was built by the caller before this call, so input
    the domain refuses is a 422 before the key is claimed (ADR-0017 D5, ADR-0018).
    """

    def effect(transaction: UnitOfWork) -> StoredResponse:
        new = apply(transaction)
        return stored_json(status.HTTP_201_CREATED, to_reconciliation_result_response(new))

    return run_idempotently(request, uow, key, raw, effect, path_params={"result_id": result_id})


@router.post(
    "/reconciliation-results/{result_id}/adjustments",
    status_code=status.HTTP_201_CREATED,
    response_model=ReconciliationResultResponse,
    dependencies=_DEPENDENCIES,
    summary="Ajusta um resultado DIVERGENTE para CONCILIADO",
    openapi_extra=_openapi(ManualActionIn),
    responses=_RESPONSES,
)
def adjust_result(
    request: Request,
    result_id: UUID,
    raw: Annotated[bytearray, Depends(read_json_body)],
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
    clock: Annotated[Clock, Depends(get_clock)],
    ids: Annotated[IdGenerator, Depends(get_id_generator)],
) -> ReconciliationResultResponse | Response:
    """Adjust the current ``DIVERGENTE`` result `result_id`; answer the new result (RN-30)."""
    key = idempotency_key(request)  # after the query and the path, before the body
    body = parse_json_body(ManualActionIn, raw)
    correlation_id = UUID(correlation_id_of(request.scope))
    use_case = AdjustResult(uow, clock, ids)
    if key is None:
        new = use_case.execute(
            result_id, reason=body.reason, author=body.author, correlation_id=correlation_id
        )
        return to_reconciliation_result_response(new)
    correction = AdjustResult.correction(reason=body.reason, author=body.author)
    return _with_key(
        request,
        uow,
        key,
        raw,
        result_id,
        lambda transaction: use_case.apply(transaction, result_id, correction, correlation_id),
    )


@router.post(
    "/reconciliation-results/{result_id}/resolutions",
    status_code=status.HTTP_201_CREATED,
    response_model=ReconciliationResultResponse,
    dependencies=_DEPENDENCIES,
    summary="Resolve um resultado DUPLICADO em CONCILIADO ou DIVERGENTE",
    openapi_extra=_openapi(ResolutionIn),
    responses=_RESPONSES,
)
def resolve_duplicate(
    request: Request,
    result_id: UUID,
    raw: Annotated[bytearray, Depends(read_json_body)],
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
    clock: Annotated[Clock, Depends(get_clock)],
    ids: Annotated[IdGenerator, Depends(get_id_generator)],
) -> ReconciliationResultResponse | Response:
    """Resolve the current ``DUPLICADO`` result `result_id`; answer the new result (RN-14).

    The resolution does not say which settlement is accepted; the reason documents it.
    """
    key = idempotency_key(request)  # after the query and the path, before the body
    body = parse_json_body(ResolutionIn, raw)  # only CONCILIADO or DIVERGENTE pass (422)
    new_status = ReconciliationStatus(body.new_status)
    correlation_id = UUID(correlation_id_of(request.scope))
    use_case = ResolveDuplicate(uow, clock, ids)
    if key is None:
        new = use_case.execute(
            result_id,
            new_status=new_status,
            discrepancies=body.discrepancies,
            reason=body.reason,
            author=body.author,
            correlation_id=correlation_id,
        )
        return to_reconciliation_result_response(new)
    correction = ResolveDuplicate.correction(
        new_status=new_status,
        discrepancies=body.discrepancies,
        reason=body.reason,
        author=body.author,
    )
    return _with_key(
        request,
        uow,
        key,
        raw,
        result_id,
        lambda transaction: use_case.apply(transaction, result_id, correction, correlation_id),
    )


@router.post(
    "/reconciliation-results/{result_id}/reversals",
    status_code=status.HTTP_201_CREATED,
    response_model=ReconciliationResultResponse,
    dependencies=_DEPENDENCIES,
    summary="Estorna um resultado CONCILIADO, abrindo um novo ciclo em PENDENTE",
    openapi_extra=_openapi(ManualActionIn),
    responses=_RESPONSES,
)
def reverse_result(
    request: Request,
    result_id: UUID,
    raw: Annotated[bytearray, Depends(read_json_body)],
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
    clock: Annotated[Clock, Depends(get_clock)],
    ids: Annotated[IdGenerator, Depends(get_id_generator)],
) -> ReconciliationResultResponse | Response:
    """Reverse the current ``CONCILIADO`` result `result_id`; answer the new ``PENDENTE``.

    The next reconciliation run reclassifies it with the current data (RN-23).
    """
    key = idempotency_key(request)  # after the query and the path, before the body
    body = parse_json_body(ManualActionIn, raw)
    correlation_id = UUID(correlation_id_of(request.scope))
    use_case = ReverseResult(uow, clock, ids)
    if key is None:
        new = use_case.execute(
            result_id, reason=body.reason, author=body.author, correlation_id=correlation_id
        )
        return to_reconciliation_result_response(new)
    correction = ReverseResult.correction(reason=body.reason, author=body.author)
    return _with_key(
        request,
        uow,
        key,
        raw,
        result_id,
        lambda transaction: use_case.apply(transaction, result_id, correction, correlation_id),
    )
