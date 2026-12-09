"""Errors of the API as RFC 9457 Problem Details, mapped by one central handler (RN-42).

Every error response is ``application/problem+json`` with ``type`` (``about:blank``: the
status says it all), ``title`` (the HTTP status phrase), ``status``, ``detail`` and
``instance`` (``urn:uuid:<correlation id>``, the id of this occurrence, also sent in
``X-Correlation-ID`` and logged). Mapping (skill `padrao-api-persistencia` §1):

| Error | HTTP |
|---|---|
| `BatchValidationError` (with the ``errors`` extension) | 422 |
| `InvalidBatchError`, invalid query parameters or JSON body | 422 |
| `InvalidContractError`, `InvalidFeeRateError` | 422 |
| `CurrencyMismatchError`, `InvalidCurrencyError` | 422 |
| `InvalidManualActionError` | 422 |
| `ConflictingRecordError`, `IdempotencyKeyReusedError` | 409 |
| `StaleReconciliationResultError` (one neutral text for every route) | 409 |
| `InvalidTransitionError` | 409 |
| `ReconciliationResultNotFoundError` | 404 |
| `PayloadTooLargeError` | 413 |
| `UnsupportedMediaTypeError` | 415 |
| other HTTP errors of the framework (unknown route, method) | their status |
| `UnreadableStoredRecordError` (a stored row that is not a valid record) | 500, own text |
| `DatabaseUnavailableError` (readiness check, ADR-0021) | 503, fixed text |
| anything else | 500, from `conciliacao.api.correlation` |

Details are fixed texts or issue messages, which never echo the batch content nor the values
of a JSON body (names of keys and query parameters are shown cut and escaped): the messages
of `ConflictingRecordError`, `InvalidBatchError`, `StaleReconciliationResultError`, of the
contract errors and of the manual action errors (`InvalidManualActionError`,
`InvalidTransitionError`, `ReconciliationResultNotFoundError`) may quote record keys, ids,
statuses or values, so they are neither returned nor logged. An invalid UUID in the path is
reported with a fixed message: Pydantic's own message quotes a character of the value.
An unreadable stored row is answered with a fixed text too, and logged as an error with the
kind and the id of the row only, never its content nor the chained error (ADR-0019).
A failed readiness check is answered with a fixed text and logged as a warning with the
types of the errors only, never the message of the database error (ADR-0021).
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
from conciliacao.application.ports import DatabaseUnavailableError, UnreadableStoredRecordError
from conciliacao.domain.errors import (
    BatchValidationError,
    ConflictingRecordError,
    CurrencyMismatchError,
    IdempotencyKeyReusedError,
    InvalidBatchError,
    InvalidContractError,
    InvalidCurrencyError,
    InvalidFeeRateError,
    InvalidManualActionError,
    InvalidTransitionError,
    ReconciliationResultNotFoundError,
    StaleReconciliationResultError,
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


def conflicting_record_response(request: Request, error: Exception) -> JSONResponse:
    """409 of a `ConflictingRecordError` (RN-21), logged as rejected.

    Public so that RN-22 can store this same response for an ``Idempotency-Key``.
    """
    detail = (
        "a record of the batch already exists with the same business key and different "
        "content; nothing was stored"
    )
    return _rejected(request, 409, error, detail)


def _idempotency_key_reused(request: Request, error: Exception) -> Response:
    # Fixed text: neither the key nor anything of the request is echoed (RN-22).
    detail = "the Idempotency-Key was already used with a different request; nothing was stored"
    return _rejected(request, 409, error, detail)


def _stale_reconciliation_result(request: Request, error: Exception) -> Response:
    # One neutral fixed text for the run and the manual actions (ADR-0018): the message
    # quotes the key or the id. Whatever was attempted was rolled back whole.
    detail = (
        "the reconciliation result is not the current result of its key, or it changed "
        "meanwhile; nothing was stored"
    )
    return _rejected(request, 409, error, detail)


def _invalid_transition(request: Request, error: Exception) -> Response:
    # Fixed text: the message names the statuses (RN-30).
    detail = (
        "the action is not allowed from the status of the reconciliation result (RN-30); "
        "nothing was stored"
    )
    return _rejected(request, 409, error, detail)


def _reconciliation_result_not_found(request: Request, error: Exception) -> Response:
    # Fixed text: the message quotes the id.
    return _rejected(request, 404, error, "reconciliation result not found")


def _invalid_manual_action(request: Request, error: Exception) -> Response:
    # Fixed text: the message may name the author, the reason or a value (ADR-0018).
    detail = (
        "the manual action is invalid: reason (up to 1000 characters) and author (up to 128 "
        "characters, never 'sistema') must be non-blank text, and the discrepancies must fit "
        "the new status; nothing was stored"
    )
    return _rejected(request, 422, error, detail)


_UNREADABLE_STORED_RECORD = (
    "a stored record could not be read as a valid record; nothing was changed"
)


def _unreadable_stored_record(request: Request, exception: Exception) -> Response:
    error = cast(UnreadableStoredRecordError, exception)  # registered for this type only
    correlation_id = correlation_id_of(request.scope)
    status = HTTPStatus.INTERNAL_SERVER_ERROR
    # Kind and id only (a system-generated UUID): never the row content, the message of the
    # chained domain error nor a stack trace (ADR-0019). The id is not in the response.
    _logger.error(
        "unreadable_stored_record",
        correlation_id=correlation_id,
        status_code=status.value,
        error_type=type(error).__name__,
        record_type=error.record_type,
        record_id=str(error.record_id),
    )
    return problem_response(status.value, _UNREADABLE_STORED_RECORD, correlation_id)


def _database_unavailable(request: Request, exception: Exception) -> Response:
    error = cast(DatabaseUnavailableError, exception)  # registered for this type only
    correlation_id = correlation_id_of(request.scope)
    status = HTTPStatus.SERVICE_UNAVAILABLE
    # Types only: the message of the database error may name the host, the user or the SQL.
    _logger.warning(
        "database_unavailable",
        correlation_id=correlation_id,
        status_code=status.value,
        error_type=type(error).__name__,
        cause_type=error.cause_type,
    )
    return problem_response(status.value, "the database is not available", correlation_id)


def _invalid_contract(request: Request, error: Exception) -> Response:
    return _rejected(request, 422, error, "the contract is invalid; nothing was stored")


def _invalid_fee_rate(request: Request, error: Exception) -> Response:
    detail = "the fee rate of the contract is invalid; nothing was stored"
    return _rejected(request, 422, error, detail)


def _currency_mismatch(request: Request, error: Exception) -> Response:
    detail = "the amounts of the contract are not in its currency; nothing was stored"
    return _rejected(request, 422, error, detail)


def _invalid_currency(request: Request, error: Exception) -> Response:
    detail = "the currency must be an ISO 4217 code (3 uppercase letters); nothing was stored"
    return _rejected(request, 422, error, detail)


def _payload_too_large(request: Request, error: Exception) -> Response:
    return _rejected(request, 413, error, str(error))


def _unsupported_media_type(request: Request, error: Exception) -> Response:
    return _rejected(request, 415, error, str(error))


MAX_SHOWN_NAME_LENGTH = 64
"""Characters of a key or parameter name shown in a 422 ``detail``; longer names are cut."""


def _escaped(char: str) -> str:
    code = ord(char)
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


_BACKSLASH = chr(92)


def _shown_char(char: str) -> str:
    return char if char.isprintable() else _escaped(char)


def _shown_name(part: object) -> str:
    """A part of an error location as shown in ``detail`` (RN-42).

    Names of keys and query parameters come from the client: they are cut to
    `MAX_SHOWN_NAME_LENGTH` characters (marked with ``…``) and then every non-printable
    character (controls such as NUL, line breaks, format characters) is escaped as
    ``\\uXXXX`` (``\\UXXXXXXXX`` above U+FFFF), so a name cannot grow the response
    nor forge lines in what shows it. A literal backslash is doubled, so it is never mistaken
    for one of these escapes.
    """
    text = str(part)
    if len(text) > MAX_SHOWN_NAME_LENGTH:
        text = text[:MAX_SHOWN_NAME_LENGTH] + "…"
    return "".join(_BACKSLASH * 2 if char == _BACKSLASH else _shown_char(char) for char in text)


_INVALID_UUID = "Input should be a valid UUID"
"""Fixed message of an invalid UUID: Pydantic's ``uuid_parsing`` message quotes a character
of the value (e.g. "found `P` at 0"), and a path parameter must not be echoed (RN-42)."""


def _shown_message(item: dict[str, object]) -> str:
    return _INVALID_UUID if str(item["type"]).startswith("uuid_") else str(item["msg"])


def _request_validation(request: Request, exception: Exception) -> Response:
    error = cast(RequestValidationError, exception)  # registered for this type only
    # Location and message only: Pydantic's ``input`` (the value sent) is left out.
    problems = "; ".join(
        f"{'.'.join(_shown_name(part) for part in item['loc'])}: {_shown_message(item)}"
        for item in error.errors()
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
    ConflictingRecordError: conflicting_record_response,
    IdempotencyKeyReusedError: _idempotency_key_reused,
    StaleReconciliationResultError: _stale_reconciliation_result,
    InvalidTransitionError: _invalid_transition,
    ReconciliationResultNotFoundError: _reconciliation_result_not_found,
    InvalidManualActionError: _invalid_manual_action,
    UnreadableStoredRecordError: _unreadable_stored_record,
    DatabaseUnavailableError: _database_unavailable,
    # The more specific InvalidFeeRateError is listed too: Starlette picks by the MRO.
    InvalidContractError: _invalid_contract,
    InvalidFeeRateError: _invalid_fee_rate,
    CurrencyMismatchError: _currency_mismatch,
    InvalidCurrencyError: _invalid_currency,
    PayloadTooLargeError: _payload_too_large,
    UnsupportedMediaTypeError: _unsupported_media_type,
    RequestValidationError: _request_validation,
    StarletteHTTPException: _http_error,
}


def register_error_handlers(app: FastAPI) -> None:
    """Install the central mapping of errors to Problem Details (RN-42)."""
    for error_type, handler in _HANDLERS.items():
        app.add_exception_handler(error_type, handler)
