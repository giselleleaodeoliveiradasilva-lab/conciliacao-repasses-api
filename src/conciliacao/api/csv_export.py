"""Safe CSV export of the current results and of the audit trail (RN-43; ADR-0020).

`write_csv` writes cells by their type (RN-43, amended):

- a **text** cell (`str`) that starts with ``=``, ``+``, ``-``, ``@``, TAB or CR gets a ``'``
  in front (`protect_text`), so a spreadsheet never runs it as a formula; a dangerous
  character elsewhere in the cell is left alone;
- a **`Money`** cell is written with its 2 places (``format(amount, "f")``, never `float`)
  and is never prefixed: ``-10.00`` stays ``-10.00``.

Every cell is quoted (``QUOTE_ALL``, inner quotes doubled, RFC 4180), every record ends with
CRLF, and the file is UTF-8 with a BOM. Every column that is not `Money` is text, including
UUIDs, dates, instants, enum values and hashes: for their fixed formats the protection is a
no-op, and it does not depend on those formats staying as they are (ADR-0020).

The rows of the two exports are built from the mappers of the JSON listings, so the columns,
their order and the formatting of each value are those of ``GET /reconciliation-results``
and ``GET /audit-events``; an absent value is an empty cell, and the discrepancies are
joined by ``|``. This module is part of the API (the HTTP representation of a read, like the
JSON), uses only the standard library and the domain `Money`, and does no I/O.
"""

import csv
import io
from collections.abc import Iterable, Sequence
from uuid import UUID

from conciliacao.api.mappers import to_audit_event_response, to_reconciliation_result_response
from conciliacao.api.schemas import AuditEventResponse, ReconciliationResultResponse
from conciliacao.domain.audit import AuditEvent
from conciliacao.domain.money import Money
from conciliacao.domain.stored_result import StoredReconciliationResult

DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
"""First characters of a text cell that get the ``'`` prefix (RN-43)."""

_PREFIX = "'"
_BOM = "﻿"
DISCREPANCY_SEPARATOR = "|"
"""Joins the discrepancies of a result in one cell, in the fixed order (ADR-0020)."""

type Cell = str | Money
"""A cell of the export: text (protected by RN-43) or money (never prefixed)."""


def protect_text(text: str) -> str:
    """The text of a cell as exported: with ``'`` in front when it starts dangerously (RN-43).

    A text that already starts with ``'`` gets no special treatment.
    """
    return _PREFIX + text if text.startswith(DANGEROUS_PREFIXES) else text


def _money_text(money: Money) -> str:
    # `Money` is always normalized to exactly 2 places; "f" never uses exponent notation.
    return format(money.amount, "f")


def _written(cell: Cell) -> str:
    return _money_text(cell) if isinstance(cell, Money) else protect_text(cell)


def write_csv(header: Sequence[str], rows: Iterable[Sequence[Cell]]) -> bytes:
    """The bytes of a CSV file with `header` and `rows`, protected by RN-43.

    UTF-8 with BOM, every cell quoted, CRLF after every record (the header included). No
    rows gives a file with only the header.

    Raises:
        ValueError: If a row does not have one cell per column of `header`.
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow([protect_text(name) for name in header])
    for row in rows:
        if len(row) != len(header):
            raise ValueError(f"row has {len(row)} cells, expected {len(header)}")
        writer.writerow([_written(cell) for cell in row])
    return (_BOM + buffer.getvalue()).encode("utf-8")


def _optional(value: UUID | str | None) -> str:
    return "" if value is None else str(value)


RECONCILIATION_RESULT_COLUMNS = (
    "result_id",
    "source",
    "transaction_id",
    "status",
    "discrepancies",
    "reference_date",
    "previous_result_id",
)
"""Columns of the results export: the fields of the JSON listing, in its order."""


def _result_row(item: ReconciliationResultResponse) -> tuple[Cell, ...]:
    return (
        str(item.result_id),
        item.source,
        item.transaction_id,
        item.status.value,
        DISCREPANCY_SEPARATOR.join(kind.value for kind in item.discrepancies),
        item.reference_date.isoformat(),
        _optional(item.previous_result_id),
    )


def reconciliation_results_csv(results: Iterable[StoredReconciliationResult]) -> bytes:
    """The results export: one row per given result, in the given order (RN-43)."""
    rows = (_result_row(to_reconciliation_result_response(result)) for result in results)
    return write_csv(RECONCILIATION_RESULT_COLUMNS, rows)


AUDIT_EVENT_COLUMNS = (
    "event_id",
    "event_type",
    "entity_type",
    "entity_id",
    "previous_state",
    "new_state",
    "reason",
    "author",
    "occurred_at",
    "correlation_id",
    "previous_hash",
    "hash",
)
"""Columns of the audit trail export: the fields of the JSON listing, in its order."""


def _event_row(item: AuditEventResponse) -> tuple[Cell, ...]:
    return (
        str(item.event_id),
        item.event_type.value,
        item.entity_type.value,
        str(item.entity_id),
        _optional(None if item.previous_state is None else item.previous_state.value),
        item.new_state.value,
        _optional(item.reason),
        item.author,
        item.occurred_at,  # ISO 8601 UTC with microseconds and Z, as in the JSON (RN-33)
        str(item.correlation_id),
        item.previous_hash,
        item.hash,
    )


def audit_events_csv(events: Iterable[AuditEvent]) -> bytes:
    """The audit trail export: one row per given event, in the given order (RN-43)."""
    return write_csv(AUDIT_EVENT_COLUMNS, (_event_row(to_audit_event_response(e)) for e in events))
