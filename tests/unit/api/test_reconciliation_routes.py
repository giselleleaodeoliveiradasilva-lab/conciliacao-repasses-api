"""Route tests of ``POST /reconciliations`` and ``GET /reconciliation-results`` with fakes.

Rules: RN-16 (key order), RN-23 (a rerun without new data writes nothing; no
``Idempotency-Key`` on this route, ADR-0016), RN-30 (finalized results are kept; only the
current result of each key is listed), RN-31 (the events carry the request correlation id),
RN-40 (``reference_date`` is a strict ``YYYY-MM-DD`` date), RN-41 (strict JSON body of at most
64 KiB, no repeated keys, ``application/json``, no query parameters; order
415 -> 413 -> 422; dates between 1900-01-01 and 2999-12-31) and RN-42 (errors as RFC 9457
Problem Details; the 409 of `StaleReconciliationResultError` has a fixed text, without
echoing anything). RN-13/RN-17: a stored key whose expected date leaves the supported date
range is ``PENDENTE`` alone, and the run goes on (ADR-0019).

The app is the real one from `create_app`; the unit of work, the clock and the identifier
generator are replaced by fakes (no real clock).

Data of the builders: fee 1.99% + 0.50, D+2, tolerance of 1 day. The entry TX-1 of
2026-03-10 (gross 100.00) expects net 97.51 (100.00 - 1.99 - 0.50) on 2026-03-12 and its
settlement pays exactly that: ``CONCILIADO``. The entry TX-2 has no settlement: ``PENDENTE``
up to 2026-03-13 (2026-03-12 + 1 day), ``DIVERGENTE`` with ``ORFAO_INTERNO`` from 2026-03-14.
Identifiers are sequential UUID4: in the first run, result TX-1 = 1, its event = 2,
result TX-2 = 3 (``PENDENTE``, no event).
"""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import get_clock, get_id_generator, get_unit_of_work
from conciliacao.domain.audit import AuditEvent
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import StaleReconciliationResultError
from conciliacao.domain.stored_result import StoredReconciliationResult
from conciliacao.infrastructure.system import SystemClock, Uuid4Generator
from tests.builders import make_contract, make_ledger_entry, make_settlement
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator
from tests.fakes.repositories import InMemoryReconciliationResultRepository
from tests.fakes.unit_of_work import FakeUnitOfWork

SENSITIVE = "PRIVATE-DATA-7Q"  # a value sent that must never appear in responses or logs
PROBLEM_KEYS = {"type", "title", "status", "detail", "instance"}
NOW = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
LAST_DAY = "2026-03-13"  # TX-2 still PENDENTE
DAY_AFTER = "2026-03-14"  # TX-2 DIVERGENTE (ORFAO_INTERNO)
ID1 = "00000000-0000-4000-8000-000000000001"
ID3 = "00000000-0000-4000-8000-000000000003"
ID4 = "00000000-0000-4000-8000-000000000004"
JSON_LIMIT = 65_536  # 64 KiB


def _key(transaction_id: str, status: str, outcome: str) -> dict[str, str]:
    return {
        "source": "ACQUIRER_A",
        "transaction_id": transaction_id,
        "status": status,
        "outcome": outcome,
    }


@pytest.fixture
def uow() -> FakeUnitOfWork:
    return FakeUnitOfWork()


def _app(uow: FakeUnitOfWork) -> FastAPI:
    # The session factory is never used: the unit of work is overridden by the fake.
    application = create_app(sessionmaker())
    application.dependency_overrides[get_unit_of_work] = lambda: uow
    clock = FakeClock(NOW)
    ids = SequentialIdGenerator()
    application.dependency_overrides[get_clock] = lambda: clock
    application.dependency_overrides[get_id_generator] = lambda: ids
    return application


@pytest.fixture
def client(uow: FakeUnitOfWork) -> Iterator[TestClient]:
    with TestClient(_app(uow)) as test_client:
        yield test_client


def _seed(uow: FakeUnitOfWork, *records: LedgerEntry | Settlement) -> None:
    with uow:
        uow.contracts.add(make_contract())
        for record in records:
            if isinstance(record, LedgerEntry):
                uow.ledger_entries.add(record)
            else:
                uow.settlements.add(record)
        uow.commit()


def _seed_default(uow: FakeUnitOfWork) -> None:
    _seed(
        uow,
        make_ledger_entry(),
        make_settlement(),
        make_ledger_entry(transaction_id="TX-2"),
    )


def _run(client: TestClient, reference_date: object = LAST_DAY, **kwargs: Any) -> Any:
    return client.post("/reconciliations", json={"reference_date": reference_date}, **kwargs)


def _raw_run(client: TestClient, raw: bytes | str, content_type: str = "application/json") -> Any:
    return client.post("/reconciliations", content=raw, headers={"Content-Type": content_type})


def _results(uow: FakeUnitOfWork) -> tuple[StoredReconciliationResult, ...]:
    with uow:
        return uow.reconciliation_results.list_all()


def _events(uow: FakeUnitOfWork) -> tuple[AuditEvent, ...]:
    with uow:
        return uow.audit_events.list_all()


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


# ================================================================ POST: 200


def test_rn16_rn23_run_answers_200_with_the_outcome_of_every_key_in_key_order(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _seed_default(uow)
    # Act
    response = _run(client)
    # Assert: one item per key, without aggregated summary; status values in Portuguese
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == [
        _key("TX-1", "CONCILIADO", "CREATED"),
        _key("TX-2", "PENDENTE", "CREATED"),
    ]
    assert list(response.json()[0]) == ["source", "transaction_id", "status", "outcome"]
    assert "location" not in response.headers


def test_rn16_keys_are_answered_in_key_order_not_insertion_order(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: inserted TX-2 then TX-10; string order puts "TX-10" first
    _seed(uow, make_ledger_entry(transaction_id="TX-2"), make_ledger_entry(transaction_id="TX-10"))
    # Act
    response = _run(client)
    # Assert
    assert [item["transaction_id"] for item in response.json()] == ["TX-10", "TX-2"]


def test_rn23_rn30_second_run_answers_transitioned_and_unchanged(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _seed_default(uow)
    _run(client)
    # Act: the window of TX-2 has expired
    response = _run(client, DAY_AFTER)
    # Assert
    assert response.status_code == 200
    assert response.json() == [
        _key("TX-1", "CONCILIADO", "UNCHANGED"),
        _key("TX-2", "DIVERGENTE", "TRANSITIONED"),
    ]


def test_rn23_rerun_without_new_data_answers_unchanged_and_writes_nothing(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _seed_default(uow)
    _run(client)
    stored = (_results(uow), _events(uow))
    # Act
    response = _run(client)
    # Assert
    assert response.json() == [
        _key("TX-1", "CONCILIADO", "UNCHANGED"),
        _key("TX-2", "PENDENTE", "UNCHANGED"),
    ]
    assert (_results(uow), _events(uow)) == stored


def test_rn30_finalized_key_the_engine_now_classifies_otherwise_is_flagged(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: TX-1 CONCILIADO, then a second settlement of TX-1 arrives (engine: DUPLICADO)
    _seed(uow, make_ledger_entry(), make_settlement())
    _run(client)
    with uow:
        uow.settlements.add(make_settlement(settlement_id="ST-2"))
        uow.commit()
    # Act
    response = _run(client)
    # Assert: the stored status is kept (RN-30), the outcome flags the difference
    assert response.json() == [_key("TX-1", "CONCILIADO", "FINALIZED_DIFFERS_FROM_ENGINE")]


def test_rn16_run_without_any_record_answers_an_empty_list(client: TestClient) -> None:
    # Act
    response = _run(client)
    # Assert
    assert response.status_code == 200
    assert response.json() == []


def test_rn31_events_carry_the_correlation_id_of_the_request(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _seed_default(uow)
    # Act
    response = _run(client)
    # Assert: the id sent in X-Correlation-ID is the one stored in the event
    (event,) = _events(uow)
    assert event.correlation_id == UUID(response.headers["x-correlation-id"])
    assert event.occurred_at == NOW  # from the injected clock


def test_rn31_client_correlation_id_is_ignored_in_the_events(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _seed_default(uow)
    sent = "11111111-1111-4111-8111-111111111111"
    # Act
    response = _run(client, headers={"X-Correlation-ID": sent})
    # Assert
    (event,) = _events(uow)
    assert str(event.correlation_id) == response.headers["x-correlation-id"]
    assert str(event.correlation_id) != sent


@pytest.mark.parametrize(
    "content_type", ["application/json; charset=utf-8", "Application/JSON", "application/json ;x=1"]
)
def test_rn41_json_media_type_parameters_are_ignored(client: TestClient, content_type: str) -> None:
    # Act
    response = _raw_run(client, json.dumps({"reference_date": LAST_DAY}), content_type)
    # Assert
    assert response.status_code == 200


@pytest.mark.parametrize("reference_date", ["1900-01-01", "2024-02-29", "2999-12-31"])
def test_rn40_rn41_any_existing_date_of_the_business_range_is_accepted(
    client: TestClient, reference_date: str
) -> None:
    # Act
    response = _run(client, reference_date)
    # Assert
    assert response.status_code == 200


def test_rn31_every_run_response_has_a_new_correlation_id(client: TestClient) -> None:
    # Act
    first = _run(client)
    second = _run(client)
    # Assert
    assert first.headers["x-correlation-id"] != second.headers["x-correlation-id"]


# ================================================================ POST: Idempotency-Key


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("run-2026-03-13", id="valid-format"),
        pytest.param("", id="empty"),
        pytest.param("has space", id="outside-the-format"),
        pytest.param("k" * 129, id="too-long"),
    ],
)
def test_rn22_rn23_idempotency_key_is_ignored_on_reconciliations(
    client: TestClient, uow: FakeUnitOfWork, key: str
) -> None:
    # Arrange
    _seed_default(uow)
    # Act: the header is neither validated nor stored (RN-22 lists only /batches, /contracts)
    first = _run(client, headers={"Idempotency-Key": key})
    second = _run(client, headers={"Idempotency-Key": key})
    # Assert: each request runs; the rerun is answered by RN-23, not by a stored response
    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json() == [
        _key("TX-1", "CONCILIADO", "UNCHANGED"),
        _key("TX-2", "PENDENTE", "UNCHANGED"),
    ]
    with uow:
        assert uow.idempotency_keys.find("POST /reconciliations", key) is None


def test_rn22_repeated_idempotency_key_header_is_ignored_on_reconciliations(
    client: TestClient,
) -> None:
    # Act
    response = client.post(
        "/reconciliations",
        content=json.dumps({"reference_date": LAST_DAY}),
        headers=[
            ("Content-Type", "application/json"),
            ("Idempotency-Key", "a"),
            ("Idempotency-Key", "b"),
        ],
    )
    # Assert
    assert response.status_code == 200


# ================================================================ POST: 422


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        pytest.param({}, "body.reference_date: Field required", id="missing"),
        pytest.param(
            {"reference_date": None},
            "body.reference_date: Input should be a valid string",
            id="null",
        ),
        pytest.param(
            {"reference_date": 20260313},
            "body.reference_date: Input should be a valid string",
            id="number",
        ),
        pytest.param(
            {"reference_date": ["2026-03-13"]},
            "body.reference_date: Input should be a valid string",
            id="list",
        ),
        pytest.param(
            {"reference_date": "20260313"},
            "body.reference_date: date must be in the format YYYY-MM-DD",
            id="basic-format",
        ),
        pytest.param(
            {"reference_date": "2026-03-13T00:00:00"},
            "body.reference_date: date must be in the format YYYY-MM-DD",
            id="datetime",
        ),
        pytest.param(
            {"reference_date": "2026-03-13Z"},
            "body.reference_date: date must be in the format YYYY-MM-DD",
            id="with-zone",
        ),
        pytest.param(
            {"reference_date": " 2026-03-13"},
            "body.reference_date: date must be in the format YYYY-MM-DD",
            id="leading-space",
        ),
        pytest.param(
            {"reference_date": "2026-W11-2"},
            "body.reference_date: date must be in the format YYYY-MM-DD",
            id="iso-week",
        ),
        pytest.param(
            {"reference_date": "13/03/2026"},
            "body.reference_date: date must be in the format YYYY-MM-DD",
            id="brazilian-format",
        ),
        pytest.param(
            {"reference_date": "2026-02-30"},
            "body.reference_date: date does not exist",
            id="nonexistent-day",
        ),
        pytest.param(
            {"reference_date": "2025-02-29"},
            "body.reference_date: date does not exist",
            id="not-a-leap-year",
        ),
        pytest.param(
            {"reference_date": LAST_DAY, "source": "ACQUIRER_A"},
            "body.source: Extra inputs are not permitted",
            id="unknown-field",
        ),
        pytest.param(
            {"reference_date": "1899-12-31"},
            "body.reference_date: date must be between 1900-01-01 and 2999-12-31",
            id="day-before-the-business-range",
        ),
        pytest.param(
            {"reference_date": "3000-01-01"},
            "body.reference_date: date must be between 1900-01-01 and 2999-12-31",
            id="day-after-the-business-range",
        ),
        pytest.param(
            {"reference_date": "9999-12-31"},
            "body.reference_date: date must be between 1900-01-01 and 2999-12-31",
            id="date-max",
        ),
    ],
)
def test_rn40_rn41_invalid_body_answers_422_and_runs_nothing(
    client: TestClient, uow: FakeUnitOfWork, body: dict[str, Any], detail: str
) -> None:
    # Arrange
    _seed_default(uow)
    # Act
    response = client.post("/reconciliations", json=body)
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"] == f"invalid request: {detail}"
    assert (_results(uow), _events(uow)) == ((), ())


def test_rn41_invalid_reference_date_is_never_echoed(client: TestClient) -> None:
    # Act
    response = _run(client, SENSITIVE)
    # Assert
    _assert_problem(response, 422)
    assert SENSITIVE not in response.text


def test_rn41_repeated_key_answers_422_naming_only_the_key(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: the last value would win silently in a plain JSON decoder
    _seed_default(uow)
    raw = f'{{"reference_date": "{LAST_DAY}", "reference_date": "{SENSITIVE}"}}'
    # Act
    response = _raw_run(client, raw)
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"] == "invalid request: body.reference_date: key must not be repeated"
    assert SENSITIVE not in response.text
    assert _results(uow) == ()


def test_rn41_repeated_key_with_equal_values_is_still_rejected(client: TestClient) -> None:
    # Act
    response = _raw_run(
        client, f'{{"reference_date": "{LAST_DAY}", "reference_date": "{LAST_DAY}"}}'
    )
    # Assert
    _assert_problem(response, 422)


@pytest.mark.parametrize("raw", ["[]", '"2026-03-13"', "1", "null", "true"])
def test_rn41_body_that_is_not_a_json_object_answers_422(client: TestClient, raw: str) -> None:
    # Act
    response = _raw_run(client, raw)
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"] == "invalid request: body: must be a JSON object"
    assert "ReconciliationIn" not in response.text


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(b"", id="empty"),
        pytest.param(f'{{"reference_date": "{SENSITIVE}"'.encode(), id="truncated"),
        pytest.param(b'{"reference_date": "\xff"}', id="not-utf8"),
    ],
)
def test_rn41_json_the_decoder_refuses_answers_422_without_echo(
    client: TestClient, raw: bytes
) -> None:
    # Act
    response = _raw_run(client, raw)
    # Assert
    problem = _assert_problem(response, 422)
    assert "JSON decode error" in problem["detail"]
    assert SENSITIVE not in response.text


@pytest.mark.parametrize(
    ("query", "detail"),
    [
        ("reference_date=2026-03-13", "query.reference_date: Extra inputs are not permitted"),
        ("a=1&a=2", "query.a: Extra inputs are not permitted"),
    ],
)
def test_rn41_any_query_parameter_answers_422_and_runs_nothing(
    client: TestClient, uow: FakeUnitOfWork, query: str, detail: str
) -> None:
    # Arrange
    _seed_default(uow)
    # Act
    response = client.post(f"/reconciliations?{query}", json={"reference_date": LAST_DAY})
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"] == f"invalid request: {detail}"
    assert _results(uow) == ()


# ================================================================ POST: 415 and 413


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Content-Type": "text/plain"}, id="text-plain"),
        pytest.param({"Content-Type": "application/problem+json"}, id="other-json"),
        pytest.param({}, id="missing"),
    ],
)
def test_rn41_content_type_other_than_json_answers_415(
    client: TestClient, uow: FakeUnitOfWork, headers: dict[str, str]
) -> None:
    # Arrange
    _seed_default(uow)
    # Act: the body itself is valid
    response = client.post(
        "/reconciliations", content=json.dumps({"reference_date": LAST_DAY}), headers=headers
    )
    # Assert
    problem = _assert_problem(response, 415)
    assert problem["detail"] == "Content-Type must be application/json"
    assert _results(uow) == ()


def _padded(size: int) -> bytes:
    """A valid body padded with trailing spaces (insignificant in JSON) to `size` bytes."""
    raw = json.dumps({"reference_date": LAST_DAY}).encode()
    return raw + b" " * (size - len(raw))


def test_rn41_json_body_of_exactly_64_kib_is_accepted(client: TestClient) -> None:
    # Arrange
    raw = _padded(JSON_LIMIT)
    # Act
    response = _raw_run(client, raw)
    # Assert
    assert len(raw) == JSON_LIMIT
    assert response.status_code == 200


def test_rn41_json_body_one_byte_above_64_kib_answers_413_and_runs_nothing(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange
    _seed_default(uow)
    # Act
    response = _raw_run(client, _padded(JSON_LIMIT + 1))
    # Assert
    problem = _assert_problem(response, 413)
    assert problem["detail"] == "request body exceeds the maximum size of 65536 bytes"
    assert _results(uow) == ()


def test_rn41_wrong_media_type_answers_415_before_413(client: TestClient) -> None:
    # Act
    response = _raw_run(client, _padded(JSON_LIMIT + 1), "text/plain")
    # Assert
    _assert_problem(response, 415)


def test_rn41_body_above_64_kib_answers_413_before_a_query_parameter(client: TestClient) -> None:
    # Act
    response = client.post(
        "/reconciliations",
        params={"x": "1"},
        content=_padded(JSON_LIMIT + 1),
        headers={"Content-Type": "application/json"},
    )
    # Assert
    _assert_problem(response, 413)


def test_rn41_query_parameter_answers_422_before_an_invalid_body(client: TestClient) -> None:
    # Act
    response = client.post("/reconciliations?x=1", json={"reference_date": "invalid"})
    # Assert: only the query is reported
    problem = _assert_problem(response, 422)
    assert problem["detail"] == "invalid request: query.x: Extra inputs are not permitted"


# ================================================================ POST: 409


class _RacingResults(InMemoryReconciliationResultRepository):
    """Behaves as if another transaction stored a result of the key after the read."""

    def add(self, result: StoredReconciliationResult) -> None:
        raise StaleReconciliationResultError(f"result of {SENSITIVE!r} is stale")


class _RacingUnitOfWork(FakeUnitOfWork):
    def _new_reconciliation_result_repository(
        self, records: list[StoredReconciliationResult]
    ) -> InMemoryReconciliationResultRepository:
        return _RacingResults(records)


def test_rn30_rn42_stale_result_answers_409_with_a_fixed_text_and_stores_nothing() -> None:
    # Arrange
    uow = _RacingUnitOfWork()
    _seed(uow, make_ledger_entry(source=SENSITIVE, transaction_id=SENSITIVE))
    with uow:
        uow.contracts.add(make_contract(source=SENSITIVE))
        uow.commit()
    # Act
    with TestClient(_app(uow)) as client:
        response = _run(client)
    # Assert: nothing of the message (which quotes the key) is echoed
    problem = _assert_problem(response, 409)
    assert problem["detail"] == (
        "the reconciliation result is not the current result of its key, or it changed "
        "meanwhile; nothing was stored"
    )
    assert SENSITIVE not in response.text
    assert (_results(uow), _events(uow)) == ((), ())


# ================================================================ POST: date out of range


def test_rn41_csv_entry_outside_the_business_date_range_is_rejected_at_import(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Act: 9999-12-30 + D+2 would leave the supported date range in the engine (ADR-0019)
    imported = client.post(
        "/batches",
        params={"source": "ACQUIRER_A", "batch_type": "ledger_entries"},
        content=(
            "transaction_id,transaction_date,gross_amount,currency\n"
            f"{SENSITIVE},9999-12-30,100.00,BRL\n"
        ).encode(),
        headers={"Content-Type": "text/csv"},
    )
    # Assert
    assert imported.status_code == 422
    assert imported.json()["errors"] == [
        {
            "line": 2,
            "field": "transaction_date",
            "message": "date must be between 1900-01-01 and 2999-12-31",
        }
    ]
    with uow:
        assert uow.ledger_entries.list_all() == ()


def test_rn13_rn17_stored_entry_whose_expected_date_is_out_of_range_is_pendente_alone(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: an ordinary D+2 contract and data that are reconciled, plus ONE entry of
    # 9999-12-30 stored before the RN-41 ceilings; 9999-12-30 + 2 days is beyond 9999-12-31
    _seed(
        uow,
        make_ledger_entry(),
        make_settlement(),
        make_ledger_entry(transaction_id="TX-2"),
        make_ledger_entry(transaction_id=SENSITIVE, transaction_date=date(9999, 12, 30)),
    )
    # Act
    with structlog.testing.capture_logs() as logs:
        response = _run(client)
    # Assert: 200; that key alone is PENDENTE, the others are classified as usual
    assert response.status_code == 200
    assert response.json() == [
        _key(SENSITIVE, "PENDENTE", "CREATED"),
        _key("TX-1", "CONCILIADO", "CREATED"),
        _key("TX-2", "PENDENTE", "CREATED"),
    ]
    stored = {result.key.transaction_id: result for result in _results(uow)}
    assert (stored[SENSITIVE].status.value, stored[SENSITIVE].discrepancies) == ("PENDENTE", ())
    assert [log for log in logs if log["event"] == "unhandled_error"] == []


# ================================================================ POST: OpenAPI


def test_rn41_post_reconciliations_documents_its_json_body_in_openapi(client: TestClient) -> None:
    # Act
    spec = client.get("/openapi.json").json()
    # Assert
    post = spec["paths"]["/reconciliations"]["post"]
    schema = post["requestBody"]["content"]["application/json"]["schema"]
    assert post["requestBody"]["required"] is True
    assert schema["required"] == ["reference_date"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["reference_date"]["format"] == "date"
    assert {"200", "409", "413", "415", "422"} <= set(post["responses"])
    assert "parameters" not in post  # no Idempotency-Key documented (ADR-0016)


# ================================================================ GET /reconciliation-results


def test_rn30_get_results_of_an_empty_repository_is_an_empty_list(client: TestClient) -> None:
    # Act
    response = client.get("/reconciliation-results")
    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == []


def test_rn16_rn30_get_results_lists_only_the_current_result_of_each_key(
    client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: run 1 stores results 1 (TX-1) and 3 (TX-2 PENDENTE); run 2 stores result 4
    # (TX-2 DIVERGENTE, previous 3) and its event 5
    _seed_default(uow)
    _run(client)
    _run(client, DAY_AFTER)
    # Act
    response = client.get("/reconciliation-results")
    # Assert: result 3 is history, not listed; key order
    assert response.status_code == 200
    assert response.json() == [
        {
            "result_id": ID1,
            "source": "ACQUIRER_A",
            "transaction_id": "TX-1",
            "status": "CONCILIADO",
            "discrepancies": [],
            "reference_date": LAST_DAY,
            "previous_result_id": None,
        },
        {
            "result_id": ID4,
            "source": "ACQUIRER_A",
            "transaction_id": "TX-2",
            "status": "DIVERGENTE",
            "discrepancies": ["ORFAO_INTERNO"],
            "reference_date": DAY_AFTER,
            "previous_result_id": ID3,
        },
    ]
    assert len(_results(uow)) == 3  # the history is kept


@pytest.mark.parametrize("query", ["status=PENDENTE", "page=1", "a=1&a=2"])
def test_rn41_get_results_with_a_query_parameter_answers_422(
    client: TestClient, query: str
) -> None:
    # Act
    response = client.get(f"/reconciliation-results?{query}")
    # Assert
    problem = _assert_problem(response, 422)
    assert problem["detail"].endswith(": Extra inputs are not permitted")


# ================================================================ wiring


def test_rn16_the_app_wires_the_system_clock_and_uuid4_generator() -> None:
    # Act: the real implementations only; the fakes are wired by the tests' overrides
    wiring = create_app(sessionmaker()).state.wiring
    # Assert
    assert isinstance(wiring.clock, SystemClock)
    assert isinstance(wiring.ids, Uuid4Generator)


def test_rn16_run_without_overrides_uses_the_wired_clock_and_ids(uow: FakeUnitOfWork) -> None:
    # Arrange: only the unit of work is replaced; nothing to reconcile, so the clock is unused
    application = create_app(sessionmaker())
    application.dependency_overrides[get_unit_of_work] = lambda: uow
    # Act
    with TestClient(application) as client:
        response = _run(client)
    # Assert
    assert (response.status_code, response.json()) == (200, [])
