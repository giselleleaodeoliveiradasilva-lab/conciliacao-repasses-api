"""``POST /batches``: import a CSV batch file (RN-20, RN-21, RN-41).

The route is thin: it validates the request (media type, size, query), reads the file with
the batch parser, calls the one use case `ImportBatch` and maps the result. Errors leave as
exceptions and are mapped by `conciliacao.api.errors` (RN-42).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from conciliacao.api.dependencies import (
    BatchParser,
    get_batch_parser,
    get_unit_of_work,
    read_csv_body,
    reject_repeated_query_parameters,
)
from conciliacao.api.mappers import to_batch_type, to_import_batch_response
from conciliacao.api.schemas import (
    BatchValidationProblemDetails,
    ImportBatchQuery,
    ImportBatchResponse,
    ProblemDetails,
)
from conciliacao.application.import_batch import ImportBatch
from conciliacao.application.ports import UnitOfWork

router = APIRouter()

_PROBLEM = "application/problem+json"


def _problem(description: str, model: type[ProblemDetails] = ProblemDetails) -> dict[str, object]:
    return {"description": description, "model": model, "content": {_PROBLEM: {}}}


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
        }
    },
    responses={
        status.HTTP_200_OK: {
            "description": "Lote já existente (mesmo hash): nada foi gravado (RN-20).",
            "model": ImportBatchResponse,
        },
        status.HTTP_409_CONFLICT: _problem("Registro conflitante (RN-21); nada foi gravado."),
        status.HTTP_413_CONTENT_TOO_LARGE: _problem("Corpo acima de 10 MiB (RN-41)."),
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: _problem("Content-Type diferente de text/csv."),
        status.HTTP_422_UNPROCESSABLE_CONTENT: _problem(
            "Arquivo ou parâmetros inválidos (RN-41); `errors` lista os problemas do arquivo.",
            BatchValidationProblemDetails,
        ),
    },
)
def import_batch(
    query: Annotated[ImportBatchQuery, Query()],
    raw: Annotated[bytearray, Depends(read_csv_body)],
    parse: Annotated[BatchParser, Depends(get_batch_parser)],
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
    response: Response,
) -> ImportBatchResponse:
    """Import the CSV body as a batch of `batch_type` from `source`.

    Answers 201 with the new batch, or 200 when a batch with the same hash already existed
    and nothing was written (RN-20). No ``Location`` header: there is no batch resource.
    """
    parsed = parse(raw, query.source, to_batch_type(query.batch_type))
    result = ImportBatch(uow).execute(parsed)
    response.status_code = status.HTTP_201_CREATED if result.created else status.HTTP_200_OK
    return to_import_batch_response(result)
