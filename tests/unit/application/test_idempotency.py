"""RN-22 in the application layer, with the in-memory fakes.

Covers the identity of a request (`request_fingerprint`), the format of a key
(`is_valid_idempotency_key`) and the use case `RunIdempotently`: the first request runs the
effect and stores its response in the same transaction; the same key with the same request
replays it without a new effect; with another request it raises
`IdempotencyKeyReusedError`; a `ConflictingRecordError` undoes the effect but its 409 is
stored; an unexpected error stores nothing.
"""

import hashlib

import pytest

from conciliacao.application.idempotency import (
    MAX_IDEMPOTENCY_KEY_LENGTH,
    IdempotentRequest,
    RunIdempotently,
    is_valid_idempotency_key,
    request_fingerprint,
)
from conciliacao.application.ports import IdempotencyRecord, StoredResponse, UnitOfWork
from conciliacao.domain.errors import ConflictingRecordError, IdempotencyKeyReusedError
from tests.builders import brl, make_contract, make_ledger_entry, make_parsed_batch
from tests.fakes.repositories import InMemoryIdempotencyKeyRepository
from tests.fakes.unit_of_work import FakeUnitOfWork

_ROUTE = "POST /contracts"
_KEY = "PRIVATE-KEY-9Z"
_HASH = "0f" * 32
_OTHER_HASH = "a1" * 32
_REQUEST = IdempotentRequest(route=_ROUTE, key=_KEY, request_hash=_HASH)
_CREATED = StoredResponse(201, "application/json", b'{"n":1}')
_CONFLICT = StoredResponse(409, "application/problem+json", b'{"status":409}')


# ================================================================ request_fingerprint


def test_rn22_fingerprint_hashes_the_canonical_serialization() -> None:
    # Arrange: the canonical bytes, written by hand: one line of ASCII JSON (sorted keys,
    # no spaces, query pairs sorted), a line feed, then the body exactly as received
    canonical = (
        b'{"media_type":"text/csv","query":[["batch_type","ledger_entries"],["source","A"]]}'
        b"\nTX-1,\xc3\xa9\r\n"
    )
    # Act
    fingerprint = request_fingerprint(
        "text/csv", [("source", "A"), ("batch_type", "ledger_entries")], b"TX-1,\xc3\xa9\r\n"
    )
    # Assert
    assert fingerprint == hashlib.sha256(canonical).hexdigest()


def test_rn22_fingerprint_escapes_non_ascii_query_values_in_the_json_line() -> None:
    # Arrange: ensure_ascii, so the first line never holds a raw line feed or non-ASCII byte
    canonical = b'{"media_type":"application/json","query":[["s","\\u00e9\\n"]]}\n{}'
    # Act
    fingerprint = request_fingerprint("application/json", [("s", "é\n")], b"{}")
    # Assert
    assert fingerprint == hashlib.sha256(canonical).hexdigest()


def test_rn22_fingerprint_does_not_depend_on_the_order_of_the_query_pairs() -> None:
    # Act
    forward = request_fingerprint("text/csv", [("a", "1"), ("b", "2")], b"x")
    backward = request_fingerprint("text/csv", [("b", "2"), ("a", "1")], b"x")
    # Assert
    assert forward == backward


@pytest.mark.parametrize(
    ("media_type", "query", "body"),
    [
        pytest.param("text/csv", [("source", "A")], b"x ", id="one-more-byte"),
        pytest.param("text/csv", [("source", "A")], b"X", id="other-byte"),
        pytest.param("text/csv", [("source", "B")], b"x", id="query-value"),
        pytest.param("text/csv", [("sourcE", "A")], b"x", id="query-name"),
        pytest.param("text/csv", [], b"x", id="no-query"),
        pytest.param("application/json", [("source", "A")], b"x", id="media-type"),
        # A query value that mimics the end of the JSON line and the start of the body
        pytest.param("text/csv", [("source", 'A"]]}\nx')], b"", id="query-mimics-body"),
    ],
)
def test_rn22_fingerprint_changes_with_any_part_of_the_request(
    media_type: str, query: list[tuple[str, str]], body: bytes
) -> None:
    # Arrange
    reference = request_fingerprint("text/csv", [("source", "A")], b"x")
    # Act / Assert
    assert request_fingerprint(media_type, query, body) != reference


def test_rn22_fingerprint_accepts_a_bytearray_body_as_bytes() -> None:
    # Act / Assert
    assert request_fingerprint("text/csv", [], bytearray(b"abc")) == request_fingerprint(
        "text/csv", [], b"abc"
    )


def test_rn22_fingerprint_of_a_lone_surrogate_in_the_query_is_a_sha256_hex_digest() -> None:
    # Act
    fingerprint = request_fingerprint("text/csv", [("source", "\ud800")], b"")
    # Assert
    assert len(fingerprint) == 64
    assert set(fingerprint) <= set("0123456789abcdef")


# ================================================================ key format


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("a", id="one-character"),
        pytest.param("!", id="lowest-0x21"),
        pytest.param("~", id="highest-0x7e"),
        pytest.param("k" * MAX_IDEMPOTENCY_KEY_LENGTH, id="128-characters"),
        pytest.param("8b1f3c2e-6a4d-4f0e-9b7a-1c2d3e4f5a6b", id="uuid"),
        pytest.param("".join(chr(code) for code in range(0x21, 0x7F)), id="every-allowed"),
    ],
)
def test_rn22_key_with_1_to_128_printable_ascii_characters_is_valid(key: str) -> None:
    # Act / Assert
    assert is_valid_idempotency_key(key) is True


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("", id="empty"),
        pytest.param("k" * 129, id="129-characters"),
        pytest.param("a b", id="inner-space"),
        pytest.param(" ", id="only-space"),
        pytest.param("a\t", id="tab"),
        pytest.param("a\x00", id="nul"),
        pytest.param("a\x7f", id="del-0x7f"),
        pytest.param("ação", id="non-ascii"),
        pytest.param("a\u00a0", id="nbsp"),
    ],
)
def test_rn22_key_outside_the_format_is_invalid(key: str) -> None:
    # Act / Assert
    assert is_valid_idempotency_key(key) is False


def test_rn22_maximum_key_length_is_128() -> None:
    # Assert
    assert MAX_IDEMPOTENCY_KEY_LENGTH == 128


# ================================================================ RunIdempotently


class _Effect:
    """Stores a contract (an observable effect) and answers `response`; counts its calls."""

    def __init__(self, response: StoredResponse = _CREATED) -> None:
        self.response = response
        self.calls = 0

    def __call__(self, uow: UnitOfWork) -> StoredResponse:
        self.calls += 1
        uow.contracts.add(make_contract())
        return self.response


class _ConflictResponse:
    """Answers `_CONFLICT` for a `ConflictingRecordError`, keeping the errors it received."""

    def __init__(self) -> None:
        self.errors: list[ConflictingRecordError] = []

    def __call__(self, error: ConflictingRecordError) -> StoredResponse:
        self.errors.append(error)
        return _CONFLICT


class _UnexpectedError(Exception):
    """An error that is not a business result (e.g. the database went away)."""


def _stored_contracts(uow: UnitOfWork) -> int:
    with uow:
        return len(uow.contracts.list_all())


def _stored_key(uow: UnitOfWork, route: str = _ROUTE) -> IdempotencyRecord | None:
    with uow:
        return uow.idempotency_keys.find(route, _KEY)


def _run(
    uow: UnitOfWork,
    effect: _Effect,
    request: IdempotentRequest = _REQUEST,
    on_conflict: _ConflictResponse | None = None,
) -> StoredResponse:
    return RunIdempotently(uow).execute(request, effect, on_conflict or _ConflictResponse())


def test_rn22_first_request_runs_the_effect_and_stores_its_response() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    effect = _Effect()
    # Act
    response = _run(uow, effect)
    # Assert: committed together, the effect and the key with its response
    assert response == _CREATED
    assert effect.calls == 1
    assert _stored_contracts(uow) == 1
    assert _stored_key(uow) == IdempotencyRecord(_ROUTE, _KEY, _HASH, _CREATED)


def test_rn22_same_key_and_same_request_replays_the_response_without_a_new_effect() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _run(uow, _Effect())
    second = _Effect(response=StoredResponse(201, "application/json", b'{"n":2}'))
    # Act
    response = _run(uow, second)
    # Assert
    assert response == _CREATED
    assert second.calls == 0
    assert _stored_contracts(uow) == 1


def test_rn22_same_key_and_another_request_raises_and_changes_nothing() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _run(uow, _Effect())
    second = _Effect()
    other_request = IdempotentRequest(route=_ROUTE, key=_KEY, request_hash=_OTHER_HASH)
    # Act
    with pytest.raises(IdempotencyKeyReusedError) as error:
        _run(uow, second, other_request)
    # Assert: fixed message, without the key
    assert str(error.value) == "the idempotency key was already used with a different request"
    assert _KEY not in str(error.value)
    assert second.calls == 0
    assert _stored_contracts(uow) == 1
    assert _stored_key(uow) == IdempotencyRecord(_ROUTE, _KEY, _HASH, _CREATED)


def test_rn22_same_key_on_another_route_runs_the_effect_again() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _run(uow, _Effect())
    second = _Effect()
    other_route = IdempotentRequest(route="POST /batches", key=_KEY, request_hash=_OTHER_HASH)
    # Act
    response = _run(uow, second, other_route)
    # Assert
    assert response == _CREATED
    assert second.calls == 1
    assert _stored_contracts(uow) == 2
    assert _stored_key(uow, "POST /batches") == IdempotencyRecord(
        "POST /batches", _KEY, _OTHER_HASH, _CREATED
    )


class _ConflictingImport(_Effect):
    """Writes a batch and a ledger entry that conflicts with a stored one (RN-21)."""

    def __call__(self, uow: UnitOfWork) -> StoredResponse:
        self.calls += 1
        uow.batches.add(make_parsed_batch(make_ledger_entry()).batch)
        uow.ledger_entries.add(make_ledger_entry(transaction_id="TX-0"))
        uow.ledger_entries.add(make_ledger_entry(gross_amount=brl("1.00")))
        return self.response


def test_rn21_rn22_conflicting_record_undoes_the_effect_and_stores_its_409() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    with uow:
        uow.ledger_entries.add(make_ledger_entry())
        uow.commit()
    on_conflict = _ConflictResponse()
    # Act
    response = _run(uow, _ConflictingImport(), on_conflict=on_conflict)
    # Assert: the response comes from on_conflict, which got the error itself
    assert response == _CONFLICT
    assert [type(error) for error in on_conflict.errors] == [ConflictingRecordError]
    with uow:
        assert uow.ledger_entries.list_all() == (make_ledger_entry(),)
        assert uow.batches.find_by_hash(make_parsed_batch(make_ledger_entry()).content_hash) is None
    assert _stored_key(uow) == IdempotencyRecord(_ROUTE, _KEY, _HASH, _CONFLICT)


def test_rn21_rn22_stored_409_is_replayed_without_running_the_effect_again() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    with uow:
        uow.ledger_entries.add(make_ledger_entry())
        uow.commit()
    _run(uow, _ConflictingImport())
    second, on_conflict = _ConflictingImport(), _ConflictResponse()
    # Act
    response = _run(uow, second, on_conflict=on_conflict)
    # Assert
    assert response == _CONFLICT
    assert second.calls == 0
    assert on_conflict.errors == []


class _FailingEffect(_Effect):
    def __call__(self, uow: UnitOfWork) -> StoredResponse:
        super().__call__(uow)
        raise _UnexpectedError


def test_rn22_unexpected_error_stores_nothing_and_propagates() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    # Act
    with pytest.raises(_UnexpectedError):
        _run(uow, _FailingEffect())
    # Assert: neither the effect nor the key
    assert _stored_contracts(uow) == 0
    assert _stored_key(uow) is None


def test_rn22_key_of_a_request_that_failed_unexpectedly_can_be_used_again() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    with pytest.raises(_UnexpectedError):
        _run(uow, _FailingEffect())
    retry = _Effect()
    # Act
    response = _run(uow, retry)
    # Assert
    assert response == _CREATED
    assert retry.calls == 1
    assert _stored_contracts(uow) == 1


def test_rn22_key_committed_without_a_response_is_an_error() -> None:
    # Arrange: impossible through the use case, which claims and completes in one transaction
    uow = FakeUnitOfWork()
    with uow:
        uow.idempotency_keys.claim(_ROUTE, _KEY, _HASH)
        uow.commit()
    # Act / Assert
    with pytest.raises(RuntimeError, match="has no stored response"):
        _run(uow, _Effect())


class _LosingIdempotencyKeyRepository(InMemoryIdempotencyKeyRepository):
    """Reports every key as taken, but finds none: a broken repository."""

    def claim(self, route: str, key: str, request_hash: str) -> bool:
        return False


class _LosingUnitOfWork(FakeUnitOfWork):
    def _new_idempotency_key_repository(
        self, records: dict[tuple[str, str], IdempotencyRecord]
    ) -> InMemoryIdempotencyKeyRepository:
        return _LosingIdempotencyKeyRepository(records)


def test_rn22_key_reported_as_taken_but_not_found_is_an_error() -> None:
    # Arrange: keys are never deleted (RN-22), so this means the repository is broken
    uow = _LosingUnitOfWork()
    effect = _Effect()
    # Act / Assert
    with pytest.raises(RuntimeError, match="reported as taken but not found"):
        _run(uow, effect)
    assert effect.calls == 0
