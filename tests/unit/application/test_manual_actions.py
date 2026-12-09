"""Manual actions with in-memory fakes: `AdjustResult`, `ResolveDuplicate` and `ReverseResult`
(RN-11 to RN-14, RN-23, RN-30 to RN-33; ADR-0017).

Each action, in one unit of work: takes the run lock before any read; reads the result by its
id and the current result of its key (only the current one may be corrected); checks the
RN-30 transition; stores a new result pointing to the original, with its reference date; and
appends the manual event about the new result. One commit; any error undoes everything.

Ids: the fake generator starts at 100, so the new result is 100 and its event is 101.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import pytest

from conciliacao.application.audit import AuditChainVerification, VerifyAuditChain
from conciliacao.application.manual_actions import AdjustResult, ResolveDuplicate, ReverseResult
from conciliacao.application.reconciliation import KeyOutcome, ReconciledKey, RunReconciliation
from conciliacao.domain.audit import AuditEntityType, AuditEvent, AuditEventType
from conciliacao.domain.errors import (
    InvalidAuditEventError,
    InvalidManualActionError,
    InvalidTransitionError,
    ReconciliationResultNotFoundError,
    StaleReconciliationResultError,
)
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from conciliacao.domain.transitions import ManualCorrection
from tests.builders import make_contract, make_ledger_entry, make_settlement
from tests.fakes.clock import FakeClock
from tests.fakes.ids import SequentialIdGenerator
from tests.fakes.repositories import (
    InMemoryAuditEventRepository,
    InMemoryReconciliationResultRepository,
    InMemoryReconciliationRunLock,
)
from tests.fakes.unit_of_work import FakeUnitOfWork

_NOW = datetime(2026, 12, 1, 9, 30, 0, tzinfo=UTC)
_CORRELATION_ID = UUID("0b6f3a52-7c1e-4d8a-9f20-5e4c3b2a1d0f")
_KEY = MatchKey("ACQUIRER_A", "TX-1")
_OTHER_KEY = MatchKey("ACQUIRER_A", "TX-2")
_REFERENCE_DATE = date(2026, 3, 13)
_REASON = "valor confirmado com a adquirente"
_AUTHOR = "ana.souza"
_INTACT = AuditChainVerification(intact=True, event_id=None, position=None, issue=None)

CONCILIADO = ReconciliationStatus.CONCILIADO
DIVERGENTE = ReconciliationStatus.DIVERGENTE
PENDENTE = ReconciliationStatus.PENDENTE
DUPLICADO = ReconciliationStatus.DUPLICADO

VALOR = DiscrepancyType.VALOR
PRAZO = DiscrepancyType.PRAZO
MOEDA = DiscrepancyType.MOEDA
DUPLICIDADE = DiscrepancyType.DUPLICIDADE


def _id(n: int) -> UUID:
    return UUID(int=n, version=4)


def _result(
    n: int,
    status: ReconciliationStatus,
    *,
    key: MatchKey = _KEY,
    discrepancies: tuple[DiscrepancyType, ...] = (),
    previous: int | None = None,
) -> StoredReconciliationResult:
    return StoredReconciliationResult(
        result_id=_id(n),
        key=key,
        status=status,
        discrepancies=discrepancies,
        reference_date=_REFERENCE_DATE,
        previous_result_id=None if previous is None else _id(previous),
    )


_FIRST_ID = _id(1)
_DIVERGENTE_1 = _result(1, DIVERGENTE, discrepancies=(VALOR, PRAZO))
_DUPLICADO_1 = _result(1, DUPLICADO, discrepancies=(DUPLICIDADE,))
_CONCILIADO_1 = _result(1, CONCILIADO)


def _seed(uow: FakeUnitOfWork, *results: StoredReconciliationResult) -> None:
    with uow:
        for result in results:
            uow.reconciliation_results.add(result)
        uow.commit()


def _results(uow: FakeUnitOfWork) -> tuple[StoredReconciliationResult, ...]:
    with uow:
        return uow.reconciliation_results.list_all()


def _events(uow: FakeUnitOfWork) -> tuple[AuditEvent, ...]:
    with uow:
        return uow.audit_events.list_all()


def _transition(event: AuditEvent) -> tuple[object, ...]:
    """What the use case states about an event (the chain fields come from the ports)."""
    return (
        event.event_type,
        event.entity_type,
        event.entity_id,
        event.previous_state,
        event.new_state,
        event.reason,
        event.author,
        event.correlation_id,
    )


def _adjust(uow: FakeUnitOfWork, clock: FakeClock | None = None) -> AdjustResult:
    return AdjustResult(uow, clock or FakeClock(_NOW), SequentialIdGenerator(100))


def _resolve(uow: FakeUnitOfWork) -> ResolveDuplicate:
    return ResolveDuplicate(uow, FakeClock(_NOW), SequentialIdGenerator(100))


def _reverse(uow: FakeUnitOfWork) -> ReverseResult:
    return ReverseResult(uow, FakeClock(_NOW), SequentialIdGenerator(100))


def _do_adjust(
    uow: FakeUnitOfWork, result_id: UUID = _FIRST_ID, **overrides: Any
) -> StoredReconciliationResult:
    arguments: dict[str, Any] = {
        "reason": _REASON,
        "author": _AUTHOR,
        "correlation_id": _CORRELATION_ID,
    }
    arguments.update(overrides)
    return _adjust(uow).execute(result_id, **arguments)


def _do_resolve(
    uow: FakeUnitOfWork, result_id: UUID = _FIRST_ID, **overrides: Any
) -> StoredReconciliationResult:
    arguments: dict[str, Any] = {
        "new_status": CONCILIADO,
        "discrepancies": (),
        "reason": _REASON,
        "author": _AUTHOR,
        "correlation_id": _CORRELATION_ID,
    }
    arguments.update(overrides)
    return _resolve(uow).execute(result_id, **arguments)


def _do_reverse(
    uow: FakeUnitOfWork, result_id: UUID = _FIRST_ID, **overrides: Any
) -> StoredReconciliationResult:
    arguments: dict[str, Any] = {
        "reason": _REASON,
        "author": _AUTHOR,
        "correlation_id": _CORRELATION_ID,
    }
    arguments.update(overrides)
    return _reverse(uow).execute(result_id, **arguments)


_ACTIONS = [
    pytest.param(_do_adjust, _DIVERGENTE_1, id="adjustment"),
    pytest.param(_do_resolve, _DUPLICADO_1, id="resolution"),
    pytest.param(_do_reverse, _CONCILIADO_1, id="reversal"),
]


# ---------------------------------------------------------------- each action, end to end


def test_rn30_rn31_adjustment_turns_divergente_into_conciliado_with_an_ajuste_event() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _DIVERGENTE_1)
    # Act
    new = _adjust(uow).execute(
        _id(1), reason=_REASON, author=_AUTHOR, correlation_id=_CORRELATION_ID
    )
    # Assert: the original is kept; the new result points to it, without discrepancies
    assert new == _result(100, CONCILIADO, previous=1)
    assert _results(uow) == (_DIVERGENTE_1, new)
    (event,) = _events(uow)
    assert _transition(event) == (
        AuditEventType.AJUSTE,
        AuditEntityType.RESULTADO_CONCILIACAO,
        _id(100),
        DIVERGENTE,
        CONCILIADO,
        _REASON,
        _AUTHOR,
        _CORRELATION_ID,
    )
    assert (event.event_id, event.occurred_at) == (_id(101), _NOW)


def test_rn14_rn30_rn31_resolution_turns_duplicado_into_conciliado() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _DUPLICADO_1)
    # Act
    new = _resolve(uow).execute(
        _id(1),
        new_status=CONCILIADO,
        discrepancies=(),
        reason="ST-2 é reenvio do extrato; ST-1 aceita",
        author=_AUTHOR,
        correlation_id=_CORRELATION_ID,
    )
    # Assert
    assert new == _result(100, CONCILIADO, previous=1)
    assert _results(uow) == (_DUPLICADO_1, new)
    (event,) = _events(uow)
    assert _transition(event) == (
        AuditEventType.RESOLUCAO,
        AuditEntityType.RESULTADO_CONCILIACAO,
        _id(100),
        DUPLICADO,
        CONCILIADO,
        "ST-2 é reenvio do extrato; ST-1 aceita",
        _AUTHOR,
        _CORRELATION_ID,
    )


def test_rn12_rn14_resolution_to_divergente_stores_the_discrepancies_in_the_fixed_order() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _DUPLICADO_1)
    # Act: given as PRAZO, VALOR (a list, out of order)
    new = _resolve(uow).execute(
        _id(1),
        new_status=DIVERGENTE,
        discrepancies=[PRAZO, VALOR],
        reason="cobrança em dobro confirmada",
        author=_AUTHOR,
        correlation_id=_CORRELATION_ID,
    )
    # Assert: VALOR before PRAZO (DiscrepancyType order)
    assert new == _result(100, DIVERGENTE, discrepancies=(VALOR, PRAZO), previous=1)
    assert _results(uow)[-1] == new
    (event,) = _events(uow)
    assert (event.event_type, event.previous_state, event.new_state) == (
        AuditEventType.RESOLUCAO,
        DUPLICADO,
        DIVERGENTE,
    )


def test_rn30_rn31_reversal_turns_conciliado_into_pendente_with_an_estorno_event() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _CONCILIADO_1)
    # Act
    new = _reverse(uow).execute(
        _id(1),
        reason="estorno solicitado pela adquirente",
        author=_AUTHOR,
        correlation_id=_CORRELATION_ID,
    )
    # Assert
    assert new == _result(100, PENDENTE, previous=1)
    assert _results(uow) == (_CONCILIADO_1, new)
    (event,) = _events(uow)
    assert _transition(event) == (
        AuditEventType.ESTORNO,
        AuditEntityType.RESULTADO_CONCILIACAO,
        _id(100),
        CONCILIADO,
        PENDENTE,
        "estorno solicitado pela adquirente",
        _AUTHOR,
        _CORRELATION_ID,
    )


@pytest.mark.parametrize(("action", "original"), _ACTIONS)
def test_rn30_new_result_keeps_the_key_and_the_reference_date_of_the_original(
    action: Callable[..., StoredReconciliationResult], original: StoredReconciliationResult
) -> None:
    # Arrange: the original was produced at 2026-03-13; the action happens later
    uow = FakeUnitOfWork()
    _seed(uow, original)
    # Act
    new = action(uow)
    # Assert
    assert (new.key, new.reference_date, new.previous_result_id) == (
        _KEY,
        date(2026, 3, 13),
        _id(1),
    )


def test_rn30_correction_of_a_later_result_of_the_key_points_to_it() -> None:
    # Arrange: PENDENTE (1) -> DIVERGENTE (2); the current is 2
    uow = FakeUnitOfWork()
    _seed(uow, _result(1, PENDENTE), _result(2, DIVERGENTE, discrepancies=(VALOR,), previous=1))
    # Act
    new = _do_adjust(uow, _id(2))
    # Assert
    assert new == _result(100, CONCILIADO, previous=2)


def test_rn33_manual_events_keep_the_chain_intact() -> None:
    # Arrange: DIVERGENTE -> (adjustment) CONCILIADO -> (reversal) PENDENTE
    uow = FakeUnitOfWork()
    _seed(uow, _DIVERGENTE_1)
    _do_adjust(uow)
    # Act
    ReverseResult(uow, FakeClock(_NOW), SequentialIdGenerator(200)).execute(
        _id(100), reason="estorno", author=_AUTHOR, correlation_id=_CORRELATION_ID
    )
    # Assert
    assert [event.event_type for event in _events(uow)] == [
        AuditEventType.AJUSTE,
        AuditEventType.ESTORNO,
    ]
    assert VerifyAuditChain(uow).execute() == _INTACT


# ---------------------------------------------------------------- only the current result (D1)


@pytest.mark.parametrize(("action", "original"), _ACTIONS)
def test_rn30_unknown_result_id_raises_not_found_and_writes_nothing(
    action: Callable[..., object], original: StoredReconciliationResult
) -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, original)
    # Act / Assert
    with pytest.raises(ReconciliationResultNotFoundError, match=str(_id(77))):
        action(uow, _id(77))
    assert _results(uow) == (original,)
    assert _events(uow) == ()


@pytest.mark.parametrize(("action", "original"), _ACTIONS)
def test_rn30_result_that_is_not_the_current_one_raises_stale_and_writes_nothing(
    action: Callable[..., object], original: StoredReconciliationResult
) -> None:
    # Arrange: a newer result of the same key (2) supersedes the original (1)
    uow = FakeUnitOfWork()
    newer = _result(2, original.status, discrepancies=original.discrepancies, previous=1)
    _seed(uow, original, newer)
    # Act / Assert
    with pytest.raises(StaleReconciliationResultError, match="current"):
        action(uow, _id(1))
    assert _results(uow) == (original, newer)
    assert _events(uow) == ()


def test_rn30_current_result_of_another_key_does_not_make_it_stale() -> None:
    # Arrange: a later result of another key
    uow = FakeUnitOfWork()
    other = _result(2, DIVERGENTE, key=_OTHER_KEY, discrepancies=(VALOR,))
    _seed(uow, _DIVERGENTE_1, other)
    # Act
    new = _do_adjust(uow)
    # Assert
    assert new == _result(100, CONCILIADO, previous=1)
    assert _results(uow) == (_DIVERGENTE_1, other, new)


def test_rn30_the_result_of_an_adjustment_cannot_be_adjusted_again() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _DIVERGENTE_1)
    _do_adjust(uow)
    # Act / Assert: the original is no longer current
    with pytest.raises(StaleReconciliationResultError):
        AdjustResult(uow, FakeClock(_NOW), SequentialIdGenerator(200)).execute(
            _id(1), reason=_REASON, author=_AUTHOR, correlation_id=_CORRELATION_ID
        )
    assert len(_results(uow)) == 2


# ---------------------------------------------------------------- transitions (RN-30)


@pytest.mark.parametrize(
    ("action", "original"),
    [
        pytest.param(_do_adjust, _CONCILIADO_1, id="adjust-conciliado"),
        pytest.param(_do_adjust, _DUPLICADO_1, id="adjust-duplicado"),
        pytest.param(_do_adjust, _result(1, PENDENTE), id="adjust-pendente"),
        pytest.param(_do_resolve, _CONCILIADO_1, id="resolve-conciliado"),
        pytest.param(_do_resolve, _DIVERGENTE_1, id="resolve-divergente"),
        pytest.param(_do_resolve, _result(1, PENDENTE), id="resolve-pendente"),
        pytest.param(_do_reverse, _DIVERGENTE_1, id="reverse-divergente"),
        pytest.param(_do_reverse, _DUPLICADO_1, id="reverse-duplicado"),
        pytest.param(_do_reverse, _result(1, PENDENTE), id="reverse-pendente"),
    ],
)
def test_rn30_action_on_a_status_it_does_not_apply_to_raises_invalid_transition(
    action: Callable[..., object], original: StoredReconciliationResult
) -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, original)
    # Act / Assert
    with pytest.raises(InvalidTransitionError, match="RN-30"):
        action(uow)
    assert _results(uow) == (original,)
    assert _events(uow) == ()


@pytest.mark.parametrize("new_status", [PENDENTE, DUPLICADO])
def test_rn30_resolution_to_a_status_other_than_conciliado_or_divergente_is_invalid(
    new_status: ReconciliationStatus,
) -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _DUPLICADO_1)
    # Act / Assert
    with pytest.raises(InvalidTransitionError, match=f"DUPLICADO to {new_status.value}"):
        _do_resolve(uow, new_status=new_status)
    assert _results(uow) == (_DUPLICADO_1,)
    assert _events(uow) == ()


# ---------------------------------------------------------------- input (D3, D5)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        pytest.param({"new_status": DIVERGENTE, "discrepancies": ()}, "at least one", id="empty"),
        pytest.param(
            {"new_status": DIVERGENTE, "discrepancies": (VALOR, VALOR)}, "repeated", id="repeated"
        ),
        pytest.param(
            {"new_status": DIVERGENTE, "discrepancies": (DUPLICIDADE,)},
            "DUPLICIDADE",
            id="duplicidade",
        ),
        pytest.param(
            {"new_status": DIVERGENTE, "discrepancies": [MOEDA, VALOR]},
            r"VALOR.*MOEDA",
            id="valor-with-moeda",
        ),
        pytest.param(
            {"new_status": DIVERGENTE, "discrepancies": ["VALOR"]},
            "DiscrepancyType",
            id="element-str",
        ),
        pytest.param(
            {"new_status": CONCILIADO, "discrepancies": (VALOR,)},
            "not accepted for CONCILIADO",
            id="conciliado-with-discrepancy",
        ),
    ],
)
def test_rn11_rn12_rn14_resolution_with_discrepancies_that_do_not_fit_is_rejected(
    overrides: dict[str, Any], match: str
) -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _DUPLICADO_1)
    # Act / Assert
    with pytest.raises(InvalidManualActionError, match=match):
        _do_resolve(uow, **overrides)
    assert _results(uow) == (_DUPLICADO_1,)
    assert _events(uow) == ()


class _Opaque:
    """A non-iterable value whose repr must not be echoed in the error message."""

    def __repr__(self) -> str:
        return "<segredo-do-chamador>"


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(None, id="none"),
        pytest.param(1, id="int"),
        pytest.param(_Opaque(), id="object"),
    ],
)
def test_rn12_rn30_resolution_with_non_iterable_discrepancies_is_rejected_before_any_lock(
    value: object,
) -> None:
    # Arrange
    uow = _SpyUnitOfWork()
    _seed(uow, _DUPLICADO_1)
    uow.calls.clear()
    # Act / Assert: a fixed message, without echoing the value
    with pytest.raises(InvalidManualActionError) as raised:
        _do_resolve(uow, new_status=DIVERGENTE, discrepancies=value)
    assert str(raised.value) == "discrepancies must be an iterable of DiscrepancyType"
    assert uow.calls == []
    assert _results(uow) == (_DUPLICADO_1,)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        pytest.param({"author": "sistema"}, "reserved", id="system-author"),
        pytest.param({"author": " SISTEMA\t"}, "reserved", id="system-author-case-and-spaces"),
        pytest.param({"author": ""}, "author", id="empty-author"),
        pytest.param(
            {"author": "\N{NO-BREAK SPACE}\N{EM SPACE}"}, "author", id="unicode-blank-author"
        ),
        pytest.param({"author": "a" * 129}, r"author.*128", id="author-129"),
        pytest.param({"author": "ana\x00"}, r"author.*NUL", id="author-nul"),
        pytest.param({"author": "ana\udc80"}, r"author.*UTF-8", id="author-surrogate"),
        pytest.param({"reason": ""}, "reason", id="empty-reason"),
        pytest.param({"reason": " \t\n"}, "reason", id="blank-reason"),
        pytest.param({"reason": "m" * 1001}, r"reason.*1000", id="reason-1001"),
        pytest.param({"reason": "motivo\x00"}, r"reason.*NUL", id="reason-nul"),
    ],
)
@pytest.mark.parametrize(("action", "original"), _ACTIONS)
def test_rn30_rn31_invalid_author_or_reason_is_rejected_before_any_lock_or_write(
    action: Callable[..., object],
    original: StoredReconciliationResult,
    overrides: dict[str, Any],
    match: str,
) -> None:
    # Arrange
    uow = _SpyUnitOfWork()
    _seed(uow, original)
    uow.calls.clear()
    # Act / Assert
    with pytest.raises(InvalidManualActionError, match=match):
        action(uow, **overrides)
    assert uow.calls == []
    assert _results(uow) == (original,)


@pytest.mark.parametrize(("action", "original"), _ACTIONS)
def test_rn30_rn31_author_of_128_and_reason_of_1000_characters_are_accepted(
    action: Callable[..., object], original: StoredReconciliationResult
) -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, original)
    # Act
    action(uow, author="a" * 128, reason="m" * 1000)
    # Assert
    (event,) = _events(uow)
    assert (event.author, event.reason) == ("a" * 128, "m" * 1000)


# ---------------------------------------------------------------- transaction (D6)


class _SpyUnitOfWork(FakeUnitOfWork):
    """Records, in order, the run lock, the repositories used and the commits."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    @property
    def reconciliation_results(self) -> InMemoryReconciliationResultRepository:
        self.calls.append("reconciliation_results")
        return super().reconciliation_results

    @property
    def audit_events(self) -> InMemoryAuditEventRepository:
        self.calls.append("audit_events")
        return super().audit_events

    def _new_reconciliation_run_lock(self) -> InMemoryReconciliationRunLock:
        calls = self.calls

        class _Lock(InMemoryReconciliationRunLock):
            def acquire(self) -> None:
                super().acquire()
                calls.append("run_lock")

        return _Lock()

    def commit(self) -> None:
        self.calls.append("commit")
        super().commit()


@pytest.mark.parametrize(("action", "original"), _ACTIONS)
def test_rn23_rn30_run_lock_is_taken_before_any_read_and_there_is_a_single_commit(
    action: Callable[..., object], original: StoredReconciliationResult
) -> None:
    # Arrange
    uow = _SpyUnitOfWork()
    _seed(uow, original)
    uow.calls.clear()
    # Act
    action(uow)
    # Assert: lock, then the results (read and add), then the event, then one commit
    assert uow.calls[0] == "run_lock"
    assert uow.calls.count("run_lock") == 1
    assert uow.calls.index("reconciliation_results") < uow.calls.index("audit_events")
    assert uow.calls.count("commit") == 1
    assert uow.calls[-1] == "commit"


@pytest.mark.parametrize(
    ("use_case_class", "original", "extra"),
    [
        pytest.param(AdjustResult, _DIVERGENTE_1, {}, id="adjustment"),
        pytest.param(ResolveDuplicate, _DUPLICADO_1, {"new_status": CONCILIADO}, id="resolution"),
        pytest.param(ReverseResult, _CONCILIADO_1, {}, id="reversal"),
    ],
)
def test_rn30_rn31_invalid_event_rolls_back_the_new_result(
    use_case_class: Callable[..., Any],
    original: StoredReconciliationResult,
    extra: dict[str, Any],
) -> None:
    # Arrange: a naive instant from the clock makes the event invalid (RN-40)
    uow = FakeUnitOfWork()
    _seed(uow, original)
    naive = FakeClock(datetime(2026, 12, 1, 9, 30))  # noqa: DTZ001
    use_case = use_case_class(uow, naive, SequentialIdGenerator(100))
    # Act / Assert
    with pytest.raises(InvalidAuditEventError, match="occurred_at"):
        use_case.execute(
            _id(1), reason=_REASON, author=_AUTHOR, correlation_id=_CORRELATION_ID, **extra
        )
    assert _results(uow) == (original,)
    assert _events(uow) == ()


class _StaleOnAddUnitOfWork(FakeUnitOfWork):
    """A concurrent writer stores a result of the key between the read and the insert."""

    def _new_reconciliation_result_repository(
        self, records: list[StoredReconciliationResult]
    ) -> InMemoryReconciliationResultRepository:
        class _Racing(InMemoryReconciliationResultRepository):
            def add(self, result: StoredReconciliationResult) -> None:
                if result.result_id == _id(100):
                    raise StaleReconciliationResultError("concurrent result")
                super().add(result)

        return _Racing(records)


def test_rn30_stale_error_on_insert_writes_nothing() -> None:
    # Arrange
    uow = _StaleOnAddUnitOfWork()
    _seed(uow, _DIVERGENTE_1)
    # Act / Assert
    with pytest.raises(StaleReconciliationResultError, match="concurrent"):
        _do_adjust(uow)
    assert _results(uow) == (_DIVERGENTE_1,)
    assert _events(uow) == ()


class _FailingCommitUnitOfWork(FakeUnitOfWork):
    """Fails the commit of the manual action (the seed commits before it is armed)."""

    armed = False

    def commit(self) -> None:
        if self.armed:
            raise RuntimeError("commit failed")
        super().commit()


def test_rn30_failed_commit_keeps_neither_the_result_nor_the_event() -> None:
    # Arrange
    uow = _FailingCommitUnitOfWork()
    _seed(uow, _DIVERGENTE_1)
    uow.armed = True
    # Act / Assert
    with pytest.raises(RuntimeError, match="commit failed"):
        _do_adjust(uow)
    uow.armed = False
    assert _results(uow) == (_DIVERGENTE_1,)
    assert _events(uow) == ()


# ---------------------------------------------------------------- reversal and the next run (D9)


def _seed_records(uow: FakeUnitOfWork, *records: object) -> None:
    with uow:
        uow.contracts.add(make_contract())
        for record in records:
            if record is _ENTRY:
                uow.ledger_entries.add(_ENTRY)
            else:
                uow.settlements.add(record)  # type: ignore[arg-type]
        uow.commit()


_ENTRY = make_ledger_entry()  # 2026-03-10, gross 100.00: expects 97.51 on 2026-03-12
_SETTLEMENT = make_settlement()  # ST-1, 97.51 on 2026-03-12: CONCILIADO with _ENTRY
_SECOND_SETTLEMENT = make_settlement(settlement_id="ST-2")


def _run(uow: FakeUnitOfWork, first_id: int) -> tuple[ReconciledKey, ...]:
    use_case = RunReconciliation(uow, FakeClock(_NOW), SequentialIdGenerator(first_id))
    return use_case.execute(_REFERENCE_DATE, _CORRELATION_ID)


def test_rn23_rn30_reversal_opens_pendente_that_the_next_run_reclassifies_with_new_data() -> None:
    # Arrange: CONCILIADO (result 1, event 2); then a second settlement arrives
    uow = FakeUnitOfWork()
    _seed_records(uow, _ENTRY, _SETTLEMENT)
    _run(uow, 1)
    with uow:
        uow.settlements.add(_SECOND_SETTLEMENT)
        uow.commit()
    flagged = _run(uow, 10)
    # Act: reverse (result 100, event 101), run again (result 20, event 21), resolve
    ReverseResult(uow, FakeClock(_NOW), SequentialIdGenerator(100)).execute(
        _id(1),
        reason="segunda liquidação recebida",
        author=_AUTHOR,
        correlation_id=_CORRELATION_ID,
    )
    rerun = _run(uow, 20)
    resolved = ResolveDuplicate(uow, FakeClock(_NOW), SequentialIdGenerator(300)).execute(
        _id(20),
        new_status=DIVERGENTE,
        discrepancies=(VALOR,),
        reason="ST-2 é cobrança indevida",
        author=_AUTHOR,
        correlation_id=_CORRELATION_ID,
    )
    # Assert
    assert flagged == (ReconciledKey(_KEY, CONCILIADO, KeyOutcome.FINALIZED_DIFFERS_FROM_ENGINE),)
    assert rerun == (ReconciledKey(_KEY, DUPLICADO, KeyOutcome.TRANSITIONED),)
    assert [(r.result_id, r.status, r.previous_result_id) for r in _results(uow)] == [
        (_id(1), CONCILIADO, None),
        (_id(100), PENDENTE, _id(1)),
        (_id(20), DUPLICADO, _id(100)),
        (_id(300), DIVERGENTE, _id(20)),
    ]
    assert resolved.discrepancies == (VALOR,)
    assert [
        (event.event_type, event.entity_id, event.previous_state, event.new_state)
        for event in _events(uow)
    ] == [
        (AuditEventType.TRANSICAO_AUTOMATICA, _id(1), None, CONCILIADO),
        (AuditEventType.ESTORNO, _id(100), CONCILIADO, PENDENTE),
        (AuditEventType.TRANSICAO_AUTOMATICA, _id(20), PENDENTE, DUPLICADO),
        (AuditEventType.RESOLUCAO, _id(300), DUPLICADO, DIVERGENTE),
    ]
    assert VerifyAuditChain(uow).execute() == _INTACT


def test_rn23_rn30_reversal_without_new_data_goes_back_to_the_same_status_on_the_next_run() -> None:
    # Arrange: CONCILIADO (result 1, event 2), reversed (result 100, event 101)
    uow = FakeUnitOfWork()
    _seed_records(uow, _ENTRY, _SETTLEMENT)
    _run(uow, 1)
    ReverseResult(uow, FakeClock(_NOW), SequentialIdGenerator(100)).execute(
        _id(1), reason="estorno por engano", author=_AUTHOR, correlation_id=_CORRELATION_ID
    )
    # Act: same data, same reference date (result 20, event 21)
    outcome = _run(uow, 20)
    # Assert: the PENDENTE is reclassified like any PENDENTE
    assert outcome == (ReconciledKey(_KEY, CONCILIADO, KeyOutcome.TRANSITIONED),)
    assert [(r.result_id, r.status) for r in _results(uow)] == [
        (_id(1), CONCILIADO),
        (_id(100), PENDENTE),
        (_id(20), CONCILIADO),
    ]
    last = _events(uow)[-1]
    assert (last.event_type, last.entity_id, last.previous_state, last.new_state) == (
        AuditEventType.TRANSICAO_AUTOMATICA,
        _id(20),
        PENDENTE,
        CONCILIADO,
    )


# ---------------------------------------------------------------- apply in an open unit of work
# (7c2, RN-22: the routes with ``Idempotency-Key`` run the action inside the transaction that
# claims the key; ADR-0018)


def test_rn30_correction_builders_fix_the_kind_and_the_new_status_of_each_action() -> None:
    # Act
    adjustment = AdjustResult.correction(reason=_REASON, author=_AUTHOR)
    resolution = ResolveDuplicate.correction(
        new_status=DIVERGENTE, discrepancies=[PRAZO, VALOR], reason=_REASON, author=_AUTHOR
    )
    reversal = ReverseResult.correction(reason=_REASON, author=_AUTHOR)
    # Assert
    assert adjustment == ManualCorrection(AuditEventType.AJUSTE, CONCILIADO, (), _REASON, _AUTHOR)
    assert resolution == ManualCorrection(
        AuditEventType.RESOLUCAO, DIVERGENTE, (VALOR, PRAZO), _REASON, _AUTHOR
    )
    assert reversal == ManualCorrection(AuditEventType.ESTORNO, PENDENTE, (), _REASON, _AUTHOR)


def test_rn30_resolution_builder_defaults_to_no_discrepancies() -> None:
    # Act
    resolution = ResolveDuplicate.correction(new_status=CONCILIADO, reason=_REASON, author=_AUTHOR)
    # Assert
    assert resolution.discrepancies == ()


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(lambda: AdjustResult.correction(reason=" ", author=_AUTHOR), id="adjust"),
        pytest.param(lambda: ReverseResult.correction(reason=_REASON, author="sistema"), id="rev"),
        pytest.param(
            lambda: ResolveDuplicate.correction(
                new_status=DIVERGENTE,
                discrepancies=None,  # type: ignore[arg-type]
                reason=_REASON,
                author=_AUTHOR,
            ),
            id="resolve-not-iterable",
        ),
        pytest.param(
            lambda: ResolveDuplicate.correction(
                new_status=CONCILIADO, discrepancies=[VALOR], reason=_REASON, author=_AUTHOR
            ),
            id="resolve-conciliado-with-discrepancy",
        ),
    ],
)
def test_rn30_rn31_correction_builders_reject_invalid_input_without_a_unit_of_work(
    build: Callable[[], ManualCorrection],
) -> None:
    # Act / Assert: no unit of work is involved at all
    with pytest.raises(InvalidManualActionError):
        build()


def _corrections() -> list[Any]:
    return [
        pytest.param(
            _adjust,
            AdjustResult.correction(reason=_REASON, author=_AUTHOR),
            _DIVERGENTE_1,
            CONCILIADO,
            id="adjustment",
        ),
        pytest.param(
            _resolve,
            ResolveDuplicate.correction(new_status=CONCILIADO, reason=_REASON, author=_AUTHOR),
            _DUPLICADO_1,
            CONCILIADO,
            id="resolution",
        ),
        pytest.param(
            _reverse,
            ReverseResult.correction(reason=_REASON, author=_AUTHOR),
            _CONCILIADO_1,
            PENDENTE,
            id="reversal",
        ),
    ]


@pytest.mark.parametrize(("factory", "correction", "original", "status"), _corrections())
def test_rn22_rn30_apply_runs_inside_an_open_unit_of_work_and_does_not_commit(
    factory: Callable[[FakeUnitOfWork], Any],
    correction: ManualCorrection,
    original: StoredReconciliationResult,
    status: ReconciliationStatus,
) -> None:
    # Arrange
    uow = _SpyUnitOfWork()
    _seed(uow, original)
    uow.calls.clear()
    # Act: the caller owns the transaction and leaves it without committing
    with uow:
        new = factory(uow).apply(uow, _id(1), correction, _CORRELATION_ID)
        seen = (uow.reconciliation_results.list_all(), uow.audit_events.list_all())
    # Assert: inside the transaction the result and the event exist; nothing was committed
    assert new == _result(100, status, previous=1)
    assert seen[0] == (original, new)
    assert [event.event_type for event in seen[1]] == [correction.kind]
    assert uow.calls[0] == "run_lock"
    assert "commit" not in uow.calls
    assert _results(uow) == (original,)
    assert _events(uow) == ()


@pytest.mark.parametrize(("factory", "correction", "original", "status"), _corrections())
def test_rn30_apply_followed_by_the_callers_commit_stores_result_and_event(
    factory: Callable[[FakeUnitOfWork], Any],
    correction: ManualCorrection,
    original: StoredReconciliationResult,
    status: ReconciliationStatus,
) -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, original)
    # Act
    with uow:
        new = factory(uow).apply(uow, _id(1), correction, _CORRELATION_ID)
        uow.commit()
    # Assert
    assert _results(uow) == (original, _result(100, status, previous=1))
    assert new.status is status
    (event,) = _events(uow)
    assert _transition(event)[:5] == (
        correction.kind,
        AuditEntityType.RESULTADO_CONCILIACAO,
        _id(100),
        original.status,
        status,
    )


def test_rn30_apply_with_an_unknown_id_raises_not_found() -> None:
    # Arrange
    uow = FakeUnitOfWork()
    _seed(uow, _DIVERGENTE_1)
    correction = AdjustResult.correction(reason=_REASON, author=_AUTHOR)
    # Act / Assert
    with uow, pytest.raises(ReconciliationResultNotFoundError):
        _adjust(uow).apply(uow, _id(77), correction, _CORRELATION_ID)
    assert _results(uow) == (_DIVERGENTE_1,)


def test_rn30_apply_of_a_forbidden_transition_raises_invalid_transition() -> None:
    # Arrange: a reversal of a DIVERGENTE
    uow = FakeUnitOfWork()
    _seed(uow, _DIVERGENTE_1)
    correction = ReverseResult.correction(reason=_REASON, author=_AUTHOR)
    # Act / Assert
    with uow, pytest.raises(InvalidTransitionError, match="RN-30"):
        _reverse(uow).apply(uow, _id(1), correction, _CORRELATION_ID)
    assert _results(uow) == (_DIVERGENTE_1,)


@pytest.mark.parametrize(
    ("factory", "correction"),
    [
        pytest.param(
            _adjust, ReverseResult.correction(reason=_REASON, author=_AUTHOR), id="adjust-estorno"
        ),
        pytest.param(
            _resolve, AdjustResult.correction(reason=_REASON, author=_AUTHOR), id="resolve-ajuste"
        ),
        pytest.param(
            _reverse,
            ResolveDuplicate.correction(new_status=CONCILIADO, reason=_REASON, author=_AUTHOR),
            id="reverse-resolucao",
        ),
    ],
)
def test_rn30_apply_refuses_a_correction_of_another_action_before_any_lock(
    factory: Callable[[FakeUnitOfWork], Any], correction: ManualCorrection
) -> None:
    # Arrange: a programming error, not a business one (it never comes from the input)
    uow = _SpyUnitOfWork()
    _seed(uow, _DIVERGENTE_1)
    uow.calls.clear()
    # Act / Assert
    with uow, pytest.raises(ValueError, match="does not match"):
        factory(uow).apply(uow, _id(1), correction, _CORRELATION_ID)
    assert "run_lock" not in uow.calls
    assert _results(uow) == (_DIVERGENTE_1,)
