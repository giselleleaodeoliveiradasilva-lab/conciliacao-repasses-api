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

Known limitation: the guarantee is for a race on the same key. Two concurrent batches
writing overlapping keys in opposite order (A: K1 then K2; B: K2 then K1) wait on each
other and PostgreSQL aborts one with a deadlock (``OperationalError``), which is not
translated here. Batches belong to the ``ImportBatch`` use case (a later increment), where
the options are writing each batch in key order or retrying on a translated deadlock.

Reads are ordered by the surrogate primary key (insertion order): deterministic and free of
text collation (ADR-0008 item 1). The reconciliation engine sorts by key anyway (RN-16).
"""

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import InstrumentedAttribute, Session

from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import ConflictingRecordError
from conciliacao.infrastructure.db.mappers import (
    contract_from_model,
    contract_to_model,
    ledger_entry_from_model,
    ledger_entry_to_model,
    settlement_from_model,
    settlement_to_model,
)
from conciliacao.infrastructure.db.models import (
    Base,
    ContractModel,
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
