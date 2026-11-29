"""Strict CSV reader that turns a batch file into a `ParsedBatch` (RN-20, RN-41).

Layout (RN-41): UTF-8 (a leading BOM is discarded), mandatory header line, separator ``,``,
RFC 4180 quotes, dates ``YYYY-MM-DD``, amounts as plain digits with an optional point and 1
or 2 decimal places; the source is a parameter, not a column. Columns may come in any order,
but the set must be exactly the one of the batch type.

Reading steps:

1. Source and size are checked before decoding: a file larger than `max_bytes` is never
   decoded (RN-41); a source with space/TAB at the edges is rejected, not fixed, because it
   enters the hash as given (RN-20).
2. The text is decoded with ``utf-8-sig`` and split into records by an RFC 4180 tokenizer
   that also records the physical line where each record starts (header = line 1), so line
   breaks inside quoted fields do not shift the lines of the following records. A record is
   ended by CRLF, CR or LF. A quote inside an unquoted field, a character after a closing
   quote and an unterminated quoted field are errors (RFC 4180 grammar).
   The tokenizer is lazy and yields a run of empty lines as one event (ADR-0011).
3. The fields go through `normalize_rows`, the same normalization used by the batch hash,
   and the records are built from its output, never from the raw fields: equal hashes then
   imply equal records (RN-20, ADR-0010). Blank lines are held only as a count and dropped
   at the end of the file, as the normalization drops trailing empty lines.
4. Every problem becomes a `BatchValidationIssue` and they are raised together in a
   `BatchValidationError` (RN-41), up to `MAX_ISSUES` (1000): one issue more stops the
   reading and adds a final item. Problems that make the rest unreadable stop the reading:
   source/size (before decoding), invalid UTF-8, empty file and header problems. A file
   without records and a NUL (U+0000) in any field or in the source are issues too.

Messages never echo field content (or unknown column names), which may hold sensitive data.
A key repeated inside the file is not checked here: that is RN-21, applied by the import.
"""

import codecs
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import cast

from conciliacao.domain.batch import BatchType, ParsedBatch, batch_content_hash, normalize_rows
from conciliacao.domain.entities import MAX_IDENTIFIER_LENGTH, LedgerEntry, Settlement
from conciliacao.domain.errors import BatchValidationError, BatchValidationIssue, DomainError
from conciliacao.domain.money import Money

DEFAULT_MAX_BYTES = 10 * 1024 * 1024
"""Default maximum file size: 10 MiB (RN-41)."""

_HEADER_LINE = 1

MAX_ISSUES = 1000
"""Ceiling of listed issues (RN-41): one more stops the reading and adds a final item."""

MAX_FIELDS = 32
"""Maximum number of fields of a record, header included (RN-41).

Checked by the tokenizer while it reads, so the fields beyond it are never materialized: the
rest of the record is skipped in one regex step. Accepted files have at most 6 columns, so
the limit never changes how an accepted file is split, nor its hash (ADR-0011).
"""

_TOO_MANY_ISSUES = "too many errors; further errors were not listed"
_NUL = "\x00"  # U+0000: rejected in any field and in the source (RN-41)
_NUL_IN_FIELD = "field contains a NUL character"

# ---------------------------------------------------------------- tokenizer (RFC 4180)

# Quoted field: inner quotes are doubled. The content is an atomic group with possessive
# quantifiers: a plain repeated group `(?:""[^"]*)*` keeps one backtracking point per
# repetition (about 1.15 GB for a field with 5 million `""`), the same defect described for
# `_EMPTY_LINES`. The content is always the longest run of non-quotes and `""` pairs, so no
# backtracking is ever needed and the split is the same (ADR-0011). Because the content takes
# every `""` pair, the closing quote is never followed by another quote (no lookahead needed)
# and `"ab""` (an escaped quote at the end of the file) is an unterminated field.
_QUOTED = re.compile(r'"((?>[^"]*+(?:""[^"]*+)*+))"')
# Unquoted field: anything but a quote, the separator or a line break (may be empty).
_UNQUOTED = re.compile(r'[^",\r\n]*')
# Rest of a malformed field, read only to resynchronize at the next separator or line break.
_REST_OF_FIELD = re.compile(r"[^,\r\n]*")
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
# A run of empty lines, consumed in one step: any sequence of CR and LF splits into CRLF,
# CR and LF breaks unambiguously (counted by `_count_line_breaks`). A character class, not
# a repeated group `(?:\r\n|\r|\n)+`, whose backtracking state grows with every repetition
# (about 1.3 GB for 10 million empty lines).
_EMPTY_LINES = re.compile(r"[\r\n]+")

# Rest of a record after its field limit, skipped without materializing it: any number of
# `,field` steps with the same grammar `_iter_records` applies after a quote problem (a
# quoted field, possibly followed by characters up to the next separator or line break, or
# an unquoted field read up to the next separator or line break). Possessive, so a run of
# millions of separators takes no backtracking state. It stops before a line break, at the
# end of the text, or before `,"` that opens an unterminated quoted field.
_REST_OF_RECORD = re.compile(r'(?:,(?:"(?>[^"]*+(?:""[^"]*+)*+)"[^,\r\n]*+|(?!")[^,\r\n]*+))*+')

_UNTERMINATED_QUOTE = "unterminated quoted field"
_AFTER_CLOSING_QUOTE = "unexpected character after a closing quote"
_QUOTE_IN_UNQUOTED = "quote inside an unquoted field"


def _too_many_fields(max_fields: int) -> str:
    return f"record has more than {max_fields} fields"


@dataclass(frozen=True, slots=True)
class _RawRecord:
    """Fields of one record as written, the line where it starts and its quote problem."""

    line: int
    fields: tuple[str, ...]
    problem: str | None


@dataclass(frozen=True, slots=True)
class _EmptyLines:
    """A run of `count` consecutive empty lines (records without fields) from `line`."""

    line: int
    count: int


def _always_match(pattern: re.Pattern[str], text: str, pos: int) -> re.Match[str]:
    # Only for patterns ending in `*`, which always match (possibly empty).
    return cast(re.Match[str], pattern.match(text, pos))


def _count_line_breaks(text: str, start: int, stop: int) -> int:
    # CRLF, lone CR and lone LF count one line each; counted in place, without copies.
    return (
        text.count("\n", start, stop)
        + text.count("\r", start, stop)
        - text.count("\r\n", start, stop)
    )


def _iter_records(text: str, max_fields: int = MAX_FIELDS) -> Iterator[_RawRecord | _EmptyLines]:
    """Split `text` lazily into records of fields, with the line where each one starts.

    An empty line is a record without fields, as the standard `csv` module reads it, so
    ``""`` (one empty quoted field) and an empty line stay different rows for the hash.
    Consecutive empty lines come as one `_EmptyLines` run, so millions of them cost one
    step and no objects. After a quote problem the record is read to its end, so the
    following records keep their boundaries and lines; only an unterminated quote swallows
    the rest of the file. Lazy, so the caller can stop reading at the issue ceiling.

    A record with more than `max_fields` fields keeps only the first `max_fields` and gets
    a problem (unless it already has one); the rest of it is skipped without being
    materialized, with the same grammar, so the boundaries and lines of the following
    records do not change (RN-41).
    """
    pos, line, end = 0, 1, len(text)
    while pos < end:
        start_line = line
        empty_lines = _EMPTY_LINES.match(text, pos)
        if empty_lines is not None:
            count = _count_line_breaks(text, pos, empty_lines.end())
            yield _EmptyLines(start_line, count)
            pos, line = empty_lines.end(), line + count
            continue
        fields: list[str] = []
        problem: str | None = None
        while True:
            if text.startswith('"', pos):
                quoted = _QUOTED.match(text, pos)
                if quoted is None:
                    fields.append(text[pos + 1 :])
                    problem, pos = problem or _UNTERMINATED_QUOTE, end
                    break
                value = quoted.group(1).replace('""', '"')
                line += _count_line_breaks(text, quoted.start(1), quoted.end(1))
                pos = quoted.end()
                if pos < end and text[pos] not in ",\r\n":
                    problem = problem or _AFTER_CLOSING_QUOTE
                    rest = _always_match(_REST_OF_FIELD, text, pos)
                    value, pos = value + rest.group(), rest.end()
            else:
                unquoted = _always_match(_UNQUOTED, text, pos)
                value, pos = unquoted.group(), unquoted.end()
                if pos < end and text[pos] == '"':
                    problem = problem or _QUOTE_IN_UNQUOTED
                    rest = _always_match(_REST_OF_FIELD, text, pos)
                    value, pos = value + rest.group(), rest.end()
            fields.append(value)
            if pos < end and text[pos] == ",":
                if len(fields) == max_fields:
                    problem = problem or _too_many_fields(max_fields)
                    rest = _always_match(_REST_OF_RECORD, text, pos)
                    # Outside quotes the skipped text has no line break, so every break
                    # counted here is inside a quoted field, as in the loop above.
                    line += _count_line_breaks(text, pos, rest.end())
                    pos = rest.end()
                    if pos < end and text[pos] == ",":
                        # `,"` opening an unterminated quoted field: it takes the rest of
                        # the file, as above.
                        pos = end
                    break
                pos += 1
                continue
            break
        line_break = _LINE_BREAK.match(text, pos)
        if line_break is not None:
            pos, line = line_break.end(), line + 1
        yield _RawRecord(start_line, tuple(fields), problem)


# ---------------------------------------------------------------- field converters


class _FieldError(Exception):
    """A field value is invalid; carries the reason only, never the value."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


_REQUIRED = "required field is empty"
# ASCII classes on purpose: `\d` would also accept other Unicode digits, which `Decimal`
# and `date.fromisoformat` would then read (e.g. Arabic-Indic digits).
_AMOUNT = re.compile(r"[0-9]+(?:\.[0-9]{1,2})?")
_TOO_MANY_PLACES = re.compile(r"[0-9]+\.[0-9]{3,}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CURRENCY = re.compile(r"[A-Z]{3}")
# NUMERIC(18,2) holds up to 16 integer digits (RN-41): larger amounts are rejected here
# instead of failing later in the database with a raw "numeric field overflow".
_AMOUNT_LIMIT = Decimal("1E16")


def _text(value: str) -> str:
    # Same rule as the entities (blank for `str.strip()`): a field with only Unicode spaces,
    # such as NBSP, is kept as content by RN-20 but rejected as empty (decision in RN-41).
    if not value.strip():
        raise _FieldError(_REQUIRED)
    return value


_TOO_LONG_IDENTIFIER = f"identifier must not exceed {MAX_IDENTIFIER_LENGTH} characters"


def _identifier(value: str) -> str:
    # RN-41: at most 128 characters. `value` is already normalized (space/TAB stripped, as
    # RN-20 does for the hash), which is exactly what the entity and the database receive;
    # `len` counts code points, as PostgreSQL's `char_length`, never bytes.
    text = _text(value)
    if len(text) > MAX_IDENTIFIER_LENGTH:
        raise _FieldError(_TOO_LONG_IDENTIFIER)
    return text


def _date(value: str) -> date:
    if not value:
        raise _FieldError(_REQUIRED)
    # `date.fromisoformat` alone also accepts 20260310 and 2026-W11-2; RN-41 is YYYY-MM-DD.
    if _DATE.fullmatch(value) is None:
        raise _FieldError("date must be in the format YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise _FieldError("date does not exist") from None


def _amount(value: str) -> Decimal:
    if not value:
        raise _FieldError(_REQUIRED)
    if _AMOUNT.fullmatch(value) is None:
        if _TOO_MANY_PLACES.fullmatch(value) is not None:
            # Rejected, never rounded; places are counted as written (RN-01).
            raise _FieldError("amount must not have more than 2 decimal places")
        raise _FieldError(
            "amount must be digits with an optional decimal point and 1 or 2 decimal places"
        )
    amount = Decimal(value)  # built from the text (RN-01)
    if amount <= 0:
        raise _FieldError("amount must be greater than zero")
    if amount >= _AMOUNT_LIMIT:
        raise _FieldError("amount exceeds 16 integer digits (NUMERIC(18,2))")
    return amount


def _currency(value: str) -> str:
    if not value:
        raise _FieldError(_REQUIRED)
    if _CURRENCY.fullmatch(value) is None:
        raise _FieldError("currency must be 3 uppercase letters (ISO 4217)")
    return value


# ---------------------------------------------------------------- layouts and records


@dataclass(frozen=True, slots=True)
class _Layout:
    required: tuple[str, ...]
    optional: tuple[str, ...]


_LAYOUTS: dict[BatchType, _Layout] = {
    BatchType.SETTLEMENTS: _Layout(
        required=("transaction_id", "settlement_id", "settlement_date", "net_amount", "currency"),
        optional=("gross_amount",),
    ),
    BatchType.LEDGER_ENTRIES: _Layout(
        required=("transaction_id", "transaction_date", "gross_amount", "currency"),
        optional=(),
    ),
}


class _Row:
    """Values of one record by column; converts them and collects their issues."""

    def __init__(self, line: int, values: Mapping[str, str]) -> None:
        self.line = line
        self._values = values
        self.issues: list[BatchValidationIssue] = []

    def read[T](self, column: str, convert: Callable[[str], T]) -> T | None:
        """Converted value of `column`, or ``None`` after recording its issue."""
        value = self._values[column]
        if _NUL in value:
            # Rejected in any field (RN-41); checked first, so it is the only issue.
            self.issues.append(BatchValidationIssue(self.line, column, _NUL_IN_FIELD))
            return None
        try:
            return convert(value)
        except _FieldError as error:
            self.issues.append(BatchValidationIssue(self.line, column, error.reason))
            return None

    def read_optional_amount(self, column: str) -> Decimal | None:
        """Amount of an optional column; absent or empty is ``None`` (RN-41)."""
        if not self._values.get(column, ""):
            return None
        return self.read(column, _amount)


def _ledger_entry(source: str, row: _Row) -> LedgerEntry | None:
    transaction_id = row.read("transaction_id", _identifier)
    transaction_date = row.read("transaction_date", _date)
    gross_amount = row.read("gross_amount", _amount)
    currency = row.read("currency", _currency)
    # A value is None only when its issue was recorded; the checks also narrow the types.
    if (
        transaction_id is None
        or transaction_date is None
        or gross_amount is None
        or currency is None
    ):
        return None
    return LedgerEntry(
        source=source,
        transaction_id=transaction_id,
        transaction_date=transaction_date,
        gross_amount=Money(gross_amount, currency),
    )


def _settlement(source: str, row: _Row) -> Settlement | None:
    transaction_id = row.read("transaction_id", _identifier)
    settlement_id = row.read("settlement_id", _identifier)
    settlement_date = row.read("settlement_date", _date)
    net_amount = row.read("net_amount", _amount)
    currency = row.read("currency", _currency)
    gross_amount = row.read_optional_amount("gross_amount")
    # `gross_amount` may be None when valid, so a failure there shows only in `row.issues`.
    if (
        row.issues
        or transaction_id is None
        or settlement_id is None
        or settlement_date is None
        or net_amount is None
        or currency is None
    ):
        return None
    return Settlement(
        source=source,
        transaction_id=transaction_id,
        settlement_id=settlement_id,
        settlement_date=settlement_date,
        net_amount=Money(net_amount, currency),
        gross_amount=None if gross_amount is None else Money(gross_amount, currency),
    )


_BUILDERS: dict[BatchType, Callable[[str, _Row], LedgerEntry | Settlement | None]] = {
    BatchType.SETTLEMENTS: _settlement,
    BatchType.LEDGER_ENTRIES: _ledger_entry,
}


# ---------------------------------------------------------------- checks


def _source_issues(source: str) -> list[BatchValidationIssue]:
    if not source.strip():
        return [BatchValidationIssue(None, None, "source must not be empty")]
    issues: list[BatchValidationIssue] = []
    if source != source.strip(" \t"):
        # Rejected, not fixed: the source enters the hash as given (RN-20).
        message = "source must not have spaces or tabs at the edges"
        issues.append(BatchValidationIssue(None, None, message))
    if _NUL in source:
        issues.append(BatchValidationIssue(None, None, "source must not contain a NUL character"))
    if len(source) > MAX_IDENTIFIER_LENGTH:
        # Counted as given: the source is not normalized (RN-20).
        message = f"source must not exceed {MAX_IDENTIFIER_LENGTH} characters"
        issues.append(BatchValidationIssue(None, None, message))
    return issues


def _decode(raw: bytes | bytearray) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        # `utf-8-sig` counts from after the BOM; report the offset in the file.
        offset = error.start + (len(codecs.BOM_UTF8) if raw.startswith(codecs.BOM_UTF8) else 0)
        issue = BatchValidationIssue(
            None, None, f"file is not valid UTF-8 (invalid byte at offset {offset})"
        )
        raise BatchValidationError([issue]) from None


class _CeilingExceededError(Exception):
    """One issue more than `MAX_ISSUES` was found: the reading stops."""


class _Issues:
    """Issues found so far, up to `MAX_ISSUES` (RN-41)."""

    def __init__(self) -> None:
        self.items: list[BatchValidationIssue] = []

    def add(self, issue: BatchValidationIssue) -> None:
        if len(self.items) >= MAX_ISSUES:
            raise _CeilingExceededError
        self.items.append(issue)

    def raise_if_any(self) -> None:
        if self.items:
            raise BatchValidationError(self.items)


def _check_header(header: tuple[str, ...], layout: _Layout, issues: _Issues) -> None:
    known = {*layout.required, *layout.optional}
    seen: set[str] = set()
    for position, column in enumerate(header, start=1):
        # The position, not the name: an unknown "column" may be data (no header line).
        if _NUL in column:
            message = f"header column {position} contains a NUL character"
            issues.add(BatchValidationIssue(_HEADER_LINE, None, message))
        elif column not in known:
            message = f"header column {position} is not a known column"
            issues.add(BatchValidationIssue(_HEADER_LINE, None, message))
        elif column in seen:
            message = f"header column {column} is repeated"
            issues.add(BatchValidationIssue(_HEADER_LINE, None, message))
        seen.add(column)
    for column in layout.required:
        if column not in seen:
            message = f"required header column {column} is missing"
            issues.add(BatchValidationIssue(_HEADER_LINE, None, message))
    issues.raise_if_any()  # header problems stop the reading


class _Reader:
    """Consumes the records of `_iter_records` and builds the entities (RN-20, RN-41).

    Blank lines (no fields, or one field that normalizes to empty) are kept pending, only
    as their number of fields (one byte each), and discarded at the end: trailing empty
    lines are dropped by the normalization of the hash (RN-20), so they are never
    materialized. A blank line followed by a non-blank record is in the middle of the file
    and is reported as a row with a wrong number of fields, as before.
    """

    def __init__(self, source: str, batch_type: BatchType) -> None:
        self._source = source
        self._layout = _LAYOUTS[batch_type]
        self._build = _BUILDERS[batch_type]
        self.issues = _Issues()
        self.header: tuple[str, ...] | None = None
        self._position: dict[str, int] = {}
        self.kept: list[tuple[str, ...]] = []  # raw fields of the non-blank rows, for the hash
        self.entities: list[LedgerEntry | Settlement] = []
        self._pending = bytearray()
        self._pending_line = 0

    def read(self, text: str) -> None:
        for event in _iter_records(text):
            if isinstance(event, _EmptyLines):
                self._hold(event.line, bytes(event.count))
                continue
            normalized = normalize_rows([event.fields])
            if event.problem is None and not normalized:
                # One field, blank after normalization (empty lines come as `_EmptyLines`).
                self._hold(event.line, b"\x01")
                continue
            # `normalize_rows` drops a lone blank row, but a blank field with a quote problem
            # (a final lone `"`) is still a malformed record.
            row = normalized[0] if normalized else ("",)
            if self.header is None:
                self._read_header(event, row)
            else:
                self._flush_pending(self.header)
                self._read_record(self.header, event, row)
        if self.header is None:
            raise BatchValidationError(
                [BatchValidationIssue(None, None, "file is empty: a header line is required")]
            )

    def _hold(self, line: int, field_counts: bytes) -> None:
        if not self._pending:
            self._pending_line = line
        self._pending.extend(field_counts)

    def _flush_pending(self, header: tuple[str, ...]) -> None:
        expected = len(header)
        for offset, found in enumerate(self._pending):
            message = f"expected {expected} fields, found {found}"
            self.issues.add(BatchValidationIssue(self._pending_line + offset, None, message))
        self._pending.clear()

    def _read_header(self, record: _RawRecord, row: tuple[str, ...]) -> None:
        if self._pending:
            # The first line is blank: it is the header (no fields or one empty field).
            row = () if self._pending[0] == 0 else ("",)
        elif record.problem is not None:
            raise BatchValidationError([BatchValidationIssue(_HEADER_LINE, None, record.problem)])
        _check_header(row, self._layout, self.issues)
        self.header = row
        self._position = {column: index for index, column in enumerate(row)}
        self.kept.append(record.fields)

    def _read_record(
        self, header: tuple[str, ...], record: _RawRecord, fields: tuple[str, ...]
    ) -> None:
        if record.problem is not None:
            self.issues.add(BatchValidationIssue(record.line, None, record.problem))
            return
        if len(fields) != len(header):
            message = f"expected {len(header)} fields, found {len(fields)}"
            self.issues.add(BatchValidationIssue(record.line, None, message))
            return
        self.kept.append(record.fields)
        row = _Row(record.line, dict(zip(header, fields, strict=True)))
        try:
            entity = self._build(self._source, row)
        except DomainError:
            # Defensive: the checks above mirror the entity rules; should the domain become
            # stricter, its error (which may quote the value) is not leaked (RN-42).
            message = "record rejected by domain validation"
            self.issues.add(BatchValidationIssue(record.line, None, message))
            return
        for issue in sorted(row.issues, key=lambda issue: self._position[cast(str, issue.field)]):
            self.issues.add(issue)
        if entity is not None:
            self.entities.append(entity)


def parse_batch_csv(
    raw: bytes | bytearray,
    source: str,
    batch_type: BatchType,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> ParsedBatch:
    """Read a CSV batch file into a `ParsedBatch` (RN-20, RN-41).

    Args:
        raw: The file content, as received (`bytes`, or the `bytearray` the API read it
            into, which is decoded the same way).
        source: Source of the batch and of every record; enters the hash as given.
        batch_type: Kind of records; defines the exact set of columns.
        max_bytes: Maximum size of `raw`, checked before decoding (default 10 MiB).

    Returns:
        The batch, with its records in file order and the hash of `batch_content_hash` over
        the same rows the records were built from.

    Raises:
        BatchValidationError: With every problem found (line, field and reason), up to
            `MAX_ISSUES`; one issue more stops the reading and adds a final item saying that
            further errors were not listed. Nothing is read further after a source/size,
            encoding, empty file or header problem. A file without records is an issue too.
    """
    source_and_size = _source_issues(source)
    if len(raw) > max_bytes:
        message = f"file exceeds the maximum size of {max_bytes} bytes"
        source_and_size.append(BatchValidationIssue(None, None, message))
    if source_and_size:
        raise BatchValidationError(source_and_size)

    reader = _Reader(source, batch_type)
    try:
        reader.read(_decode(raw))
    except _CeilingExceededError:
        final = BatchValidationIssue(None, None, _TOO_MANY_ISSUES)
        raise BatchValidationError([*reader.issues.items, final]) from None
    reader.issues.raise_if_any()
    if not reader.entities:
        raise BatchValidationError([BatchValidationIssue(None, None, "file has no records")])

    # Same hash as over every row of the file: trailing blank lines are dropped by the
    # normalization anyway, and a blank line in the middle always fails the field count.
    content_hash = batch_content_hash(source, reader.kept)
    return ParsedBatch(
        source=source,
        batch_type=batch_type,
        content_hash=content_hash,
        records=tuple(reader.entities),
    )
