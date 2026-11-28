"""Import batches: content normalization, batch hash, `Batch` and `ParsedBatch` (RN-20).

A batch is identified by ``SHA-256(source + normalized content)`` (RN-20, ADR-0005). The
exact bytes hashed are fixed here, because changing them would change the hash of every
batch already stored and break idempotency (ADR-0010):

1. **Normalization** (`normalize_rows`): the content arrives already split into fields,
   header line included. In each field, CRLF and lone CR become LF, then only space
   (U+0020) and TAB (U+0009) are stripped from the edges: any other character, including
   Unicode spaces and LF left at the edges, is content. There is no Unicode normalization.
   Trailing empty lines (no fields, or a single empty field after normalization) are
   removed; a line of separators only (``,,``) and empty lines in the middle are content.
2. **Canonical serialization** (`normalized_content`): every field is enclosed in double
   quotes with inner double quotes doubled (RFC 4180 style, always quoted), fields are
   joined by ``,`` and lines by ``\\n``. Because every field is quoted, a separator, quote
   or line break inside a field is always inside quotes, and the text can be decoded back
   into exactly the same rows. A decodable encoding is injective, so two different
   divisions of fields can never produce the same text.
3. **Source/content boundary** (`batch_content_hash`): the hashed text is the source,
   quoted the same way, then ``\\n``, then the normalized content, encoded in UTF-8. A
   quoted field is self-delimiting (it ends at the first quote not followed by another
   quote), so the boundary is unambiguous: ``"A"`` + ``BC`` cannot collide with ``"AB"`` +
   ``C``, whatever characters the source contains.

The digest is lowercase hexadecimal, 64 characters.
"""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from conciliacao.domain._validation import require_non_blank_str
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import InvalidBatchError

_CONTENT_HASH_FORMAT = re.compile(r"[0-9a-f]{64}")


class BatchType(Enum):
    """Kind of records a batch carries; a batch has a single type (RN-20)."""

    SETTLEMENTS = "SETTLEMENTS"
    LEDGER_ENTRIES = "LEDGER_ENTRIES"


_RECORD_TYPE: dict[BatchType, type[LedgerEntry | Settlement]] = {
    BatchType.SETTLEMENTS: Settlement,
    BatchType.LEDGER_ENTRIES: LedgerEntry,
}


_EDGE_SPACES = " \t"
"""The only "spaces" stripped from field edges (RN-20): U+0020 and U+0009."""


def _normalize_field(field: str) -> str:
    # Explicit set instead of `str.strip()`: RN-20 keeps every other character as content,
    # and the result does not depend on the Python version's Unicode whitespace table.
    return field.replace("\r\n", "\n").replace("\r", "\n").strip(_EDGE_SPACES)


def _is_empty_line(row: tuple[str, ...]) -> bool:
    # No fields, or one field empty after normalization (RN-20); ",," is content.
    return row in ((), ("",))


def normalize_rows(rows: Sequence[Sequence[str]]) -> tuple[tuple[str, ...], ...]:
    """Normalize batch content already split into fields, header line included (RN-20).

    Line breaks inside fields become ``\\n`` (CRLF and lone CR), space and TAB (and only
    them) are stripped from the edges of each field and trailing empty lines are removed.

    Raises:
        InvalidBatchError: If `rows` is not a sequence of rows of `str` fields (a `str`
            is rejected as a row, since it is not split into fields). The message names
            the row index (0 = header line), never the content, which may hold sensitive
            data.
    """
    if isinstance(rows, str) or not isinstance(rows, Sequence):
        raise InvalidBatchError("batch content must be rows split into str fields")
    normalized: list[tuple[str, ...]] = []
    for index, row in enumerate(rows):
        if isinstance(row, str) or not isinstance(row, Sequence):
            raise InvalidBatchError(
                f"row index {index} (0 = header) must be a sequence of str fields, "
                f"got {type(row).__name__}"
            )
        if not all(isinstance(field, str) for field in row):
            raise InvalidBatchError(f"row index {index} (0 = header) must hold only str fields")
        normalized.append(tuple(_normalize_field(field) for field in row))
    while normalized and _is_empty_line(normalized[-1]):
        normalized.pop()
    return tuple(normalized)


def _quote(field: str) -> str:
    return '"' + field.replace('"', '""') + '"'


def normalized_content(rows: Sequence[Sequence[str]]) -> str:
    """Return the canonical text of the normalized rows (RN-20).

    Every field is quoted, with inner quotes doubled; fields are joined by ``,`` and lines
    by ``\\n``. The text decodes back into exactly the normalized rows, so different rows
    never share a text.

    Raises:
        InvalidBatchError: See `normalize_rows`.
    """
    return "\n".join(",".join(_quote(field) for field in row) for row in normalize_rows(rows))


def batch_content_hash(source: str, rows: Sequence[Sequence[str]]) -> str:
    """Compute the batch hash ``SHA-256(source + normalized content)`` (RN-20).

    The hashed bytes are the UTF-8 encoding of the quoted `source`, a ``\\n`` and
    `normalized_content` (header line included). The source is not normalized.

    Returns:
        The digest as 64 lowercase hexadecimal characters.

    Raises:
        InvalidBatchError: If `source` is blank or not a `str`, the rows are not split into
            `str` fields, or the text cannot be encoded in UTF-8 (lone surrogates).
    """
    require_non_blank_str("source", source, InvalidBatchError)
    text = _quote(source) + "\n" + normalized_content(rows)
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise InvalidBatchError("batch source and content must be encodable in UTF-8") from error
    return hashlib.sha256(data).hexdigest()


def _require_content_hash(value: object) -> None:
    if not isinstance(value, str) or _CONTENT_HASH_FORMAT.fullmatch(value) is None:
        raise InvalidBatchError(
            f"content_hash must be 64 lowercase hexadecimal characters, got {value!r}"
        )


def _require_batch_type(value: object) -> None:
    if not isinstance(value, BatchType):
        raise InvalidBatchError(f"batch_type must be a BatchType, got {value!r}")


@dataclass(frozen=True, slots=True)
class Batch:
    """Immutable reference to an imported batch, identified by its content hash (RN-20).

    Attributes:
        source: Source (acquirer, gateway or partner) that sent the batch.
        batch_type: Kind of records of the batch.
        content_hash: `batch_content_hash` of the batch, 64 lowercase hex characters.

    Raises:
        InvalidBatchError: If `source` is blank or not a `str`, `batch_type` is not a
            `BatchType` or `content_hash` is not a lowercase SHA-256 hex digest.
    """

    source: str
    batch_type: BatchType
    content_hash: str

    def __post_init__(self) -> None:
        require_non_blank_str("source", self.source, InvalidBatchError)
        _require_batch_type(self.batch_type)
        _require_content_hash(self.content_hash)


@dataclass(frozen=True, slots=True)
class ParsedBatch:
    """Immutable batch read from a file, with its records, ready to be imported (RN-20).

    A batch has a single type and a single source: every record must be of the type of
    `batch_type` (`Settlement` or `LedgerEntry`) and of `source`.

    Attributes:
        source: Source of the batch and of every record.
        batch_type: Kind of records of the batch.
        content_hash: `batch_content_hash` of the file the records came from.
        records: The records, in file order; never empty.

    Raises:
        InvalidBatchError: If a field is invalid as in `Batch`, `records` is not a `tuple`
            or is empty (header only), or a record is of another type or source.
    """

    source: str
    batch_type: BatchType
    content_hash: str
    records: tuple[LedgerEntry | Settlement, ...]

    def __post_init__(self) -> None:
        require_non_blank_str("source", self.source, InvalidBatchError)
        _require_batch_type(self.batch_type)
        _require_content_hash(self.content_hash)
        if not isinstance(self.records, tuple):
            raise InvalidBatchError(f"records must be a tuple, got {type(self.records).__name__}")
        if not self.records:
            raise InvalidBatchError("batch has no records")
        record_type = _RECORD_TYPE[self.batch_type]
        for record in self.records:
            if not isinstance(record, record_type):
                raise InvalidBatchError(
                    f"{self.batch_type.value} batch cannot hold a record of type "
                    f"{type(record).__name__}"
                )
            if record.source != self.source:
                raise InvalidBatchError(
                    f"batch of source {self.source!r} cannot hold a record of source "
                    f"{record.source!r}"
                )

    @property
    def batch(self) -> Batch:
        """The `Batch` reference of this parsed batch."""
        return Batch(self.source, self.batch_type, self.content_hash)
