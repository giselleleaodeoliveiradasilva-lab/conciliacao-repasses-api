"""Status transitions of a stored result and the manual corrections (RN-11 to RN-14, RN-30, RN-31).

`require_allowed_transition` is the RN-30 table, by kind of transition (the audit event type
that records it):

- ``TRANSICAO_AUTOMATICA`` (engine): ``PENDENTE`` -> ``CONCILIADO`` | ``DIVERGENTE`` |
  ``DUPLICADO``;
- ``AJUSTE`` (manual): ``DIVERGENTE`` -> ``CONCILIADO``;
- ``RESOLUCAO`` (manual): ``DUPLICADO`` -> ``CONCILIADO`` | ``DIVERGENTE``;
- ``ESTORNO`` (manual): ``CONCILIADO`` -> ``PENDENTE`` (a new cycle).

Any other transition raises `InvalidTransitionError`. A manual correction never changes the
original result: `corrected_result` builds a new one that points to it (RN-30). See ADR-0017.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from conciliacao.domain._validation import require_storable_text
from conciliacao.domain.audit import SYSTEM_AUTHOR, AuditEventType
from conciliacao.domain.errors import InvalidManualActionError, InvalidTransitionError
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult

MAX_AUTHOR_LENGTH = 128
"""Maximum length of the author of a manual action, in characters (code points)."""

MAX_REASON_LENGTH = 1_000
"""Maximum length of the reason of a manual action, in characters (code points)."""

_CONCILIADO = ReconciliationStatus.CONCILIADO
_DIVERGENTE = ReconciliationStatus.DIVERGENTE
_PENDENTE = ReconciliationStatus.PENDENTE
_DUPLICADO = ReconciliationStatus.DUPLICADO

_ALLOWED: Mapping[
    AuditEventType, Mapping[ReconciliationStatus, frozenset[ReconciliationStatus]]
] = {
    AuditEventType.TRANSICAO_AUTOMATICA: {
        _PENDENTE: frozenset({_CONCILIADO, _DIVERGENTE, _DUPLICADO}),
    },
    AuditEventType.AJUSTE: {_DIVERGENTE: frozenset({_CONCILIADO})},
    AuditEventType.RESOLUCAO: {_DUPLICADO: frozenset({_CONCILIADO, _DIVERGENTE})},
    AuditEventType.ESTORNO: {_CONCILIADO: frozenset({_PENDENTE})},
}

_DISCREPANCY_ORDER = tuple(DiscrepancyType)


def require_allowed_transition(
    kind: AuditEventType, previous: ReconciliationStatus, new: ReconciliationStatus
) -> None:
    """Accept only the transitions of the RN-30 table for `kind`.

    Args:
        kind: The kind of transition, as recorded by its audit event.
        previous: Status of the current result.
        new: Status of the new result.

    Raises:
        InvalidTransitionError: The transition is not in the table for `kind`.
    """
    if new not in _ALLOWED[kind].get(previous, frozenset()):
        raise InvalidTransitionError(
            f"{kind.value} does not allow the transition from {previous.value} to "
            f"{new.value} (RN-30)"
        )


def _require_text(name: str, value: object, max_length: int) -> None:
    # Blank includes Unicode spaces (`str.strip`), as for the audit event texts.
    if not isinstance(value, str) or not value.strip():
        raise InvalidManualActionError(f"{name} must be a non-blank str, got {value!r}")
    if len(value) > max_length:
        raise InvalidManualActionError(
            f"{name} must have at most {max_length} characters, got {len(value)}"
        )
    require_storable_text(name, value, InvalidManualActionError)


def _is_reserved_author(author: str) -> bool:
    """Whether `author` is the engine author, ignoring case and edge spaces (RN-31).

    Edge spaces are those of `str.strip` (Unicode spaces such as NBSP included), the same
    notion as the blank check. A presentation defense, not a security one: homoglyphs are not
    covered; what tells engine and manual events apart is the event type (`is_manual`).
    """
    return author.strip().casefold() == SYSTEM_AUTHOR.casefold()


def _canonical_discrepancies(
    status: ReconciliationStatus, value: object
) -> tuple[DiscrepancyType, ...]:
    """Check the discrepancies given for `status` and return them in the fixed order."""
    if not isinstance(value, tuple) or not all(isinstance(kind, DiscrepancyType) for kind in value):
        raise InvalidManualActionError(
            f"discrepancies must be a tuple of DiscrepancyType, got {value!r}"
        )
    if status is not _DIVERGENTE:
        # RN-11, RN-13: CONCILIADO and PENDENTE have no discrepancy.
        if value:
            raise InvalidManualActionError(f"discrepancies are not accepted for {status.value}")
        return ()
    if not value:
        raise InvalidManualActionError("DIVERGENTE needs at least one discrepancy (RN-12)")
    if len(set(value)) != len(value):
        raise InvalidManualActionError("discrepancies must not be repeated (RN-12)")
    if DiscrepancyType.DUPLICIDADE in value:
        raise InvalidManualActionError("DUPLICIDADE is not accepted when leaving DUPLICADO (RN-14)")
    if DiscrepancyType.VALOR in value and DiscrepancyType.MOEDA in value:
        # With MOEDA the amount is not compared, so VALOR is never recorded with it. Pair and
        # orphan types may be mixed: the resolution records the operator's judgment (ADR-0017).
        raise InvalidManualActionError(
            "VALOR is not accepted together with MOEDA: with MOEDA the amount is not "
            "compared (RN-12)"
        )
    return tuple(sorted(value, key=_DISCREPANCY_ORDER.index))


@dataclass(frozen=True, slots=True)
class ManualCorrection:
    """What a manual action states: kind, new status and content, reason and author (RN-30).

    Attributes:
        kind: ``AJUSTE``, ``RESOLUCAO`` or ``ESTORNO``.
        new_status: Status of the new result.
        discrepancies: Discrepancies of the new result: none for ``CONCILIADO`` and
            ``PENDENTE`` (RN-11, RN-13); for ``DIVERGENTE``, at least one, not repeated,
            never ``DUPLICIDADE`` (RN-14) and never ``VALOR`` together with ``MOEDA``
            (RN-12). Pair and orphan types may be mixed. Kept in the `DiscrepancyType` order.
        reason: Why: non-blank, at most `MAX_REASON_LENGTH` characters.
        author: Who: non-blank, at most `MAX_AUTHOR_LENGTH` characters and never
            `SYSTEM_AUTHOR`, reserved for the engine (RN-31), compared ignoring case and edge
            spaces.

    Reason and author are kept as given (no trimming); both must be storable text (no NUL,
    encodable in UTF-8). Whether the transition itself is allowed depends on the current
    result and is checked by `corrected_result`.

    Raises:
        InvalidManualActionError: If any field is invalid.
    """

    kind: AuditEventType
    new_status: ReconciliationStatus
    discrepancies: tuple[DiscrepancyType, ...]
    reason: str
    author: str

    def __post_init__(self) -> None:
        if not isinstance(self.kind, AuditEventType) or not self.kind.is_manual:
            raise InvalidManualActionError(
                f"kind must be a manual AuditEventType, got {self.kind!r}"
            )
        if not isinstance(self.new_status, ReconciliationStatus):
            raise InvalidManualActionError(
                f"new_status must be a ReconciliationStatus, got {self.new_status!r}"
            )
        canonical = _canonical_discrepancies(self.new_status, self.discrepancies)
        object.__setattr__(self, "discrepancies", canonical)
        _require_text("reason", self.reason, MAX_REASON_LENGTH)
        _require_text("author", self.author, MAX_AUTHOR_LENGTH)
        if _is_reserved_author(self.author):
            raise InvalidManualActionError(
                f"author {SYSTEM_AUTHOR!r} is reserved for the engine (RN-31)"
            )


def corrected_result(
    current: StoredReconciliationResult, correction: ManualCorrection, result_id: UUID
) -> StoredReconciliationResult:
    """Build the new result of a manual correction of `current` (RN-30).

    The new result has the key and the reference date of `current` and points to it; the
    original is never changed.

    Raises:
        InvalidTransitionError: The RN-30 table does not allow the kind of `correction` from
            the status of `current` to its new status.
    """
    require_allowed_transition(correction.kind, current.status, correction.new_status)
    return StoredReconciliationResult(
        result_id=result_id,
        key=current.key,
        status=correction.new_status,
        discrepancies=correction.discrepancies,
        reference_date=current.reference_date,
        previous_result_id=current.result_id,
    )
