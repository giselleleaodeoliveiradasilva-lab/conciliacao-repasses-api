"""Audit trail with chained hash: canonical JSON, append and verification (RN-31 to RN-33).

The hash is computed here, in the application, inside the transaction that persists the
event; the reconciliation engine knows nothing about audit nor hashes (RN-33, ADR-0004).

Canonical JSON of an event (RN-33, ADR-0014): every field except ``hash``, as one JSON
object with sorted keys, no spaces and UTF-8 text (no ``\\uXXXX`` escapes for non-ASCII
characters); enums as their values, UUIDs in the lowercase hyphenated form, the instant in
ISO 8601 UTC with microseconds and the ``Z`` suffix (``2026-11-30T12:34:56.123456Z``) and
absent values as explicit ``null``. Then::

    hash = SHA-256(UTF-8(previous_hash + canonical JSON)), as 64 lowercase hex characters.

The chain is single and global; appends are serialized by the repository
(`AuditEventRepository.last_for_append`) until the transaction ends.
"""

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC
from enum import Enum
from uuid import UUID

from conciliacao.application.ports import Clock, IdGenerator, UnitOfWork, UnreadableAuditEvent
from conciliacao.domain.audit import (
    GENESIS_HASH,
    AuditEntityType,
    AuditEvent,
    AuditEventType,
)
from conciliacao.domain.reconciliation import ReconciliationStatus


def canonical_json(event: AuditEvent) -> str:
    """Return the canonical JSON of `event`: every field except `hash` (RN-33).

    Sorted keys, no spaces, non-ASCII characters kept as such (encoded in UTF-8 by
    `audit_event_hash`), enums as values, UUIDs as lowercase hyphenated strings, the instant
    as ISO 8601 UTC with microseconds and ``Z``, and ``null`` for absent values.
    """
    # `isoformat` always writes 4 year digits (``strftime("%Y")`` does not on every platform).
    instant = event.occurred_at.astimezone(UTC).replace(tzinfo=None)
    fields = {
        "author": event.author,
        "correlation_id": str(event.correlation_id),
        "entity_id": str(event.entity_id),
        "entity_type": event.entity_type.value,
        "event_id": str(event.event_id),
        "event_type": event.event_type.value,
        "new_state": event.new_state.value,
        "occurred_at": instant.isoformat(timespec="microseconds") + "Z",
        "previous_hash": event.previous_hash,
        "previous_state": None if event.previous_state is None else event.previous_state.value,
        "reason": event.reason,
    }
    return json.dumps(fields, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def audit_event_hash(event: AuditEvent) -> str:
    """Return ``SHA-256(previous_hash + canonical JSON)`` of `event` (RN-33).

    The stored `event.hash` is not part of the input, so the result is what the stored hash
    must be.
    """
    payload = event.previous_hash + canonical_json(event)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class NewAuditEvent:
    """What the caller states about a transition; the rest is filled by `AppendAuditEvent`.

    Attributes mirror `AuditEvent` (RN-31); the identifier, the instant and the hashes are
    not given: they come from the `IdGenerator` and `Clock` ports and from the chain.
    """

    event_type: AuditEventType
    entity_type: AuditEntityType
    entity_id: UUID
    previous_state: ReconciliationStatus | None
    new_state: ReconciliationStatus
    reason: str | None
    author: str
    correlation_id: UUID


class AppendAuditEvent:
    """Append an event to the single audit chain, inside an open unit of work (RN-31, RN-33).

    Used by the use cases that change state (reconciliation, adjustment, resolution,
    reversal), in the same transaction as the change: this class never commits. Steps:

    1. `AuditEventRepository.last_for_append` serializes appends until the transaction ends
       (in PostgreSQL, ``pg_advisory_xact_lock``) and returns the last event;
    2. the new event takes its identifier from `IdGenerator`, its instant from `Clock` and,
       as `previous_hash`, the hash of the last event (64 zeros for the first one);
    3. the hash is computed (`audit_event_hash`) and the event is stored.

    The domain validates the event (e.g. a manual event without reason, or a naive instant
    from the clock, raises `InvalidAuditEventError` and nothing is stored).
    """

    def __init__(self, clock: Clock, ids: IdGenerator) -> None:
        self._clock = clock
        self._ids = ids

    def apply(self, uow: UnitOfWork, new: NewAuditEvent) -> AuditEvent:
        """Chain, hash and store `new` in the already open `uow`, without committing.

        Raises:
            InvalidAuditEventError: The event is invalid (RN-30, RN-31, RN-40).
        """
        last = uow.audit_events.last_for_append()
        previous_hash = GENESIS_HASH if last is None else last.hash
        draft = AuditEvent(
            event_id=self._ids.new_id(),
            event_type=new.event_type,
            entity_type=new.entity_type,
            entity_id=new.entity_id,
            previous_state=new.previous_state,
            new_state=new.new_state,
            reason=new.reason,
            author=new.author,
            occurred_at=self._clock.now(),
            correlation_id=new.correlation_id,
            previous_hash=previous_hash,
            # Placeholder in a valid format: `audit_event_hash` never reads it.
            hash=GENESIS_HASH,
        )
        event = replace(draft, hash=audit_event_hash(draft))
        uow.audit_events.add(event)
        return event


class AuditChainIssue(Enum):
    """Why an event breaks the chain (RN-33)."""

    INVALID_GENESIS = "INVALID_GENESIS"
    """The first event does not have the 64 zeros as `previous_hash`."""
    PREVIOUS_HASH_MISMATCH = "PREVIOUS_HASH_MISMATCH"
    """`previous_hash` is not the stored hash of the event before it."""
    HASH_MISMATCH = "HASH_MISMATCH"
    """The stored hash is not the hash recomputed from the event content."""
    INVALID_CONTENT = "INVALID_CONTENT"
    """The stored row cannot be read as a valid event (e.g. tampered outside the domain)."""


@dataclass(frozen=True, slots=True)
class AuditChainVerification:
    """Outcome of the chain verification (RN-33).

    Attributes:
        intact: ``True`` when every event is consistent (also for an empty chain).
        event_id: The first inconsistent event, or ``None`` when intact.
        position: Its 1-based position in insertion order, or ``None`` when intact.
        issue: Why it is inconsistent, or ``None`` when intact.
    """

    intact: bool
    event_id: UUID | None
    position: int | None
    issue: AuditChainIssue | None


_INTACT = AuditChainVerification(intact=True, event_id=None, position=None, issue=None)


def verify_audit_chain(
    events: Iterable[AuditEvent | UnreadableAuditEvent],
) -> AuditChainVerification:
    """Recompute the chain of `events`, in the given (insertion) order (RN-33).

    For each event, in order: it must be readable (an `UnreadableAuditEvent` is reported as
    `INVALID_CONTENT`); its `previous_hash` must be the 64 zeros (first event) or the stored
    hash of the event before it; then its stored hash must equal the recomputed one. The
    first event that fails is reported; the rest is not inspected.
    """
    expected_previous = GENESIS_HASH
    for position, event in enumerate(events, start=1):
        if isinstance(event, UnreadableAuditEvent):
            return _broken(event.event_id, position, AuditChainIssue.INVALID_CONTENT)
        issue = _chain_issue(event, expected_previous, position)
        if issue is not None:
            return _broken(event.event_id, position, issue)
        expected_previous = event.hash
    return _INTACT


def _broken(event_id: UUID, position: int, issue: AuditChainIssue) -> AuditChainVerification:
    return AuditChainVerification(intact=False, event_id=event_id, position=position, issue=issue)


def _chain_issue(
    event: AuditEvent, expected_previous: str, position: int
) -> AuditChainIssue | None:
    """Why the readable `event`, at `position`, breaks the chain; ``None`` if consistent."""
    if event.previous_hash != expected_previous:
        first = position == 1
        return AuditChainIssue.INVALID_GENESIS if first else AuditChainIssue.PREVIOUS_HASH_MISMATCH
    if audit_event_hash(event) != event.hash:
        return AuditChainIssue.HASH_MISMATCH
    return None


class VerifyAuditChain:
    """Use case: recompute the whole audit chain and point at the first inconsistency."""

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    def execute(self) -> AuditChainVerification:
        """Read every event in insertion order and verify the chain (`verify_audit_chain`).

        Rows that cannot be read as valid events are reported as `INVALID_CONTENT` at their
        position, never raised (`AuditEventRepository.list_for_verification`).
        """
        with self._uow as uow:
            return verify_audit_chain(uow.audit_events.list_for_verification())


class ListAuditEvents:
    """Use case: read the audit trail, without filters (RN-31, RN-32)."""

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    def execute(self) -> tuple[AuditEvent, ...]:
        """Return every event in insertion order (the chain order, RN-33)."""
        with self._uow as uow:
            return uow.audit_events.list_all()
