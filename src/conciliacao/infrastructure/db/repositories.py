"""SQLAlchemy implementations of the repository ports (RN-16, RN-21; ADR-0008, ADR-0009).

Every write starts from a domain entity and goes through `mappers` (never raw values from
the boundary, ADR-0008 item 8), and every read returns domain entities rebuilt by `mappers`:
ORM models never leave this module.

RN-21 under concurrency: ledger entries and settlements are written with
``INSERT ... ON CONFLICT (business key) DO NOTHING RETURNING``. If no row comes back, the
existing row is read and compared with the entity as a whole: equal is a no-op, different
raises `ConflictingRecordError`. When another transaction holds an uncommitted row with the
same key, PostgreSQL makes the insert wait for it, then either inserts (the other rolled
back) or skips (it committed); so a unique violation never surfaces, the transaction is not
aborted and no savepoint is needed. The conflict target is restricted to the business key,
so CHECK and other violations still raise the database error, unmasked.

The guarantee is for a race on the same key. Two concurrent writers of overlapping keys in
opposite order (A: K1 then K2; B: K2 then K1) would wait on each other and PostgreSQL would
abort one with a deadlock (``OperationalError``), which is not translated here. The
``ImportBatch`` use case prevents it by writing every batch in business key order (RN-20).

Batches (RN-20) are written with ``INSERT ... ON CONFLICT (content_hash) DO NOTHING
RETURNING``: a concurrent import of the same batch waits for the first one and then gets
"not inserted", never a unique violation.

Idempotency keys (RN-22) are claimed with ``INSERT ... ON CONFLICT (route, idempotency_key)
DO NOTHING RETURNING``: a concurrent request with the same key waits for the first one's
transaction, then gets "not claimed" (it committed) or claims the key (it rolled back). The
response is stored with an ``UPDATE`` restricted to the pending row of the key.

Reconciliation results and audit events (RN-30 to RN-34) are append-only: their
repositories only insert and read, and a database trigger refuses ``UPDATE``, ``DELETE`` and
``TRUNCATE``. A new result is accepted only if it points to the current result of its key;
under concurrency the constraints of the table (unique previous result, one first result per
key) make the slower transaction fail instead of forking the history; that failure, and only
that one, is raised as `StaleReconciliationResultError` (ADR-0015). Audit appends are
serialized by ``pg_advisory_xact_lock(AUDIT_CHAIN_LOCK_KEY)``, taken by `last_for_append`
and held until the transaction ends (RN-33). Reconciliation runs are serialized by
``pg_advisory_xact_lock(RECONCILIATION_RUN_LOCK_KEY)`` (`SqlAlchemyReconciliationRunLock`),
always taken before the chain lock (RN-23).

Reads are ordered by the surrogate primary key (insertion order): deterministic and free of
text collation (ADR-0008 item 1). The reconciliation engine sorts by key anyway (RN-16).
"""

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any  # only for SQLAlchemy generics of untyped column lists (below)
from uuid import UUID

from psycopg.errors import UniqueViolation
from sqlalchemy import ColumnElement, DateTime, Select, case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import InstrumentedAttribute, Session

from conciliacao.application.ports import (
    IdempotencyRecord,
    StoredResponse,
    UnreadableAuditEvent,
    UnreadableStoredRecordError,
)
from conciliacao.domain.audit import AuditEvent
from conciliacao.domain.batch import Batch
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import (
    ConflictingRecordError,
    InvalidAuditEventError,
    InvalidReconciliationResultError,
    StaleReconciliationResultError,
)
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.stored_result import StoredReconciliationResult
from conciliacao.infrastructure.db.mappers import (
    audit_event_from_model,
    audit_event_to_model,
    batch_from_model,
    batch_to_model,
    contract_from_model,
    contract_to_model,
    ledger_entry_from_model,
    ledger_entry_to_model,
    settlement_from_model,
    settlement_to_model,
    stored_result_from_model,
    stored_result_to_model,
)
from conciliacao.infrastructure.db.models import (
    AuditEventModel,
    Base,
    BatchModel,
    ContractModel,
    IdempotencyKeyModel,
    LedgerEntryModel,
    ReconciliationResultModel,
    SettlementModel,
)

AUDIT_CHAIN_LOCK_KEY = 0x415544495443484E
"""Key of the transaction-level advisory lock that serializes the audit chain (RN-33).

The 8 bytes of the ASCII text ``AUDITCHN`` read as a signed 64-bit integer
(4707744067222718542). Constant and unique in the application: no other code may take an
advisory lock with this key.
"""

RECONCILIATION_RUN_LOCK_KEY = 0x5245434F4E52554E
"""Key of the transaction-level advisory lock that serializes reconciliation runs (RN-23).

The 8 bytes of the ASCII text ``RECONRUN`` read as a signed 64-bit integer
(5928218492398622030). Constant and unique in the application: no other code may take an
advisory lock with this key. Always taken before `AUDIT_CHAIN_LOCK_KEY` (ADR-0015).
"""

_LINEAR_HISTORY_CONSTRAINTS = frozenset(
    {
        "uq_reconciliation_results_first_result_per_key",
        "uq_reconciliation_results_previous_result_id",
    }
)
"""Unique constraints of ``reconciliation_results`` that keep each history linear (ADR-0014).

Violated only when another transaction committed a result of the same key after this one
read the current result: the stale-result case of RN-30.
"""

_FIRST_UTC_INSTANT = datetime.min.replace(tzinfo=UTC)
_LAST_UTC_INSTANT = datetime.max.replace(tzinfo=UTC)

type _BusinessKey = tuple[InstrumentedAttribute[str], InstrumentedAttribute[str]]


def _column_values(model: Base) -> dict[str, object]:
    """Values of every non primary key column of a model built by `mappers`."""
    return {
        attribute.key: getattr(model, attribute.key)
        for attribute in inspect(model).mapper.column_attrs
        if not any(column.primary_key for column in attribute.columns)
    }


def _add_unique[M: Base, E](
    session: Session,
    model: M,
    key: _BusinessKey,
    entity: E,
    from_model: Callable[[M], E],
) -> None:
    """Insert `model` unless its business `key` exists; then compare with `entity` (RN-21).

    Raises:
        ConflictingRecordError: The stored record with the same key differs from `entity`.
    """
    model_type = type(model)
    statement = (
        insert(model_type)
        .values(_column_values(model))
        .on_conflict_do_nothing(index_elements=list(key))
        .returning(key[0])
    )
    if session.execute(statement).first() is not None:
        return
    # Not inserted: the row with this key is committed, or was written by this transaction
    # (READ COMMITTED sees both). Rows are never deleted (RN-34), so it exists.
    stored = session.scalars(
        select(model_type).where(*(column == getattr(model, column.key) for column in key))
    ).one()
    if from_model(stored) != entity:
        key_values = tuple(getattr(model, column.key) for column in key)
        raise ConflictingRecordError(
            f"{model_type.__tablename__} {key_values!r} already exists with different content"
        )


class _SessionRepository:
    """Repository bound to the session of one unit of work transaction.

    `SqlAlchemyUnitOfWork` calls `close` when its ``with`` block ends; a reference kept after
    that raises the same `RuntimeError` as the in-memory fakes, instead of the SQLAlchemy
    error of the permanently closed session (``close_resets_only=False``, see `session`).
    """

    def __init__(self, session: Session) -> None:
        self._db_session = session
        self._closed = False

    def close(self) -> None:
        """Refuse any further use; called by the unit of work when its block ends."""
        self._closed = True

    @property
    def _session(self) -> Session:
        if self._closed:
            raise RuntimeError("repository used outside its with block")
        return self._db_session


class SqlAlchemyLedgerEntryRepository(_SessionRepository):
    """`LedgerEntryRepository` on ``ledger_entries``, unique by ``(source, transaction_id)``."""

    def add(self, entry: LedgerEntry) -> None:
        """Store `entry`; an identical existing entry is a no-op (RN-21).

        Raises:
            ConflictingRecordError: An entry with the same key and different content exists.
        """
        _add_unique(
            self._session,
            ledger_entry_to_model(entry),
            (LedgerEntryModel.source, LedgerEntryModel.transaction_id),
            entry,
            ledger_entry_from_model,
        )

    def list_all(self) -> tuple[LedgerEntry, ...]:
        """Return every ledger entry in insertion order."""
        models = self._session.scalars(select(LedgerEntryModel).order_by(LedgerEntryModel.id))
        return tuple(ledger_entry_from_model(model) for model in models)


class SqlAlchemySettlementRepository(_SessionRepository):
    """`SettlementRepository` on ``settlements``, unique by ``(source, settlement_id)``."""

    def add(self, settlement: Settlement) -> None:
        """Store `settlement`; an identical existing settlement is a no-op (RN-21).

        Raises:
            ConflictingRecordError: A settlement with the same key and different content
                (including the optional gross amount) exists.
        """
        _add_unique(
            self._session,
            settlement_to_model(settlement),
            (SettlementModel.source, SettlementModel.settlement_id),
            settlement,
            settlement_from_model,
        )

    def list_all(self) -> tuple[Settlement, ...]:
        """Return every settlement in insertion order."""
        models = self._session.scalars(select(SettlementModel).order_by(SettlementModel.id))
        return tuple(settlement_from_model(model) for model in models)


class SqlAlchemyContractRepository(_SessionRepository):
    """`ContractRepository` on ``contracts``: no identity rule, every `add` inserts."""

    def add(self, contract: Contract) -> None:
        """Store `contract`; flushed at once so database errors surface here."""
        self._session.add(contract_to_model(contract))
        self._session.flush()

    def list_all(self) -> tuple[Contract, ...]:
        """Return every contract in insertion order."""
        models = self._session.scalars(select(ContractModel).order_by(ContractModel.id))
        return tuple(contract_from_model(model) for model in models)


class SqlAlchemyBatchRepository(_SessionRepository):
    """`BatchRepository` on ``batches``, unique by ``content_hash`` (RN-20)."""

    def add(self, batch: Batch) -> bool:
        """Store `batch` unless its hash exists; return whether it was stored (RN-20).

        ``ON CONFLICT (content_hash) DO NOTHING``: if another transaction holds an
        uncommitted batch with the same hash, PostgreSQL makes this insert wait for it,
        then skips it (the other committed) or inserts (it rolled back). The stored batch
        is never overwritten and the unique violation never surfaces.
        """
        statement = (
            insert(BatchModel)
            .values(_column_values(batch_to_model(batch)))
            .on_conflict_do_nothing(index_elements=[BatchModel.content_hash])
            .returning(BatchModel.id)
        )
        return self._session.execute(statement).first() is not None

    def find_by_hash(self, content_hash: str) -> Batch | None:
        """Return the batch with `content_hash`, or ``None`` if there is none."""
        model = self._session.scalars(
            select(BatchModel).where(BatchModel.content_hash == content_hash)
        ).one_or_none()
        return None if model is None else batch_from_model(model)


def _idempotency_record(model: IdempotencyKeyModel) -> IdempotencyRecord:
    """The record of a row; the response is ``None`` only while the claim is pending."""
    response = None
    if (
        model.response_status is not None
        and model.response_media_type is not None
        and model.response_body is not None
    ):
        response = StoredResponse(
            model.response_status, model.response_media_type, bytes(model.response_body)
        )
    return IdempotencyRecord(model.route, model.idempotency_key, model.request_hash, response)


class SqlAlchemyIdempotencyKeyRepository(_SessionRepository):
    """`IdempotencyKeyRepository` on ``idempotency_keys``, unique by ``(route, key)``."""

    def claim(self, route: str, key: str, request_hash: str) -> bool:
        """Insert a pending row for ``(route, key)`` unless one exists (RN-22).

        ``ON CONFLICT (route, idempotency_key) DO NOTHING``: an uncommitted row with the same
        key makes this insert wait for its transaction, then skip it (it committed) or
        insert (it rolled back); the unique violation never surfaces.
        """
        statement = (
            insert(IdempotencyKeyModel)
            .values(route=route, idempotency_key=key, request_hash=request_hash)
            .on_conflict_do_nothing(
                index_elements=[IdempotencyKeyModel.route, IdempotencyKeyModel.idempotency_key]
            )
            .returning(IdempotencyKeyModel.id)
        )
        return self._session.execute(statement).first() is not None

    def find(self, route: str, key: str) -> IdempotencyRecord | None:
        """Return the record of ``(route, key)``, or ``None`` if there is none."""
        model = self._session.scalars(
            select(IdempotencyKeyModel).where(
                IdempotencyKeyModel.route == route, IdempotencyKeyModel.idempotency_key == key
            )
        ).one_or_none()
        return None if model is None else _idempotency_record(model)

    def complete(self, route: str, key: str, response: StoredResponse) -> None:
        """Store `response` in the pending row of ``(route, key)``.

        Raises:
            RuntimeError: No pending row (never claimed, or already completed).
        """
        statement = (
            update(IdempotencyKeyModel)
            .where(
                IdempotencyKeyModel.route == route,
                IdempotencyKeyModel.idempotency_key == key,
                IdempotencyKeyModel.response_status.is_(None),
            )
            .values(
                response_status=response.status_code,
                response_media_type=response.media_type,
                response_body=response.body,
            )
            .returning(IdempotencyKeyModel.id)
            .execution_options(synchronize_session=False)
        )
        if self._session.execute(statement).first() is None:
            raise RuntimeError(f"no pending idempotency key of {route} to complete")
        # A row loaded earlier by `find` must not shadow the new values.
        self._session.expire_all()


class SqlAlchemyReconciliationResultRepository(_SessionRepository):
    """`ReconciliationResultRepository` on ``reconciliation_results``: insert and read only."""

    def add(self, result: StoredReconciliationResult) -> None:
        """Store `result` as the new current result of its key (RN-30).

        The current result is read first: `result` must point to it (or to nothing when the
        key has no result). Two concurrent transactions pointing to the same current result
        cannot both commit: the second insert waits for the first transaction and, if it
        commits, fails on ``UNIQUE (previous_result_id)`` or on the unique first result per
        key (the history never forks). Only those two violations are translated; any other
        integrity error (e.g. a repeated ``result_id`` or a CHECK) is raised as is.

        Raises:
            StaleReconciliationResultError: `result` does not point to the current result of
                its key, or a concurrent transaction committed a newer one; nothing is
                written (the database transaction is aborted and must be rolled back).
        """
        current = self.current(result.key)
        expected = None if current is None else current.result_id
        key = (result.key.source, result.key.transaction_id)
        if result.previous_result_id != expected:
            raise StaleReconciliationResultError(
                f"result of {key!r} must point to the current result of its key"
            )
        self._session.add(stored_result_to_model(result))
        try:
            self._session.flush()
        except IntegrityError as error:
            if not _violates_linear_history(error):
                raise
            raise StaleReconciliationResultError(
                f"result of {key!r} must point to the current result of its key; a concurrent "
                "transaction stored a newer one"
            ) from error

    def current(self, key: MatchKey) -> StoredReconciliationResult | None:
        """Return the most recent result of `key` (highest surrogate key), or ``None``."""
        model = self._session.scalars(
            select(ReconciliationResultModel)
            .where(
                ReconciliationResultModel.source == key.source,
                ReconciliationResultModel.transaction_id == key.transaction_id,
            )
            .order_by(ReconciliationResultModel.id.desc())
            .limit(1)
        ).one_or_none()
        return None if model is None else stored_result_from_model(model)

    def find_by_id(self, result_id: UUID) -> StoredReconciliationResult | None:
        """Return the result with `result_id` (``UNIQUE (result_id)``), or ``None``.

        Read safely, as `list_all` (ADR-0019).

        Raises:
            UnreadableStoredRecordError: The row cannot be read as a valid result.
        """
        row = self._session.execute(
            _readable_results().where(ReconciliationResultModel.result_id == result_id)
        ).one_or_none()
        return None if row is None else _readable_result(dict(row._mapping))

    def list_all(self) -> tuple[StoredReconciliationResult, ...]:
        """Return every stored result in insertion order.

        ``reference_date`` is read only when Python can represent it (years 1 to 9999);
        otherwise (``'infinity'``, ``'-infinity'``, year 10000 or later, before year 1) it
        is read as ``NULL``, so the driver never fails on the row and the domain refuses it.

        Raises:
            UnreadableStoredRecordError: A row cannot be read as a valid result (ADR-0019).
        """
        rows = self._session.execute(_readable_results().order_by(ReconciliationResultModel.id))
        return tuple(_readable_result(dict(row._mapping)) for row in rows)


# `Any`: the row type of a select over a runtime list of columns cannot be spelled out;
# rows are read by name (`row._mapping`) and rebuilt through the domain, which validates.
def _readable_results() -> Select[Any]:
    """Columns of ``reconciliation_results``, with ``reference_date`` read only when valid."""
    day = ReconciliationResultModel.reference_date
    readable_day = case((day.between(date.min, date.max), day), else_=None)
    return select(
        *_columns_except(ReconciliationResultModel, "reference_date"),
        readable_day.label("reference_date"),
    )


def _readable_result(values: dict[str, object]) -> StoredReconciliationResult:
    """Rebuild the result of a row of `_readable_results`, or raise (ADR-0019)."""
    model = ReconciliationResultModel(**values)
    try:
        return stored_result_from_model(model)
    except InvalidReconciliationResultError as error:
        raise UnreadableStoredRecordError("reconciliation_result", model.result_id) from error


# `Any`: `Table.c` mixes columns of different Python types (UUID, str, date, ...).
def _columns_except(model: type[Base], name: str) -> list[ColumnElement[Any]]:
    """Every column of `model` but the surrogate ``id`` and `name` (selected apart)."""
    return [column for column in model.__table__.c if column.key not in {"id", name}]


def _violates_linear_history(error: IntegrityError) -> bool:
    """Whether `error` is a unique violation of the linear history of a key (ADR-0015)."""
    cause = error.orig
    return (
        isinstance(cause, UniqueViolation)
        and cause.diag.constraint_name in _LINEAR_HISTORY_CONSTRAINTS
    )


class SqlAlchemyReconciliationRunLock(_SessionRepository):
    """`ReconciliationRunLock` as a transaction-level advisory lock (RN-23, ADR-0015)."""

    def acquire(self) -> None:
        """``pg_advisory_xact_lock(RECONCILIATION_RUN_LOCK_KEY)``, held until the end.

        Reentrant in the same transaction; any other transaction calling it waits.
        """
        self._session.execute(select(func.pg_advisory_xact_lock(RECONCILIATION_RUN_LOCK_KEY)))


class SqlAlchemyAuditEventRepository(_SessionRepository):
    """`AuditEventRepository` on ``audit_events``: the single chain, insert and read only."""

    def last_for_append(self) -> AuditEvent | None:
        """Take the chain lock until the transaction ends, then read the last event (RN-33).

        ``pg_advisory_xact_lock`` makes any other transaction calling this wait. The last
        event is read by a separate statement, after the lock is granted: under
        ``READ COMMITTED`` it sees what the previous holder committed.
        """
        self._session.execute(select(func.pg_advisory_xact_lock(AUDIT_CHAIN_LOCK_KEY)))
        model = self._session.scalars(
            select(AuditEventModel).order_by(AuditEventModel.id.desc()).limit(1)
        ).one_or_none()
        return None if model is None else audit_event_from_model(model)

    def add(self, event: AuditEvent) -> None:
        """Append `event`; flushed at once so database errors surface here."""
        self._session.add(audit_event_to_model(event))
        self._session.flush()

    def list_all(self) -> tuple[AuditEvent, ...]:
        """Return every event in insertion order, the chain order (RN-33).

        Read as `list_for_verification` reads, but a row that cannot be read as a valid
        event is raised instead of returned (ADR-0019).

        Raises:
            UnreadableStoredRecordError: A row cannot be read as a valid event.
        """
        readable: list[AuditEvent] = []
        for event in self.list_for_verification():
            if isinstance(event, UnreadableAuditEvent):
                raise UnreadableStoredRecordError("audit_event", event.event_id)
            readable.append(event)
        return tuple(readable)

    def list_for_verification(self) -> tuple[AuditEvent | UnreadableAuditEvent, ...]:
        """Return every event in chain order; unreadable rows as `UnreadableAuditEvent`.

        The instant is read in UTC as ``timestamp`` and only when Python can represent it
        (years 1 to 9999 in UTC); otherwise (``'infinity'``, ``'-infinity'``, year 10000 or
        later, before year 1) it is read as ``NULL``, so the driver never fails on the row
        and the domain rejects it. Reading it in UTC also makes the result independent of
        the session time zone. A row rejected by the domain (`InvalidAuditEventError`) is
        returned as an `UnreadableAuditEvent` with its ``event_id`` (``uuid NOT NULL``).
        """
        instant = AuditEventModel.occurred_at
        utc_instant = case(
            (
                instant.between(_FIRST_UTC_INSTANT, _LAST_UTC_INSTANT),
                func.timezone("UTC", instant, type_=DateTime()),
            ),
            else_=None,
        )
        rows = self._session.execute(
            select(
                *_columns_except(AuditEventModel, "occurred_at"),
                utc_instant.label("occurred_at"),
            ).order_by(AuditEventModel.id)
        )
        return tuple(_event_or_unreadable(dict(row._mapping)) for row in rows)


def _event_or_unreadable(values: dict[str, object]) -> AuditEvent | UnreadableAuditEvent:
    """Rebuild the event of a row of `list_for_verification`, or mark it unreadable."""
    naive_utc = values.pop("occurred_at")
    occurred_at = naive_utc.replace(tzinfo=UTC) if isinstance(naive_utc, datetime) else None
    model = AuditEventModel(**values, occurred_at=occurred_at)
    try:
        return audit_event_from_model(model)
    except InvalidAuditEventError:
        return UnreadableAuditEvent(model.event_id)
