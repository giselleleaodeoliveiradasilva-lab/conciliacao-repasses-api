"""Route tests of the manual actions and of ``GET /reconciliation-results/{result_id}``, with
fakes (RN-11 to RN-14, RN-22, RN-30, RN-31, RN-41, RN-42; ADR-0017, ADR-0018).

- ``POST /reconciliation-results/{result_id}/adjustments`` -> `AdjustResult`;
- ``POST /reconciliation-results/{result_id}/resolutions`` -> `ResolveDuplicate`;
- ``POST /reconciliation-results/{result_id}/reversals`` -> `ReverseResult`;
- ``GET /reconciliation-results/{result_id}`` -> `GetReconciliationResult`.

Actions answer 201 with the NEW result (no ``Location``); 404 for an unknown id; 409 for a
transition RN-30 forbids or a result that is no longer current (one neutral text); 422 for
input the domain refuses (fixed text, nothing echoed). Order of the checks:
415 -> 413 -> 422 query -> 422 result_id -> 422 Idempotency-Key -> 422 body -> 422 domain ->
lock, read and effect. The optional ``Idempotency-Key`` is scoped by method and CONCRETE path
(canonical UUID), stores only the 201 and never a business error (RN-22).

The app is the real one from `create_app`; the unit of work, the clock and the identifier
generator are fakes. Seed: result 1 = TX-1 ``DIVERGENTE`` (VALOR, PRAZO), result 2 = TX-2
``DUPLICADO`` (DUPLICIDADE), result 3 = TX-3 ``CONCILIADO``, all of 2026-03-13. Ids of the
actions start at 100: the new result is 100 and its event 101.
"""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any, NoReturn
from uuid import UUID

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import (
    MAX_JSON_BODY_BYTES,
    get_clock,
    get_id_generator,
    get_unit_of_work,
)
from conciliacao.application.ports import IdempotencyRecord, UnreadableStoredRecordError
from conciliacao.domain.audit import AuditEvent, AuditEventType
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator
from tests.fakes.repositories import InMemoryReconciliationResultRepository
from tests.fakes.unit_of_work import FakeUnitOfWork

SENSITIVE = "PRIVATE-DATA-7Q"  # a value sent that must never appear in responses or logs
KEY = "PRIVATE-KEY-7Q"
PROBLEM_KEYS = {"type", "title", "status", "detail", "instance"}
NOW = datetime(2026, 12, 1, 9, 30, 0, tzinfo=UTC)
REFERENCE_DATE = date(2026, 3, 13)
REASON = "valor confirmado com a adquirente"
AUTHOR = "ana.souza"
BODY = {"reason": REASON, "author": AUTHOR}

CONCILIADO = ReconciliationStatus.CONCILIADO
DIVERGENTE = ReconciliationStatus.DIVERGENTE
PENDENTE = ReconciliationStatus.PENDENTE
DUPLICADO = ReconciliationStatus.DUPLICADO


def _id(n: int) -> UUID:
    return UUID(int=n, version=4)


ID1, ID2, ID3, ID100 = (str(_id(n)) for n in (1, 2, 3, 100))
UNKNOWN = str(_id(77))

NOT_FOUND_DETAIL = "reconciliation result not found"
TRANSITION_DETAIL = (
    "the action is not allowed from the status of the reconciliation result (RN-30); "
    "nothing was stored"
)
STALE_DETAIL = (
    "the reconciliation result is not the current result of its key, or it changed "
    "meanwhile; nothing was stored"
)
INVALID_ACTION_DETAIL = (
    "the manual action is invalid: reason (up to 1000 characters) and author (up to 128 "
    "characters, never 'sistema') must be non-blank text, and the discrepancies must fit the "
    "new status; nothing was stored"
)
REUSED_DETAIL = "the Idempotency-Key was already used with a different request; nothing was stored"
INVALID_KEY_DETAIL = (
    "invalid request: header.Idempotency-Key: must have 1 to 128 printable ASCII characters "
    "(0x21 to 0x7E)"
)
INVALID_UUID_DETAIL = "invalid request: path.result_id: Input should be a valid UUID"


def _stored(
    n: int,
    transaction_id: str,
    status: ReconciliationStatus,
    discrepancies: tuple[DiscrepancyType, ...] = (),
) -> StoredReconciliationResult:
    return StoredReconciliationResult(
        result_id=_id(n),
        key=MatchKey("ACQUIRER_A", transaction_id),
        status=status,
        discrepancies=discrepancies,
        reference_date=REFERENCE_DATE,
        previous_result_id=None,
    )


DIVERGENTE_1 = _stored(1, "TX-1", DIVERGENTE, (DiscrepancyType.VALOR, DiscrepancyType.PRAZO))
DUPLICADO_2 = _stored(2, "TX-2", DUPLICADO, (DiscrepancyType.DUPLICIDADE,))
CONCILIADO_3 = _stored(3, "TX-3", CONCILIADO)
SEED = (DIVERGENTE_1, DUPLICADO_2, CONCILIADO_3)


def _response(
    result_id: str,
    transaction_id: str,
    status: str,
    discrepancies: list[str],
    previous: str | None,
) -> dict[str, Any]:
    return {
        "result_id": result_id,
        "source": "ACQUIRER_A",
        "transaction_id": transaction_id,
        "status": status,
        "discrepancies": discrepancies,
        "reference_date": "2026-03-13",
        "previous_result_id": previous,
    }


@pytest.fixture
def uow() -> FakeUnitOfWork:
    uow = FakeUnitOfWork()
    with uow:
        for result in SEED:
            uow.reconciliation_results.add(result)
        uow.commit()
    return uow


@pytest.fixture
def app(uow: FakeUnitOfWork) -> FastAPI:
    # The session factory is never used: the unit of work is overridden by the fake.
    application = create_app(sessionmaker())
    clock = FakeClock(NOW)
    ids = SequentialIdGenerator(100)
    application.dependency_overrides[get_unit_of_work] = lambda: uow
    application.dependency_overrides[get_clock] = lambda: clock
    application.dependency_overrides[get_id_generator] = lambda: ids
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _post(
    client: TestClient,
    action: str,
    result_id: str,
    body: object = None,
    *,
    key: str | None = None,
    raw: bytes | str | None = None,
    content_type: str = "application/json",
    query: str = "",
) -> Any:
    headers = {"Content-Type": content_type}
    if key is not None:
        headers["Idempotency-Key"] = key
    content = raw if raw is not None else json.dumps(BODY if body is None else body)
    return client.post(
        f"/reconciliation-results/{result_id}/{action}{query}", content=content, headers=headers
    )


def _results(uow: FakeUnitOfWork) -> tuple[StoredReconciliationResult, ...]:
    with uow:
        return uow.reconciliation_results.list_all()


def _events(uow: FakeUnitOfWork) -> tuple[AuditEvent, ...]:
    with uow:
        return uow.audit_events.list_all()


def _keys(uow: FakeUnitOfWork) -> list[str]:
    with uow:
        return sorted(route for route, _ in uow.idempotency_keys.records)


def _stored_key(uow: FakeUnitOfWork, route: str) -> IdempotencyRecord | None:
    with uow:
        return uow.idempotency_keys.find(route, KEY)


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


def _assert_nothing_written(uow: FakeUnitOfWork) -> None:
    assert _results(uow) == SEED
    assert _events(uow) == ()


# ================================================================ 201: each action


def test_rn30_rn31_adjustment_answers_201_with_the_new_conciliado_result(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act
    response = _post(client, "adjustments", ID1)
    # Assert: the new result, pointing to the original; no Location
    assert response.status_code == 201
    assert response.headers["content-type"] == "application/json"
    assert "location" not in response.headers
    assert response.json() == _response(ID100, "TX-1", "CONCILIADO", [], ID1)
    assert _results(uow)[:3] == SEED
    (event,) = _events(uow)
    assert (event.event_type, event.entity_id, event.previous_state, event.new_state) == (
        AuditEventType.AJUSTE,
        _id(100),
        DIVERGENTE,
        CONCILIADO,
    )
    assert (event.reason, event.author, event.occurred_at) == (REASON, AUTHOR, NOW)


def test_rn12_rn14_resolution_to_divergente_answers_the_discrepancies_in_the_fixed_order(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: PRAZO before VALOR, out of the DiscrepancyType order
    body = {**BODY, "new_status": "DIVERGENTE", "discrepancies": ["PRAZO", "VALOR"]}
    # Act
    response = _post(client, "resolutions", ID2, body)
    # Assert
    assert response.status_code == 201
    assert response.json() == _response(ID100, "TX-2", "DIVERGENTE", ["VALOR", "PRAZO"], ID2)
    (event,) = _events(uow)
    assert (event.event_type, event.previous_state, event.new_state) == (
        AuditEventType.RESOLUCAO,
        DUPLICADO,
        DIVERGENTE,
    )


def test_rn11_rn14_resolution_to_conciliado_without_discrepancies_field(
    client: TestClient,
) -> None:
    # Act: discrepancies is optional, [] by default
    response = _post(client, "resolutions", ID2, {**BODY, "new_status": "CONCILIADO"})
    # Assert
    assert response.status_code == 201
    assert response.json() == _response(ID100, "TX-2", "CONCILIADO", [], ID2)


def test_rn30_rn31_reversal_answers_201_with_the_new_pendente_result(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act
    response = _post(client, "reversals", ID3)
    # Assert
    assert response.status_code == 201
    assert response.json() == _response(ID100, "TX-3", "PENDENTE", [], ID3)
    (event,) = _events(uow)
    assert (event.event_type, event.previous_state, event.new_state) == (
        AuditEventType.ESTORNO,
        CONCILIADO,
        PENDENTE,
    )


@pytest.mark.parametrize(
    ("action", "result_id", "body"),
    [
        pytest.param("adjustments", ID1, BODY, id="adjustment"),
        pytest.param("resolutions", ID2, {**BODY, "new_status": "CONCILIADO"}, id="resolution"),
        pytest.param("reversals", ID3, BODY, id="reversal"),
    ],
)
def test_rn31_event_carries_the_correlation_id_of_the_request(
    client: TestClient, uow: FakeUnitOfWork, action: str, result_id: str, body: dict[str, Any]
) -> None:
    # Act: a client X-Correlation-ID is not used (the API generates its own)
    response = client.post(
        f"/reconciliation-results/{result_id}/{action}",
        json=body,
        headers={"X-Correlation-ID": "11111111-1111-4111-8111-111111111111"},
    )
    # Assert
    assert response.status_code == 201
    (event,) = _events(uow)
    assert str(event.correlation_id) == response.headers["x-correlation-id"]
    assert str(event.correlation_id) != "11111111-1111-4111-8111-111111111111"


@pytest.mark.parametrize(
    "result_id",
    [
        pytest.param(ID1.upper(), id="uppercase"),
        pytest.param(ID1.replace("-", ""), id="without-hyphens"),
    ],
)
def test_rn30_other_spellings_of_the_uuid_reach_the_same_result(
    client: TestClient, result_id: str
) -> None:
    # Act
    response = _post(client, "adjustments", result_id)
    # Assert
    assert response.status_code == 201
    assert response.json()["previous_result_id"] == ID1


def test_rn30_author_of_128_and_reason_of_1000_characters_are_accepted(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act
    response = _post(client, "adjustments", ID1, {"reason": "m" * 1000, "author": "a" * 128})
    # Assert
    assert response.status_code == 201
    (event,) = _events(uow)
    assert (event.reason, event.author) == ("m" * 1000, "a" * 128)


# ================================================================ 404 and 409


@pytest.mark.parametrize(
    ("action", "body"),
    [
        pytest.param("adjustments", BODY, id="adjustment"),
        pytest.param("resolutions", {**BODY, "new_status": "CONCILIADO"}, id="resolution"),
        pytest.param("reversals", BODY, id="reversal"),
    ],
)
def test_rn30_rn42_unknown_result_answers_404_without_echoing_the_id(
    client: TestClient, uow: FakeUnitOfWork, action: str, body: dict[str, Any]
) -> None:
    # Act
    response = _post(client, action, UNKNOWN, body)
    # Assert
    problem = _assert_problem(response, 404)
    assert problem["detail"] == NOT_FOUND_DETAIL
    assert UNKNOWN not in response.text
    _assert_nothing_written(uow)


@pytest.mark.parametrize(
    ("action", "result_id", "body"),
    [
        pytest.param("adjustments", ID3, BODY, id="adjust-conciliado"),
        pytest.param("adjustments", ID2, BODY, id="adjust-duplicado"),
        pytest.param("resolutions", ID1, {**BODY, "new_status": "CONCILIADO"}, id="resolve-div"),
        pytest.param("reversals", ID1, BODY, id="reverse-divergente"),
        pytest.param("reversals", ID2, BODY, id="reverse-duplicado"),
    ],
)
def test_rn30_rn42_forbidden_transition_answers_409_with_a_fixed_text(
    client: TestClient, uow: FakeUnitOfWork, action: str, result_id: str, body: dict[str, Any]
) -> None:
    # Act
    response = _post(client, action, result_id, body)
    # Assert: the message of the error (with the statuses) is not returned
    problem = _assert_problem(response, 409)
    assert problem["detail"] == TRANSITION_DETAIL
    _assert_nothing_written(uow)


def test_rn30_rn42_result_that_is_no_longer_current_answers_409_with_the_neutral_text(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: result 1 was adjusted (new result 100)
    _post(client, "adjustments", ID1)
    stored = (_results(uow), _events(uow))
    # Act: a second adjustment of result 1
    response = _post(client, "adjustments", ID1)
    # Assert
    problem = _assert_problem(response, 409)
    assert problem["detail"] == STALE_DETAIL
    assert ID1 not in response.text
    assert (_results(uow), _events(uow)) == stored


# ================================================================ 422 of the domain


@pytest.mark.parametrize(
    ("action", "result_id", "body"),
    [
        pytest.param("adjustments", ID1, {"reason": REASON, "author": "sistema"}, id="sistema"),
        pytest.param(
            "adjustments", ID1, {"reason": REASON, "author": " Sistema "}, id="sistema-spaces"
        ),
        pytest.param("adjustments", ID1, {"reason": " \t", "author": AUTHOR}, id="blank-reason"),
        pytest.param("adjustments", ID1, {"reason": REASON, "author": ""}, id="empty-author"),
        pytest.param(
            "reversals", ID3, {"reason": SENSITIVE * 100, "author": AUTHOR}, id="reason-1500"
        ),
        pytest.param(
            "reversals", ID3, {"reason": REASON, "author": SENSITIVE * 10}, id="author-150"
        ),
        pytest.param(
            "reversals", ID3, {"reason": f"{SENSITIVE}\u0000", "author": AUTHOR}, id="nul"
        ),
        pytest.param(
            "resolutions",
            ID2,
            {**BODY, "new_status": "DIVERGENTE"},
            id="divergente-without-discrepancies",
        ),
        pytest.param(
            "resolutions",
            ID2,
            {**BODY, "new_status": "DIVERGENTE", "discrepancies": ["DUPLICIDADE"]},
            id="duplicidade",
        ),
        pytest.param(
            "resolutions",
            ID2,
            {**BODY, "new_status": "DIVERGENTE", "discrepancies": ["VALOR", "VALOR"]},
            id="repeated",
        ),
        pytest.param(
            "resolutions",
            ID2,
            {**BODY, "new_status": "DIVERGENTE", "discrepancies": ["VALOR", "MOEDA"]},
            id="valor-with-moeda",
        ),
        pytest.param(
            "resolutions",
            ID2,
            {**BODY, "new_status": "CONCILIADO", "discrepancies": ["VALOR"]},
            id="conciliado-with-discrepancy",
        ),
    ],
)
def test_rn30_rn41_rn42_input_the_domain_refuses_answers_422_without_echo(
    client: TestClient, uow: FakeUnitOfWork, action: str, result_id: str, body: dict[str, Any]
) -> None:
    # Act
    with structlog.testing.capture_logs() as logs:
        response = _post(client, action, result_id, body)
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"] == INVALID_ACTION_DETAIL
    assert SENSITIVE not in response.text
    assert SENSITIVE not in repr(logs)
    _assert_nothing_written(uow)


def test_rn30_domain_422_comes_before_the_lookup_of_the_result(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act: invalid author on an unknown id -> 422, not 404
    response = _post(client, "adjustments", UNKNOWN, {"reason": REASON, "author": "sistema"})
    # Assert
    assert _assert_problem(response, 422)["detail"] == INVALID_ACTION_DETAIL


# ================================================================ 422 of the body


@pytest.mark.parametrize(
    ("action", "body", "detail"),
    [
        pytest.param("adjustments", {"author": AUTHOR}, "body.reason: Field required", id="no-r"),
        pytest.param("reversals", {"reason": REASON}, "body.author: Field required", id="no-a"),
        pytest.param(
            "adjustments",
            {"reason": REASON, "author": 7},
            "body.author: Input should be a valid string",
            id="author-number",
        ),
        pytest.param(
            "adjustments",
            {"reason": None, "author": AUTHOR},
            "body.reason: Input should be a valid string",
            id="reason-null",
        ),
        pytest.param(
            "adjustments",
            {**BODY, "new_status": "CONCILIADO"},
            "body.new_status: Extra inputs are not permitted",
            id="adjustment-with-new-status",
        ),
        pytest.param(
            "reversals",
            {**BODY, "discrepancies": []},
            "body.discrepancies: Extra inputs are not permitted",
            id="reversal-with-discrepancies",
        ),
        pytest.param("resolutions", BODY, "body.new_status: Field required", id="no-status"),
        pytest.param(
            "resolutions",
            {**BODY, "new_status": "conciliado"},
            "body.new_status: Input should be 'CONCILIADO' or 'DIVERGENTE'",
            id="status-lowercase",
        ),
        pytest.param(
            "resolutions",
            {**BODY, "new_status": "DIVERGENTE", "discrepancies": "VALOR"},
            "body.discrepancies: Input should be a valid list",
            id="discrepancies-string",
        ),
        pytest.param(
            "resolutions",
            {**BODY, "new_status": "DIVERGENTE", "discrepancies": None},
            "body.discrepancies: Input should be a valid list",
            id="discrepancies-null",
        ),
        pytest.param(
            "resolutions",
            {**BODY, "new_status": "DIVERGENTE", "discrepancies": ["valor"]},
            "body.discrepancies.0: Input should be 'VALOR', 'PRAZO', 'MOEDA', 'ORFAO_INTERNO', "
            "'ORFAO_EXTERNO' or 'DUPLICIDADE'",
            id="discrepancy-lowercase",
        ),
    ],
)
def test_rn41_invalid_body_answers_422_and_writes_nothing(
    client: TestClient, uow: FakeUnitOfWork, action: str, body: dict[str, Any], detail: str
) -> None:
    # Act
    response = _post(client, action, ID1, body)
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"] == f"invalid request: {detail}"
    _assert_nothing_written(uow)


class _EnterCountingUnitOfWork(FakeUnitOfWork):
    """Counts the transactions opened: none means no claim, lock, read or write."""

    def __init__(self) -> None:
        super().__init__()
        self.enters = 0

    def __enter__(self) -> "_EnterCountingUnitOfWork":
        self.enters += 1
        return super().__enter__()


@pytest.mark.parametrize("key", [None, KEY], ids=["without-key", "with-key"])
@pytest.mark.parametrize(
    ("result_id", "body"),
    [
        pytest.param(ID2, {**BODY, "new_status": "PENDENTE"}, id="pendente"),
        pytest.param(ID2, {**BODY, "new_status": "DUPLICADO"}, id="duplicado"),
        pytest.param(
            UNKNOWN,
            {"reason": REASON, "author": "sistema", "new_status": "PENDENTE"},
            id="pendente-before-domain-and-lookup",
        ),
    ],
)
def test_rn30_rn41_resolution_to_pendente_or_duplicado_answers_422_of_the_body_before_any_effect(
    app: FastAPI, result_id: str, body: dict[str, Any], key: str | None
) -> None:
    # Arrange: the seed in a unit of work that counts the transactions opened by the request
    uow = _EnterCountingUnitOfWork()
    with uow:
        for result in SEED:
            uow.reconciliation_results.add(result)
        uow.commit()
    uow.enters = 0
    app.dependency_overrides[get_unit_of_work] = lambda: uow
    # Act
    with TestClient(app) as client:
        response = _post(client, "resolutions", result_id, body, key=key)
    # Assert: refused by the schema (only CONCILIADO or DIVERGENTE), not by the domain (409)
    problem = _assert_problem(response, 422)
    assert problem["detail"] == (
        "invalid request: body.new_status: Input should be 'CONCILIADO' or 'DIVERGENTE'"
    )
    assert uow.enters == 0  # no claim of the key, no lock, no read
    _assert_nothing_written(uow)
    assert _keys(uow) == []


def test_rn41_invalid_values_of_the_body_are_never_echoed(client: TestClient) -> None:
    # Act
    response = _post(client, "resolutions", ID2, {**BODY, "new_status": SENSITIVE})
    # Assert
    _assert_problem(response, 422)
    assert SENSITIVE not in response.text


def test_rn41_repeated_key_answers_422_naming_only_the_key(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    raw = f'{{"reason": "{REASON}", "author": "{AUTHOR}", "author": "{SENSITIVE}"}}'
    # Act
    response = _post(client, "adjustments", ID1, raw=raw)
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"] == "invalid request: body.author: key must not be repeated"
    assert SENSITIVE not in response.text
    _assert_nothing_written(uow)


@pytest.mark.parametrize("raw", ["[]", '"x"', "null", "{"])
def test_rn41_body_that_is_not_a_json_object_answers_422(client: TestClient, raw: str) -> None:
    # Act
    response = _post(client, "reversals", ID3, raw=raw)
    # Assert
    _assert_problem(response, 422)


# ================================================================ 422 of the path and the query


@pytest.mark.parametrize(
    "result_id",
    [
        pytest.param(SENSITIVE, id="text"),
        pytest.param("x" * 36, id="36-characters"),
        pytest.param(ID1[:-4], id="short"),
        pytest.param("1", id="number"),
    ],
)
@pytest.mark.parametrize("action", ["adjustments", "resolutions", "reversals"])
def test_rn41_result_id_that_is_not_a_uuid_answers_422_without_echo(
    client: TestClient, uow: FakeUnitOfWork, action: str, result_id: str
) -> None:
    # Act
    response = _post(client, action, result_id)
    # Assert: not even the first character of the value is shown
    problem = _assert_problem(response, 422)
    assert problem["detail"] == INVALID_UUID_DETAIL
    assert "`" not in problem["detail"]
    _assert_nothing_written(uow)


@pytest.mark.parametrize("query", ["?dry_run=1", "?a=1&a=2"])
def test_rn41_any_query_parameter_answers_422(
    client: TestClient, uow: FakeUnitOfWork, query: str
) -> None:
    # Act
    response = _post(client, "adjustments", ID1, query=query)
    # Assert
    assert _assert_problem(response, 422)["detail"].endswith(": Extra inputs are not permitted")
    _assert_nothing_written(uow)


# ================================================================ 415 and 413


@pytest.mark.parametrize("content_type", ["text/plain", "application/problem+json"])
def test_rn41_content_type_other_than_json_answers_415(
    client: TestClient, uow: FakeUnitOfWork, content_type: str
) -> None:
    # Act
    response = _post(client, "adjustments", ID1, content_type=content_type)
    # Assert
    assert _assert_problem(response, 415)["detail"] == "Content-Type must be application/json"
    _assert_nothing_written(uow)


def _padded(size: int) -> bytes:
    """A valid body padded with trailing spaces (insignificant in JSON) to `size` bytes."""
    raw = json.dumps(BODY).encode()
    return raw + b" " * (size - len(raw))


def test_rn41_json_body_of_exactly_64_kib_is_accepted(client: TestClient) -> None:
    # Act
    response = _post(client, "adjustments", ID1, raw=_padded(MAX_JSON_BODY_BYTES))
    # Assert
    assert response.status_code == 201


def test_rn41_json_body_one_byte_above_64_kib_answers_413(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act
    response = _post(client, "adjustments", ID1, raw=_padded(MAX_JSON_BODY_BYTES + 1))
    # Assert
    _assert_problem(response, 413)
    _assert_nothing_written(uow)


# ================================================================ order of the checks


@pytest.mark.parametrize(
    ("request_parts", "status", "detail_part"),
    [
        pytest.param(
            {"content_type": "text/plain", "raw": _padded(MAX_JSON_BODY_BYTES + 1)},
            415,
            "Content-Type",
            id="415-before-413",
        ),
        pytest.param(
            {"raw": _padded(MAX_JSON_BODY_BYTES + 1), "query": "?x=1", "result_id": SENSITIVE},
            413,
            "maximum size",
            id="413-before-query",
        ),
        pytest.param(
            {"query": "?x=1", "result_id": SENSITIVE, "key": "a b", "raw": "{"},
            422,
            "query.x",
            id="query-before-result-id",
        ),
        pytest.param(
            {"result_id": SENSITIVE, "key": "a b", "raw": "{"},
            422,
            "path.result_id",
            id="result-id-before-key",
        ),
        pytest.param(
            {"key": "a b", "raw": "{"}, 422, "header.Idempotency-Key", id="key-before-body"
        ),
        pytest.param(
            {"body": {"reason": REASON, "author": "sistema", "x": 1}},
            422,
            "body.x",
            id="body-before-domain",
        ),
        pytest.param(
            {"result_id": UNKNOWN, "body": {"reason": REASON, "author": "sistema"}},
            422,
            "manual action is invalid",
            id="domain-before-lookup",
        ),
    ],
)
def test_rn22_rn41_order_of_the_checks(
    client: TestClient,
    uow: FakeUnitOfWork,
    request_parts: dict[str, Any],
    status: int,
    detail_part: str,
) -> None:
    # Arrange
    parts = dict(request_parts)
    result_id = parts.pop("result_id", ID1)
    # Act
    response = _post(client, "adjustments", result_id, **parts)
    # Assert: only the first failing check is reported
    problem = _assert_problem(response, status)
    assert detail_part in problem["detail"]
    _assert_nothing_written(uow)


# ================================================================ Idempotency-Key


def test_rn22_action_replay_answers_the_same_201_bytes_and_stores_one_result(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    first = _post(client, "adjustments", ID1, key=KEY)
    # Act
    second = _post(client, "adjustments", ID1, key=KEY)
    # Assert: no 409 of a stale result, the stored response is replayed
    assert (first.status_code, second.status_code) == (201, 201)
    assert second.content == first.content
    assert second.headers["content-type"] == "application/json"
    assert second.headers["x-correlation-id"] != first.headers["x-correlation-id"]
    assert len(_results(uow)) == 4
    assert len(_events(uow)) == 1


@pytest.mark.parametrize(
    ("action", "result_id", "body"),
    [
        pytest.param("adjustments", ID1, BODY, id="adjustment"),
        pytest.param("resolutions", ID2, {**BODY, "new_status": "CONCILIADO"}, id="resolution"),
        pytest.param("reversals", ID3, BODY, id="reversal"),
    ],
)
def test_rn22_key_scope_is_the_method_and_the_concrete_path(
    client: TestClient, uow: FakeUnitOfWork, action: str, result_id: str, body: dict[str, Any]
) -> None:
    # Act
    response = _post(client, action, result_id, body, key=KEY)
    # Assert
    assert response.status_code == 201
    stored = _stored_key(uow, f"POST /reconciliation-results/{result_id}/{action}")
    assert stored is not None
    assert stored.response is not None
    assert (stored.response.status_code, stored.response.body) == (201, response.content)


def test_rn22_action_with_a_key_answers_the_same_bytes_as_without_one(
    app: FastAPI, uow: FakeUnitOfWork
) -> None:
    # Arrange: two apps on equal seeds and fresh id generators
    other_uow = FakeUnitOfWork()
    with other_uow:
        for result in SEED:
            other_uow.reconciliation_results.add(result)
        other_uow.commit()
    other_app = create_app(sessionmaker())
    other_app.dependency_overrides[get_unit_of_work] = lambda: other_uow
    other_app.dependency_overrides[get_clock] = lambda: FakeClock(NOW)
    other_ids = SequentialIdGenerator(100)
    other_app.dependency_overrides[get_id_generator] = lambda: other_ids
    # Act
    with TestClient(app) as client, TestClient(other_app) as other_client:
        without_key = _post(client, "adjustments", ID1)
        with_key = _post(other_client, "adjustments", ID1, key=KEY)
    # Assert
    assert with_key.status_code == without_key.status_code == 201
    assert with_key.content == without_key.content
    assert with_key.headers["content-type"] == without_key.headers["content-type"]


@pytest.mark.parametrize(
    "spelling",
    [
        pytest.param(ID1.upper(), id="uppercase"),
        pytest.param(ID1.replace("-", ""), id="without-hyphens"),
        pytest.param("{" + ID1 + "}", id="braces"),
        pytest.param("urn:uuid:" + ID1, id="urn"),
    ],
)
def test_rn22_scope_uses_the_canonical_uuid_so_other_spellings_replay(
    client: TestClient, uow: FakeUnitOfWork, spelling: str
) -> None:
    # Arrange
    first = _post(client, "adjustments", ID1, key=KEY)
    # Act
    second = _post(client, "adjustments", spelling, key=KEY)
    # Assert: the same entry (canonical lowercase UUID with hyphens), so the 201 is replayed
    assert second.status_code == 201
    assert second.content == first.content
    assert _keys(uow) == [f"POST /reconciliation-results/{ID1}/adjustments"]
    assert len(_events(uow)) == 1


def test_rn22_percent_encoded_path_is_the_same_scope(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    first = _post(client, "adjustments", ID1, key=KEY)
    encoded = "".join(f"%{ord(char):02X}" for char in ID1)
    # Act
    second = client.post(
        f"/reconciliation-results/{encoded}/adjustments",
        content=json.dumps(BODY),
        headers={"Content-Type": "application/json", "Idempotency-Key": KEY},
    )
    # Assert
    assert (second.status_code, second.content) == (201, first.content)
    assert _keys(uow) == [f"POST /reconciliation-results/{ID1}/adjustments"]


def test_rn22_same_key_on_another_result_id_is_another_entry_and_runs_the_action(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: result 1 adjusted with the key (new result 100)
    first = _post(client, "adjustments", ID1, key=KEY)
    # Act: the same key and body on result 3 (a CONCILIADO), another path
    second = _post(client, "reversals", ID3, key=KEY)
    third = _post(client, "adjustments", ID100, key=KEY)
    # Assert: each is executed; the third answers by its own result (100 is CONCILIADO)
    assert (first.status_code, second.status_code) == (201, 201)
    assert _assert_problem(third, 409)["detail"] == TRANSITION_DETAIL
    assert _keys(uow) == [
        f"POST /reconciliation-results/{ID1}/adjustments",
        f"POST /reconciliation-results/{ID3}/reversals",
    ]
    assert [event.event_type for event in _events(uow)] == [
        AuditEventType.AJUSTE,
        AuditEventType.ESTORNO,
    ]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"reason": "outro motivo", "author": AUTHOR}, id="other-value"),
        pytest.param({"author": AUTHOR, "reason": REASON}, id="key-order"),
    ],
)
def test_rn22_same_key_with_another_body_answers_409_and_writes_nothing(
    client: TestClient, uow: FakeUnitOfWork, body: dict[str, Any]
) -> None:
    # Arrange
    first = _post(client, "adjustments", ID1, key=KEY)
    stored = (_results(uow), _events(uow))
    # Act
    response = _post(client, "adjustments", ID1, body, key=KEY)
    # Assert
    assert _assert_problem(response, 409)["detail"] == REUSED_DETAIL
    assert KEY not in response.text
    assert (_results(uow), _events(uow)) == stored
    assert _post(client, "adjustments", ID1, key=KEY).content == first.content


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("", id="empty"),
        pytest.param("k" * 129, id="129-characters"),
        pytest.param("PRIVATE KEY", id="inner-space"),
    ],
)
def test_rn22_key_outside_the_format_answers_422_without_echo(
    client: TestClient, uow: FakeUnitOfWork, key: str
) -> None:
    # Act
    response = _post(client, "adjustments", ID1, key=key)
    # Assert
    assert _assert_problem(response, 422)["detail"] == INVALID_KEY_DETAIL
    assert "PRIVATE" not in response.text
    _assert_nothing_written(uow)
    assert _keys(uow) == []


def test_rn22_repeated_key_header_answers_422(client: TestClient, uow: FakeUnitOfWork) -> None:
    # Act
    response = client.post(
        f"/reconciliation-results/{ID1}/adjustments",
        content=json.dumps(BODY),
        headers=[
            ("Content-Type", "application/json"),
            ("Idempotency-Key", KEY),
            ("Idempotency-Key", KEY),
        ],
    )
    # Assert
    problem = _assert_problem(response, 422)
    assert (
        problem["detail"] == "invalid request: header.Idempotency-Key: header must not be repeated"
    )
    _assert_nothing_written(uow)


def _unknown_id(client: TestClient) -> Any:
    return _post(client, "adjustments", UNKNOWN, key=KEY)


def _forbidden_transition(client: TestClient) -> Any:
    return _post(client, "reversals", ID1, key=KEY)


def _domain_422(client: TestClient) -> Any:
    return _post(client, "adjustments", ID1, {"reason": REASON, "author": "sistema"}, key=KEY)


def _body_422(client: TestClient) -> Any:
    return _post(client, "adjustments", ID1, {"reason": REASON}, key=KEY)


@pytest.mark.parametrize(
    ("rejected", "status"),
    [
        pytest.param(_unknown_id, 404, id="404"),
        pytest.param(_forbidden_transition, 409, id="409-transition"),
        pytest.param(_domain_422, 422, id="422-domain"),
        pytest.param(_body_422, 422, id="422-body"),
    ],
)
def test_rn22_business_and_validation_errors_are_not_stored(
    client: TestClient, uow: FakeUnitOfWork, rejected: Any, status: int
) -> None:
    # Act
    response = rejected(client)
    # Assert: no entry for the key; nothing written
    assert response.status_code == status
    assert _keys(uow) == []
    _assert_nothing_written(uow)


def test_rn22_after_an_error_the_same_key_reevaluates_the_request(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: the reversal of the DIVERGENTE result 1 is refused (409 of the transition)
    refused = _forbidden_transition(client)
    _post(client, "adjustments", ID1)  # result 1 is adjusted (new result 100), without a key
    # Act: the same key and the same request again
    again = _forbidden_transition(client)
    # Assert: the first 409 was not stored; the request is evaluated again (now stale)
    assert _assert_problem(refused, 409)["detail"] == TRANSITION_DETAIL
    assert _assert_problem(again, 409)["detail"] == STALE_DETAIL
    assert _keys(uow) == []


@pytest.mark.parametrize(
    ("action", "result_id", "body"),
    [
        pytest.param("adjustments", ID1, BODY, id="adjustment"),
        pytest.param("resolutions", ID2, {**BODY, "new_status": "CONCILIADO"}, id="resolution"),
        pytest.param("reversals", ID3, BODY, id="reversal"),
    ],
)
def test_rn22_rn31_rn33_event_with_a_key_carries_the_correlation_id_of_the_first_request(
    client: TestClient, uow: FakeUnitOfWork, action: str, result_id: str, body: dict[str, Any]
) -> None:
    # Arrange
    url = f"/reconciliation-results/{result_id}/{action}"
    first = client.post(
        url,
        json=body,
        headers={
            "Idempotency-Key": KEY,
            "X-Correlation-ID": "11111111-1111-4111-8111-111111111111",
        },
    )
    # Act: the same request and key, with another client X-Correlation-ID
    replay = client.post(
        url,
        json=body,
        headers={
            "Idempotency-Key": KEY,
            "X-Correlation-ID": "22222222-2222-4222-8222-222222222222",
        },
    )
    # Assert: one event, with the correlation id the API gave the first request (RN-31)
    assert (first.status_code, replay.status_code) == (201, 201)
    assert replay.content == first.content
    (event,) = _events(uow)
    assert str(event.correlation_id) == first.headers["x-correlation-id"]
    assert str(event.correlation_id) != replay.headers["x-correlation-id"]
    assert len(_results(uow)) == 4


@pytest.mark.parametrize(
    "invalid_body",
    [
        pytest.param({"reason": "valor confirmado com a adquirente"}, id="422-body"),
        pytest.param(
            {"reason": "valor confirmado com a adquirente", "author": "sistema"}, id="422-domain"
        ),
    ],
)
def test_rn22_after_a_422_the_same_key_with_the_corrected_body_answers_201(
    client: TestClient, uow: FakeUnitOfWork, invalid_body: dict[str, Any]
) -> None:
    # Arrange: the first request with the key is refused (nothing claimed nor stored)
    refused = _post(client, "adjustments", ID1, invalid_body, key=KEY)
    # Act: the same key and route, with the corrected body
    corrected = _post(
        client,
        "adjustments",
        ID1,
        {"reason": "valor confirmado com a adquirente", "author": "ana.souza"},
        key=KEY,
    )
    # Assert: executed (201), not a 409 of a different request; one event, the key stored once
    assert refused.status_code == 422
    assert corrected.status_code == 201
    assert corrected.json() == _response(ID100, "TX-1", "CONCILIADO", [], ID1)
    assert [event.event_type for event in _events(uow)] == [AuditEventType.AJUSTE]
    assert _keys(uow) == [f"POST /reconciliation-results/{ID1}/adjustments"]
    stored = _stored_key(uow, f"POST /reconciliation-results/{ID1}/adjustments")
    assert stored is not None
    assert stored.response is not None
    assert (stored.response.status_code, stored.response.body) == (201, corrected.content)


def test_rn22_stale_409_is_not_stored(client: TestClient, uow: FakeUnitOfWork) -> None:
    # Arrange: result 1 adjusted without a key
    _post(client, "adjustments", ID1)
    # Act
    response = _post(client, "adjustments", ID1, key=KEY)
    # Assert
    assert _assert_problem(response, 409)["detail"] == STALE_DETAIL
    assert _keys(uow) == []


UNREADABLE_DETAIL = "a stored record could not be read as a valid record; nothing was changed"


def _unreadable_find_by_id(*_args: object) -> NoReturn:
    raise UnreadableStoredRecordError("reconciliation_result", _id(1))


@pytest.mark.parametrize(
    ("action", "result_id", "body"),
    [
        pytest.param("adjustments", ID1, BODY, id="adjustment"),
        pytest.param("resolutions", ID2, {**BODY, "new_status": "CONCILIADO"}, id="resolution"),
        pytest.param("reversals", ID3, BODY, id="reversal"),
    ],
)
def test_rn22_rn42_unreadable_result_answers_its_own_500_and_leaves_the_key_free(
    client: TestClient,
    uow: FakeUnitOfWork,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    result_id: str,
    body: dict[str, Any],
) -> None:
    # Arrange: the stored row of the result cannot be read (ADR-0019)
    monkeypatch.setattr(
        InMemoryReconciliationResultRepository, "find_by_id", _unreadable_find_by_id
    )
    # Act
    failed = _post(client, action, result_id, body, key=KEY)
    monkeypatch.undo()  # the row is readable again
    retried = _post(client, action, result_id, body, key=KEY)
    # Assert: the fixed 500 of its own, nothing of the row, nothing written by it
    assert _assert_problem(failed, 500)["detail"] == UNREADABLE_DETAIL
    assert ID1 not in failed.text
    # Assert: the 500 was not stored (RN-22): the same key runs the action now
    assert retried.status_code == 201
    assert retried.json()["result_id"] == ID100
    assert len(_results(uow)) == len(SEED) + 1
    stored = _stored_key(uow, f"POST /reconciliation-results/{result_id}/{action}")
    assert stored is not None
    assert stored.response is not None
    assert (stored.response.status_code, stored.response.body) == (201, retried.content)


def test_rn22_the_key_is_never_logged(client: TestClient) -> None:
    # Act
    with structlog.testing.capture_logs() as logs:
        statuses = [
            _post(client, "adjustments", ID1, key=KEY).status_code,
            _post(client, "adjustments", ID1, key=KEY).status_code,
            _post(
                client, "adjustments", ID1, {"reason": "x", "author": AUTHOR}, key=KEY
            ).status_code,
        ]
    # Assert
    assert statuses == [201, 201, 409]
    assert KEY not in repr(logs)


_CONTRACT_JSON = json.dumps(
    {
        "source": "ACQUIRER_A",
        "currency": "BRL",
        "fee_rate": "0.0199",
        "fixed_fee": "0.50",
        "settlement_days": 2,
        "date_tolerance_days": 1,
        "valid_from": "2026-01-01",
        "valid_until": None,
    }
).encode()
_LEDGER_CSV = b"transaction_id,transaction_date,gross_amount,currency\nTX-1,2026-03-10,100.00,BRL\n"


@pytest.mark.parametrize(
    ("url", "content", "content_type", "scope"),
    [
        pytest.param(
            "/batches?source=ACQUIRER_A&batch_type=ledger_entries",
            _LEDGER_CSV,
            "text/csv",
            "POST /batches",
            id="batches",
        ),
        pytest.param(
            "/contracts", _CONTRACT_JSON, "application/json", "POST /contracts", id="contracts"
        ),
    ],
)
@pytest.mark.parametrize("root_path", ["", "/api"])
def test_rn22_scope_of_the_routes_without_path_parameters_is_unchanged(
    app: FastAPI,
    uow: FakeUnitOfWork,
    url: str,
    content: bytes,
    content_type: str,
    scope: str,
    root_path: str,
) -> None:
    # Act: also behind a root path (a proxy prefix is not part of the scope)
    with TestClient(app, root_path=root_path) as client:
        response = client.post(
            url, content=content, headers={"Content-Type": content_type, "Idempotency-Key": KEY}
        )
    # Assert: the same value as before 7c2, so keys already stored keep working
    assert response.status_code == 201
    assert _keys(uow) == [scope]


# ================================================================ GET /reconciliation-results/{id}


def test_rn30_get_by_id_answers_the_current_result(client: TestClient) -> None:
    # Act
    response = client.get(f"/reconciliation-results/{ID1}")
    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == _response(ID1, "TX-1", "DIVERGENTE", ["VALOR", "PRAZO"], None)


def test_rn30_get_by_id_answers_a_result_that_is_no_longer_current_without_is_current(
    client: TestClient,
) -> None:
    # Arrange: result 1 adjusted into result 100
    _post(client, "adjustments", ID1)
    # Act
    original = client.get(f"/reconciliation-results/{ID1}")
    new = client.get(f"/reconciliation-results/{ID100}")
    # Assert: the original is preserved and consultable; same schema as the listing
    assert original.status_code == new.status_code == 200
    assert original.json() == _response(ID1, "TX-1", "DIVERGENTE", ["VALOR", "PRAZO"], None)
    assert new.json() == _response(ID100, "TX-1", "CONCILIADO", [], ID1)
    assert "is_current" not in original.json()


def test_rn30_get_by_unknown_id_answers_404_without_echo(client: TestClient) -> None:
    # Act
    response = client.get(f"/reconciliation-results/{UNKNOWN}")
    # Assert
    assert _assert_problem(response, 404)["detail"] == NOT_FOUND_DETAIL
    assert UNKNOWN not in response.text


def test_rn41_get_by_id_that_is_not_a_uuid_answers_422_without_echo(client: TestClient) -> None:
    # Act
    response = client.get(f"/reconciliation-results/{SENSITIVE}")
    # Assert
    assert _assert_problem(response, 422)["detail"] == INVALID_UUID_DETAIL


@pytest.mark.parametrize("query", ["status=PENDENTE", "a=1&a=2"])
def test_rn41_get_by_id_with_a_query_parameter_answers_422_before_the_id(
    client: TestClient, query: str
) -> None:
    # Act: the id is invalid too; the query is reported first
    response = client.get(f"/reconciliation-results/{SENSITIVE}?{query}")
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"].endswith(": Extra inputs are not permitted")
    assert "result_id" not in problem["detail"]


@pytest.mark.parametrize("key", [KEY, "", "a b"])
def test_rn22_get_by_id_ignores_the_idempotency_key(
    client: TestClient, uow: FakeUnitOfWork, key: str
) -> None:
    # Act
    response = client.get(f"/reconciliation-results/{ID1}", headers={"Idempotency-Key": key})
    # Assert
    assert response.status_code == 200
    assert _keys(uow) == []


# ================================================================ OpenAPI


def _resolve_refs(spec: dict[str, Any], node: object) -> list[str]:
    """Every ``$ref`` under `node` that does not point to an existing component."""
    if isinstance(node, dict):
        broken = []
        ref = node.get("$ref")
        if isinstance(ref, str):
            name = ref.removeprefix("#/components/schemas/")
            if ref == name or name not in spec["components"]["schemas"]:
                broken.append(ref)
        return broken + [b for value in node.values() for b in _resolve_refs(spec, value)]
    if isinstance(node, list):
        return [b for value in node for b in _resolve_refs(spec, value)]
    return []


@pytest.mark.parametrize(
    ("action", "fields"),
    [
        pytest.param("adjustments", ["reason", "author"], id="adjustment"),
        pytest.param("resolutions", ["new_status", "reason", "author"], id="resolution"),
        pytest.param("reversals", ["reason", "author"], id="reversal"),
    ],
)
def test_rn22_rn41_openapi_documents_each_action(
    client: TestClient, action: str, fields: list[str]
) -> None:
    # Act
    spec = client.get("/openapi.json").json()
    # Assert
    post = spec["paths"][f"/reconciliation-results/{{result_id}}/{action}"]["post"]
    schema = post["requestBody"]["content"]["application/json"]["schema"]
    assert post["requestBody"]["required"] is True
    assert schema["required"] == fields
    assert schema["additionalProperties"] is False
    assert "$defs" not in schema
    assert _resolve_refs(spec, post) == []
    assert {"201", "404", "409", "413", "415", "422"} <= set(post["responses"])
    assert "location" not in json.dumps(post["responses"]["201"]).lower()
    (header,) = [p for p in post["parameters"] if p["in"] == "header"]
    assert (header["name"], header["required"]) == ("Idempotency-Key", False)
    (path_param,) = [p for p in post["parameters"] if p["in"] == "path"]
    assert path_param["schema"]["format"] == "uuid"


def test_rn30_openapi_documents_only_conciliado_and_divergente_as_new_status(
    client: TestClient,
) -> None:
    # Act
    spec = client.get("/openapi.json").json()
    # Assert
    post = spec["paths"]["/reconciliation-results/{result_id}/resolutions"]["post"]
    schema = post["requestBody"]["content"]["application/json"]["schema"]
    assert schema["properties"]["new_status"]["enum"] == ["CONCILIADO", "DIVERGENTE"]


def test_rn30_openapi_documents_get_by_id(client: TestClient) -> None:
    # Act
    spec = client.get("/openapi.json").json()
    # Assert
    get = spec["paths"]["/reconciliation-results/{result_id}"]["get"]
    assert {"200", "404", "422"} <= set(get["responses"])
    assert all(p["in"] != "header" for p in get["parameters"])
