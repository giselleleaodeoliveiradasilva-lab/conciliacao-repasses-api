"""Unit tests of the safe CSV writer and of the export rows (RN-43; ADR-0020).

RN-43 (amended): a **text** cell that starts with ``=``, ``+``, ``-``, ``@``, TAB or CR gets
a ``'`` in front; a `Money` cell is written with 2 places and never prefixed (``-10.00`` stays
``-10.00``); every cell is quoted (QUOTE_ALL, RFC 4180) and every record ends with CRLF. The
file starts with the UTF-8 BOM (D5). The rows of the two exports mirror the JSON listings:
same columns, same order and the same formatting of each value.

The expected bytes are literals written by hand, never produced by the code under test.
"""

import csv
import io
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from conciliacao.api.csv_export import (
    AUDIT_EVENT_COLUMNS,
    DANGEROUS_PREFIXES,
    RECONCILIATION_RESULT_COLUMNS,
    audit_events_csv,
    protect_text,
    reconciliation_results_csv,
    write_csv,
)
from conciliacao.api.schemas import AuditEventResponse, ReconciliationResultResponse
from conciliacao.domain.audit import AuditEntityType, AuditEventType
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.money import Money
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from tests.builders import make_audit_event, make_stored_result

BOM = b"\xef\xbb\xbf"
DANGEROUS = ["=", "+", "-", "@", "\t", "\r"]


def _cells(raw: bytes) -> list[list[str]]:
    """Parse an exported file as a client would: BOM dropped, RFC 4180 quoting."""
    assert raw.startswith(BOM)
    return list(csv.reader(io.StringIO(raw[len(BOM) :].decode("utf-8"), newline="")))


def _unprotected(cell: str) -> str:
    """Undo the RN-43 prefix as a client that knows the rule would."""
    return cell[1:] if cell[:1] == "'" and cell[1:2] in DANGEROUS else cell


# ================================================================ text cells


@pytest.mark.parametrize("char", DANGEROUS, ids=["eq", "plus", "minus", "at", "tab", "cr"])
def test_rn43_text_cell_starting_with_a_dangerous_character_gets_a_quote_prefix(
    char: str,
) -> None:
    # Act
    raw = write_csv(("col",), [(f"{char}cmd",)])
    # Assert: the prefixed cell, quoted, after the header
    assert raw == BOM + f'"col"\r\n"\'{char}cmd"\r\n'.encode()


@pytest.mark.parametrize("char", DANGEROUS, ids=["eq", "plus", "minus", "at", "tab", "cr"])
def test_rn43_dangerous_character_in_the_middle_of_a_text_cell_is_not_prefixed(
    char: str,
) -> None:
    # Act
    raw = write_csv(("col",), [(f"a{char}b",)])
    # Assert
    assert raw == BOM + f'"col"\r\n"a{char}b"\r\n'.encode()


def test_rn43_dangerous_prefixes_are_exactly_the_ones_of_the_rule() -> None:
    # Assert
    assert frozenset(DANGEROUS_PREFIXES) == frozenset(DANGEROUS)


@pytest.mark.parametrize(
    ("text", "protected"),
    [
        pytest.param('=HYPERLINK("http://x","y")', '\'=HYPERLINK("http://x","y")', id="eq"),
        pytest.param("-10.00", "'-10.00", id="negative-looking-text"),
        pytest.param("@SUM(A1)", "'@SUM(A1)", id="at"),
        pytest.param("ACQUIRER_A", "ACQUIRER_A", id="plain"),
        pytest.param("", "", id="empty"),
        pytest.param(" =1+1", " =1+1", id="leading-space-not-in-the-rule"),
        pytest.param("'=x", "'=x", id="already-quoted-no-special-treatment"),
    ],
)
def test_rn43_protect_text(text: str, protected: str) -> None:
    # Act / Assert
    assert protect_text(text) == protected


# ================================================================ money cells


@pytest.mark.parametrize(
    ("amount", "written"),
    [
        pytest.param("-10.00", "-10.00", id="negative"),
        pytest.param("0.00", "0.00", id="zero"),
        pytest.param("-0.01", "-0.01", id="one-cent-below-zero"),
        pytest.param("10", "10.00", id="two-places-always"),
        pytest.param("1234567890123456.78", "1234567890123456.78", id="largest-stored"),
    ],
)
def test_rn43_money_cell_is_written_with_two_places_and_never_prefixed(
    amount: str, written: str
) -> None:
    # Act
    raw = write_csv(("amount",), [(Money(Decimal(amount), "BRL"),)])
    # Assert
    assert raw == BOM + f'"amount"\r\n"{written}"\r\n'.encode()


def test_rn43_money_and_text_side_by_side_follow_the_column_type() -> None:
    # Act: the same "-10.00" as text is prefixed, as money is not
    raw = write_csv(("text", "amount"), [("-10.00", Money(Decimal("-10.00"), "BRL"))])
    # Assert
    assert raw == BOM + b'"text","amount"\r\n"\'-10.00","-10.00"\r\n'


# ================================================================ format


def test_rn43_every_cell_is_quoted_and_every_record_ends_with_crlf() -> None:
    # Act
    raw = write_csv(("a", "b"), [("1", ""), ("x", "y")])
    # Assert
    assert raw == BOM + b'"a","b"\r\n"1",""\r\n"x","y"\r\n'


def test_rn43_file_starts_with_the_utf8_bom_and_keeps_non_ascii_text() -> None:
    # Act
    raw = write_csv(("motivo",), [("Correção nº 42 — ok",)])
    # Assert
    assert raw == BOM + '"motivo"\r\n"Correção nº 42 — ok"\r\n'.encode()


@pytest.mark.parametrize(
    ("text", "written"),
    [
        pytest.param('diz "olá"', '"diz ""olá"""', id="quotes-doubled"),
        pytest.param("linha 1\nlinha 2", '"linha 1\nlinha 2"', id="lf-inside"),
        pytest.param("linha 1\r\nlinha 2", '"linha 1\r\nlinha 2"', id="crlf-inside"),
        pytest.param("a,b", '"a,b"', id="comma-inside"),
    ],
)
def test_rn43_quotes_and_line_breaks_inside_text_follow_rfc_4180(text: str, written: str) -> None:
    # Act
    raw = write_csv(("col",), [(text,)])
    # Assert: the bytes, and a RFC 4180 reader gets the text back
    assert raw == BOM + f'"col"\r\n{written}\r\n'.encode()
    assert _cells(raw) == [["col"], [text]]


def test_rn43_empty_export_has_only_the_header() -> None:
    # Act
    raw = write_csv(("a", "b"), [])
    # Assert
    assert raw == BOM + b'"a","b"\r\n'


def test_rn43_row_with_a_wrong_number_of_cells_is_refused() -> None:
    # Act / Assert: a programming error, never a shifted column
    with pytest.raises(ValueError, match="2 cells, expected 1"):
        write_csv(("a",), [("x", "y")])


# ================================================================ properties


@given(st.lists(st.text(), min_size=1, max_size=5))
def test_rn43_no_exported_text_cell_starts_with_a_dangerous_character(texts: list[str]) -> None:
    # Act
    header = tuple(f"c{position}" for position in range(len(texts)))
    (_, row) = _cells(write_csv(header, [tuple(texts)]))
    # Assert
    assert not any(cell[:1] in DANGEROUS for cell in row)


@given(st.lists(st.text(), min_size=1, max_size=5))
def test_rn43_round_trip_gives_the_text_back_without_the_prefix(texts: list[str]) -> None:
    # Act
    header = tuple(f"c{position}" for position in range(len(texts)))
    (_, row) = _cells(write_csv(header, [tuple(texts)]))
    # Assert: a cell is the text itself, or "'" + text when the text starts dangerously
    assert [_unprotected(cell) for cell in row] == texts
    assert all(
        cell == text or (cell == "'" + text and text[:1] in DANGEROUS)
        for cell, text in zip(row, texts, strict=True)
    )


@given(
    st.decimals(
        places=2,
        allow_nan=False,
        allow_infinity=False,
        min_value=Decimal("-9999999999999999.99"),
        max_value=Decimal("9999999999999999.99"),
    )
)
def test_rn43_money_round_trip_keeps_the_value_with_two_places_and_no_prefix(
    amount: Decimal,
) -> None:
    # Act
    (_, (cell,)) = _cells(write_csv(("amount",), [(Money(amount, "BRL"),)]))
    # Assert
    assert cell[:1] != "'"
    assert Decimal(cell) == amount
    assert cell.split(".")[1].isdigit()
    assert len(cell.split(".")[1]) == 2


# ================================================================ export rows


def test_rn43_results_columns_mirror_the_json_listing() -> None:
    # Assert: same fields, same order as GET /reconciliation-results
    assert tuple(ReconciliationResultResponse.model_fields) == RECONCILIATION_RESULT_COLUMNS


def test_rn43_audit_event_columns_mirror_the_json_listing() -> None:
    # Assert: same fields, same order as GET /audit-events
    assert tuple(AuditEventResponse.model_fields) == AUDIT_EVENT_COLUMNS


def test_rn43_results_export_writes_each_field_as_in_the_json() -> None:
    # Arrange: a first result (no previous) and a later one with two discrepancies
    first = make_stored_result(
        result_id=UUID("5d0e6f7a-8b9c-4d1e-a2f3-b4c5d6e7f809"),
        key=MatchKey("ACQUIRER_A", "TX-1"),
        status=ReconciliationStatus.CONCILIADO,
        discrepancies=(),
        reference_date=date(2026, 3, 13),
    )
    second = make_stored_result(
        result_id=UUID("0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"),
        key=MatchKey("@SUM(A1)", "=1+2"),
        status=ReconciliationStatus.DIVERGENTE,
        discrepancies=(DiscrepancyType.VALOR, DiscrepancyType.PRAZO),
        reference_date=date(2026, 3, 14),
        previous_result_id=UUID("c4d5e6f7-a8b9-4c0d-9e1f-2a3b4c5d6e7f"),
    )
    # Act
    raw = reconciliation_results_csv([first, second])
    # Assert
    assert raw == BOM + (
        b'"result_id","source","transaction_id","status","discrepancies","reference_date",'
        b'"previous_result_id"\r\n'
        b'"5d0e6f7a-8b9c-4d1e-a2f3-b4c5d6e7f809","ACQUIRER_A","TX-1","CONCILIADO","",'
        b'"2026-03-13",""\r\n'
        b'"0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d","\'@SUM(A1)","\'=1+2","DIVERGENTE",'
        b'"VALOR|PRAZO","2026-03-14","c4d5e6f7-a8b9-4c0d-9e1f-2a3b4c5d6e7f"\r\n'
    )


def test_rn43_audit_events_export_writes_each_field_as_in_the_json() -> None:
    # Arrange: an automatic event (nulls) and a manual one with malicious texts
    automatic = make_audit_event(
        event_id=UUID("9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"),
        entity_id=UUID("5d0e6f7a-8b9c-4d1e-a2f3-b4c5d6e7f809"),
        previous_state=None,
        reason=None,
        occurred_at=datetime(2026, 11, 30, 12, 34, 56, 123456, tzinfo=UTC),
        correlation_id=UUID("2c7d9e14-8a3b-4f61-9d0e-5b6a7c8d9e0f"),
        hash="ab" * 32,
    )
    manual = make_audit_event(
        event_id=UUID("3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b"),
        event_type=AuditEventType.AJUSTE,
        entity_type=AuditEntityType.RESULTADO_CONCILIACAO,
        entity_id=UUID("7e6d5c4b-3a29-4180-9f7e-6d5c4b3a2918"),
        previous_state=ReconciliationStatus.DIVERGENTE,
        new_state=ReconciliationStatus.CONCILIADO,
        reason='=HYPERLINK("http://evil","x")',
        author="+analista",
        occurred_at=datetime(2026, 11, 30, 12, 35, tzinfo=UTC),
        correlation_id=UUID("9b2f6c1e-4d3a-4f8b-9c7d-1e2f3a4b5c6d"),
        previous_hash="ab" * 32,
        hash="cd" * 32,
    )
    # Act
    raw = audit_events_csv([automatic, manual])
    # Assert
    zeros, ab, cd = "0" * 64, "ab" * 32, "cd" * 32
    assert (
        raw
        == BOM
        + (
            '"event_id","event_type","entity_type","entity_id","previous_state","new_state",'
            '"reason","author","occurred_at","correlation_id","previous_hash","hash"\r\n'
            '"9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d","TRANSICAO_AUTOMATICA","RESULTADO_CONCILIACAO",'
            '"5d0e6f7a-8b9c-4d1e-a2f3-b4c5d6e7f809","","CONCILIADO","","sistema",'
            f'"2026-11-30T12:34:56.123456Z","2c7d9e14-8a3b-4f61-9d0e-5b6a7c8d9e0f","{zeros}",'
            f'"{ab}"\r\n'
            '"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b","AJUSTE","RESULTADO_CONCILIACAO",'
            '"7e6d5c4b-3a29-4180-9f7e-6d5c4b3a2918","DIVERGENTE","CONCILIADO",'
            '"\'=HYPERLINK(""http://evil"",""x"")","\'+analista","2026-11-30T12:35:00.000000Z",'
            f'"9b2f6c1e-4d3a-4f8b-9c7d-1e2f3a4b5c6d","{ab}","{cd}"\r\n'
        ).encode()
    )


@pytest.mark.parametrize(
    "value",
    [
        *(member.value for member in ReconciliationStatus),
        *(member.value for member in DiscrepancyType),
        *(member.value for member in AuditEventType),
        *(member.value for member in AuditEntityType),
    ],
)
def test_rn43_enum_values_never_need_the_prefix(value: str) -> None:
    # Assert: the protection of these system-generated columns is a no-op (ADR-0020)
    assert protect_text(value) == value
