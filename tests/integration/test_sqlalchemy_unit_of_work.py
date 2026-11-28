"""The SQLAlchemy repositories and unit of work against a real PostgreSQL 17.

Runs the shared `UnitOfWorkContract` (RN-16, RN-21) and the cases only a real database has:
two concurrent transactions writing the same business key (RN-21) and CHECK violations that
must not be disguised as conflicts (RN-41).

Unlike the other integration tests, these commit for real, so every test starts and ends
with empty tables (``TRUNCATE``).
"""

import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DataError, IntegrityError, InvalidRequestError
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.application.ports import UnitOfWork
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import ConflictingRecordError
from conciliacao.infrastructure.db.session import create_database_engine, create_session_factory
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.builders import brl, make_contract, make_ledger_entry, make_settlement
from tests.contracts.unit_of_work_contract import UnitOfWorkContract

pytestmark = pytest.mark.integration

_LOCK_WAIT_TIMEOUT_SECONDS = 10.0
_RESULT_TIMEOUT_SECONDS = 30.0

type _Record = LedgerEntry | Settlement


@pytest.fixture
def engine(migrated_engine: Engine, database_url: str) -> Iterator[Engine]:
    """Engine built by the project factory on the migrated database; tables left empty."""
    del migrated_engine  # requested only so that the schema exists
    database_engine = create_database_engine(database_url)
    try:
        yield database_engine
    finally:
        with database_engine.begin() as conn:
            conn.execute(text("TRUNCATE ledger_entries, settlements, contracts RESTART IDENTITY"))
        database_engine.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(engine)


class TestSqlAlchemyUnitOfWork(UnitOfWorkContract):
    @pytest.fixture
    def uow(self, session_factory: sessionmaker[Session]) -> UnitOfWork:
        return SqlAlchemyUnitOfWork(session_factory)


def _add(uow: UnitOfWork, record: _Record) -> None:
    if isinstance(record, LedgerEntry):
        uow.ledger_entries.add(record)
    else:
        uow.settlements.add(record)


def _commit(uow: UnitOfWork, record: _Record) -> None:
    with uow:
        _add(uow, record)
        uow.commit()


def _stored(uow: UnitOfWork) -> tuple[_Record, ...]:
    with uow:
        return uow.ledger_entries.list_all() + uow.settlements.list_all()


@dataclass(frozen=True)
class _ConcurrentUnitOfWork:
    """Unit of work whose sessions all use one known connection (backend `pid`)."""

    uow: SqlAlchemyUnitOfWork
    pid: int


@pytest.fixture
def concurrent(engine: Engine) -> Iterator[_ConcurrentUnitOfWork]:
    """Second unit of work pinned to one connection, so its backend pid is known.

    Bound to a `Connection` instead of the engine only to learn the pid; the behavior under
    test (repositories and unit of work) is the same as with `create_session_factory`.
    """
    with engine.connect() as conn:
        pid = conn.execute(text("SELECT pg_backend_pid()")).scalar_one()
        conn.commit()
        factory = sessionmaker(bind=conn, close_resets_only=False)
        yield _ConcurrentUnitOfWork(SqlAlchemyUnitOfWork(factory), pid)


def _wait_until_backend_waits_on_a_lock(engine: Engine, pid: int) -> None:
    """Block until the backend `pid` (the second transaction) is waiting on a lock.

    Proves the second transaction really reached the database and is blocked by the first
    one's uncommitted row, instead of running after the first one finished.
    """
    deadline = time.monotonic() + _LOCK_WAIT_TIMEOUT_SECONDS
    query = text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid")
    while time.monotonic() < deadline:
        # A new connection per poll: pg_stat_activity is a per-transaction snapshot.
        with engine.connect() as conn:
            if conn.execute(query, {"pid": pid}).scalar_one_or_none() == "Lock":
                return
        time.sleep(0.05)
    pytest.fail("the concurrent transaction never blocked on the first one")


_ENTRY = make_ledger_entry()
_SETTLEMENT = make_settlement()


@pytest.mark.parametrize(
    "record", [pytest.param(_ENTRY, id="ledger-entry"), pytest.param(_SETTLEMENT, id="settlement")]
)
def test_rn21_concurrent_identical_insert_is_a_noop(
    engine: Engine,
    session_factory: sessionmaker[Session],
    concurrent: _ConcurrentUnitOfWork,
    record: _Record,
) -> None:
    # Arrange
    first = SqlAlchemyUnitOfWork(session_factory)
    with ThreadPoolExecutor(max_workers=1) as executor:
        # Act: the second transaction inserts the same key while the first is uncommitted
        with first:
            _add(first, record)
            pending = executor.submit(_commit, concurrent.uow, record)
            _wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
            first.commit()
        # Assert: no unique violation leaks, and a single row exists
        pending.result(timeout=_RESULT_TIMEOUT_SECONDS)
    assert _stored(first) == (record,)


@pytest.mark.parametrize(
    ("record", "different"),
    [
        pytest.param(_ENTRY, make_ledger_entry(gross_amount=brl("100.01")), id="ledger-entry"),
        pytest.param(_SETTLEMENT, make_settlement(gross_amount=brl("100.00")), id="settlement"),
    ],
)
def test_rn21_concurrent_insert_with_different_content_raises_conflict(
    engine: Engine,
    session_factory: sessionmaker[Session],
    concurrent: _ConcurrentUnitOfWork,
    record: _Record,
    different: _Record,
) -> None:
    # Arrange
    first = SqlAlchemyUnitOfWork(session_factory)
    with ThreadPoolExecutor(max_workers=1) as executor:
        # Act
        with first:
            _add(first, record)
            pending = executor.submit(_commit, concurrent.uow, different)
            _wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
            first.commit()
        # Assert
        with pytest.raises(ConflictingRecordError):
            pending.result(timeout=_RESULT_TIMEOUT_SECONDS)
    assert _stored(first) == (record,)


@pytest.mark.parametrize(
    ("record", "different"),
    [
        pytest.param(_ENTRY, make_ledger_entry(gross_amount=brl("100.01")), id="ledger-entry"),
        pytest.param(_SETTLEMENT, make_settlement(gross_amount=brl("100.00")), id="settlement"),
    ],
)
def test_rn21_concurrent_insert_is_stored_when_the_first_transaction_rolls_back(
    engine: Engine,
    session_factory: sessionmaker[Session],
    concurrent: _ConcurrentUnitOfWork,
    record: _Record,
    different: _Record,
) -> None:
    # Arrange
    first = SqlAlchemyUnitOfWork(session_factory)
    with ThreadPoolExecutor(max_workers=1) as executor:
        # Act: the first transaction leaves without commit
        with first:
            _add(first, record)
            pending = executor.submit(_commit, concurrent.uow, different)
            _wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
        # Assert
        pending.result(timeout=_RESULT_TIMEOUT_SECONDS)
    assert _stored(first) == (different,)


@pytest.mark.parametrize(
    ("record", "constraint"),
    [
        pytest.param(
            make_ledger_entry(gross_amount=brl("0.00")),
            "ck_ledger_entries_gross_amount_positive",
            id="ledger-gross-zero",
        ),
        pytest.param(
            make_settlement(net_amount=brl("-1.00")),
            "ck_settlements_net_amount_positive",
            id="settlement-net-negative",
        ),
        pytest.param(
            make_settlement(gross_amount=brl("0.00")),
            "ck_settlements_gross_amount_positive",
            id="settlement-gross-zero",
        ),
    ],
)
def test_rn41_check_violation_is_not_reported_as_conflict(
    session_factory: sessionmaker[Session], record: _Record, constraint: str
) -> None:
    # Arrange: valid in the domain; "> 0" is a boundary rule (RN-41) also kept by the database
    uow = SqlAlchemyUnitOfWork(session_factory)
    # Act / Assert
    with pytest.raises(IntegrityError, match=constraint), uow:
        _add(uow, record)
    assert _stored(uow) == ()


@pytest.mark.parametrize(
    ("stored", "invalid", "constraint"),
    [
        pytest.param(
            _ENTRY,
            make_ledger_entry(gross_amount=brl("0.00")),
            "ck_ledger_entries_gross_amount_positive",
            id="ledger-entry",
        ),
        pytest.param(
            _SETTLEMENT,
            make_settlement(net_amount=brl("0.00")),
            "ck_settlements_net_amount_positive",
            id="settlement",
        ),
    ],
)
def test_rn21_rn41_check_violation_with_existing_key_is_not_reported_as_conflict(
    session_factory: sessionmaker[Session], stored: _Record, invalid: _Record, constraint: str
) -> None:
    # Arrange: same key, different content; PostgreSQL evaluates CHECK before ON CONFLICT
    uow = SqlAlchemyUnitOfWork(session_factory)
    _commit(uow, stored)
    # Act / Assert
    with pytest.raises(IntegrityError, match=constraint), uow:
        _add(uow, invalid)
    assert _stored(uow) == (stored,)


def _add_contract_with_huge_fixed_fee(uow: UnitOfWork) -> None:
    uow.contracts.add(make_contract(fixed_fee=brl("10000000000000000.00")))


def _add_ledger_entry_with_huge_gross_amount(uow: UnitOfWork) -> None:
    uow.ledger_entries.add(make_ledger_entry(gross_amount=brl("10000000000000000.00")))


def _add_settlement_with_huge_net_amount(uow: UnitOfWork) -> None:
    uow.settlements.add(make_settlement(net_amount=brl("10000000000000000.00")))


@pytest.mark.parametrize(
    "add",
    [
        pytest.param(_add_contract_with_huge_fixed_fee, id="contract"),
        pytest.param(_add_ledger_entry_with_huge_gross_amount, id="ledger-entry"),
        pytest.param(_add_settlement_with_huge_net_amount, id="settlement"),
    ],
)
def test_rn41_amount_above_numeric_18_2_is_rejected_by_add_itself(
    session_factory: sessionmaker[Session], add: Callable[[UnitOfWork], None]
) -> None:
    # Arrange: valid in the domain (Money has no magnitude ceiling); 17 integer digits
    uow = SqlAlchemyUnitOfWork(session_factory)
    # Act / Assert: the error surfaces at add, before any commit, and is never truncated
    with uow, pytest.raises(DataError, match="numeric field overflow"):
        add(uow)


def test_session_factory_sessions_stay_closed_after_close(
    session_factory: sessionmaker[Session],
) -> None:
    # Arrange: close_resets_only=False; a reset session would silently open a new
    # transaction and could hold key locks "idle in transaction"
    session = session_factory()
    session.close()
    # Act / Assert
    with pytest.raises(InvalidRequestError, match="permanently closed"):
        session.execute(text("SELECT 1"))
