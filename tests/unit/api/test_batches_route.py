"""Route tests of ``POST /batches`` with in-memory fakes (RN-20, RN-21, RN-41, RN-42).

Rules: RN-20 (new batch -> 201, same hash -> 200 and nothing written), RN-21 (conflicting
record -> 409, nothing written), RN-41 (CSV body with ``Content-Type: text/csv``, size limit
read in streaming -> 413, file issues -> 422 with ``errors``, unknown query parameters
rejected) and RN-42 (every error as RFC 9457 Problem Details, unexpected errors -> 500 with
no internals). Every response carries a fresh ``X-Correlation-ID``, and neither responses
nor logs echo the content of the batch.

The app is the real one from `create_app`; only the unit of work (and, where stated, the
parser) is replaced through FastAPI dependency overrides.
"""

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import BatchParser, get_batch_parser, get_unit_of_work
from conciliacao.domain.batch import BatchType, ParsedBatch, batch_content_hash
from conciliacao.domain.errors import InvalidBatchError
from conciliacao.infrastructure.csv.batch_reader import DEFAULT_MAX_BYTES
from tests.builders import brl, make_ledger_entry, make_settlement
from tests.fakes.unit_of_work import FakeUnitOfWork

SOURCE = "ACQUIRER_A"
SENSITIVE = "PRIVATE-DATA-7Q"  # batch content that must never appear in responses or logs
LEDGER_HEADER = "transaction_id,transaction_date,gross_amount,currency"
LEDGER_CSV = f"{LEDGER_HEADER}\nTX-1,2026-03-10,100.00,BRL\n"
SETTLEMENT_CSV = (
    "transaction_id,settlement_id,settlement_date,net_amount,currency\n"
    "TX-1,ST-1,2026-03-12,97.51,BRL\n"
)
CSV = {"Content-Type": "text/csv"}
LEDGER_QUERY = {"source": SOURCE, "batch_type": "ledger_entries"}
PROBLEM_KEYS = {"type", "title", "status", "detail", "instance"}
LEDGER_HASH = batch_content_hash(
    SOURCE,
    [["transaction_id", "transaction_date", "gross_amount", "currency"],
     ["TX-1", "2026-03-10", "100.00", "BRL"]],
)  # fmt: skip


@pytest.fixture
def uow() -> FakeUnitOfWork:
    return FakeUnitOfWork()


@pytest.fixture
def app(uow: FakeUnitOfWork) -> FastAPI:
    # The session factory is never used: the unit of work is overridden by the fake.
    application = create_app(sessionmaker())
    application.dependency_overrides[get_unit_of_work] = lambda: uow
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _post(
    client: TestClient,
    body: str | bytes = LEDGER_CSV,
    *,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    content = body.encode("utf-8") if isinstance(body, str) else body
    return client.post(
        "/batches",
        params=LEDGER_QUERY if params is None else params,
        content=content,
        headers=CSV if headers is None else headers,
    )


def _assert_problem(response: Any, status: int) -> dict[str, Any]:
    """Assert an RFC 9457 response with `status`; return its body."""
    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    assert body.keys() >= PROBLEM_KEYS
    assert body["status"] == status
    assert body["type"] == "about:blank"
    assert body["instance"] == f"urn:uuid:{response.headers['x-correlation-id']}"
    return body


def _stored(uow: FakeUnitOfWork) -> tuple[object, ...]:
    with uow:
        return (*uow.ledger_entries.list_all(), *uow.settlements.list_all())


# ================================================================ success


def test_rn20_new_batch_is_imported_with_201(client: TestClient, uow: FakeUnitOfWork) -> None:
    # Act
    response = _post(client)
    # Assert
    assert response.status_code == 201
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {
        "source": SOURCE,
        "batch_type": "ledger_entries",
        "content_hash": LEDGER_HASH,
        "created": True,
    }
    assert "location" not in response.headers
    assert _stored(uow) == (make_ledger_entry(),)


def test_rn20_settlement_batch_answers_its_type_in_lowercase(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act
    response = _post(client, SETTLEMENT_CSV, params={"source": SOURCE, "batch_type": "settlements"})
    # Assert
    assert response.status_code == 201
    assert response.json()["batch_type"] == "settlements"
    assert _stored(uow) == (make_settlement(net_amount=brl("97.51")),)


def test_rn20_reimport_answers_200_and_writes_nothing(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _post(client)
    # Act: same content with CRLF and spaces at the edges of a field
    response = _post(client, f"{LEDGER_HEADER}\r\nTX-1, 2026-03-10 ,100.00,BRL\r\n")
    # Assert
    assert response.status_code == 200
    assert response.json() == {
        "source": SOURCE,
        "batch_type": "ledger_entries",
        "content_hash": LEDGER_HASH,
        "created": False,
    }
    assert _stored(uow) == (make_ledger_entry(),)


@pytest.mark.parametrize(
    "content_type",
    ["text/csv; charset=utf-8", "text/csv; charset=latin-1", "Text/CSV", "text/csv ;q=1"],
)
def test_rn41_media_type_parameters_are_ignored(client: TestClient, content_type: str) -> None:
    # Act: the body is always read as UTF-8 (RN-41), whatever charset is declared
    response = _post(client, headers={"Content-Type": content_type})
    # Assert
    assert response.status_code == 201


# ================================================================ 409


def test_rn21_conflicting_record_answers_409_and_writes_nothing(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: SENSITIVE is the key of the conflicting record
    _post(client, f"{LEDGER_HEADER}\n{SENSITIVE},2026-03-10,100.00,BRL\n")
    conflicting = f"{LEDGER_HEADER}\nTX-0,2026-03-10,1.00,BRL\n{SENSITIVE},2026-03-10,200.00,BRL\n"
    # Act
    response = _post(client, conflicting)
    # Assert
    body = _assert_problem(response, 409)
    assert body.keys() == PROBLEM_KEYS
    assert SENSITIVE not in response.text
    assert _stored(uow) == (make_ledger_entry(transaction_id=SENSITIVE),)


# ================================================================ 413


def test_rn41_body_above_the_limit_answers_413(client: TestClient, uow: FakeUnitOfWork) -> None:
    # Act
    response = _post(client, b"x" * (DEFAULT_MAX_BYTES + 1))
    # Assert
    body = _assert_problem(response, 413)
    assert body["detail"] == f"request body exceeds the maximum size of {DEFAULT_MAX_BYTES} bytes"
    assert _stored(uow) == ()


def test_rn41_body_of_exactly_the_limit_is_accepted(client: TestClient) -> None:
    # Arrange: a valid file padded with trailing empty lines up to exactly 10 MiB (RN-20)
    raw = LEDGER_CSV.encode("utf-8")
    raw += b"\n" * (DEFAULT_MAX_BYTES - len(raw))
    # Act
    response = _post(client, raw)
    # Assert
    assert len(raw) == DEFAULT_MAX_BYTES
    assert response.status_code == 201
    assert response.json()["content_hash"] == LEDGER_HASH


_CHUNK = 1024 * 1024
_CHUNKS_OFFERED = 50  # 50 MiB, far above the limit


def _asgi_post(
    app: FastAPI,
    headers: list[tuple[bytes, bytes]],
    chunk: bytes = b"x" * _CHUNK,
    chunks_offered: int = _CHUNKS_OFFERED,
) -> tuple[int, dict[bytes, bytes], bytes, int]:
    """Call the app as an ASGI server would, offering `chunks_offered` chunks of body.

    Returns the status, the response headers, the response body and how many body chunks the
    app asked for (calls to ``receive``).
    """
    received = [0]
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        received[0] += 1
        more = received[0] < chunks_offered
        return {"type": "http.request", "body": chunk, "more_body": more}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/batches",
        "raw_path": b"/batches",
        "query_string": b"source=ACQUIRER_A&batch_type=ledger_entries",
        "root_path": "",
        "headers": [(b"content-type", b"text/csv"), *headers],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))  # type: ignore[arg-type]
    start = next(message for message in messages if message["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return start["status"], dict(start["headers"]), body, received[0]


def test_rn41_body_without_content_length_is_cut_while_streaming(app: FastAPI) -> None:
    # Act: no Content-Length; 50 MiB offered in 1 MiB chunks
    status, headers, body, received = _asgi_post(app, [])
    # Assert: stops at the chunk that crosses 10 MiB (the 11th), instead of reading 50
    assert status == 413
    assert headers[b"content-type"] == b"application/problem+json"
    assert json.loads(body)["status"] == 413
    assert received == 11


def test_rn41_body_larger_than_its_declared_content_length_is_cut_while_streaming(
    app: FastAPI,
) -> None:
    # Act: declares 100 bytes, sends 50 MiB
    status, _, _, received = _asgi_post(app, [(b"content-length", b"100")])
    # Assert
    assert status == 413
    assert received == 11


def test_rn41_declared_content_length_with_thousands_of_digits_answers_413_without_reading(
    app: FastAPI,
) -> None:
    # Arrange: 5000 significant digits; `int()` alone refuses more than 4300 (it was a 500)
    declared = b"9" * 5000
    # Act
    status, _, _, received = _asgi_post(app, [(b"content-length", declared)])
    # Assert
    assert status == 413
    assert received == 0


def test_rn41_declared_content_length_with_leading_zeros_is_its_value(app: FastAPI) -> None:
    # Arrange: 4400 zeros and a 1 is a valid Content-Length of 1 byte, far below the limit;
    # the actual body is the valid file, in one chunk (the stream check still applies)
    declared = b"0" * 4400 + b"1"
    # Act
    status, _, _, received = _asgi_post(
        app, [(b"content-length", declared)], LEDGER_CSV.encode("utf-8"), chunks_offered=1
    )
    # Assert: no early 413 (nor 500): the body is read and imported
    assert status == 201
    assert received == 1


def test_rn41_declared_content_length_equal_to_the_limit_gives_no_early_413(app: FastAPI) -> None:
    # Arrange: the declared value has as many digits as the limit and is not above it
    declared = str(DEFAULT_MAX_BYTES).encode()
    # Act
    status, _, _, received = _asgi_post(
        app, [(b"content-length", declared)], LEDGER_CSV.encode("utf-8"), chunks_offered=1
    )
    # Assert
    assert status == 201
    assert received == 1


def test_rn41_declared_content_length_above_the_limit_answers_413_without_reading(
    app: FastAPI,
) -> None:
    # Arrange
    declared = str(DEFAULT_MAX_BYTES + 1).encode()
    # Act
    status, headers, _, received = _asgi_post(app, [(b"content-length", declared)])
    # Assert
    assert status == 413
    assert b"x-correlation-id" in headers
    assert received == 0


# ================================================================ 415


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Content-Type": "application/json"}, id="json"),
        pytest.param({"Content-Type": "text/plain"}, id="text-plain"),
        pytest.param({"Content-Type": "text/csvx"}, id="similar-name"),
        pytest.param({}, id="missing"),
    ],
)
def test_rn41_content_type_other_than_text_csv_answers_415(
    client: TestClient, uow: FakeUnitOfWork, headers: dict[str, str]
) -> None:
    # Act
    response = _post(client, headers=headers)
    # Assert
    body = _assert_problem(response, 415)
    assert body["detail"] == "Content-Type must be text/csv"
    assert _stored(uow) == ()


# ================================================================ 422


@pytest.mark.parametrize(
    ("params", "named"),
    [
        pytest.param({"batch_type": "ledger_entries"}, "source", id="source-missing"),
        pytest.param({"source": SOURCE}, "batch_type", id="batch-type-missing"),
        pytest.param({"source": SOURCE, "batch_type": "LEDGER_ENTRIES"}, "batch_type", id="upper"),
        pytest.param({"source": SOURCE, "batch_type": "contracts"}, "batch_type", id="unknown"),
        pytest.param({**LEDGER_QUERY, "extra": "1"}, "extra", id="unknown-parameter"),
    ],
)
def test_rn41_invalid_query_answers_422(
    client: TestClient, uow: FakeUnitOfWork, params: dict[str, str], named: str
) -> None:
    # Act
    response = _post(client, params=params)
    # Assert
    body = _assert_problem(response, 422)
    assert body.keys() == PROBLEM_KEYS
    assert f"query.{named}" in body["detail"]
    assert _stored(uow) == ()


def test_rn41_invalid_file_answers_422_with_every_issue(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: line 2 has a zero amount; line 3 has an invalid date and an invalid currency
    raw = f"{LEDGER_HEADER}\n{SENSITIVE},2026-03-10,0,BRL\nTX-2,{SENSITIVE},1.00,{SENSITIVE}\n"
    # Act
    response = _post(client, raw)
    # Assert
    body = _assert_problem(response, 422)
    date_issue = "date must be in the format YYYY-MM-DD"
    currency_issue = "currency must be 3 uppercase letters (ISO 4217)"
    assert body["errors"] == [
        {"line": 2, "field": "gross_amount", "message": "amount must be greater than zero"},
        {"line": 3, "field": "transaction_date", "message": date_issue},
        {"line": 3, "field": "currency", "message": currency_issue},
    ]
    assert SENSITIVE not in response.text
    assert _stored(uow) == ()


def test_rn41_file_problem_without_line_has_null_line_and_field(client: TestClient) -> None:
    # Act: only the header (RN-41)
    response = _post(client, f"{LEDGER_HEADER}\n")
    # Assert
    body = _assert_problem(response, 422)
    assert body["errors"] == [{"line": None, "field": None, "message": "file has no records"}]


def test_rn41_errors_are_listed_up_to_the_ceiling_of_1001_items(client: TestClient) -> None:
    # Arrange: 1500 rows with one issue each
    rows = "".join(f"TX-{n},2026-03-10,0,BRL\n" for n in range(1500))
    # Act
    response = _post(client, f"{LEDGER_HEADER}\n{rows}")
    # Assert: 1000 issues and the final item (RN-41)
    errors = _assert_problem(response, 422)["errors"]
    assert len(errors) == 1001
    assert errors[-1] == {
        "line": None,
        "field": None,
        "message": "too many errors; further errors were not listed",
    }


def test_rn20_invalid_batch_answers_422_without_echoing_its_message(app: FastAPI) -> None:
    # Arrange: a parser that raises InvalidBatchError quoting content
    def parse(raw: bytes, source: str, batch_type: BatchType) -> ParsedBatch:
        raise InvalidBatchError(f"bad batch {SENSITIVE}")

    app.dependency_overrides[get_batch_parser] = lambda: parse
    # Act
    with TestClient(app) as client:
        response = _post(client)
    # Assert
    body = _assert_problem(response, 422)
    assert body.keys() == PROBLEM_KEYS
    assert SENSITIVE not in response.text


# ================================================================ other errors and 500


def test_rn42_unknown_route_answers_problem_details(client: TestClient) -> None:
    # Act
    response = client.get("/nope")
    # Assert
    _assert_problem(response, 404)


def test_rn42_wrong_method_answers_problem_details(client: TestClient) -> None:
    # Act
    response = client.get("/batches")
    # Assert
    _assert_problem(response, 405)


class _BrokenUnitOfWork(FakeUnitOfWork):
    def __enter__(self) -> "_BrokenUnitOfWork":
        raise RuntimeError(f"database exploded near {SENSITIVE}")


def test_rn42_unexpected_error_answers_500_without_internals_and_is_logged(app: FastAPI) -> None:
    # Arrange
    app.dependency_overrides[get_unit_of_work] = _BrokenUnitOfWork
    # Act
    with structlog.testing.capture_logs() as logs, TestClient(app) as client:
        response = _post(client, f"{LEDGER_HEADER}\n{SENSITIVE},2026-03-10,100.00,BRL\n")
    # Assert
    body = _assert_problem(response, 500)
    assert body.keys() == PROBLEM_KEYS
    assert body["detail"] == "an unexpected error occurred"
    assert SENSITIVE not in response.text
    assert "RuntimeError" not in response.text
    correlation_id = response.headers["x-correlation-id"]
    (error_log,) = [log for log in logs if log["event"] == "unhandled_error"]
    assert error_log["correlation_id"] == correlation_id
    assert error_log["error_type"] == "builtins.RuntimeError"
    assert error_log["log_level"] == "error"
    assert SENSITIVE not in repr(logs)


def test_rn42_logs_never_echo_batch_content(client: TestClient) -> None:
    # Arrange: a valid file, an invalid one and a conflicting one, all with SENSITIVE
    valid = f"{LEDGER_HEADER}\n{SENSITIVE},2026-03-10,100.00,BRL\n"
    invalid = f"{LEDGER_HEADER}\nTX-9,{SENSITIVE},0,BRL\n"
    conflicting = f"{LEDGER_HEADER}\n{SENSITIVE},2026-03-10,200.00,BRL\n"
    # Act
    with structlog.testing.capture_logs() as logs:
        statuses = [_post(client, body).status_code for body in (valid, invalid, conflicting)]
    # Assert
    assert statuses == [201, 422, 409]
    assert logs != []
    assert SENSITIVE not in repr(logs)


def test_rn42_every_request_is_logged_with_its_correlation_id(client: TestClient) -> None:
    # Act
    with structlog.testing.capture_logs() as logs:
        response = _post(client)
    # Assert
    (finished,) = [log for log in logs if log["event"] == "request_finished"]
    assert finished["correlation_id"] == response.headers["x-correlation-id"]
    assert finished["status_code"] == 201
    assert finished["method"] == "POST"
    assert finished["path"] == "/batches"


# ================================================================ correlation id


@pytest.mark.parametrize(
    ("body", "headers", "status"),
    [
        pytest.param(LEDGER_CSV, CSV, 201, id="created"),
        pytest.param("", {"Content-Type": "application/json"}, 415, id="unsupported"),
        pytest.param(f"{LEDGER_HEADER}\n", CSV, 422, id="invalid"),
    ],
)
def test_rn42_every_response_has_a_new_correlation_id(
    client: TestClient, body: str, headers: dict[str, str], status: int
) -> None:
    # Act
    first = _post(client, body, headers=headers)
    second = _post(client, body, headers=headers)
    # Assert
    assert (first.status_code, second.status_code) in {(status, status), (status, 200)}
    ids = {first.headers["x-correlation-id"], second.headers["x-correlation-id"]}
    assert len(ids) == 2
    assert all(uuid.UUID(value).version == 4 for value in ids)


def test_rn42_correlation_id_sent_by_the_client_is_ignored(client: TestClient) -> None:
    # Arrange
    sent = str(uuid.uuid4())
    # Act
    response = _post(client, headers={**CSV, "X-Correlation-ID": sent})
    # Assert
    assert response.status_code == 201
    assert response.headers.get_list("x-correlation-id") != [sent]
    assert len(response.headers.get_list("x-correlation-id")) == 1
    assert uuid.UUID(response.headers["x-correlation-id"]).version == 4


def test_rn42_500_also_has_a_correlation_id(app: FastAPI) -> None:
    # Arrange
    app.dependency_overrides[get_unit_of_work] = _BrokenUnitOfWork
    # Act
    with TestClient(app) as client:
        response = _post(client)
    # Assert
    assert response.status_code == 500
    assert uuid.UUID(response.headers["x-correlation-id"]).version == 4


# ======================================================= query: identifier length, repetition


def test_rn41_source_of_128_characters_in_the_query_is_accepted(client: TestClient) -> None:
    # Act
    response = _post(client, params={"source": "A" * 128, "batch_type": "ledger_entries"})
    # Assert
    assert response.status_code == 201
    assert response.json()["source"] == "A" * 128


def test_rn41_source_of_129_characters_in_the_query_answers_422(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act
    response = _post(client, params={"source": "A" * 129, "batch_type": "ledger_entries"})
    # Assert
    body = _assert_problem(response, 422)
    assert body.keys() == PROBLEM_KEYS
    assert "query.source" in body["detail"]
    assert "A" * 129 not in response.text
    assert _stored(uow) == ()


@pytest.mark.parametrize(
    ("params", "named"),
    [
        pytest.param(
            [("source", "A"), ("source", "B"), ("batch_type", "ledger_entries")],
            "source",
            id="source",
        ),
        pytest.param(
            [("source", SOURCE), ("batch_type", "ledger_entries"), ("batch_type", "settlements")],
            "batch_type",
            id="batch-type",
        ),
        pytest.param(
            [("source", SOURCE), ("source", SOURCE), ("batch_type", "ledger_entries")],
            "source",
            id="same-value-twice",
        ),
    ],
)
def test_rn41_repeated_query_parameter_answers_422(
    client: TestClient, uow: FakeUnitOfWork, params: list[tuple[str, str]], named: str
) -> None:
    # Act
    response = client.post("/batches", params=params, content=LEDGER_CSV, headers=CSV)
    # Assert
    body = _assert_problem(response, 422)
    assert f"query.{named}: parameter must not be repeated" in body["detail"]
    assert _stored(uow) == ()


# ================================================================ order of the statuses

_REPEATED = [("source", SOURCE), ("source", SOURCE), ("batch_type", "ledger_entries")]


def test_rn41_wrong_media_type_answers_415_before_a_repeated_query_parameter(
    client: TestClient,
) -> None:
    # Act: 415 and 413 come before any 422 of the query
    response = client.post(
        "/batches", params=_REPEATED, content=LEDGER_CSV, headers={"Content-Type": "text/plain"}
    )
    # Assert
    _assert_problem(response, 415)


def test_rn41_body_above_the_limit_answers_413_before_a_repeated_query_parameter(
    client: TestClient,
) -> None:
    # Act
    response = client.post(
        "/batches", params=_REPEATED, content=b"x" * (DEFAULT_MAX_BYTES + 1), headers=CSV
    )
    # Assert
    _assert_problem(response, 413)


def test_rn41_wrong_media_type_answers_415_before_an_invalid_query(client: TestClient) -> None:
    # Act: the same order for the other query errors (missing batch_type)
    response = client.post(
        "/batches",
        params={"source": SOURCE},
        content=LEDGER_CSV,
        headers={"Content-Type": "text/plain"},
    )
    # Assert
    _assert_problem(response, 415)


def test_rn41_repeated_query_parameter_with_a_valid_body_answers_422_and_reads_it_once(
    app: FastAPI,
) -> None:
    # Arrange: the body is read by one dependency and shared (FastAPI caches it per request)
    calls = [0]
    real: BatchParser = app.state.wiring.parse_batch

    def counting_parse(raw: bytes | bytearray, source: str, batch_type: BatchType) -> ParsedBatch:
        calls[0] += 1
        return real(raw, source, batch_type)

    app.dependency_overrides[get_batch_parser] = lambda: counting_parse
    # Act
    with TestClient(app) as client:
        response = client.post("/batches", params=_REPEATED, content=LEDGER_CSV, headers=CSV)
        valid = client.post("/batches", params=LEDGER_QUERY, content=LEDGER_CSV, headers=CSV)
    # Assert
    body = _assert_problem(response, 422)
    assert "query.source: parameter must not be repeated" in body["detail"]
    assert valid.status_code == 201
    assert calls[0] == 1  # only the valid request reached the parser
