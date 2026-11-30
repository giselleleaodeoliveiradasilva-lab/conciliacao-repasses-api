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

Reads are ordered by the surrogate primary key (insertion order): deterministic and free of
text collation (ADR-0008 item 1). The reconciliation engine sorts by key anyway (RN-16).
"""

from collections.abc import Callable

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import InstrumentedAttribute, Session

from conciliacao.application.ports import IdempotencyRecord, StoredResponse
from conciliacao.domain.batch import Batch
from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import ConflictingRecordError
from conciliacao.infrastructure.db.mappers import (
    batch_from_model,
    batch_to_model,
    contract_from_model,
    contract_to_model,
    ledger_entry_from_model,
    ledger_entry_to_model,
    settlement_from_model,
    settlement_to_model,
)
from conciliacao.infrastructure.db.models import (
    Base,
    BatchModel,
    ContractModel,
    IdempotencyKeyModel,
    LedgerEntryModel,
    SettlementModel,
)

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
