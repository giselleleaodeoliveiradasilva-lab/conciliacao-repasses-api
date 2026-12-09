"""Stored rows that cannot be read as valid records, on PostgreSQL 17 (RN-33, RN-42).

A row changed directly in the database (append-only trigger disabled **inside the test
transaction only**) that passes the CHECKs of its table but not the domain validation, or
that the driver cannot even load (``'infinity'``, years outside 1 to 9999), makes the reads
of the listings raise `UnreadableStoredRecordError` with the kind and the id of the row,
never a driver or domain error (ADR-0019). The message carries nothing of the row content.

These tests commit for real; the `engine` fixture empties the tables at the end.
"""

from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.application.ports import UnreadableStoredRecordError
from conciliacao.domain.matching import MatchKey
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.builders import make_audit_event, make_stored_result

pytestmark = pytest.mark.integration

_FIRST = UUID(int=1, version=4)
_SECOND = UUID(int=2, version=4)


@pytest.fixture
def uow(session_factory: sessionmaker[Session]) -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(session_factory)


def _tamper(engine: Engine, table: str, statement: str) -> None:
    """Run `statement` with the append-only trigger disabled only inside this transaction."""
    trigger = f"{table}_append_only"
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}"))
        conn.execute(text(statement), {"id": _SECOND})
        conn.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}"))


# ================================================================ audit events


def _store_two_events(uow: SqlAlchemyUnitOfWork) -> None:
    with uow:
        uow.audit_events.add(make_audit_event(event_id=_FIRST, hash="ab" * 32))
        uow.audit_events.add(
            make_audit_event(event_id=_SECOND, previous_hash="ab" * 32, hash="cd" * 32)
        )
        uow.commit()


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param(
            r"UPDATE audit_events SET author = E'\u00a0' WHERE event_id = :id",
            id="author-nbsp-only",
        ),
        pytest.param(
            "UPDATE audit_events SET occurred_at = 'infinity' WHERE event_id = :id",
            id="instant-infinity",
        ),
        pytest.param(
            "UPDATE audit_events SET occurred_at = '-infinity' WHERE event_id = :id",
            id="instant-minus-infinity",
        ),
        pytest.param(
            "UPDATE audit_events SET occurred_at = '10000-01-01 00:00:00+00' WHERE event_id = :id",
            id="instant-year-10000",
        ),
        pytest.param(
            r"UPDATE audit_events SET reason = E'\u00a0\u00a0' WHERE event_id = :id",
            id="reason-nbsp-only",
        ),
    ],
)
def test_rn42_listing_events_with_an_unreadable_row_raises_unreadable_stored_record(
    engine: Engine, uow: SqlAlchemyUnitOfWork, statement: str
) -> None:
    # Arrange
    _store_two_events(uow)
    _tamper(engine, "audit_events", statement)
    # Act
    with uow, pytest.raises(UnreadableStoredRecordError) as error:
        uow.audit_events.list_all()
    # Assert: kind and id of the row, nothing of its content
    assert (error.value.record_type, error.value.record_id) == ("audit_event", _SECOND)
    assert str(error.value) == f"stored audit_event {_SECOND} cannot be read as a valid record"


def test_rn33_listing_events_still_reads_instants_at_the_limits_of_utc(
    engine: Engine, uow: SqlAlchemyUnitOfWork
) -> None:
    # Arrange: representable in UTC, so readable (the chain verification flags the hash)
    _store_two_events(uow)
    _tamper(
        engine,
        "audit_events",
        "UPDATE audit_events SET occurred_at = '9999-12-31 23:59:59.999999+00' "
        "WHERE event_id = :id",
    )
    # Act
    with uow:
        events = uow.audit_events.list_all()
    # Assert
    assert [event.occurred_at.year for event in events] == [2026, 9999]


# ================================================================ reconciliation results


def _store_two_results(uow: SqlAlchemyUnitOfWork) -> None:
    with uow:
        uow.reconciliation_results.add(make_stored_result(result_id=_FIRST))
        uow.reconciliation_results.add(
            make_stored_result(result_id=_SECOND, key=MatchKey("ACQUIRER_A", "TX-2"))
        )
        uow.commit()


_UNREADABLE_RESULTS = [
    pytest.param(
        r"UPDATE reconciliation_results SET source = E'\u00a0' WHERE result_id = :id",
        id="source-nbsp-only",
    ),
    pytest.param(
        "UPDATE reconciliation_results SET reference_date = 'infinity' WHERE result_id = :id",
        id="reference-date-infinity",
    ),
    pytest.param(
        "UPDATE reconciliation_results SET reference_date = '-infinity' WHERE result_id = :id",
        id="reference-date-minus-infinity",
    ),
    pytest.param(
        "UPDATE reconciliation_results SET reference_date = '10000-01-01' WHERE result_id = :id",
        id="reference-date-year-10000",
    ),
    pytest.param(
        "UPDATE reconciliation_results SET reference_date = '0001-12-31 BC' WHERE result_id = :id",
        id="reference-date-before-year-1",
    ),
]


@pytest.mark.parametrize("statement", _UNREADABLE_RESULTS)
def test_rn42_listing_results_with_an_unreadable_row_raises_unreadable_stored_record(
    engine: Engine, uow: SqlAlchemyUnitOfWork, statement: str
) -> None:
    # Arrange
    _store_two_results(uow)
    _tamper(engine, "reconciliation_results", statement)
    # Act
    with uow, pytest.raises(UnreadableStoredRecordError) as error:
        uow.reconciliation_results.list_all()
    # Assert
    assert (error.value.record_type, error.value.record_id) == ("reconciliation_result", _SECOND)
    assert str(error.value) == (
        f"stored reconciliation_result {_SECOND} cannot be read as a valid record"
    )


@pytest.mark.parametrize("statement", _UNREADABLE_RESULTS)
def test_rn42_finding_an_unreadable_result_by_id_raises_unreadable_stored_record(
    engine: Engine, uow: SqlAlchemyUnitOfWork, statement: str
) -> None:
    # Arrange
    _store_two_results(uow)
    _tamper(engine, "reconciliation_results", statement)
    # Act
    with uow, pytest.raises(UnreadableStoredRecordError) as error:
        uow.reconciliation_results.find_by_id(_SECOND)
    # Assert
    assert (error.value.record_type, error.value.record_id) == ("reconciliation_result", _SECOND)


def test_rn30_readable_rows_are_found_by_id_next_to_an_unreadable_one(
    engine: Engine, uow: SqlAlchemyUnitOfWork
) -> None:
    # Arrange
    _store_two_results(uow)
    _tamper(
        engine,
        "reconciliation_results",
        "UPDATE reconciliation_results SET reference_date = 'infinity' WHERE result_id = :id",
    )
    # Act
    with uow:
        found = uow.reconciliation_results.find_by_id(_FIRST)
    # Assert
    assert found == make_stored_result(result_id=_FIRST)


@pytest.mark.parametrize("reference_date", ["0001-01-01", "9999-12-31"])
def test_rn30_reference_dates_at_the_limits_of_python_are_read(
    engine: Engine, uow: SqlAlchemyUnitOfWork, reference_date: str
) -> None:
    # Arrange
    _store_two_results(uow)
    _tamper(
        engine,
        "reconciliation_results",
        f"UPDATE reconciliation_results SET reference_date = '{reference_date}' "  # noqa: S608
        "WHERE result_id = :id",
    )
    # Act
    with uow:
        listed = uow.reconciliation_results.list_all()
        found = uow.reconciliation_results.find_by_id(_SECOND)
    # Assert
    assert listed[1] == found
    assert found is not None
    assert found.reference_date.isoformat() == reference_date
