"""RN-22 (``Idempotency-Key``) on ``POST /batches`` and ``POST /contracts``, with fakes.

Rules: RN-22 (same key + same request -> the stored response, without a new effect; same key
+ another request -> 409, not stored; key scoped by route; key format 1 to 128 characters
from 0x21 to 0x7E, else 422; a repeated header -> 422; only 201, 200 and the 409 of
`ConflictingRecordError` are stored; 413, 415 and 422 are checked before the key and never
stored), RN-21 (the 409 of a conflicting record is stored with nothing written), RN-41
(order of the checks) and RN-42 (Problem Details without echoing the key).

The app is the real one from `create_app`; only the unit of work is replaced. Without the
header, the routes behave as before (their own test modules are unchanged).
"""

import asyncio
import json
from collections.abc import Iterator
from typing import Any

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import MAX_JSON_BODY_BYTES, get_unit_of_work
from conciliacao.application.ports import IdempotencyRecord
from conciliacao.infrastructure.csv.batch_reader import DEFAULT_MAX_BYTES
from tests.builders import make_ledger_entry
from tests.fakes.unit_of_work import FakeUnitOfWork

KEY = "PRIVATE-KEY-7Q"  # must never appear in responses or logs
SOURCE = "ACQUIRER_A"
LEDGER_HEADER = "transaction_id,transaction_date,gross_amount,currency"
LEDGER_CSV = f"{LEDGER_HEADER}\nTX-1,2026-03-10,100.00,BRL\n"
OTHER_LEDGER_CSV = f"{LEDGER_HEADER}\nTX-2,2026-03-10,100.00,BRL\n"
LEDGER_QUERY = {"source": SOURCE, "batch_type": "ledger_entries"}
CONTRACT: dict[str, Any] = {
    "source": "ACQUIRER_A",
    "currency": "BRL",
    "fee_rate": "0.0199",
    "fixed_fee": "0.50",
    "settlement_days": 2,
    "date_tolerance_days": 1,
    "valid_from": "2026-01-01",
    "valid_until": None,
}
CONTRACT_JSON = json.dumps(CONTRACT).encode("utf-8")
PROBLEM_KEYS = {"type", "title", "status", "detail", "instance"}
REUSED_DETAIL = "the Idempotency-Key was already used with a different request; nothing was stored"
INVALID_KEY_DETAIL = (
    "invalid request: header.Idempotency-Key: must have 1 to 128 printable ASCII characters "
    "(0x21 to 0x7E)"
)
REPEATED_KEY_DETAIL = "invalid request: header.Idempotency-Key: header must not be repeated"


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


def _post_batch(
    client: TestClient,
    body: str | bytes = LEDGER_CSV,
    *,
    key: str | bytes | None = KEY,
    params: dict[str, str] | None = None,
    content_type: str = "text/csv",
) -> Any:
    headers: list[tuple[str | bytes, str | bytes]] = [("Content-Type", content_type)]
    if key is not None:
        headers.append(("Idempotency-Key", key))
    return client.post(
        "/batches",
        params=LEDGER_QUERY if params is None else params,
        content=body.encode("utf-8") if isinstance(body, str) else body,
        headers=headers,
    )


def _post_contract(
    client: TestClient,
    body: bytes = CONTRACT_JSON,
    *,
    key: str | None = KEY,
    content_type: str = "application/json",
    url: str = "/contracts",
) -> Any:
    headers = {"Content-Type": content_type}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(url, content=body, headers=headers)


def _assert_problem(response: Any, status: int) -> dict[str, Any]:
    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    assert body.keys() == PROBLEM_KEYS
    assert body["status"] == status
    assert body["instance"] == f"urn:uuid:{response.headers['x-correlation-id']}"
    return body


def _stored_records(uow: FakeUnitOfWork) -> tuple[object, ...]:
    with uow:
        return (*uow.ledger_entries.list_all(), *uow.settlements.list_all())


def _stored_batches(uow: FakeUnitOfWork) -> int:
    with uow:
        return len(uow.batches.records)


def _stored_contracts(uow: FakeUnitOfWork) -> int:
    with uow:
        return len(uow.contracts.list_all())


def _stored_key(uow: FakeUnitOfWork, route: str) -> IdempotencyRecord | None:
    with uow:
        return uow.idempotency_keys.find(route, KEY)


def _asgi_post(app: FastAPI, path: str, query_string: bytes, body: bytes) -> tuple[int, bytes]:
    """Call the app as an ASGI server would, with the query string exactly as given."""
    messages: list[dict[str, Any]] = []
    sent = [False]

    async def receive() -> dict[str, Any]:
        if sent[0]:  # pragma: no cover - the body is read once
            return {"type": "http.disconnect"}
        sent[0] = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string,
        "root_path": "",
        "headers": [(b"content-type", b"text/csv"), (b"idempotency-key", KEY.encode("ascii"))],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))  # type: ignore[arg-type]
    start = next(message for message in messages if message["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return start["status"], content


# ================================================================ POST /batches: replay


def test_rn22_batch_with_a_key_is_imported_and_its_response_stored(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act
    response = _post_batch(client)
    # Assert
    assert response.status_code == 201
    assert response.headers["content-type"] == "application/json"
    assert response.json()["created"] is True
    assert _stored_records(uow) == (make_ledger_entry(),)
    stored = _stored_key(uow, "POST /batches")
    assert stored is not None
    assert stored.response is not None
    assert (stored.response.status_code, stored.response.body) == (201, response.content)


def test_rn22_batch_replay_answers_the_same_status_and_body_without_a_new_effect(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    first = _post_batch(client)
    # Act
    second = _post_batch(client)
    # Assert: a real reimport would answer 200 with created false (RN-20); the replay
    # answers the stored 201, with the correlation id of the new request
    assert second.status_code == 201
    assert second.content == first.content
    assert second.headers["content-type"] == "application/json"
    assert second.headers["x-correlation-id"] != first.headers["x-correlation-id"]
    assert _stored_records(uow) == (make_ledger_entry(),)
    assert _stored_batches(uow) == 1


def test_rn20_rn22_reimport_answered_200_is_stored_and_replayed(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: imported without a key, then sent again with one
    _post_batch(client, key=None)
    reimport = _post_batch(client)
    # Act
    replay = _post_batch(client)
    # Assert
    assert reimport.status_code == 200
    assert reimport.json()["created"] is False
    assert replay.status_code == 200
    assert replay.content == reimport.content
    assert _stored_records(uow) == (make_ledger_entry(),)


@pytest.mark.parametrize("content_type", ["TEXT/CSV", "text/csv; charset=utf-8", "text/csv ;q=1"])
def test_rn22_media_type_is_compared_normalized(client: TestClient, content_type: str) -> None:
    # Arrange
    first = _post_batch(client)
    # Act
    second = _post_batch(client, content_type=content_type)
    # Assert: same request, so the stored 201 is replayed
    assert second.status_code == 201
    assert second.content == first.content


@pytest.mark.parametrize(
    "query_string",
    [
        pytest.param(b"batch_type=ledger_entries&source=ACQUIRER_A", id="other-order"),
        pytest.param(b"source=%41CQUIRER_A&batch_type=ledger_entries", id="percent-encoded"),
        pytest.param(b"source=ACQUIRER%5FA&batch_type=ledger%5Fentries", id="encoded-underscore"),
    ],
)
def test_rn22_query_is_compared_as_sorted_decoded_pairs(
    app: FastAPI, client: TestClient, query_string: bytes
) -> None:
    # Arrange
    first = _post_batch(client)
    # Act
    status, content = _asgi_post(app, "/batches", query_string, LEDGER_CSV.encode("utf-8"))
    # Assert
    assert (status, content) == (201, first.content)


# ================================================================ POST /batches: 409


@pytest.mark.parametrize(
    ("body", "params"),
    [
        pytest.param(OTHER_LEDGER_CSV, LEDGER_QUERY, id="other-body"),
        pytest.param(LEDGER_CSV.replace("\n", "\r\n"), LEDGER_QUERY, id="same-hash-other-bytes"),
        pytest.param(LEDGER_CSV, {"source": "ACQUIRER_B", "batch_type": "ledger_entries"}, id="q"),
    ],
)
def test_rn22_same_key_with_another_request_answers_409_and_writes_nothing(
    client: TestClient, uow: FakeUnitOfWork, body: str, params: dict[str, str]
) -> None:
    # Arrange
    first = _post_batch(client)
    # Act
    response = _post_batch(client, body, params=params)
    # Assert: fixed text, the key is not echoed; nothing else was written
    problem = _assert_problem(response, 409)
    assert problem["detail"] == REUSED_DETAIL
    assert KEY not in response.text
    assert _stored_records(uow) == (make_ledger_entry(),)
    assert _stored_batches(uow) == 1
    # The 409 is not stored: the original request still replays its 201
    assert _post_batch(client).content == first.content


def test_rn21_rn22_conflicting_record_409_is_stored_and_replayed(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: TX-1 already stored with another amount
    _post_batch(client, key=None)
    conflicting = f"{LEDGER_HEADER}\nTX-0,2026-03-10,1.00,BRL\nTX-1,2026-03-10,200.00,BRL\n"
    first = _post_batch(client, conflicting)
    # Act
    replay = _post_batch(client, conflicting)
    # Assert: same status and body (instance of the first request), new correlation id
    problem = _assert_problem(first, 409)
    assert "already exists with the same business key" in problem["detail"]
    assert replay.status_code == 409
    assert replay.headers["content-type"] == "application/problem+json"
    assert replay.content == first.content
    assert replay.headers["x-correlation-id"] != first.headers["x-correlation-id"]
    assert _stored_records(uow) == (make_ledger_entry(),)
    assert _stored_batches(uow) == 1
    stored = _stored_key(uow, "POST /batches")
    assert stored is not None
    assert stored.response is not None
    assert stored.response.status_code == 409


# ================================================================ POST /batches: not stored


def _invalid_csv(client: TestClient) -> Any:
    return _post_batch(client, f"{LEDGER_HEADER}\nTX-1,2026-03-10,100.005,BRL\n")


def _wrong_media_type(client: TestClient) -> Any:
    return _post_batch(client, content_type="application/json")


def _too_large(client: TestClient) -> Any:
    return _post_batch(client, b"x" * (DEFAULT_MAX_BYTES + 1))


def _invalid_query(client: TestClient) -> Any:
    return _post_batch(client, params={"source": SOURCE})


def _repeated_query(client: TestClient) -> Any:
    return client.post(
        "/batches?source=ACQUIRER_A&source=ACQUIRER_A&batch_type=ledger_entries",
        content=LEDGER_CSV.encode("utf-8"),
        headers={"Content-Type": "text/csv", "Idempotency-Key": KEY},
    )


@pytest.mark.parametrize(
    ("rejected", "status"),
    [
        pytest.param(_invalid_csv, 422, id="422-file"),
        pytest.param(_invalid_query, 422, id="422-query"),
        pytest.param(_repeated_query, 422, id="422-repeated-query"),
        pytest.param(_wrong_media_type, 415, id="415"),
        pytest.param(_too_large, 413, id="413"),
    ],
)
def test_rn22_rejected_batch_request_is_not_stored_and_the_key_can_be_used_again(
    client: TestClient, uow: FakeUnitOfWork, rejected: Any, status: int
) -> None:
    # Arrange
    first = rejected(client)
    # Act: the corrected request, with the same key
    corrected = _post_batch(client)
    # Assert
    assert first.status_code == status
    assert corrected.status_code == 201
    assert _stored_records(uow) == (make_ledger_entry(),)


# ================================================================ key format


@pytest.mark.parametrize(
    "key",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"k" * 129, id="129-characters"),
        pytest.param(b"PRIVATE KEY", id="inner-space"),
        pytest.param(b"PRIVATE\tKEY", id="tab"),
        pytest.param(b"PRIVATE\x7fKEY", id="del"),
        pytest.param("PRIVATE-ÇÃO".encode(), id="utf-8"),
        pytest.param("PRIVATE-É".encode("latin-1"), id="latin-1"),
    ],
)
def test_rn22_key_outside_the_format_answers_422_without_echo_and_stores_nothing(
    client: TestClient, uow: FakeUnitOfWork, key: bytes
) -> None:
    # Act
    response = _post_batch(client, key=key)
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"] == INVALID_KEY_DETAIL
    assert "PRIVATE" not in response.text
    assert _stored_records(uow) == ()


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("k" * 128, id="128-characters"),
        pytest.param("!", id="0x21"),
        pytest.param("~", id="0x7e"),
        pytest.param("".join(chr(code) for code in range(0x21, 0x7F)), id="every-allowed"),
    ],
)
def test_rn22_key_inside_the_format_is_accepted(client: TestClient, key: str) -> None:
    # Act
    first = _post_batch(client, key=key)
    replay = _post_batch(client, key=key)
    # Assert
    assert first.status_code == 201
    assert (replay.status_code, replay.content) == (201, first.content)


@pytest.mark.parametrize(
    "values",
    [pytest.param((KEY, KEY), id="equal"), pytest.param((KEY, "OTHER"), id="different")],
)
def test_rn22_repeated_key_header_answers_422(
    client: TestClient, uow: FakeUnitOfWork, values: tuple[str, str]
) -> None:
    # Act
    response = client.post(
        "/batches",
        params=LEDGER_QUERY,
        content=LEDGER_CSV.encode("utf-8"),
        headers=[("Content-Type", "text/csv")] + [("Idempotency-Key", value) for value in values],
    )
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"] == REPEATED_KEY_DETAIL
    assert KEY not in response.text
    assert _stored_records(uow) == ()


# ================================================================ order of the checks


def test_rn22_invalid_query_is_reported_before_an_invalid_key(client: TestClient) -> None:
    # Act
    response = _post_batch(client, key=b"", params={"source": SOURCE})
    # Assert
    problem = _assert_problem(response, 422)
    assert "query.batch_type" in problem["detail"]
    assert "Idempotency-Key" not in problem["detail"]


def test_rn22_invalid_key_is_reported_before_an_invalid_file(client: TestClient) -> None:
    # Act
    response = _post_batch(client, "not,a,batch\n", key=b"")
    # Assert
    assert _assert_problem(response, 422)["detail"] == INVALID_KEY_DETAIL


@pytest.mark.parametrize(
    ("content_type", "body", "status"),
    [
        pytest.param("application/json", LEDGER_CSV.encode("utf-8"), 415, id="415"),
        pytest.param("text/csv", b"x" * (DEFAULT_MAX_BYTES + 1), 413, id="413"),
    ],
)
def test_rn22_media_type_and_size_are_checked_before_the_key(
    client: TestClient, content_type: str, body: bytes, status: int
) -> None:
    # Act
    response = _post_batch(client, body, key=b"", content_type=content_type)
    # Assert
    _assert_problem(response, status)


# ================================================================ scope by route


def test_rn22_same_key_on_both_routes_is_two_entries(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act
    batch = _post_batch(client)
    contract = _post_contract(client)
    # Assert
    assert (batch.status_code, contract.status_code) == (201, 201)
    assert _stored_records(uow) == (make_ledger_entry(),)
    assert _stored_contracts(uow) == 1
    assert _stored_key(uow, "POST /batches") is not None
    assert _stored_key(uow, "POST /contracts") is not None


# ================================================================ POST /contracts


def test_rn22_contract_replay_answers_the_same_201_and_stores_one_contract(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    first = _post_contract(client)
    # Act
    second = _post_contract(client)
    # Assert
    assert first.status_code == 201
    assert second.status_code == 201
    assert second.content == first.content
    assert second.headers["content-type"] == "application/json"
    assert second.headers["x-correlation-id"] != first.headers["x-correlation-id"]
    assert _stored_contracts(uow) == 1


def test_rn22_contract_with_a_key_answers_the_same_bytes_as_without_one(
    client: TestClient,
) -> None:
    # Act
    without_key = _post_contract(client, key=None)
    with_key = _post_contract(client)
    # Assert
    assert with_key.status_code == without_key.status_code == 201
    assert with_key.content == without_key.content
    assert with_key.headers["content-type"] == without_key.headers["content-type"]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(json.dumps({**CONTRACT, "fixed_fee": "0.51"}).encode(), id="other-value"),
        # The body is compared byte by byte: other key order or spacing is another request
        pytest.param(json.dumps(dict(reversed(CONTRACT.items()))).encode(), id="key-order"),
        pytest.param(json.dumps(CONTRACT, indent=1).encode(), id="spacing"),
    ],
)
def test_rn22_contract_with_the_same_key_and_another_body_answers_409(
    client: TestClient, uow: FakeUnitOfWork, body: bytes
) -> None:
    # Arrange
    _post_contract(client)
    # Act
    response = _post_contract(client, body)
    # Assert
    assert _assert_problem(response, 409)["detail"] == REUSED_DETAIL
    assert KEY not in response.text
    assert _stored_contracts(uow) == 1


def _invalid_contract(client: TestClient) -> Any:
    return _post_contract(client, json.dumps({**CONTRACT, "fee_rate": 0.0199}).encode())


def _contract_with_query(client: TestClient) -> Any:
    return _post_contract(client, url="/contracts?dry_run=1")


def _contract_wrong_media_type(client: TestClient) -> Any:
    return _post_contract(client, content_type="text/plain")


def _contract_too_large(client: TestClient) -> Any:
    return _post_contract(client, b" " * (MAX_JSON_BODY_BYTES + 1))


@pytest.mark.parametrize(
    ("rejected", "status"),
    [
        pytest.param(_invalid_contract, 422, id="422-body"),
        pytest.param(_contract_with_query, 422, id="422-query"),
        pytest.param(_contract_wrong_media_type, 415, id="415"),
        pytest.param(_contract_too_large, 413, id="413"),
    ],
)
def test_rn22_rejected_contract_request_is_not_stored_and_the_key_can_be_used_again(
    client: TestClient, uow: FakeUnitOfWork, rejected: Any, status: int
) -> None:
    # Arrange
    first = rejected(client)
    # Act
    corrected = _post_contract(client)
    # Assert
    assert first.status_code == status
    assert corrected.status_code == 201
    assert _stored_contracts(uow) == 1


def test_rn22_contract_query_is_reported_before_an_invalid_key(client: TestClient) -> None:
    # Act
    response = client.post(
        "/contracts?dry_run=1",
        content=CONTRACT_JSON,
        headers={"Content-Type": "application/json", "Idempotency-Key": ""},
    )
    # Assert
    assert "query.dry_run" in _assert_problem(response, 422)["detail"]


def test_rn22_contract_invalid_key_is_reported_before_an_invalid_body(
    client: TestClient,
) -> None:
    # Act
    response = client.post(
        "/contracts",
        content=b"{",
        headers={"Content-Type": "application/json", "Idempotency-Key": "a b"},
    )
    # Assert
    assert _assert_problem(response, 422)["detail"] == INVALID_KEY_DETAIL


# ================================================================ logs and OpenAPI


def test_rn22_the_key_is_never_logged(client: TestClient) -> None:
    # Act
    with structlog.testing.capture_logs() as logs:
        statuses = [
            _post_batch(client).status_code,
            _post_batch(client).status_code,
            _post_batch(client, OTHER_LEDGER_CSV).status_code,
            _post_batch(client, key=f"{KEY} x").status_code,
        ]
    # Assert
    assert statuses == [201, 201, 409, 422]
    assert logs != []
    assert KEY not in repr(logs)


@pytest.mark.parametrize("path", ["/batches", "/contracts"])
def test_rn22_openapi_documents_the_optional_key_header_and_the_409(
    client: TestClient, path: str
) -> None:
    # Act
    post = client.get("/openapi.json").json()["paths"][path]["post"]
    # Assert
    (header,) = [p for p in post["parameters"] if p["in"] == "header"]
    assert header["name"] == "Idempotency-Key"
    assert header["required"] is False
    assert header["schema"] == {
        "type": "string",
        "minLength": 1,
        "maxLength": 128,
        "pattern": "^[!-~]+$",
    }
    assert "409" in post["responses"]
