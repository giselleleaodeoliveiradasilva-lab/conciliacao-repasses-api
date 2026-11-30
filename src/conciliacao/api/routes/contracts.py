"""``POST /contracts`` and ``GET /contracts`` (RN-04 to RN-06, RN-16, RN-22, RN-41).

Thin routes: each validates the request, calls one use case (`RegisterContract` or
`ListContracts`) and maps the result. Errors leave as exceptions and are mapped by
`conciliacao.api.errors` (RN-42). Neither route takes query parameters: any given is
refused with 422, as unknown or repeated parameters are in ``POST /batches``.

The body of ``POST /contracts`` is not a FastAPI body parameter: FastAPI would decode it
before any dependency (so a malformed ``+json`` body answered 422 before the 415), would
read it whole whatever its size and would keep the last value of a repeated key. It is read
by `read_json_body` (415, then 413 above 64 KiB, in streaming) and decoded and validated by
`parse_json_body` (422) in the endpoint, after the ``Idempotency-Key`` is checked, so the
order is 415 -> 413 -> 422 of the query -> 422 of the key -> 422 of the body (RN-22). The
OpenAPI document still describes it, with the schema of `ContractIn`.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from conciliacao.api.dependencies import (
    get_unit_of_work,
    idempotency_key,
    parse_json_body,
    read_json_body,
    reject_query_parameters,
)
from conciliacao.api.idempotency import IDEMPOTENCY_KEY_OPENAPI, run_idempotently, stored_json
from conciliacao.api.mappers import to_contract, to_contract_response
from conciliacao.api.schemas import ContractIn, ContractResponse, ProblemDetails
from conciliacao.application.contracts import ListContracts, RegisterContract
from conciliacao.application.ports import StoredResponse, UnitOfWork

router = APIRouter()

_PROBLEM = "application/problem+json"


def _problem(description: str) -> dict[str, object]:
    return {"description": description, "model": ProblemDetails, "content": {_PROBLEM: {}}}


@router.post(
    "/contracts",
    status_code=status.HTTP_201_CREATED,
    response_model=ContractResponse,
    # Order matters: 415 and 413 (body read first) before any 422 of the query or the body.
    dependencies=[Depends(read_json_body), Depends(reject_query_parameters)],
    summary="Cadastra um contrato",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": ContractIn.model_json_schema()}},
        },
        **IDEMPOTENCY_KEY_OPENAPI,
    },
    responses={
        status.HTTP_409_CONFLICT: _problem(
            "Idempotency-Key já usada nesta rota com outra requisição (RN-22)."
        ),
        status.HTTP_413_CONTENT_TOO_LARGE: _problem("Corpo acima de 64 KiB (RN-41)."),
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: _problem(
            "Content-Type diferente de application/json."
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: _problem(
            "JSON inválido, chave repetida, corpo inválido, termos do contrato rejeitados, "
            "parâmetro de query (RN-41) ou Idempotency-Key inválida ou repetida (RN-22)."
        ),
    },
)
def register_contract(
    request: Request,
    raw: Annotated[bytearray, Depends(read_json_body)],
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
) -> ContractResponse | Response:
    """Store a contract and answer it in the format of ``GET /contracts``.

    Duplicated or overlapping contracts are accepted (RN-06 is applied at reconciliation).
    No ``Location`` header: there is no resource for a single contract. With
    ``Idempotency-Key``, the answer is stored for the key and replayed (RN-22).
    """
    key = idempotency_key(request)  # after the query, before the body (see module docstring)
    contract = to_contract(parse_json_body(ContractIn, raw))
    if key is None:
        return to_contract_response(RegisterContract(uow).execute(contract))

    def effect(transaction: UnitOfWork) -> StoredResponse:
        stored = RegisterContract.apply(transaction, contract)
        return stored_json(status.HTTP_201_CREATED, to_contract_response(stored))

    return run_idempotently(request, uow, key, raw, effect)


@router.get(
    "/contracts",
    response_model=list[ContractResponse],
    dependencies=[Depends(reject_query_parameters)],
    summary="Lista os contratos",
    responses={status.HTTP_422_UNPROCESSABLE_CONTENT: _problem("Parâmetro de query (RN-41).")},
)
def list_contracts(
    uow: Annotated[UnitOfWork, Depends(get_unit_of_work)],
) -> list[ContractResponse]:
    """Every contract, in insertion order, without filters or pagination (RN-16)."""
    return [to_contract_response(contract) for contract in ListContracts(uow).execute()]
