"""Errors of the API as RFC 9457 Problem Details, mapped by one central handler (RN-42).

Every error response is ``application/problem+json`` with ``type`` (``about:blank``: the
status says it all), ``title`` (the HTTP status phrase), ``status``, ``detail`` and
``instance`` (``urn:uuid:<correlation id>``, the id of this occurrence, also sent in
``X-Correlation-ID`` and logged). Mapping (skill `padrao-api-persistencia` §1):

| Error | HTTP |
|---|---|
| `BatchValidationError` (with the ``errors`` extension) | 422 |
| `InvalidBatchError`, invalid query parameters | 422 |
| `ConflictingRecordError` | 409 |
| `PayloadTooLargeError` | 413 |
| `UnsupportedMediaTypeError` | 415 |
| other HTTP errors of the framework (unknown route, method) | their status |
| anything else | 500, from `conciliacao.api.correlation` |

Details are fixed texts or issue messages, which never echo the batch content: the messages
of `ConflictingRecordError` and `InvalidBatchError` may quote record keys or values, so they
are neither returned nor logged.
"""

from collections.abc import Callable
from http import HTTPStatus
from typing import cast

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import Scope

from conciliacao.api.mappers import to_batch_issues_out
from conciliacao.api.schemas import BatchValidationProblemDetails, ProblemDetails
from conciliacao.domain.errors import (
    BatchValidationError,
    ConflictingRecordError,
    InvalidBatchError,
)

PROBLEM_MEDIA_TYPE = "application/problem+json"
CORRELATION_ID_STATE = "correlation_id"
"""Key of the correlation id in the ASGI scope state (set by the correlation middleware)."""

_logger = structlog.get_logger("conciliacao.api")


class PayloadTooLargeError(Exception):
    """The request body is larger than the size limit (RN-41); HTTP 413."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"request body exceeds the maximum size of {limit} bytes")
        self.limit = limit


class UnsupportedMediaTypeError(Exception):
    """The request media type is not the expected one; HTTP 415."""

    def __init__(self, expected: str) -> None:
        super().__init__(f"Content-Type must be {expected}")
        self.expected = expected


def correlation_id_of(scope: Scope) -> str:
    """Correlation id of the request (always set by the correlation middleware)."""
    return str(scope["state"][CORRELATION_ID_STATE])


def problem_response(
    status: int, detail: str, correlation_id: str, problem: ProblemDetails | None = None
) -> JSONResponse:
    """RFC 9457 response; `problem` replaces the plain body when it has extensions."""
    body = problem or ProblemDetails(
        type="about:blank",
        title=HTTPStatus(status).phrase,
        status=status,
        detail=detail,
        instance=f"urn:uuid:{correlation_id}",
    )
    return JSONResponse(body.model_dump(mode="json"), status, media_type=PROBLEM_MEDIA_TYPE)


def _rejected(request: Request, status: int, error: Exception, detail: str) -> JSONResponse:
    correlation_id = correlation_id_of(request.scope)
    _logger.info(
        "request_rejected",
        correlation_id=correlation_id,
        status_code=status,
        error_type=type(error).__name__,
    )
    return problem_response(status, detail, correlation_id)


def _batch_validation(request: Request, exception: Exception) -> Response:
    error = cast(BatchValidationError, exception)  # registered for this type only
    correlation_id = correlation_id_of(request.scope)
    status = HTTPStatus.UNPROCESSABLE_CONTENT
    _logger.info(
        "request_rejected",
        correlation_id=correlation_id,
        status_code=status.value,
        error_type=type(error).__name__,
        issue_count=len(error.issues),
    )
    problem = BatchValidationProblemDetails(
        type="about:blank",
        title=status.phrase,
        status=status.value,
        detail=f"the batch file has {len(error.issues)} validation issue(s); nothing was stored",
        instance=f"urn:uuid:{correlation_id}",
        errors=to_batch_issues_out(error.issues),
    )
    return problem_response(status.value, problem.detail, correlation_id, problem)


def _invalid_batch(request: Request, error: Exception) -> Response:
    return _rejected(request, 422, error, "the batch is invalid; nothing was stored")


def _conflicting_record(request: Request, error: Exception) -> Response:
    detail = (
        "a record of the batch already exists with the same business key and different "
        "content; nothing was stored"
    )
    return _rejected(request, 409, error, detail)


def _payload_too_large(request: Request, error: Exception) -> Response:
    return _rejected(request, 413, error, str(error))


def _unsupported_media_type(request: Request, error: Exception) -> Response:
    return _rejected(request, 415, error, str(error))


def _request_validation(request: Request, exception: Exception) -> Response:
    error = cast(RequestValidationError, exception)  # registered for this type only
    # Location and message only: Pydantic's ``input`` (the value sent) is left out.
    problems = "; ".join(
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}" for item in error.errors()
    )
    return _rejected(request, 422, error, f"invalid request: {problems}")


def _http_error(request: Request, exception: Exception) -> Response:
    error = cast(StarletteHTTPException, exception)  # registered for this type only
    response = _rejected(request, error.status_code, error, HTTPStatus(error.status_code).phrase)
    if error.headers:
        response.headers.update(error.headers)  # e.g. Allow on 405
    return response


_HANDLERS: dict[type[Exception], Callable[[Request, Exception], Response]] = {
    BatchValidationError: _batch_validation,
    InvalidBatchError: _invalid_batch,
    ConflictingRecordError: _conflicting_record,
    PayloadTooLargeError: _payload_too_large,
    UnsupportedMediaTypeError: _unsupported_media_type,
    RequestValidationError: _request_validation,
    StarletteHTTPException: _http_error,
}


def register_error_handlers(app: FastAPI) -> None:
    """Install the central mapping of errors to Problem Details (RN-42)."""
    for error_type, handler in _HANDLERS.items():
        app.add_exception_handler(error_type, handler)
