"""FastAPI dependencies: unit of work per request, batch parser and the CSV body (RN-41).

The concrete implementations come from the composition root (`conciliacao.api.app`), which
stores them in `Wiring`; this module does not import the infrastructure. Tests replace
`get_unit_of_work` or `get_batch_parser` through ``app.dependency_overrides``.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Protocol, cast

from fastapi import Depends, Request
from fastapi.exceptions import RequestValidationError

from conciliacao.api.errors import PayloadTooLargeError, UnsupportedMediaTypeError
from conciliacao.application.ports import UnitOfWork
from conciliacao.domain.batch import BatchType, ParsedBatch

_CSV_MEDIA_TYPE = "text/csv"
_DIGITS = re.compile(r"[0-9]+")


class BatchParser(Protocol):
    """Reads the bytes of a batch file into a `ParsedBatch` (e.g. `parse_batch_csv`)."""

    def __call__(self, raw: bytes | bytearray, source: str, batch_type: BatchType) -> ParsedBatch:
        """Parse `raw`; raises `BatchValidationError` with every problem found (RN-41)."""
        ...


@dataclass(frozen=True, slots=True)
class Wiring:
    """Implementations chosen by the composition root.

    Attributes:
        unit_of_work_factory: Builds a new unit of work; called once per request.
        parse_batch: Batch file parser.
        max_body_bytes: Maximum size of a batch file body (RN-41); bodies above it are cut
            while being read.
    """

    unit_of_work_factory: Callable[[], UnitOfWork]
    parse_batch: BatchParser
    max_body_bytes: int


def _wiring(request: Request) -> Wiring:
    return cast(Wiring, request.app.state.wiring)


def get_unit_of_work(request: Request) -> UnitOfWork:
    """A new unit of work for this request; the use case opens and ends its transaction."""
    return _wiring(request).unit_of_work_factory()


def get_batch_parser(request: Request) -> BatchParser:
    """The batch file parser of the app."""
    return _wiring(request).parse_batch


def _media_type(content_type: str | None) -> str:
    # Parameters (e.g. charset) are ignored: the file is always read as UTF-8 (RN-41).
    # Media types are case-insensitive (RFC 9110).
    return (content_type or "").split(";", 1)[0].strip().lower()


def _declared_above(declared: str | None, limit: int) -> bool:
    """Whether a declared ``Content-Length`` is already above `limit` (early 413).

    Leading zeros do not change the value (``"0" * 4400 + "1"`` is 1), so they are dropped
    and the number is compared by its count of digits before any conversion: `int` refuses
    strings longer than 4300 digits, which would otherwise escape as a 500. A value with more
    significant digits than `limit` is above it, whatever its length. A missing or malformed
    value gives no early answer; the streaming check below still applies.
    """
    if declared is None or _DIGITS.fullmatch(declared) is None:
        return False
    digits = declared.lstrip("0") or "0"
    return len(digits) > len(str(limit)) or int(digits) > limit


async def read_csv_body(request: Request) -> bytearray:
    """Body of a ``text/csv`` request, read in streaming up to the size limit (RN-41).

    Async only to read the stream; the endpoints stay synchronous (ADR-0006). The declared
    ``Content-Length`` is not trusted: it only allows an early answer when it is already
    above the limit. The body is read chunk by chunk and the reading stops at the chunk that
    would cross the limit, so a larger body (with or without ``Content-Length``) never
    takes more than the limit in memory.

    Raises:
        UnsupportedMediaTypeError: The media type is not ``text/csv`` (HTTP 415).
        PayloadTooLargeError: The body is larger than the limit (HTTP 413).
    """
    if _media_type(request.headers.get("content-type")) != _CSV_MEDIA_TYPE:
        raise UnsupportedMediaTypeError(_CSV_MEDIA_TYPE)
    limit = _wiring(request).max_body_bytes
    if _declared_above(request.headers.get("content-length"), limit):
        raise PayloadTooLargeError(limit)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise PayloadTooLargeError(limit)
        body += chunk
    return body  # handed over as is: a bytes copy would double the peak (ADR-0012)


def reject_repeated_query_parameters(
    request: Request, body: Annotated[bytearray, Depends(read_csv_body)]
) -> None:
    """Reject a query parameter given more than once, e.g. ``?source=a&source=b`` (RN-41).

    FastAPI would silently keep one of the values; which source or batch type was meant is
    then ambiguous, so the request is refused, even when the values are equal.

    Depends on `read_csv_body` only for the order of the statuses: 415 and 413 come before
    any 422 of the query, as for the other query errors (validated after the dependencies).
    FastAPI caches a dependency per request, so the body is still read once and shared with
    the route.

    Raises:
        RequestValidationError: Naming every repeated parameter (HTTP 422).
    """
    del body  # requested only to run the media type and size checks first
    params = request.query_params
    repeated = sorted({name for name in params if len(params.getlist(name)) > 1})
    if repeated:
        raise RequestValidationError(
            [
                {
                    "type": "repeated_parameter",
                    "loc": ("query", name),
                    "msg": "parameter must not be repeated",
                    "input": None,
                }
                for name in repeated
            ]
        )
