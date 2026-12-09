"""The size limit of the import files is configurable and injected by `create_app` (RN-41;
ADR-0021).

``CONCILIACAO_MAX_UPLOAD_BYTES`` reaches the app as ``create_app(..., max_upload_bytes=N)``;
the same N is the limit of the streaming read of ``POST /batches`` (413) **and** the
``max_bytes`` of the CSV reader, so a limit above the reader default (10 MiB) is not refused
by the reader. Without the argument, the limit is the reader default.
"""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app
from conciliacao.api.dependencies import get_unit_of_work
from conciliacao.domain.batch import BatchType
from conciliacao.domain.errors import BatchValidationError
from conciliacao.infrastructure.csv.batch_reader import DEFAULT_MAX_BYTES
from tests.builders import make_ledger_entry
from tests.fakes.unit_of_work import FakeUnitOfWork

LEDGER_CSV = b"transaction_id,transaction_date,gross_amount,currency\nTX-1,2026-03-10,100.00,BRL\n"
CSV = {"Content-Type": "text/csv"}
QUERY = {"source": "ACQUIRER_A", "batch_type": "ledger_entries"}


def _app(uow: FakeUnitOfWork, max_upload_bytes: int) -> FastAPI:
    # The session factory is never used: the unit of work is overridden by the fake.
    application = create_app(sessionmaker(), max_upload_bytes=max_upload_bytes)
    application.dependency_overrides[get_unit_of_work] = lambda: uow
    return application


@pytest.fixture
def uow() -> FakeUnitOfWork:
    return FakeUnitOfWork()


@pytest.fixture
def small_client(uow: FakeUnitOfWork) -> Iterator[TestClient]:
    with TestClient(_app(uow, len(LEDGER_CSV) + 10)) as test_client:
        yield test_client


def test_rn41_body_above_a_configured_limit_answers_413(
    small_client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: limit = file + 10 bytes; the body is one byte above it
    limit = len(LEDGER_CSV) + 10
    body = LEDGER_CSV + b"\n" * 11
    # Act
    response = small_client.post("/batches", params=QUERY, content=body, headers=CSV)
    # Assert
    assert response.status_code == 413
    assert response.json()["detail"] == f"request body exceeds the maximum size of {limit} bytes"
    with uow:
        assert uow.ledger_entries.list_all() == ()


def test_rn41_body_of_exactly_a_configured_limit_is_accepted(
    small_client: TestClient, uow: FakeUnitOfWork
) -> None:
    # Arrange: the file padded with trailing empty lines up to exactly the limit (RN-20)
    body = LEDGER_CSV + b"\n" * 10
    # Act
    response = small_client.post("/batches", params=QUERY, content=body, headers=CSV)
    # Assert
    assert response.status_code == 201
    with uow:
        assert uow.ledger_entries.list_all() == (make_ledger_entry(),)


def test_rn41_a_limit_above_10_mib_also_reaches_the_csv_reader(uow: FakeUnitOfWork) -> None:
    # Arrange: limit 10 MiB + 1 KiB; the body is 10 MiB + 1 byte, above the reader default
    body = LEDGER_CSV + b"\n" * (DEFAULT_MAX_BYTES + 1 - len(LEDGER_CSV))
    # Act
    with TestClient(_app(uow, DEFAULT_MAX_BYTES + 1024)) as client:
        response = client.post("/batches", params=QUERY, content=body, headers=CSV)
    # Assert: accepted by the streaming read and by the reader (a 422 would be the reader
    # refusing with its own default of 10 MiB)
    assert len(body) == 10_485_761
    assert response.status_code == 201


def test_rn41_wiring_parser_checks_the_configured_limit() -> None:
    # Arrange
    application = create_app(sessionmaker(), max_upload_bytes=50)
    parse = application.state.wiring.parse_batch
    # Act
    with pytest.raises(BatchValidationError) as caught:
        parse(LEDGER_CSV, "ACQUIRER_A", BatchType.LEDGER_ENTRIES)
    # Assert
    (issue,) = caught.value.issues
    assert issue.message == "file exceeds the maximum size of 50 bytes"


def test_rn41_without_a_configured_limit_the_app_uses_10_mib() -> None:
    # Act
    application = create_app(sessionmaker())
    # Assert
    assert application.state.wiring.max_body_bytes == 10_485_760  # 10 * 1024 * 1024


@pytest.mark.parametrize("limit", [0, -1, 104_857_601])
def test_rn41_create_app_refuses_a_limit_outside_1_to_100_mib(limit: int) -> None:
    # Act / Assert
    with pytest.raises(ValueError, match="max_upload_bytes must be between 1 and 104857600"):
        create_app(sessionmaker(), max_upload_bytes=limit)


@pytest.mark.parametrize("limit", [1, 104_857_600])  # 100 * 1024 * 1024, inclusive
def test_rn41_create_app_accepts_a_limit_at_the_edges(limit: int) -> None:
    # Act
    application = create_app(sessionmaker(), max_upload_bytes=limit)
    # Assert
    assert application.state.wiring.max_body_bytes == limit
