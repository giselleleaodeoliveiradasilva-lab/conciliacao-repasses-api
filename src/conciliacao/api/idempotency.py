"""RN-22 at the HTTP boundary: from a request with ``Idempotency-Key`` to `RunIdempotently`.

`run_idempotently` builds the `IdempotentRequest` (route scope, key and request fingerprint),
runs the use case and turns the stored response back into HTTP. The first answer and every
replay are the same bytes; only ``X-Correlation-ID`` (set by the middleware) is new.

The scope of a key is the method and the CONCRETE path of the request (ADR-0018), in a
deterministic form: the path template of the matched route with each path parameter replaced
by its validated value in canonical form (a UUID in lowercase with hyphens), e.g.
``POST /reconciliation-results/0b6f3a52-7c1e-4d8a-9f20-5e4c3b2a1d0f/adjustments``. So the
spelling of the id (uppercase, without hyphens, braces, ``urn:uuid:``, percent-encoding) does
not change the scope, nor does a root path (proxy prefix), which is not part of the template.
For routes without path parameters (``/batches``, ``/contracts``) it is the template itself,
the same value used before.
"""

from collections.abc import Mapping
from typing import cast
from uuid import UUID

from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel
from starlette.responses import Response

from conciliacao.api.dependencies import IDEMPOTENCY_KEY_HEADER, normalized_media_type
from conciliacao.api.errors import PROBLEM_MEDIA_TYPE, conflicting_record_response
from conciliacao.application.idempotency import (
    MAX_IDEMPOTENCY_KEY_LENGTH,
    Effect,
    IdempotentRequest,
    RunIdempotently,
    request_fingerprint,
)
from conciliacao.application.ports import StoredResponse, UnitOfWork
from conciliacao.domain.errors import ConflictingRecordError

_JSON_MEDIA_TYPE = "application/json"

IDEMPOTENCY_KEY_OPENAPI: dict[str, object] = {
    "parameters": [
        {
            "name": IDEMPOTENCY_KEY_HEADER,
            "in": "header",
            "required": False,
            "description": (
                "Opcional (RN-22). Mesma chave e mesma requisição → a resposta guardada, sem "
                "novo efeito; outra requisição → 409. Vale por método e caminho concreto "
                "(o id do caminho em forma canônica); sem expiração."
            ),
            "schema": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_IDEMPOTENCY_KEY_LENGTH,
                "pattern": "^[!-~]+$",
            },
        }
    ]
}
"""OpenAPI of the header, merged into the operation by ``openapi_extra`` (the routes read
it through `conciliacao.api.dependencies.idempotency_key`, which FastAPI cannot document)."""


def stored_json(status_code: int, model: BaseModel) -> StoredResponse:
    """`model` serialized as FastAPI answers it (``JSONResponse`` of its JSON mode dump)."""
    response = JSONResponse(model.model_dump(mode="json"), status_code)
    return StoredResponse(status_code, _JSON_MEDIA_TYPE, bytes(response.body))


def _route_scope(request: Request, path_params: Mapping[str, UUID]) -> str:
    """Method and concrete path, e.g. ``POST /batches`` or
    ``POST /reconciliation-results/<uuid>/adjustments`` (RN-22 scope; see module docstring).

    Raises:
        KeyError: A path parameter of the route is missing from `path_params` (a programming
            error of the route, never a stored scope).
    """
    route = cast(APIRoute, request.scope["route"])
    path = route.path_format.format_map({name: str(value) for name, value in path_params.items()})
    return f"{request.method} {path}"


def run_idempotently(
    request: Request,
    uow: UnitOfWork,
    key: str,
    body: bytes | bytearray,
    effect: Effect,
    *,
    path_params: Mapping[str, UUID] | None = None,
) -> Response:
    """Run `effect` once for `key` on this method and path and answer, or replay, its
    response (RN-22).

    The request is identified by `request_fingerprint` of the normalized media type, the
    decoded query pairs and the body bytes. A `ConflictingRecordError` answers (and stores)
    the same 409 as without the key.

    Args:
        request: The HTTP request.
        uow: Unit of work in which the key is claimed and the effect runs.
        key: The ``Idempotency-Key``, already checked.
        body: The body bytes, as received.
        effect: The effect, run inside `uow` (see `Effect`).
        path_params: The validated path parameters of the route (none for ``/batches`` and
            ``/contracts``), written in canonical form into the scope.

    Raises:
        IdempotencyKeyReusedError: The key was used on this method and path by another
            request (409).
    """
    idempotent = IdempotentRequest(
        route=_route_scope(request, path_params or {}),
        key=key,
        request_hash=request_fingerprint(
            normalized_media_type(request.headers.get("content-type")),
            request.query_params.multi_items(),
            body,
        ),
    )

    def on_conflict(error: ConflictingRecordError) -> StoredResponse:
        response = conflicting_record_response(request, error)
        return StoredResponse(response.status_code, PROBLEM_MEDIA_TYPE, bytes(response.body))

    stored = RunIdempotently(uow).execute(idempotent, effect, on_conflict)
    return Response(stored.body, stored.status_code, media_type=stored.media_type)
