"""`RunIdempotently` with the SQLAlchemy unit of work on a real PostgreSQL 17 (RN-21, RN-22).

What only a real database shows: two concurrent requests with the same key, where the second
one waits on the uncommitted claim of the first (``INSERT ... ON CONFLICT DO NOTHING`` on
``UNIQUE (route, idempotency_key)``) and then replays its response, gets the 409 of a reused
key or, if the first rolled back, takes the key over. Also the savepoint that undoes a batch
with a conflicting record while the claim and its stored 409 survive.

The effect stores a contract: contracts have no unique key, so a single stored contract
proves that only the key kept the effect from running twice. These tests commit for real;
the `engine` fixture truncates every table at the end.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from conciliacao.application.idempotency import IdempotentRequest, RunIdempotently
from conciliacao.application.import_batch import ImportBatch
from conciliacao.application.ports import IdempotencyRecord, StoredResponse, UnitOfWork
from conciliacao.domain.errors import ConflictingRecordError, IdempotencyKeyReusedError
from conciliacao.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork
from tests.builders import brl, make_contract, make_ledger_entry, make_parsed_batch
from tests.integration.concurrency import (
    RESULT_TIMEOUT_SECONDS,
    ConcurrentUnitOfWork,
    Pause,
    wait_until_backend_waits_on_a_lock,
)

pytestmark = pytest.mark.integration

_ROUTE = "POST /contracts"
_KEY = "key-1"
_REQUEST = IdempotentRequest(route=_ROUTE, key=_KEY, request_hash="0f" * 32)
_OTHER_REQUEST = IdempotentRequest(route=_ROUTE, key=_KEY, request_hash="a1" * 32)
_FIRST = StoredResponse(201, "application/json", b'{"by":"first"}')
_SECOND = StoredResponse(201, "application/json", b'{"by":"second"}')
_CONFLICT = StoredResponse(409, "application/problem+json", b'{"status":409}')


@pytest.fixture
def uow(session_factory: sessionmaker[Session]) -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(session_factory)


class _FirstRequestFailedError(Exception):
    """Makes the paused first request leave its transaction without committing."""


class _StoreContract:
    """Stores a contract, optionally pauses (claim and contract uncommitted), answers."""

    def __init__(
        self, response: StoredResponse, pause: Pause | None = None, *, fail: bool = False
    ) -> None:
        self.response = response
        self.pause = pause
        self.fail = fail
        self.calls = 0

    def __call__(self, uow: UnitOfWork) -> StoredResponse:
        self.calls += 1
        uow.contracts.add(make_contract())
        if self.pause is not None:
            self.pause()
        if self.fail:
            raise _FirstRequestFailedError
        return self.response


def _unexpected_conflict(error: ConflictingRecordError) -> StoredResponse:
    raise AssertionError("no conflicting record in these tests") from error


def _run(uow: UnitOfWork, request: IdempotentRequest, effect: _StoreContract) -> StoredResponse:
    return RunIdempotently(uow).execute(request, effect, _unexpected_conflict)


def _stored_contracts(uow: UnitOfWork) -> int:
    with uow:
        return len(uow.contracts.list_all())


def _stored_key(uow: UnitOfWork) -> IdempotencyRecord | None:
    with uow:
        return uow.idempotency_keys.find(_ROUTE, _KEY)


# ---------------------------------------------------------------- concurrent


def test_rn22_concurrent_same_key_and_same_request_waits_and_replays_one_effect(
    engine: Engine, uow: SqlAlchemyUnitOfWork, concurrent: ConcurrentUnitOfWork
) -> None:
    # Arrange
    pause = Pause()
    first_effect, second_effect = _StoreContract(_FIRST, pause), _StoreContract(_SECOND)
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act: the first holds its claim uncommitted; the second blocks on it
            first = executor.submit(_run, uow, _REQUEST, first_effect)
            pause.wait_until_reached()
            second = executor.submit(_run, concurrent.uow, _REQUEST, second_effect)
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
        finally:
            pause.release.set()
        # Assert: no unique violation, no 409; both answer the first response
        assert first.result(RESULT_TIMEOUT_SECONDS) == _FIRST
        assert second.result(RESULT_TIMEOUT_SECONDS) == _FIRST
    assert (first_effect.calls, second_effect.calls) == (1, 0)
    assert _stored_contracts(uow) == 1
    assert _stored_key(uow) == IdempotencyRecord(_ROUTE, _KEY, _REQUEST.request_hash, _FIRST)


def test_rn22_concurrent_same_key_and_another_request_waits_and_answers_reused_key(
    engine: Engine, uow: SqlAlchemyUnitOfWork, concurrent: ConcurrentUnitOfWork
) -> None:
    # Arrange
    pause = Pause()
    first_effect, second_effect = _StoreContract(_FIRST, pause), _StoreContract(_SECOND)
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act
            first = executor.submit(_run, uow, _REQUEST, first_effect)
            pause.wait_until_reached()
            second = executor.submit(_run, concurrent.uow, _OTHER_REQUEST, second_effect)
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
        finally:
            pause.release.set()
        # Assert: one effect; the second sees the committed key with another request
        assert first.result(RESULT_TIMEOUT_SECONDS) == _FIRST
        with pytest.raises(IdempotencyKeyReusedError):
            second.result(RESULT_TIMEOUT_SECONDS)
    assert second_effect.calls == 0
    assert _stored_contracts(uow) == 1
    assert _stored_key(uow) == IdempotencyRecord(_ROUTE, _KEY, _REQUEST.request_hash, _FIRST)


def test_rn22_concurrent_same_key_takes_the_key_over_when_the_first_rolls_back(
    engine: Engine, uow: SqlAlchemyUnitOfWork, concurrent: ConcurrentUnitOfWork
) -> None:
    # Arrange: the first claims, writes its contract, then fails uncommitted
    pause = Pause()
    first_effect = _StoreContract(_FIRST, pause, fail=True)
    second_effect = _StoreContract(_SECOND)
    with ThreadPoolExecutor(max_workers=2) as executor:
        try:
            # Act
            first = executor.submit(_run, uow, _REQUEST, first_effect)
            pause.wait_until_reached()
            second = executor.submit(_run, concurrent.uow, _REQUEST, second_effect)
            wait_until_backend_waits_on_a_lock(engine, concurrent.pid)
        finally:
            pause.release.set()
        # Assert: the waiting claim succeeds once the first is undone
        with pytest.raises(_FirstRequestFailedError):
            first.result(RESULT_TIMEOUT_SECONDS)
        assert second.result(RESULT_TIMEOUT_SECONDS) == _SECOND
    assert second_effect.calls == 1
    assert _stored_contracts(uow) == 1
    assert _stored_key(uow) == IdempotencyRecord(_ROUTE, _KEY, _REQUEST.request_hash, _SECOND)


# ---------------------------------------------------------------- sequential


def test_rn21_rn22_conflicting_batch_is_undone_by_the_savepoint_and_its_409_stored(
    uow: SqlAlchemyUnitOfWork, engine: Engine
) -> None:
    # Arrange: TX-2 stored; the batch brings TX-1 (new) and TX-2 with another amount
    stored = make_ledger_entry(transaction_id="TX-2")
    with uow:
        uow.ledger_entries.add(stored)
        uow.commit()
    parsed = make_parsed_batch(
        make_ledger_entry(transaction_id="TX-1"),
        make_ledger_entry(transaction_id="TX-2", gross_amount=brl("1.00")),
    )
    request = IdempotentRequest(route="POST /batches", key=_KEY, request_hash="0f" * 32)

    def effect(transaction: UnitOfWork) -> StoredResponse:
        ImportBatch.apply(transaction, parsed)
        raise AssertionError("the batch has a conflicting record")  # pragma: no cover

    # Act
    response = RunIdempotently(uow).execute(request, effect, lambda error: _CONFLICT)
    # Assert: nothing of the batch was written; the key keeps the 409
    assert response == _CONFLICT
    with uow:
        assert uow.ledger_entries.list_all() == (stored,)
        assert uow.batches.find_by_hash(parsed.content_hash) is None
        assert uow.idempotency_keys.find("POST /batches", _KEY) == IdempotencyRecord(
            "POST /batches", _KEY, "0f" * 32, _CONFLICT
        )
    with engine.connect() as conn:
        created_at = conn.execute(text("SELECT created_at FROM idempotency_keys")).scalar_one()
    # The creation instant comes from the database (DEFAULT now()), timezone-aware (RN-40)
    assert isinstance(created_at, datetime)
    assert created_at.tzinfo is not None
