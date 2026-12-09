"""``POST /batches``: import a CSV batch file (RN-20, RN-21, RN-22, RN-41).

The route is thin: it validates the request (media type, size, query, ``Idempotency-Key``),
reads the file with the batch parser, calls the use case `ImportBatch` (through
`RunIdempotently` when the key is sent) and maps the result. Errors leave as exceptions and
are mapped by `conciliacao.api.errors` (RN-42).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status

from conciliacao.api.dependencies import (
    BatchParser,
    get_batch_parser,
    get_unit_of_work,
    idempotency_key,
    read_csv_body,
    reject_repeated_query_parameters,
)
from conciliacao.api.idempotency import IDEMPOTENCY_KEY_OPENAPI, run_idempotently, stored_json
from conciliacao.api.mappers import to_batch_type, to_import_batch_response
from conciliacao.api.schemas import (
    BatchValidationProblemDetails,
    ImportBatchQuery,
    ImportBatchResponse,
    ProblemDetails,
)
from conciliacao.application.import_batch import ImportBatch, ImportBatchResult
from conciliacao.application.ports import StoredResponse, UnitOfWork

router = APIRouter()

_PROBLEM = "application/problem+json"


def _problem(description: str, model: type[ProblemDetails] = ProblemDetails) -> dict[str, object]:
    return {"description": description, "model": model, "content": {_PROBLEM: {}}}


def _status_of(result: ImportBatchResult) -> int:
    return status.HTTP_201_CREATED if result.created else status.HTTP_200_OK


@router.post(
    "/batches",
    status_code=status.HTTP_201_CREATED,
    response_model=ImportBatchResponse,
    dependencies=[Depends(reject_repeated_query_parameters)],
    summary="Importa um lote CSV",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
        },
        **IDEMPOTENCY_KEY_OPENAPI,
    },
    responses={
        status.HTTP_200_OK: {
            "description": "Lote já existente (mesmo hash): nada foi gravado (RN-20).",
            "model": ImportBatchResponse,
        },
        status.HTTP_409_CONFLICT: _problem(
            "Registro conflitante (RN-21), nada foi gravado; ou Idempotency-Key já usada com "
            "outra requisição (RN-22)."
        ),
        status.HTTP_413_CONTENT_TOO_LARGE: _problem(
            "Corpo acima do limite configurado (padrão 10 MiB, RN-41)."
        ),
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: _problem("Content-Type diferente de text/csv."),
        status.HTTP_422_UNPROCESSABLE_CONTENT: _problem(
            "Arquivo ou parâmetros inválidos (RN-41); `errors` lista os problemas do arquivo.",
            BatchValidationProblemDetails,
        ),
    },
)
def import_batch(
    request: Request,
    query: Annotated[ImportBatchQuery, Query()],
    raw: Annotated[bytearray, Depends(read_csv_body)],
    parse: Annotated[BatchParser, Depends(get_batch_parser)],
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
    response: Response,
) -> ImportBatchResponse | Response:
    """Import the CSV body as a batch of `batch_type` from `source`.

    Answers 201 with the new batch, or 200 when a batch with the same hash already existed
    and nothing was written (RN-20). No ``Location`` header: there is no batch resource.
    With ``Idempotency-Key``, the answer is stored for the key and replayed (RN-22).
    """
    key = idempotency_key(request)  # after the query (validated by FastAPI), before the file
    parsed = parse(raw, query.source, to_batch_type(query.batch_type))
    if key is None:
        result = ImportBatch(uow).execute(parsed)
        response.status_code = _status_of(result)
        return to_import_batch_response(result)

    def effect(transaction: UnitOfWork) -> StoredResponse:
        result = ImportBatch.apply(transaction, parsed)
        return stored_json(_status_of(result), to_import_batch_response(result))

    return run_idempotently(request, uow, key, raw, effect)
