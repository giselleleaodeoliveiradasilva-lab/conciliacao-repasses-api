"""CSV file to database, end to end, on a real PostgreSQL 17 (RN-20, RN-21, RN-41).

CSV bytes -> `parse_batch_csv` -> `ImportBatch` -> `SqlAlchemyUnitOfWork` -> PostgreSQL.
These tests commit for real; the `engine` fixture truncates every table at the end.
"""

from datetime import date

import pytest
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.application.import_batch import ImportBatch, ImportBatchResult
from conciliacao.application.ports import UnitOfWork
from conciliacao.domain.batch import Batch, BatchType
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import ConflictingRecordError
from conciliacao.infrastructure.csv.batch_reader import parse_batch_csv
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.builders import brl, make_ledger_entry, make_settlement

pytestmark = pytest.mark.integration

SOURCE = "ACQUIRER_A"

LEDGER_CSV = (
    "transaction_id,transaction_date,gross_amount,currency\n"
    "TX-2,2026-03-11,50.10,BRL\n"
    '"TX-1",2026-03-10, 100.00 ,BRL\n'
)
SETTLEMENT_CSV = (
    "\ufeffnet_amount,currency,settlement_id,transaction_id,settlement_date,gross_amount\n"
    "97.51,BRL,ST-1,TX-1,2026-03-12,100.00\n"
    '48.60,BRL,"ST\r\n2",TX-2,2026-03-13,\n'
)


@pytest.fixture
def uow(session_factory: sessionmaker[Session]) -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(session_factory)


def _stored(uow: UnitOfWork) -> tuple[tuple[LedgerEntry, ...], tuple[Settlement, ...]]:
    with uow:
        return uow.ledger_entries.list_all(), uow.settlements.list_all()


def _stored_batch(uow: UnitOfWork, content_hash: str) -> Batch | None:
    with uow:
        return uow.batches.find_by_hash(content_hash)


def _import(uow: UnitOfWork, text: str, batch_type: BatchType) -> ImportBatchResult:
    parsed = parse_batch_csv(text.encode("utf-8"), SOURCE, batch_type)
    return ImportBatch(uow).execute(parsed)


def test_rn20_ledger_csv_is_read_and_stored_in_key_order(uow: SqlAlchemyUnitOfWork) -> None:
    # Act
    result = _import(uow, LEDGER_CSV, BatchType.LEDGER_ENTRIES)
    # Assert
    assert result.created is True
    assert _stored_batch(uow, result.batch.content_hash) == result.batch
    assert _stored(uow) == (
        (
            make_ledger_entry(),  # TX-1, 2026-03-10, 100.00 BRL
            make_ledger_entry(
                transaction_id="TX-2", transaction_date=date(2026, 3, 11), gross_amount=brl("50.10")
            ),
        ),
        (),
    )


def test_rn20_settlement_csv_with_bom_and_multiline_id_is_read_and_stored(
    uow: SqlAlchemyUnitOfWork,
) -> None:
    # Act
    result = _import(uow, SETTLEMENT_CSV, BatchType.SETTLEMENTS)
    # Assert: the CRLF inside the quoted id is stored as LF (RN-20); in key order "ST\n2"
    # comes before "ST-1" (LF U+000A < "-" U+002D)
    assert result.created is True
    assert _stored(uow) == (
        (),
        (
            make_settlement(
                transaction_id="TX-2",
                settlement_id="ST\n2",
                settlement_date=date(2026, 3, 13),
                net_amount=brl("48.60"),
            ),
            make_settlement(gross_amount=brl("100.00")),
        ),
    )


@pytest.mark.parametrize(
    "reimported",
    [
        pytest.param(LEDGER_CSV, id="same-bytes"),
        pytest.param(LEDGER_CSV.replace("\n", "\r\n"), id="crlf-instead-of-lf"),
        pytest.param(
            "\ufeff" + LEDGER_CSV.replace("BRL", "\tBRL ") + "\n  \n", id="bom-edge-spaces-blank"
        ),
    ],
)
def test_rn20_reimporting_the_same_file_creates_nothing(
    uow: SqlAlchemyUnitOfWork, reimported: str
) -> None:
    # Arrange
    first = _import(uow, LEDGER_CSV, BatchType.LEDGER_ENTRIES)
    stored_before = _stored(uow)
    # Act
    again = _import(uow, reimported, BatchType.LEDGER_ENTRIES)
    # Assert
    assert again == ImportBatchResult(batch=first.batch, created=False)
    assert _stored(uow) == stored_before


def test_rn21_file_with_a_conflicting_record_writes_nothing(uow: SqlAlchemyUnitOfWork) -> None:
    # Arrange: TX-2 is already stored with 50.10; the new file brings it with 50.11
    _import(uow, LEDGER_CSV, BatchType.LEDGER_ENTRIES)
    stored_before = _stored(uow)
    conflicting = (
        "transaction_id,transaction_date,gross_amount,currency\n"
        "TX-0,2026-03-09,10.00,BRL\n"
        "TX-2,2026-03-11,50.11,BRL\n"
        "TX-3,2026-03-12,30.00,BRL\n"
    )
    parsed = parse_batch_csv(conflicting.encode("utf-8"), SOURCE, BatchType.LEDGER_ENTRIES)
    # Act
    with pytest.raises(ConflictingRecordError):
        ImportBatch(uow).execute(parsed)
    # Assert: neither TX-0 (written before the conflict) nor TX-3 nor the batch row
    assert _stored(uow) == stored_before
    assert _stored_batch(uow, parsed.content_hash) is None
