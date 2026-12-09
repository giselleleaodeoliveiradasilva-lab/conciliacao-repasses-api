"""FastAPI dependencies: unit of work per request, batch parser, clock and identifier
generator (RN-16), the database probe of the readiness check (ADR-0021), the request bodies
(CSV and JSON, read in streaming up to a size limit), the JSON media type, the query parameter
checks (RN-41) and the ``Idempotency-Key`` header (RN-22).

The concrete implementations come from the composition root (`conciliacao.api.app`), which
stores them in `Wiring`; this module does not import the infrastructure. Tests replace
`get_unit_of_work`, `get_batch_parser`, `get_clock`, `get_id_generator` or
`get_database_probe` through
``app.dependency_overrides``.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Protocol, cast

from fastapi import Depends, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError

from conciliacao.api.errors import PayloadTooLargeError, UnsupportedMediaTypeError
from conciliacao.application.idempotency import is_valid_idempotency_key
from conciliacao.application.ports import Clock, DatabaseProbe, IdGenerator, UnitOfWork
from conciliacao.domain.batch import BatchType, ParsedBatch

_CSV_MEDIA_TYPE = "text/csv"
_JSON_MEDIA_TYPE = "application/json"
_DIGITS = re.compile(r"[0-9]+")

MAX_JSON_BODY_BYTES = 64 * 1024
"""Maximum size of a JSON request body, 64 KiB (RN-41); larger bodies answer 413."""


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
        max_body_bytes: Maximum size of a batch file body (RN-41, configurable since
            ADR-0021); bodies above it are cut while being read.
        clock: Source of the current instant of the audit events (RN-16, RN-40).
        ids: Source of the identifiers of results and events (RN-16).
        database_probe: Checks that the database answers (``GET /health/ready``).
    """

    unit_of_work_factory: Callable[[], UnitOfWork]
    parse_batch: BatchParser
    max_body_bytes: int
    clock: Clock
    ids: IdGenerator
    database_probe: DatabaseProbe


def _wiring(request: Request) -> Wiring:
    return cast(Wiring, request.app.state.wiring)


def get_unit_of_work(request: Request) -> UnitOfWork:
    """A new unit of work for this request; the use case opens and ends its transaction."""
    return _wiring(request).unit_of_work_factory()


def get_batch_parser(request: Request) -> BatchParser:
    """The batch file parser of the app."""
    return _wiring(request).parse_batch


def get_clock(request: Request) -> Clock:
    """The clock of the app (the only source of the instant, RN-16)."""
    return _wiring(request).clock


def get_id_generator(request: Request) -> IdGenerator:
    """The identifier generator of the app."""
    return _wiring(request).ids


def get_database_probe(request: Request) -> DatabaseProbe:
    """The database probe of the app (readiness check, ADR-0021)."""
    return _wiring(request).database_probe


def normalized_media_type(content_type: str | None) -> str:
    """Media type of a ``Content-Type``: lowercase, without parameters (RN-22, RN-41)."""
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


async def _read_limited_body(request: Request, limit: int) -> bytearray:
    """Read the body in streaming, refusing it as soon as it is above `limit` (ADR-0012).

    The declared ``Content-Length`` is not trusted: it only allows an early answer when it is
    already above the limit. The body is read chunk by chunk and the reading stops at the
    chunk that would cross the limit, so a larger body (with or without ``Content-Length``)
    never takes more than the limit in memory.

    Raises:
        PayloadTooLargeError: The body is larger than `limit` (HTTP 413).
    """
    if _declared_above(request.headers.get("content-length"), limit):
        raise PayloadTooLargeError(limit)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise PayloadTooLargeError(limit)
        body += chunk
    return body  # handed over as is: a bytes copy would double the peak (ADR-0012)


async def read_csv_body(request: Request) -> bytearray:
    """Body of a ``text/csv`` request, read in streaming up to the size limit (RN-41).

    Async only to read the stream; the endpoints stay synchronous (ADR-0006). The media type
    is checked first (415), then the size (413), see `_read_limited_body`.

    Raises:
        UnsupportedMediaTypeError: The media type is not ``text/csv`` (HTTP 415).
        PayloadTooLargeError: The body is larger than the limit (HTTP 413).
    """
    if normalized_media_type(request.headers.get("content-type")) != _CSV_MEDIA_TYPE:
        raise UnsupportedMediaTypeError(_CSV_MEDIA_TYPE)
    return await _read_limited_body(request, _wiring(request).max_body_bytes)


def require_json_media_type(request: Request) -> None:
    """Accept only ``application/json`` bodies (RN-41), as `read_csv_body` does for CSV.

    Same rule as the CSV routes: case-insensitive, parameters (e.g. ``charset``) ignored, and a
    missing ``Content-Type`` is refused instead of guessed. Other ``+json`` types are refused
    too, whatever the body holds: it is checked before the body is read.

    Raises:
        UnsupportedMediaTypeError: The media type is not ``application/json`` (HTTP 415).
    """
    if normalized_media_type(request.headers.get("content-type")) != _JSON_MEDIA_TYPE:
        raise UnsupportedMediaTypeError(_JSON_MEDIA_TYPE)


async def read_json_body(request: Request) -> bytearray:
    """Raw body of an ``application/json`` request, up to `MAX_JSON_BODY_BYTES` (RN-41).

    The media type is checked first (415), then the size, in streaming (413), as in
    `read_csv_body`; the JSON is decoded only afterwards by `parse_json_body`, so 415 and 413
    come before any 422. FastAPI caches it per request: the body is read once.

    Raises:
        UnsupportedMediaTypeError: The media type is not ``application/json`` (HTTP 415).
        PayloadTooLargeError: The body is larger than 64 KiB (HTTP 413).
    """
    require_json_media_type(request)
    return await _read_limited_body(request, MAX_JSON_BODY_BYTES)


def _json_error(loc: tuple[str | int, ...]) -> RequestValidationError:
    # Location only (a character offset at most): never the text that failed to decode.
    return RequestValidationError(
        [{"type": "json_invalid", "loc": loc, "msg": "JSON decode error", "input": None}]
    )


def _decode_json(raw: bytes | bytearray) -> object:
    """Decode a JSON body, refusing a key repeated in any object of it (RN-41).

    A plain decoder keeps the last value of a repeated key in silence, so which value was
    meant is ambiguous: the body is refused, even when the values are equal, as repeated CSV
    columns and query parameters are. Every repeated name is reported, never a value.

    Raises:
        RequestValidationError: Undecodable JSON or repeated keys (HTTP 422).
    """
    repeated: set[str] = set()

    def collect_repeated(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                repeated.add(key)
            result[key] = value
        return result

    try:
        data: object = json.loads(raw, object_pairs_hook=collect_repeated)
    except json.JSONDecodeError as error:
        raise _json_error(("body", error.pos)) from None
    except (ValueError, RecursionError):
        # Bytes that are not UTF-8/16/32, integers above 4300 digits or nesting too deep:
        # within 64 KiB they would otherwise escape as a 500.
        raise _json_error(("body",)) from None
    if repeated:
        raise RequestValidationError(
            [
                {
                    "type": "repeated_key",
                    "loc": ("body", name),
                    "msg": "key must not be repeated",
                    "input": None,
                }
                for name in sorted(repeated)
            ]
        )
    return data


def parse_json_body[ModelT: BaseModel](model: type[ModelT], raw: bytes | bytearray) -> ModelT:
    """Decode `raw` (see `_decode_json`) and validate it with `model` (RN-41).

    Validation errors keep FastAPI's format (location under ``body``), without the values; a
    body that is not a JSON object is refused with a fixed text.

    Raises:
        RequestValidationError: Undecodable JSON, repeated keys or an invalid body (HTTP 422).
    """
    data = _decode_json(raw)
    if not isinstance(data, dict):
        # Fixed text: Pydantic's message would name the internal model.
        raise RequestValidationError(
            [
                {
                    "type": "model_type",
                    "loc": ("body",),
                    "msg": "must be a JSON object",
                    "input": None,
                }
            ]
        )
    try:
        return model.model_validate(data)
    except ValidationError as error:
        items = error.errors(include_url=False, include_context=False, include_input=False)
        raise RequestValidationError(
            [{**item, "loc": ("body", *item["loc"])} for item in items]
        ) from None


def reject_query_parameters(request: Request) -> None:
    """Reject every query parameter of a route that takes none (RN-41).

    The same policy as ``POST /batches`` (``extra="forbid"`` and no repeated parameter): a
    route without query parameters reports each one given as unknown, once per name, so a
    repeated one is refused as well. Only names are reported, never values.

    Raises:
        RequestValidationError: Naming every parameter given, in alphabetical order (HTTP 422).
    """
    names = sorted(set(request.query_params))
    if names:
        raise RequestValidationError(
            [
                {
                    "type": "extra_forbidden",
                    "loc": ("query", name),
                    "msg": "Extra inputs are not permitted",
                    "input": None,
                }
                for name in names
            ]
        )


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


IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"


def _key_error(error_type: str, message: str) -> RequestValidationError:
    # Location and a fixed message only: the key itself is never echoed (RN-22).
    return RequestValidationError(
        [
            {
                "type": error_type,
                "loc": ("header", IDEMPOTENCY_KEY_HEADER),
                "msg": message,
                "input": None,
            }
        ]
    )


def idempotency_key(request: Request) -> str | None:
    """The ``Idempotency-Key`` of the request, or ``None`` without the header (RN-22).

    Called by the routes after the media type, size and query checks and before the body is
    validated, so the order is 415 -> 413 -> 422 of the query -> 422 of the key -> 422 of the
    body, all before the key is looked up.

    Raises:
        RequestValidationError: The header is repeated (even with equal values, as query
            parameters), or the key is not 1 to 128 characters from 0x21 to 0x7E (HTTP 422).
    """
    values = request.headers.getlist(IDEMPOTENCY_KEY_HEADER)
    if not values:
        return None
    if len(values) > 1:
        raise _key_error("repeated_header", "header must not be repeated")
    (key,) = values
    if not is_valid_idempotency_key(key):
        raise _key_error(
            "invalid_idempotency_key",
            "must have 1 to 128 printable ASCII characters (0x21 to 0x7E)",
        )
    return key
