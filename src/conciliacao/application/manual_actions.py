"""Manual actions on a stored result: `AdjustResult`, `ResolveDuplicate` and `ReverseResult`
(RN-11 to RN-14, RN-22, RN-23, RN-30 to RN-33; ADR-0017, ADR-0018).

A finalized result is never changed (RN-30): a manual action stores a new result that points
to the original and records the action as an audit event, with reason and author:

- adjustment (``AJUSTE``): ``DIVERGENTE`` -> ``CONCILIADO``;
- resolution (``RESOLUCAO``): ``DUPLICADO`` -> ``CONCILIADO`` | ``DIVERGENTE``; the
  resolution does not say which settlement is accepted, the reason documents it;
- reversal (``ESTORNO``): ``CONCILIADO`` -> ``PENDENTE``, a new cycle that the next
  reconciliation run reclassifies with the current data, as any ``PENDENTE`` (RN-23).

Only the current result of its key may be corrected. The three use cases share one core
(`_ManualAction`); the transition table lives in the domain (`require_allowed_transition`).

Each use case runs in one of two ways (ADR-0018), with the same behavior:

- `execute`: validates the input, opens its own unit of work, applies the action and
  commits;
- `correction` then `apply`: the caller builds the validated `ManualCorrection` first (before
  any lock or ``Idempotency-Key`` claim, D5 of ADR-0017) and applies it inside a unit of work
  it already opened, without committing. The routes with ``Idempotency-Key`` use it (RN-22):
  `RunIdempotently` owns that transaction.
"""

from collections.abc import Iterable
from typing import ClassVar
from uuid import UUID

from conciliacao.application.audit import AppendAuditEvent, NewAuditEvent
from conciliacao.application.ports import Clock, IdGenerator, UnitOfWork
from conciliacao.domain.audit import AuditEntityType, AuditEventType
from conciliacao.domain.errors import (
    InvalidManualActionError,
    ReconciliationResultNotFoundError,
    StaleReconciliationResultError,
)
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from conciliacao.domain.transitions import ManualCorrection, corrected_result


def _as_tuple(discrepancies: Iterable[DiscrepancyType]) -> tuple[DiscrepancyType, ...]:
    """Collect the given discrepancies; the elements are checked by `ManualCorrection`.

    Raises:
        InvalidManualActionError: `discrepancies` is not iterable (fixed message, the value
            is not echoed).
    """
    try:
        return tuple(discrepancies)
    except TypeError as cause:
        raise InvalidManualActionError(
            "discrepancies must be an iterable of DiscrepancyType"
        ) from cause


class _ManualAction:
    """Core of the manual actions: one new result and one manual event, in one transaction.

    Steps (the input was already validated by `ManualCorrection`, before any lock):

    1. take the run lock (`ReconciliationRunLock`) before any read, so the action waits for
       a reconciliation run in progress (and vice versa); the audit chain lock is taken
       afterwards by `AppendAuditEvent`, always in this order (ADR-0015). With an
       ``Idempotency-Key``, the row of the key was already claimed before both (ADR-0018);
    2. read the result by its id (`ReconciliationResultNotFoundError` if there is none) and
       the current result of its key (`StaleReconciliationResultError` if it is not the
       current one);
    3. check the RN-30 transition and build the new result (`corrected_result`): same key and
       reference date, pointing to the original;
    4. store it and append the manual event about it (``entity_id`` = the new ``result_id``,
       previous state = the original status, reason, author and correlation id; RN-31);
    5. commit once (`execute`), or leave the commit to the caller (`apply`). Any error
       leaves the unit of work without commit: nothing is kept.
    """

    _KIND: ClassVar[AuditEventType]
    """Kind of event of the action; `apply` refuses a correction of another kind."""

    def __init__(self, uow: UnitOfWork, clock: Clock, ids: IdGenerator) -> None:
        self._uow = uow
        self._ids = ids
        self._append = AppendAuditEvent(clock, ids)

    def apply(
        self,
        transaction: UnitOfWork,
        result_id: UUID,
        correction: ManualCorrection,
        correlation_id: UUID,
    ) -> StoredReconciliationResult:
        """Apply `correction` to the current result `result_id` inside the open `transaction`.

        Does not commit: the caller owns the transaction (e.g. `RunIdempotently`, RN-22).
        `correction` must come from the `correction` builder of the same use case.

        Returns:
            The new result (already added to `transaction`).

        Raises:
            ValueError: `correction` is of another action (a programming error, never the
                input); raised before any lock.
            ReconciliationResultNotFoundError: No result has `result_id`.
            StaleReconciliationResultError: The result is not the current one of its key.
            InvalidTransitionError: RN-30 does not allow it from the status of the result.
        """
        if correction.kind is not self._KIND:
            raise ValueError(
                f"the correction kind {correction.kind.value} does not match the action "
                f"{self._KIND.value}"
            )
        transaction.reconciliation_run_lock.acquire()
        original = transaction.reconciliation_results.find_by_id(result_id)
        if original is None:
            raise ReconciliationResultNotFoundError(f"reconciliation result {result_id} not found")
        current = transaction.reconciliation_results.current(original.key)
        if current is None or current.result_id != original.result_id:
            raise StaleReconciliationResultError(
                f"reconciliation result {result_id} is not the current result of its key"
            )
        new = corrected_result(original, correction, self._ids.new_id())
        transaction.reconciliation_results.add(new)
        self._append.apply(
            transaction,
            NewAuditEvent(
                event_type=correction.kind,
                entity_type=AuditEntityType.RESULTADO_CONCILIACAO,
                entity_id=new.result_id,
                previous_state=original.status,
                new_state=new.status,
                reason=correction.reason,
                author=correction.author,
                correlation_id=correlation_id,
            ),
        )
        return new

    def _execute(
        self, result_id: UUID, correction: ManualCorrection, correlation_id: UUID
    ) -> StoredReconciliationResult:
        """Open the unit of work, `apply` and commit once."""
        with self._uow as uow:
            new = self.apply(uow, result_id, correction, correlation_id)
            uow.commit()
        return new


class AdjustResult(_ManualAction):
    """Use case: manual adjustment of a ``DIVERGENTE`` result to ``CONCILIADO`` (RN-30)."""

    _KIND = AuditEventType.AJUSTE

    @staticmethod
    def correction(*, reason: str, author: str) -> ManualCorrection:
        """The validated adjustment: ``CONCILIADO`` without discrepancies (RN-11).

        Raises:
            InvalidManualActionError: Invalid reason or author (nothing locked nor read).
        """
        return ManualCorrection(
            kind=AuditEventType.AJUSTE,
            new_status=ReconciliationStatus.CONCILIADO,
            discrepancies=(),
            reason=reason,
            author=author,
        )

    def execute(
        self, result_id: UUID, *, reason: str, author: str, correlation_id: UUID
    ) -> StoredReconciliationResult:
        """Adjust the current result `result_id` and return the new ``CONCILIADO`` result.

        The new result has no discrepancies (RN-11); the event is an ``AJUSTE``.

        Raises:
            InvalidManualActionError: Invalid input, checked before any lock or read.
            ReconciliationResultNotFoundError: No result has `result_id`.
            StaleReconciliationResultError: The result is not the current one of its key.
            InvalidTransitionError: RN-30 does not allow it from the status of the result.
        """
        correction = self.correction(reason=reason, author=author)
        return self._execute(result_id, correction, correlation_id)


class ResolveDuplicate(_ManualAction):
    """Use case: manual resolution of a ``DUPLICADO`` result (RN-14, RN-30).

    The resolution does not say which settlement of the group is accepted; the reason
    documents the choice (ADR-0017).
    """

    _KIND = AuditEventType.RESOLUCAO

    @staticmethod
    def correction(
        *,
        new_status: ReconciliationStatus,
        discrepancies: Iterable[DiscrepancyType] = (),
        reason: str,
        author: str,
    ) -> ManualCorrection:
        """The validated resolution into `new_status`; arguments as in `execute`.

        Raises:
            InvalidManualActionError: Invalid discrepancies (a non-iterable value included),
                reason or author (nothing locked nor read).
        """
        return ManualCorrection(
            kind=AuditEventType.RESOLUCAO,
            new_status=new_status,
            discrepancies=_as_tuple(discrepancies),
            reason=reason,
            author=author,
        )

    def execute(
        self,
        result_id: UUID,
        *,
        new_status: ReconciliationStatus,
        discrepancies: Iterable[DiscrepancyType] = (),
        reason: str,
        author: str,
        correlation_id: UUID,
    ) -> StoredReconciliationResult:
        """Resolve the current result `result_id` into `new_status` and return the new result.

        Args:
            result_id: The current ``DUPLICADO`` result.
            new_status: ``CONCILIADO`` or ``DIVERGENTE``; any other raises
                `InvalidTransitionError`.
            discrepancies: For ``DIVERGENTE``, at least one, not repeated, never
                ``DUPLICIDADE`` (RN-14) and never ``VALOR`` together with ``MOEDA``
                (RN-12), stored in the `DiscrepancyType` order; for ``CONCILIADO``, none
                (RN-11). Otherwise (including a non-iterable value)
                `InvalidManualActionError`.
            reason: Why (non-blank, at most 1,000 characters).
            author: Who (non-blank, at most 128 characters, never ``sistema``, ignoring case
                and edge spaces).
            correlation_id: Correlation id stored in the ``RESOLUCAO`` event (RN-31).

        Raises:
            InvalidManualActionError: Invalid input, checked before any lock or read.
            ReconciliationResultNotFoundError: No result has `result_id`.
            StaleReconciliationResultError: The result is not the current one of its key.
            InvalidTransitionError: RN-30 does not allow it from the status of the result.
        """
        correction = self.correction(
            new_status=new_status, discrepancies=discrepancies, reason=reason, author=author
        )
        return self._execute(result_id, correction, correlation_id)


class ReverseResult(_ManualAction):
    """Use case: manual reversal of a ``CONCILIADO`` result, a new cycle from ``PENDENTE``.

    The next reconciliation run reclassifies the ``PENDENTE`` with the current data, as any
    ``PENDENTE``; without new data it goes back to the same status, with a new result and a
    ``TRANSICAO_AUTOMATICA`` event (the first item of RN-23 does not apply: the reversal opened a
    new cycle) (RN-23, RN-30).
    """

    _KIND = AuditEventType.ESTORNO

    @staticmethod
    def correction(*, reason: str, author: str) -> ManualCorrection:
        """The validated reversal: ``PENDENTE`` without discrepancies (RN-13).

        Raises:
            InvalidManualActionError: Invalid reason or author (nothing locked nor read).
        """
        return ManualCorrection(
            kind=AuditEventType.ESTORNO,
            new_status=ReconciliationStatus.PENDENTE,
            discrepancies=(),
            reason=reason,
            author=author,
        )

    def execute(
        self, result_id: UUID, *, reason: str, author: str, correlation_id: UUID
    ) -> StoredReconciliationResult:
        """Reverse the current result `result_id` and return the new ``PENDENTE`` result.

        The new result has no discrepancies (RN-13); the event is an ``ESTORNO``.

        Raises:
            InvalidManualActionError: Invalid input, checked before any lock or read.
            ReconciliationResultNotFoundError: No result has `result_id`.
            StaleReconciliationResultError: The result is not the current one of its key.
            InvalidTransitionError: RN-30 does not allow it from the status of the result.
        """
        correction = self.correction(reason=reason, author=author)
        return self._execute(result_id, correction, correlation_id)
