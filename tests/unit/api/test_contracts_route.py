"""Route tests of ``POST /contracts`` and ``GET /contracts`` with in-memory fakes.

Rules: RN-04, RN-05, RN-06 (contract terms, default tolerance, duplicates accepted), RN-16
(list in insertion order), RN-17 (day counts up to the ``INTEGER`` column), RN-41 (strict
JSON body of at most 64 KiB read in streaming, no repeated keys,
``Content-Type: application/json``, no query parameters; order 415 -> 413 -> 422) and RN-42
(errors as RFC 9457 Problem Details, without echoing the values sent; names are truncated
and escaped). Every response carries ``X-Correlation-ID``.

The app is the real one from `create_app`; only the unit of work is replaced.
"""

import asyncio
import json
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import get_unit_of_work
from conciliacao.domain.errors import (
    CurrencyMismatchError,
    InvalidContractError,
    InvalidFeeRateError,
)
from tests.builders import brl, make_contract
from tests.fakes.unit_of_work import FakeUnitOfWork

SENSITIVE = "PRIVATE-DATA-7Q"  # a value sent that must never appear in responses or logs
PROBLEM_KEYS = {"type", "title", "status", "detail", "instance"}
BODY: dict[str, Any] = {
    "source": "ACQUIRER_A",
    "currency": "BRL",
    "fee_rate": "0.0199",
    "fixed_fee": "0.50",
    "settlement_days": 2,
    "date_tolerance_days": 1,
    "valid_from": "2026-01-01",
    "valid_until": None,
}
RESPONSE: dict[str, Any] = {
    "source": "ACQUIRER_A",
    "currency": "BRL",
    "fee_rate": "0.019900",
    "fixed_fee": "0.50",
    "amount_tolerance": "0.00",
    "settlement_days": 2,
    "date_tolerance_days": 1,
    "valid_from": "2026-01-01",
    "valid_until": None,
}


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


def _post(client: TestClient, body: object = BODY, **kwargs: Any) -> Any:
    return client.post("/contracts", json=body, **kwargs)


def _assert_problem(response: Any, status: int) -> dict[str, Any]:
    """Assert an RFC 9457 response with `status` and only the standard members."""
    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    assert body.keys() == PROBLEM_KEYS
    assert body["status"] == status
    assert body["type"] == "about:blank"
    assert body["instance"] == f"urn:uuid:{response.headers['x-correlation-id']}"
    return body


def _stored(uow: FakeUnitOfWork) -> tuple[object, ...]:
    with uow:
        return uow.contracts.list_all()


# ================================================================ POST: 201


def test_rn04_rn05_post_contract_answers_201_with_the_stored_contract(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act
    response = _post(client)
    # Assert: rate with 6 places, money with 2, tolerance explicit, no Location
    assert response.status_code == 201
    assert response.headers["content-type"] == "application/json"
    assert response.json() == RESPONSE
    assert list(response.json()) == list(RESPONSE)  # stable field order
    assert "location" not in response.headers
    assert _stored(uow) == (make_contract(fee_rate=Decimal("0.0199"), fixed_fee=brl("0.50")),)


def test_rn05_explicit_tolerance_and_valid_until_are_answered(client: TestClient) -> None:
    # Act
    response = _post(client, {**BODY, "amount_tolerance": "0.1", "valid_until": "2026-12-31"})
    # Assert
    assert response.status_code == 201
    assert response.json()["amount_tolerance"] == "0.10"
    assert response.json()["valid_until"] == "2026-12-31"


def test_rn04_zero_fixed_fee_and_zero_rate_are_accepted(client: TestClient) -> None:
    # Act
    response = _post(client, {**BODY, "fee_rate": "0", "fixed_fee": "0"})
    # Assert
    assert response.status_code == 201
    assert (response.json()["fee_rate"], response.json()["fixed_fee"]) == ("0.000000", "0.00")


def test_rn06_duplicated_contract_is_accepted(client: TestClient, uow: FakeUnitOfWork) -> None:
    # Act
    first = _post(client)
    second = _post(client)
    # Assert
    assert (first.status_code, second.status_code) == (201, 201)
    assert len(_stored(uow)) == 2


@pytest.mark.parametrize(
    "content_type", ["application/json; charset=utf-8", "Application/JSON", "application/json ;x=1"]
)
def test_rn41_json_media_type_parameters_are_ignored(client: TestClient, content_type: str) -> None:
    # Act
    response = client.post(
        "/contracts", content=json.dumps(BODY), headers={"Content-Type": content_type}
    )
    # Assert
    assert response.status_code == 201


# ================================================================ POST: 422


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        (
            {"fee_rate": "0.0199000"},
            "invalid request: body.fee_rate: fee_rate must not have more than 6 decimal places",
        ),
        ({"fee_rate": "1"}, "invalid request: body.fee_rate: fee_rate must be less than 1"),
        (
            {"fixed_fee": "0.505"},
            "invalid request: body.fixed_fee: amount must not have more than 2 decimal places",
        ),
        (
            {"settlement_days": True},
            "invalid request: body.settlement_days: Input should be a valid integer",
        ),
        (
            {"valid_from": "20260101"},
            "invalid request: body.valid_from: date must be in the format YYYY-MM-DD",
        ),
        (
            {"source": "A" * 129},
            "invalid request: body.source: source must not exceed 128 characters",
        ),
        (
            {"fee_rate": 0.0199},
            "invalid request: body.fee_rate: Input should be a valid string",
        ),
    ],
)
def test_rn41_invalid_body_answers_422_problem_details(
    client: TestClient, uow: FakeUnitOfWork, change: dict[str, Any], detail: str
) -> None:
    # Act
    response = _post(client, {**BODY, **change})
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == detail
    assert _stored(uow) == ()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("settlement_days", 1.0, "Input should be a valid integer"),
        ("settlement_days", "2", "Input should be a valid integer"),
        ("date_tolerance_days", None, "Input should be a valid integer"),
        ("fee_rate", 1, "Input should be a valid string"),
        ("fixed_fee", True, "Input should be a valid string"),
        ("amount_tolerance", 0.05, "Input should be a valid string"),
        ("currency", ["BRL"], "Input should be a valid string"),
        ("valid_from", 20260101, "Input should be a valid string"),
    ],
)
def test_rn01_rn41_json_types_are_strict_through_the_api(
    client: TestClient, field: str, value: object, message: str
) -> None:
    # Act: the API decodes with json.loads and validates in strict mode (no coercion)
    response = _post(client, {**BODY, field: value})
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == f"invalid request: body.{field}: {message}"


def test_rn41_invalid_values_are_never_echoed(client: TestClient) -> None:
    # Arrange: every text field carries the sensitive value in an invalid form
    body = {
        **BODY,
        "source": f" {SENSITIVE}",
        "fee_rate": SENSITIVE,
        "fixed_fee": SENSITIVE,
        "amount_tolerance": SENSITIVE,
        "valid_from": SENSITIVE,
        "valid_until": SENSITIVE,
    }
    # Act
    response = _post(client, body)
    # Assert: the six fields are reported, none with its value
    problem = _assert_problem(response, 422)
    assert problem["detail"].count("body.") == 6
    assert SENSITIVE not in response.text


def test_rn41_invalid_json_answers_422_without_echo(client: TestClient) -> None:
    # Act
    response = client.post(
        "/contracts",
        content=f'{{"source": "{SENSITIVE}", '.encode(),
        headers={"Content-Type": "application/json"},
    )
    # Assert
    body = _assert_problem(response, 422)
    assert "JSON decode error" in body["detail"]
    assert SENSITIVE not in response.text


@pytest.mark.parametrize("body", ["[]", '"contract"', "1", "null"])
def test_rn41_body_that_is_not_an_object_answers_422(client: TestClient, body: str) -> None:
    # Act: raw JSON text (httpx sends no body at all for json=None)
    response = client.post("/contracts", content=body, headers={"Content-Type": "application/json"})
    # Assert
    _assert_problem(response, 422)


def test_rn41_empty_body_answers_422(client: TestClient) -> None:
    # Act
    response = client.post("/contracts", content=b"", headers={"Content-Type": "application/json"})
    # Assert
    _assert_problem(response, 422)


def test_rn41_unknown_field_answers_422(client: TestClient) -> None:
    # Act
    response = _post(client, {**BODY, "id": SENSITIVE})
    # Assert: the field name is reported as location, never its value
    body = _assert_problem(response, 422)
    assert body["detail"] == "invalid request: body.id: Extra inputs are not permitted"


def test_rn02_invalid_currency_answers_422_with_a_fixed_text(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act: the currency format is checked by the domain (RN-02)
    response = _post(client, {**BODY, "currency": "brl"})
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == (
        "the currency must be an ISO 4217 code (3 uppercase letters); nothing was stored"
    )
    assert "brl" not in response.text
    assert _stored(uow) == ()


@pytest.mark.parametrize(
    ("error", "detail"),
    [
        (InvalidContractError, "the contract is invalid; nothing was stored"),
        (InvalidFeeRateError, "the fee rate of the contract is invalid; nothing was stored"),
        (
            CurrencyMismatchError,
            "the amounts of the contract are not in its currency; nothing was stored",
        ),
    ],
)
def test_rn42_domain_errors_of_the_contract_answer_422_without_their_message(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, error: type[Exception], detail: str
) -> None:
    # Arrange: the schema already rejects these cases, so the domain is made to fail
    def failing(_: object) -> object:
        raise error(f"value {SENSITIVE}")

    monkeypatch.setattr("conciliacao.api.routes.contracts.to_contract", failing)
    # Act
    response = _post(client)
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == detail
    assert SENSITIVE not in response.text


# ================================================================ POST: 415


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Content-Type": "text/plain"}, id="text-plain"),
        pytest.param({"Content-Type": "text/csv"}, id="csv"),
        pytest.param({"Content-Type": "application/problem+json"}, id="other-json"),
        pytest.param({"Content-Type": "application/jsonx"}, id="similar-name"),
        pytest.param({}, id="missing"),
    ],
)
def test_rn41_content_type_other_than_json_answers_415(
    client: TestClient, uow: FakeUnitOfWork, headers: dict[str, str]
) -> None:
    # Act: the body itself is a valid contract
    response = client.post("/contracts", content=json.dumps(BODY), headers=headers)
    # Assert
    body = _assert_problem(response, 415)
    assert body["detail"] == "Content-Type must be application/json"
    assert _stored(uow) == ()


def test_rn41_wrong_media_type_answers_415_before_an_unknown_query_parameter(
    client: TestClient,
) -> None:
    # Act
    response = client.post(
        "/contracts", params={"x": "1"}, content=b"a", headers={"Content-Type": "text/plain"}
    )
    # Assert
    _assert_problem(response, 415)


# ================================================================ query parameters


@pytest.mark.parametrize(
    ("query", "detail"),
    [
        ("source=ACQUIRER_A", "invalid request: query.source: Extra inputs are not permitted"),
        (
            "a=1&a=2",
            "invalid request: query.a: Extra inputs are not permitted",
        ),
        (
            "b=1&a=2",
            "invalid request: query.a: Extra inputs are not permitted; "
            "query.b: Extra inputs are not permitted",
        ),
    ],
)
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_rn41_any_query_parameter_answers_422(
    client: TestClient, uow: FakeUnitOfWork, method: str, query: str, detail: str
) -> None:
    # Act
    response = client.request(method, f"/contracts?{query}", json=BODY)
    # Assert: unknown or repeated, nothing is stored
    body = _assert_problem(response, 422)
    assert body["detail"] == detail
    assert _stored(uow) == ()


def test_rn41_query_parameter_value_is_never_echoed(client: TestClient) -> None:
    # Act
    response = client.get("/contracts", params={"filter": SENSITIVE})
    # Assert
    _assert_problem(response, 422)
    assert SENSITIVE not in response.text


# ================================================================ GET


def test_rn16_get_contracts_of_an_empty_repository_is_an_empty_list(client: TestClient) -> None:
    # Act
    response = client.get("/contracts")
    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == []


def test_rn16_get_contracts_lists_every_contract_in_insertion_order(client: TestClient) -> None:
    # Arrange
    _post(client, {**BODY, "source": "ZETA"})
    _post(client, {**BODY, "source": "ALPHA", "fee_rate": "0.5", "amount_tolerance": "1"})
    _post(client, {**BODY, "source": "ZETA"})  # duplicate
    # Act
    response = client.get("/contracts")
    # Assert
    assert response.status_code == 200
    assert response.json() == [
        {**RESPONSE, "source": "ZETA"},
        {**RESPONSE, "source": "ALPHA", "fee_rate": "0.500000", "amount_tolerance": "1.00"},
        {**RESPONSE, "source": "ZETA"},
    ]


def test_rn04_post_and_get_give_the_same_json(client: TestClient) -> None:
    # Arrange
    body = {**BODY, "amount_tolerance": "0.05", "valid_until": "2026-12-31"}
    # Act
    posted = _post(client, body).json()
    listed = client.get("/contracts").json()
    # Assert
    assert listed == [posted]


def test_rn06_contract_stored_directly_is_listed(client: TestClient, uow: FakeUnitOfWork) -> None:
    # Arrange
    with uow:
        uow.contracts.add(make_contract(valid_until=date(2027, 1, 31), fee_rate=Decimal("0.1")))
        uow.commit()
    # Act
    response = client.get("/contracts")
    # Assert
    assert response.json() == [{**RESPONSE, "fee_rate": "0.100000", "valid_until": "2027-01-31"}]


# ================================================================ correlation id and logs


@pytest.mark.parametrize(
    ("method", "body", "status"),
    [("GET", None, 200), ("POST", BODY, 201), ("POST", {}, 422)],
)
def test_rn42_every_contract_response_has_a_new_correlation_id(
    client: TestClient, method: str, body: object, status: int
) -> None:
    # Act
    first = client.request(method, "/contracts", json=body)
    second = client.request(method, "/contracts", json=body)
    # Assert
    assert (first.status_code, second.status_code) == (status, status)
    assert first.headers["x-correlation-id"] != second.headers["x-correlation-id"]


def test_rn42_logs_never_echo_the_values_sent(client: TestClient) -> None:
    # Act
    with structlog.testing.capture_logs() as logs:
        _post(client, {**BODY, "fee_rate": SENSITIVE})
        _post(client, {**BODY, "source": SENSITIVE})
    # Assert
    assert [log["event"] for log in logs] == [
        "request_rejected",
        "request_finished",
        "request_finished",
    ]
    assert SENSITIVE not in repr(logs)


# ================================================================ day counts (business ceiling)

MAX_DAYS = 3_650  # business ceiling of settlement_days and date_tolerance_days (RN-41)


@pytest.mark.parametrize("field", ["settlement_days", "date_tolerance_days"])
@pytest.mark.parametrize("value", [0, MAX_DAYS])
def test_rn17_rn41_day_count_at_the_bounds_of_the_business_range_is_accepted(
    client: TestClient, field: str, value: int
) -> None:
    # Act
    response = _post(client, {**BODY, field: value})
    # Assert
    assert response.status_code == 201
    assert response.json()[field] == value


@pytest.mark.parametrize("field", ["settlement_days", "date_tolerance_days"])
@pytest.mark.parametrize("value", [MAX_DAYS + 1, 2_147_483_647, 10**30])
def test_rn17_rn41_day_count_above_the_business_ceiling_answers_422_without_echo(
    client: TestClient, uow: FakeUnitOfWork, field: str, value: int
) -> None:
    # Act
    response = _post(client, {**BODY, field: value})
    # Assert: the limit is named, the value sent is not
    body = _assert_problem(response, 422)
    assert body["detail"] == (
        f"invalid request: body.{field}: Input should be less than or equal to 3650"
    )
    assert str(value) not in response.text
    assert _stored(uow) == ()


# ================================================================ dates (business range)

DATE_RANGE = "date must be between 1900-01-01 and 2999-12-31"


@pytest.mark.parametrize("field", ["valid_from", "valid_until"])
@pytest.mark.parametrize("value", ["1900-01-01", "2999-12-31"])
def test_rn41_contract_dates_at_the_bounds_of_the_business_range_are_accepted(
    client: TestClient, field: str, value: str
) -> None:
    # Arrange: valid_from <= valid_until is not checked (decision of increment 3a)
    body = {**BODY, field: value}
    # Act
    response = _post(client, body)
    # Assert
    assert response.status_code == 201
    assert response.json()[field] == value


@pytest.mark.parametrize("field", ["valid_from", "valid_until"])
@pytest.mark.parametrize("value", ["1899-12-31", "3000-01-01", "0001-01-01", "9999-12-31"])
def test_rn41_contract_dates_outside_the_business_range_answer_422_without_echo(
    client: TestClient, uow: FakeUnitOfWork, field: str, value: str
) -> None:
    # Act
    response = _post(client, {**BODY, field: value})
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == f"invalid request: body.{field}: {DATE_RANGE}"
    assert value not in response.text
    assert _stored(uow) == ()


# ================================================================ body size (64 KiB)

JSON_LIMIT = 65_536  # 64 KiB


def _padded(size: int) -> bytes:
    """The valid BODY as JSON, padded with trailing spaces (insignificant in JSON) to `size`."""
    raw = json.dumps(BODY).encode()
    return raw + b" " * (size - len(raw))


def test_rn41_json_body_of_exactly_64_kib_is_accepted(client: TestClient) -> None:
    # Arrange
    raw = _padded(JSON_LIMIT)
    # Act
    response = client.post("/contracts", content=raw, headers={"Content-Type": "application/json"})
    # Assert
    assert len(raw) == JSON_LIMIT
    assert response.status_code == 201


def test_rn41_json_body_one_byte_above_64_kib_answers_413(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    raw = _padded(JSON_LIMIT + 1)
    # Act
    response = client.post("/contracts", content=raw, headers={"Content-Type": "application/json"})
    # Assert
    body = _assert_problem(response, 413)
    assert body["detail"] == "request body exceeds the maximum size of 65536 bytes"
    assert _stored(uow) == ()


_JSON_CHUNK = 16 * 1024
_JSON_CHUNKS_OFFERED = 50  # 800 KiB, far above the limit


def _asgi_post_contract(
    app: FastAPI,
    headers: list[tuple[bytes, bytes]],
    chunk: bytes = b" " * _JSON_CHUNK,
    chunks_offered: int = _JSON_CHUNKS_OFFERED,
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
        "path": "/contracts",
        "raw_path": b"/contracts",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json"), *headers],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))  # type: ignore[arg-type]
    start = next(message for message in messages if message["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return start["status"], dict(start["headers"]), body, received[0]


def test_rn41_json_body_without_content_length_is_cut_while_streaming(app: FastAPI) -> None:
    # Act: chunked transfer (no Content-Length); 50 chunks of 16 KiB offered
    status, headers, body, received = _asgi_post_contract(app, [])
    # Assert: stops at the chunk that crosses 64 KiB (the 5th), instead of reading 50
    assert status == 413
    assert headers[b"content-type"] == b"application/problem+json"
    assert json.loads(body)["status"] == 413
    assert received == 5


def test_rn41_json_body_larger_than_its_declared_content_length_is_cut_while_streaming(
    app: FastAPI,
) -> None:
    # Act: declares 100 bytes, sends 800 KiB
    status, _, _, received = _asgi_post_contract(app, [(b"content-length", b"100")])
    # Assert
    assert status == 413
    assert received == 5


def test_rn41_declared_content_length_above_64_kib_answers_413_without_reading(
    app: FastAPI,
) -> None:
    # Act
    status, _, _, received = _asgi_post_contract(app, [(b"content-length", b"65537")])
    # Assert
    assert status == 413
    assert received == 0


def test_rn41_declared_content_length_of_exactly_64_kib_gives_no_early_413(app: FastAPI) -> None:
    # Act: the declared value is the limit; the real body is the valid contract, in one chunk
    status, _, _, received = _asgi_post_contract(
        app, [(b"content-length", b"65536")], json.dumps(BODY).encode(), chunks_offered=1
    )
    # Assert
    assert status == 201
    assert received == 1


def test_rn41_wrong_media_type_answers_415_before_413(client: TestClient) -> None:
    # Act
    response = client.post(
        "/contracts", content=_padded(JSON_LIMIT + 1), headers={"Content-Type": "text/plain"}
    )
    # Assert
    _assert_problem(response, 415)


def test_rn41_body_above_64_kib_answers_413_before_a_query_parameter(client: TestClient) -> None:
    # Act
    response = client.post(
        "/contracts",
        params={"x": "1"},
        content=_padded(JSON_LIMIT + 1),
        headers={"Content-Type": "application/json"},
    )
    # Assert
    _assert_problem(response, 413)


def test_rn41_body_above_64_kib_answers_413_before_malformed_json(client: TestClient) -> None:
    # Act
    response = client.post(
        "/contracts", content=b"{" * (JSON_LIMIT + 1), headers={"Content-Type": "application/json"}
    )
    # Assert
    _assert_problem(response, 413)


# ================================================================ repeated JSON keys


def _raw_post(client: TestClient, raw: str, content_type: str = "application/json") -> Any:
    return client.post("/contracts", content=raw.encode(), headers={"Content-Type": content_type})


_VALID_JSON = json.dumps(BODY)[:-1]  # the valid contract without its closing brace


def test_rn41_repeated_top_level_key_answers_422_naming_only_the_key(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: the last value would win silently in a plain JSON decoder
    raw = f'{_VALID_JSON}, "fee_rate": "{SENSITIVE}"}}'
    # Act
    response = _raw_post(client, raw)
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == "invalid request: body.fee_rate: key must not be repeated"
    assert SENSITIVE not in response.text
    assert _stored(uow) == ()


def test_rn41_repeated_key_with_an_equal_valid_value_is_still_rejected(client: TestClient) -> None:
    # Act: "0.0199" twice; a valid value does not make the repetition acceptable
    response = _raw_post(client, f'{_VALID_JSON}, "fee_rate": "0.0199"}}')
    # Assert
    _assert_problem(response, 422)


def test_rn41_every_repeated_key_is_named_in_alphabetical_order(client: TestClient) -> None:
    # Act
    response = _raw_post(client, f'{_VALID_JSON}, "source": "X", "currency": "BRL"}}')
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == (
        "invalid request: body.currency: key must not be repeated; "
        "body.source: key must not be repeated"
    )


def test_rn41_repeated_key_in_a_nested_object_is_rejected(client: TestClient) -> None:
    # Act: any level counts, even inside a value that is itself invalid
    response = _raw_post(client, f'{_VALID_JSON}, "extra": {{"k": "{SENSITIVE}", "k": 1}}}}')
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == "invalid request: body.k: key must not be repeated"
    assert SENSITIVE not in response.text


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param("[" * 60_000, id="deep-nesting"),
        pytest.param('{"settlement_days": ' + "9" * 5_000 + "}", id="int-over-4300-digits"),
        pytest.param('{"source": "x"', id="truncated"),
    ],
)
def test_rn41_json_the_decoder_refuses_answers_422_never_500(client: TestClient, raw: str) -> None:
    # Act
    response = _raw_post(client, raw)
    # Assert
    body = _assert_problem(response, 422)
    assert "JSON decode error" in body["detail"]


def test_rn41_json_body_that_is_not_utf8_answers_422(client: TestClient) -> None:
    # Act: 0xFF is never valid UTF-8
    response = client.post(
        "/contracts", content=b'{"source": "\xff"}', headers={"Content-Type": "application/json"}
    )
    # Assert
    body = _assert_problem(response, 422)
    assert "JSON decode error" in body["detail"]


@pytest.mark.parametrize(
    "content_type",
    ["application/problem+json", "application/vnd.contract+json", "application/merge-patch+json"],
)
def test_rn41_other_json_media_type_answers_415_even_with_malformed_json(
    client: TestClient, content_type: str
) -> None:
    # Act: FastAPI decodes any +json body itself; the media type must be checked first
    response = _raw_post(client, f'{{"source": "{SENSITIVE}", ', content_type)
    # Assert
    body = _assert_problem(response, 415)
    assert body["detail"] == "Content-Type must be application/json"


def test_rn41_post_contracts_documents_its_json_body_in_openapi(client: TestClient) -> None:
    # Act
    spec = client.get("/openapi.json").json()
    # Assert: the body is read by a dependency, yet still documented
    post = spec["paths"]["/contracts"]["post"]
    schema = post["requestBody"]["content"]["application/json"]["schema"]
    assert post["requestBody"]["required"] is True
    assert set(schema["required"]) == set(BODY)
    assert schema["additionalProperties"] is False
    assert schema["properties"]["settlement_days"]["maximum"] == MAX_DAYS
    assert schema["properties"]["currency"]["examples"] == ["BRL"]
    assert "description" in schema["properties"]["currency"]
    assert {"413", "415", "422"} <= set(post["responses"])


# ================================================================ names in 422 details


def test_rn42_long_query_parameter_name_is_truncated_to_64_characters(client: TestClient) -> None:
    # Act
    response = client.get("/contracts", params={"n" * 100: "1"})
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == f"invalid request: query.{'n' * 64}…: Extra inputs are not permitted"


def test_rn42_name_of_exactly_64_characters_is_not_truncated(client: TestClient) -> None:
    # Act
    response = client.get("/contracts", params={"n" * 64: "1"})
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == f"invalid request: query.{'n' * 64}: Extra inputs are not permitted"


def test_rn42_control_characters_of_a_query_parameter_name_are_escaped(
    client: TestClient,
) -> None:
    # Act: NUL, line feed and ESC in the name
    response = client.get("/contracts?a%00b%0Ac%1Bd=1")
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == (
        "invalid request: query.a\\u0000b\\u000ac\\u001bd: Extra inputs are not permitted"
    )


@pytest.mark.parametrize(
    ("query", "shown"),
    [
        pytest.param("a%E2%80%AEb", "a\\u202eb", id="bidi-override"),
        pytest.param("a%F3%A0%80%81b", "a\\U000e0001b", id="above-u-ffff"),
        pytest.param("a%C3%A7b", "açb", id="printable-kept"),
    ],
)
def test_rn42_non_printable_characters_of_a_name_are_escaped(
    client: TestClient, query: str, shown: str
) -> None:
    # Act
    response = client.get(f"/contracts?{query}=1")
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == f"invalid request: query.{shown}: Extra inputs are not permitted"


def test_rn42_long_body_key_is_truncated_and_its_control_characters_escaped(
    client: TestClient,
) -> None:
    # Arrange: an unknown key with control characters, longer than 64 characters
    key = "\x00\x07" + "k" * 100
    # Act
    response = _post(client, {**BODY, key: SENSITIVE})
    # Assert: cut to the first 64 characters of the name, then escaped
    body = _assert_problem(response, 422)
    assert body["detail"] == (
        f"invalid request: body.\\u0000\\u0007{'k' * 62}…: Extra inputs are not permitted"
    )
    assert "\x00" not in response.text
    assert SENSITIVE not in response.text


def test_rn42_long_repeated_key_is_truncated(client: TestClient) -> None:
    # Arrange
    key = "r" * 70
    # Act
    response = _raw_post(client, f'{_VALID_JSON}, "{key}": 1, "{key}": 2}}')
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == f"invalid request: body.{'r' * 64}…: key must not be repeated"


# ================================================================ NBSP, NUL and large amounts


@pytest.mark.parametrize("field", ["fee_rate", "fixed_fee", "amount_tolerance", "currency"])
@pytest.mark.parametrize(
    "value",
    [
        pytest.param("0.1\u00a0", id="nbsp-at-the-end"),
        pytest.param("\u00a00.1", id="nbsp-at-the-start"),
        pytest.param("0.\u00a01", id="nbsp-inside"),
        pytest.param("0.1\x00", id="nul"),
        pytest.param("B\x00L", id="nul-in-three-chars"),
        pytest.param("B\u00a0L", id="nbsp-in-three-chars"),
    ],
)
def test_rn41_nbsp_and_nul_in_terms_and_currency_answer_422_without_echo(
    client: TestClient, uow: FakeUnitOfWork, field: str, value: str
) -> None:
    # Act
    response = _post(client, {**BODY, field: value})
    # Assert: neither the character nor its escape come back
    _assert_problem(response, 422)
    assert "\u00a0" not in response.text
    assert "\x00" not in response.text
    assert "\\u0000" not in response.text
    assert "\\u00a0" not in response.text
    assert _stored(uow) == ()


@pytest.mark.parametrize("field", ["fixed_fee", "amount_tolerance"])
def test_rn41_largest_amount_of_numeric_18_2_is_accepted_in_money_terms(
    client: TestClient, field: str
) -> None:
    # Act: 16 integer digits, the most NUMERIC(18,2) holds
    posted = _post(client, {**BODY, field: "9999999999999999.99"})
    listed = client.get("/contracts")
    # Assert
    assert posted.status_code == 201
    assert posted.json()[field] == "9999999999999999.99"
    assert listed.json() == [posted.json()]


# ================================================================ lone surrogates

SURROGATES = [0xD800, 0xDBFF, 0xDC00, 0xDFFF]


def _escaped_json(body: dict[str, Any]) -> bytes:
    # json.dumps escapes non-ASCII (ensure_ascii), so a lone surrogate travels as a JSON
    # escape, valid JSON that json.loads accepts
    return json.dumps(body).encode()


@pytest.mark.parametrize("code_point", SURROGATES)
def test_rn41_lone_surrogate_in_source_answers_422_and_stores_nothing(
    client: TestClient, uow: FakeUnitOfWork, code_point: int
) -> None:
    # Act
    response = client.post(
        "/contracts",
        content=_escaped_json({**BODY, "source": "A" + chr(code_point)}),
        headers={"Content-Type": "application/json"},
    )
    # Assert: never a 500, nothing stored
    body = _assert_problem(response, 422)
    assert body["detail"] == (
        "invalid request: body.source: source must not contain a surrogate code point"
    )
    assert _stored(uow) == ()


@pytest.mark.parametrize(
    "field",
    ["currency", "fee_rate", "fixed_fee", "amount_tolerance", "valid_from", "valid_until"],
)
def test_rn41_lone_surrogate_in_any_other_text_field_answers_422_and_stores_nothing(
    client: TestClient, uow: FakeUnitOfWork, field: str
) -> None:
    # Act
    response = client.post(
        "/contracts",
        content=_escaped_json({**BODY, field: "0" + chr(0xD800)}),
        headers={"Content-Type": "application/json"},
    )
    # Assert
    _assert_problem(response, 422)
    assert _stored(uow) == ()


def test_rn41_lone_surrogate_in_an_unknown_key_answers_422(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act
    response = client.post(
        "/contracts",
        content=_escaped_json({**BODY, "k" + chr(0xD800): 1}),
        headers={"Content-Type": "application/json"},
    )
    # Assert: Pydantic refuses the key itself (not a valid Unicode string); never a 500
    _assert_problem(response, 422)
    assert _stored(uow) == ()


def test_rn42_lone_surrogate_in_a_repeated_key_name_is_escaped_in_the_detail(
    client: TestClient,
) -> None:
    # Arrange: the JSON escape of U+D800, twice as a key
    key = "k" + BACKSLASH + "ud800"
    raw = f'{_VALID_JSON}, "{key}": 1, "{key}": 2}}'
    # Act
    response = _raw_post(client, raw)
    # Assert: the response is valid UTF-8 JSON with the escaped name
    body = _assert_problem(response, 422)
    assert body["detail"] == f"invalid request: body.{key}: key must not be repeated"


# ================================================================ body that is not an object


@pytest.mark.parametrize("raw", ["[]", '"x"', "1", "null", "true", '["ACQUIRER_A"]'])
def test_rn41_body_that_is_not_a_json_object_answers_422_with_a_fixed_text(
    client: TestClient, raw: str
) -> None:
    # Act
    response = client.post("/contracts", content=raw, headers={"Content-Type": "application/json"})
    # Assert: no internal model name in the detail
    body = _assert_problem(response, 422)
    assert body["detail"] == "invalid request: body: must be a JSON object"
    assert "ContractIn" not in response.text


# ================================================================ OpenAPI of amount_tolerance


def test_rn05_openapi_documents_amount_tolerance_as_an_optional_string_never_null(
    client: TestClient,
) -> None:
    # Act
    schema = client.get("/openapi.json").json()["paths"]["/contracts"]["post"]["requestBody"][
        "content"
    ]["application/json"]["schema"]
    # Assert: optional by omission only; null is rejected, so it is not announced
    tolerance = schema["properties"]["amount_tolerance"]
    assert tolerance["type"] == "string"
    assert "anyOf" not in tolerance
    assert "default" not in tolerance
    assert "amount_tolerance" not in schema["required"]


def test_rn05_explicit_null_amount_tolerance_is_still_rejected_through_the_api(
    client: TestClient,
) -> None:
    # Act
    response = _post(client, {**BODY, "amount_tolerance": None})
    # Assert
    body = _assert_problem(response, 422)
    assert body["detail"] == (
        "invalid request: body.amount_tolerance: must be a string when given; omit it for 0.00"
    )


# ================================================================ backslash in names

BACKSLASH = chr(92)


def test_rn42_literal_backslash_in_a_name_is_escaped(client: TestClient) -> None:
    # Act: the name is a, backslash, u0000 (six characters, no control character)
    response = client.get("/contracts?a%5Cu0000=1")
    # Assert: doubled, so it cannot be mistaken for the escape of a NUL
    body = _assert_problem(response, 422)
    assert body["detail"] == (
        "invalid request: query.a" + BACKSLASH * 2 + "u0000: Extra inputs are not permitted"
    )
