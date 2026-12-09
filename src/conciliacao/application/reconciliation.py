"""Use case `RunReconciliation`: persist the engine result of every key (RN-13 to RN-17,
RN-23, RN-30 to RN-33, RN-40; ADR-0015); `ListReconciliationResults`, which reads the
current result of every key (RN-16, RN-30; ADR-0016); and `GetReconciliationResult`, which
reads one result by its id, current or not (RN-30; ADR-0018).

The engine (`reconcile`) is pure and knows nothing about stored results nor audit. This use
case compares its result for each key with the current stored result of the key and writes
only what RN-23 and RN-30 allow (current stored result / engine result -> written, outcome):

- none / ``PENDENTE`` -> the first result, without event (no transition), `CREATED`;
- none / finalized -> the first result and an event from no state, `CREATED`;
- ``PENDENTE`` / ``PENDENTE`` -> nothing, `UNCHANGED`;
- ``PENDENTE`` / finalized -> a new result pointing to it and an event from ``PENDENTE``,
  `TRANSITIONED`;
- finalized / same content -> nothing, `UNCHANGED`;
- finalized / other content -> nothing (RN-30), `FINALIZED_DIFFERS_FROM_ENGINE`.

"Finalized" is ``CONCILIADO``, ``DIVERGENTE`` or ``DUPLICADO`` (RN-30); "content" is the
status and the discrepancies. ``PENDENTE`` never has discrepancies (RN-13), so a pending key
that stays pending has nothing new to record.
"""

from dataclasses import dataclass
from datetime import date
from enum import Enum
from uuid import UUID

from conciliacao.application.audit import AppendAuditEvent, NewAuditEvent
from conciliacao.application.ports import Clock, IdGenerator, UnitOfWork
from conciliacao.domain.audit import SYSTEM_AUTHOR, AuditEntityType, AuditEventType
from conciliacao.domain.errors import (
    InvalidReferenceDateError,
    ReconciliationResultNotFoundError,
)
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import (
    ReconciliationResult,
    ReconciliationStatus,
    reconcile,
)
from conciliacao.domain.settlement_calendar import CalendarDaysCalendar
from conciliacao.domain.stored_result import StoredReconciliationResult
from conciliacao.domain.transitions import require_allowed_transition


class KeyOutcome(Enum):
    """What a reconciliation run did with one key (ADR-0015)."""

    CREATED = "CREATED"
    """The key had no stored result: the engine result was stored as its first one."""
    TRANSITIONED = "TRANSITIONED"
    """The current result was ``PENDENTE`` and the engine finalized it (RN-23, RN-30)."""
    UNCHANGED = "UNCHANGED"
    """Nothing was written: pending stays pending, or finalized equals the engine (RN-23)."""
    FINALIZED_DIFFERS_FROM_ENGINE = "FINALIZED_DIFFERS_FROM_ENGINE"
    """The current result is finalized and the engine now classifies the key otherwise
    (status or discrepancies); nothing was written (RN-30)."""


@dataclass(frozen=True, slots=True)
class ReconciledKey:
    """Outcome of a reconciliation run for one key.

    Attributes:
        key: The ``(source, transaction_id)``.
        status: The status of the current stored result after the run.
        outcome: What the run did with the key.
    """

    key: MatchKey
    status: ReconciliationStatus
    outcome: KeyOutcome


_PENDENTE = ReconciliationStatus.PENDENTE


class RunReconciliation:
    """Reconcile every key at a reference date and persist the changes, in one transaction.

    Steps, in a single unit of work:

    1. take the run lock (`ReconciliationRunLock`) before any read, so concurrent runs are
       serialized and each one sees what the previous one committed (RN-23); the audit
       chain lock is taken afterwards by `AppendAuditEvent`, always in this order;
    2. read every ledger entry, settlement and contract and call `reconcile` with
       `CalendarDaysCalendar` (RN-17);
    3. for each engine result, in key order (RN-16), apply the table of the module
       docstring; every event is a ``TRANSICAO_AUTOMATICA`` by `SYSTEM_AUTHOR`, without
       reason, about the new result (``entity_id`` = its ``result_id``), with the given
       correlation id (RN-31, RN-33);
    4. commit once. Any error (engine, `StaleReconciliationResultError`, invalid event, ...)
       leaves the unit of work without commit, so nothing of the run is kept.
    """

    def __init__(self, uow: UnitOfWork, clock: Clock, ids: IdGenerator) -> None:
        self._uow = uow
        self._ids = ids
        self._append = AppendAuditEvent(clock, ids)

    def execute(self, reference_date: date, correlation_id: UUID) -> tuple[ReconciledKey, ...]:
        """Run the reconciliation at `reference_date` and return the outcome of every key.

        Args:
            reference_date: Business date of the run (RN-13); a plain `date`, never taken
                from the clock (RN-16, RN-40).
            correlation_id: Correlation id of the request, stored in every event (RN-31).

        Returns:
            One `ReconciledKey` per key known to the engine, in key order (RN-16).

        Raises:
            InvalidReferenceDateError: `reference_date` is not a plain `date` (RN-40).
            StaleReconciliationResultError: A concurrent writer stored a result of a key
                meanwhile (RN-30); nothing is written.
            DomainError: Any error of the engine or of the events; nothing is written.
        """
        # `type(...) is date`: a `datetime` is a `date` subclass and is rejected (RN-40).
        if type(reference_date) is not date:
            raise InvalidReferenceDateError(
                f"reference_date must be a date, got {type(reference_date).__name__}"
            )
        with self._uow as uow:
            uow.reconciliation_run_lock.acquire()
            results = reconcile(
                uow.settlements.list_all(),
                uow.ledger_entries.list_all(),
                uow.contracts.list_all(),
                CalendarDaysCalendar(),
                reference_date,
            )
            outcome = tuple(
                self._apply(uow, result, reference_date, correlation_id) for result in results
            )
            uow.commit()
        return outcome

    def _apply(
        self,
        uow: UnitOfWork,
        result: ReconciliationResult,
        reference_date: date,
        correlation_id: UUID,
    ) -> ReconciledKey:
        """Compare `result` with the current stored result of its key and write (or not)."""
        current = uow.reconciliation_results.current(result.key)
        if current is None:
            self._store(uow, result, reference_date, correlation_id, previous=None)
            return ReconciledKey(result.key, result.status, KeyOutcome.CREATED)
        if current.status is _PENDENTE:
            if result.status is _PENDENTE:
                return ReconciledKey(result.key, _PENDENTE, KeyOutcome.UNCHANGED)
            self._store(uow, result, reference_date, correlation_id, previous=current)
            return ReconciledKey(result.key, result.status, KeyOutcome.TRANSITIONED)
        # RN-23, RN-30: a finalized result is never changed by the engine.
        same = (current.status, current.discrepancies) == (result.status, result.discrepancies)
        outcome = KeyOutcome.UNCHANGED if same else KeyOutcome.FINALIZED_DIFFERS_FROM_ENGINE
        return ReconciledKey(result.key, current.status, outcome)

    def _store(
        self,
        uow: UnitOfWork,
        result: ReconciliationResult,
        reference_date: date,
        correlation_id: UUID,
        *,
        previous: StoredReconciliationResult | None,
    ) -> None:
        """Store `result` after `previous`; a finalized status also gets its event (RN-31).

        A first ``PENDENTE`` result gets no event: there was no transition. The only other
        case reaching here is ``PENDENTE`` (or none) to a finalized status, the automatic
        transition allowed by RN-30, confirmed against the domain table
        (`require_allowed_transition`).
        """
        stored = StoredReconciliationResult(
            result_id=self._ids.new_id(),
            key=result.key,
            status=result.status,
            discrepancies=result.discrepancies,
            reference_date=reference_date,
            previous_result_id=None if previous is None else previous.result_id,
        )
        if previous is not None:
            # Always allowed here (see `_apply`); the RN-30 table is the single source.
            require_allowed_transition(
                AuditEventType.TRANSICAO_AUTOMATICA, previous.status, stored.status
            )
        uow.reconciliation_results.add(stored)
        if stored.status is _PENDENTE:
            return
        self._append.apply(
            uow,
            NewAuditEvent(
                event_type=AuditEventType.TRANSICAO_AUTOMATICA,
                entity_type=AuditEntityType.RESULTADO_CONCILIACAO,
                entity_id=stored.result_id,
                previous_state=None if previous is None else previous.status,
                new_state=stored.status,
                reason=None,
                author=SYSTEM_AUTHOR,
                correlation_id=correlation_id,
            ),
        )


class ListReconciliationResults:
    """Use case: read the current result of every key, without filters (RN-16, RN-30)."""

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    def execute(self) -> tuple[StoredReconciliationResult, ...]:
        """Return the current (most recent) stored result of each key, in key order.

        The older results of a key stay stored (RN-30) but are not returned. They are told
        apart from `ReconciliationResultRepository.list_all`, in insertion order: the last
        result of a key there is its current one, the same that
        `ReconciliationResultRepository.current` returns.
        """
        with self._uow as uow:
            history = uow.reconciliation_results.list_all()
        current: dict[MatchKey, StoredReconciliationResult] = {}
        for result in history:
            current[result.key] = result  # a later result of the key replaces the earlier
        return tuple(current[key] for key in sorted(current))


class GetReconciliationResult:
    """Use case: read one stored result by its id, current or not (RN-30; ADR-0018).

    A corrected result stays preserved and consultable (RN-30), so the result is returned
    whether or not it is still the current one of its key.
    """

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    def execute(self, result_id: UUID) -> StoredReconciliationResult:
        """Return the stored result `result_id`.

        Raises:
            ReconciliationResultNotFoundError: No result has `result_id`.
        """
        with self._uow as uow:
            result = uow.reconciliation_results.find_by_id(result_id)
        if result is None:
            raise ReconciliationResultNotFoundError(f"reconciliation result {result_id} not found")
        return result
