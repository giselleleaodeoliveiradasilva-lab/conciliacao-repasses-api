"""Persisted reconciliation result: one immutable row of the history of a key (RN-30).

A `ReconciliationResult` produced by the engine says how a key is classified now; a
`StoredReconciliationResult` is what was recorded for the key at a reference date. The
history of a key is linear and append-only: the first result has no previous one, every new
result points to the previous (then current) result of the same key, and no result is ever
changed or removed (RN-30, RN-32, RN-34). The current result of a key is the most recent one.

The records of the group (ledger entry and settlements) are not linked here: they are
found by the key, since they are unique by business key and never changed nor deleted
(RN-21, RN-34). See ADR-0014.
"""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from conciliacao.domain._validation import require_non_blank_str, require_plain_date
from conciliacao.domain.errors import InvalidReconciliationResultError
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus

_DISCREPANCY_ORDER = tuple(DiscrepancyType)


def _require_discrepancies(value: object) -> None:
    if not isinstance(value, tuple) or not all(isinstance(kind, DiscrepancyType) for kind in value):
        raise InvalidReconciliationResultError(
            f"discrepancies must be a tuple of DiscrepancyType, got {value!r}"
        )
    # Fixed order and no repetition (RN-12): exactly the declaration order of the enum.
    positions = [_DISCREPANCY_ORDER.index(kind) for kind in value]
    if positions != sorted(set(positions)):
        raise InvalidReconciliationResultError(
            "discrepancies must be unique and in the DiscrepancyType declaration order, "
            f"got {[kind.value for kind in value]}"
        )


@dataclass(frozen=True, slots=True)
class StoredReconciliationResult:
    """Immutable recorded classification of one match key (RN-30).

    Attributes:
        result_id: Identifier of this result (UUID4 from the identifier port).
        key: The classified ``(source, transaction_id)``.
        status: The recorded status.
        discrepancies: Every discrepancy recorded (RN-12), unique and in the
            `DiscrepancyType` declaration order; may be empty.
        reference_date: Reference date of the reconciliation that produced it (RN-13).
        previous_result_id: The previous result of the same key, or ``None`` for the first.

    Raises:
        InvalidReconciliationResultError: If a field has the wrong type, a key part is
            blank, the discrepancies are repeated or out of order, `reference_date` is not a
            plain `date` (RN-40) or the result points to itself as its previous one.
    """

    result_id: UUID
    key: MatchKey
    status: ReconciliationStatus
    discrepancies: tuple[DiscrepancyType, ...]
    reference_date: date
    previous_result_id: UUID | None

    def __post_init__(self) -> None:
        if not isinstance(self.result_id, UUID):
            raise InvalidReconciliationResultError(
                f"result_id must be a UUID, got {type(self.result_id).__name__}"
            )
        if not isinstance(self.key, MatchKey):
            raise InvalidReconciliationResultError(
                f"key must be a MatchKey, got {type(self.key).__name__}"
            )
        require_non_blank_str("key.source", self.key.source, InvalidReconciliationResultError)
        require_non_blank_str(
            "key.transaction_id", self.key.transaction_id, InvalidReconciliationResultError
        )
        if not isinstance(self.status, ReconciliationStatus):
            raise InvalidReconciliationResultError(
                f"status must be a ReconciliationStatus, got {self.status!r}"
            )
        _require_discrepancies(self.discrepancies)
        require_plain_date("reference_date", self.reference_date, InvalidReconciliationResultError)
        if self.previous_result_id is not None and not isinstance(self.previous_result_id, UUID):
            raise InvalidReconciliationResultError(
                "previous_result_id must be a UUID or None, got "
                f"{type(self.previous_result_id).__name__}"
            )
        if self.previous_result_id == self.result_id:
            raise InvalidReconciliationResultError("previous_result_id must not be the result_id")
