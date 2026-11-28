"""Migration ``0002``: the ``batches`` table and its constraints on a real PostgreSQL 17.

Rules: RN-20 (one batch per content hash; hash is a lowercase SHA-256 hex digest; the type
is one of the `BatchType` values), RN-34 (no physical deletion: downgrade refused).
"""

import psycopg.errors
import pytest
from sqlalchemy import Connection, Table, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from conciliacao.domain.batch import Batch, BatchType
from conciliacao.infrastructure.db.mappers import batch_from_model, batch_to_model
from conciliacao.infrastructure.db.models import BatchModel

pytestmark = pytest.mark.integration

_BATCHES: Table = BatchModel.__table__  # type: ignore[assignment]
_HASH = "a2a653d2e232d14c8dfe8f9957077664ea1c24c9473f816b8c7bdb0b6e1f1248"
_VALID_ROW: dict[str, object] = {
    "source": "ACQUIRER_A",
    "batch_type": "SETTLEMENTS",
    "content_hash": _HASH,
}


def _insert(connection: Connection, **overrides: object) -> None:
    connection.execute(insert(_BATCHES).values({**_VALID_ROW, **overrides}))


def _violated_constraint(error: IntegrityError) -> str | None:
    assert isinstance(error.orig, psycopg.errors.IntegrityError)
    return error.orig.diag.constraint_name


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("content_hash", _HASH.upper(), "ck_batches_content_hash_sha256_hex"),
        ("content_hash", _HASH[:-1], "ck_batches_content_hash_sha256_hex"),
        ("content_hash", _HASH[:-1] + "g", "ck_batches_content_hash_sha256_hex"),
        ("content_hash", "", "ck_batches_content_hash_sha256_hex"),
        ("batch_type", "settlements", "ck_batches_batch_type_valid"),
        ("batch_type", "CONTRACTS", "ck_batches_batch_type_valid"),
        ("batch_type", "", "ck_batches_batch_type_valid"),
    ],
)
def test_rn20_check_constraint_rejects_invalid_value(
    connection: Connection, column: str, value: str, constraint: str
) -> None:
    # Act
    with pytest.raises(IntegrityError) as error:
        _insert(connection, **{column: value})
    # Assert
    assert _violated_constraint(error.value) == constraint


@pytest.mark.parametrize("batch_type", [member.value for member in BatchType])
def test_rn20_check_constraint_accepts_every_batch_type(
    connection: Connection, batch_type: str
) -> None:
    # Act
    _insert(connection, batch_type=batch_type)
    # Assert
    assert connection.execute(select(func.count()).select_from(_BATCHES)).scalar_one() == 1


def test_rn20_batch_is_unique_by_content_hash(connection: Connection) -> None:
    # Arrange
    _insert(connection)
    # Act: same hash even with other source and type
    with pytest.raises(IntegrityError) as error:
        _insert(connection, source="ACQUIRER_B", batch_type="LEDGER_ENTRIES")
    # Assert
    assert _violated_constraint(error.value) == "uq_batches_content_hash"


@pytest.mark.parametrize("batch_type", list(BatchType))
def test_rn20_batch_round_trip_is_unchanged(session: Session, batch_type: BatchType) -> None:
    # Arrange
    batch = Batch(source="ADQUIRENTE_SÃO", batch_type=batch_type, content_hash=_HASH)
    session.add(batch_to_model(batch))
    session.flush()
    session.expunge_all()
    # Act
    loaded = batch_from_model(session.scalars(select(BatchModel)).one())
    # Assert
    assert loaded == batch
