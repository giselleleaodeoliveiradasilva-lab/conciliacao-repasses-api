"""Tests for the strict CSV batch reader `parse_batch_csv` (RN-01, RN-02, RN-20, RN-40, RN-41).

Rules: RN-01 (amounts are `Decimal` built from text, more than 2 places rejected, never
rounded), RN-02 (currency format), RN-20 (BOM discarded, source not normalized and rejected
with spaces at the edges, records built from the same normalized rows as the hash, header
only rejected), RN-40 (business dates are `date`), RN-41 (CSV layout, strict amounts > 0,
storage limit, maximum size checked before decoding, every error reported together with
line and field), RN-42 (typed errors, no raw exception leaks).

Expected hashes come from `batch_content_hash` over rows written by hand in each test (the
hash function itself is covered by golden values in `tests/unit/domain/test_batch.py`).
"""

import csv
import io
import itertools
import re
import tracemalloc
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

import conciliacao.infrastructure.csv.batch_reader as batch_reader
from conciliacao.domain.batch import BatchType, ParsedBatch, batch_content_hash, normalize_rows
from conciliacao.domain.entities import MAX_IDENTIFIER_LENGTH, LedgerEntry, Settlement
from conciliacao.domain.errors import (
    BatchValidationError,
    BatchValidationIssue,
    InvalidBatchError,
    InvalidSettlementError,
)
from conciliacao.domain.input_formats import MAX_BUSINESS_DATE, MIN_BUSINESS_DATE
from conciliacao.domain.money import Money
from conciliacao.infrastructure.csv.batch_reader import DEFAULT_MAX_BYTES, parse_batch_csv
from conciliacao.infrastructure.db.models import MONEY
from tests.builders import brl, make_ledger_entry, make_settlement

SOURCE = "ACQUIRER_A"
LEDGER_HEADER = "transaction_id,transaction_date,gross_amount,currency"
SETTLEMENT_HEADER = "transaction_id,settlement_id,settlement_date,net_amount,currency,gross_amount"
LEDGER_ROW = "TX-1,2026-03-10,100.00,BRL"
SETTLEMENT_ROW = "TX-1,ST-1,2026-03-12,97.51,BRL,100.00"
SENSITIVE = "PRIVATE-DATA-7Q"  # field content that must never appear in an issue message

type _Located = list[tuple[int | None, str | None]]


def _csv(*lines: str, newline: str = "\n") -> bytes:
    return (newline.join(lines) + newline).encode("utf-8")


def _ledger(raw: bytes, *, source: str = SOURCE) -> ParsedBatch:
    return parse_batch_csv(raw, source, BatchType.LEDGER_ENTRIES)


def _settlements(raw: bytes, *, source: str = SOURCE) -> ParsedBatch:
    return parse_batch_csv(raw, source, BatchType.SETTLEMENTS)


def _issues(
    raw: bytes, batch_type: BatchType, *, max_bytes: int = DEFAULT_MAX_BYTES
) -> tuple[BatchValidationIssue, ...]:
    with pytest.raises(BatchValidationError) as caught:
        parse_batch_csv(raw, SOURCE, batch_type, max_bytes=max_bytes)
    return caught.value.issues


def _located(issues: tuple[BatchValidationIssue, ...]) -> _Located:
    return [(issue.line, issue.field) for issue in issues]


def _ledger_issue(row: str) -> BatchValidationIssue:
    """The single issue of a ledger file with the valid header and `row` on line 2."""
    (issue,) = _issues(_csv(LEDGER_HEADER, row), BatchType.LEDGER_ENTRIES)
    return issue


# ================================================================ happy path


def test_rn20_reads_ledger_entries_with_the_source_parameter_in_file_order() -> None:
    # Arrange
    raw = _csv(LEDGER_HEADER, "TX-2,2026-03-11,50.10,BRL", LEDGER_ROW)
    # Act
    parsed = _ledger(raw)
    # Assert
    assert parsed.source == SOURCE
    assert parsed.batch_type is BatchType.LEDGER_ENTRIES
    assert parsed.records == (
        make_ledger_entry(
            transaction_id="TX-2", transaction_date=date(2026, 3, 11), gross_amount=brl("50.10")
        ),
        make_ledger_entry(),  # TX-1, 2026-03-10, 100.00 BRL
    )


def test_rn20_reads_settlements_with_gross_amount() -> None:
    # Act
    parsed = _settlements(_csv(SETTLEMENT_HEADER, SETTLEMENT_ROW))
    # Assert
    assert parsed.batch_type is BatchType.SETTLEMENTS
    assert parsed.records == (make_settlement(gross_amount=brl("100.00")),)


def test_rn20_hash_is_the_batch_hash_of_the_normalized_rows_header_included() -> None:
    # Arrange
    raw = _csv(LEDGER_HEADER, LEDGER_ROW)
    expected_rows = [
        ["transaction_id", "transaction_date", "gross_amount", "currency"],
        ["TX-1", "2026-03-10", "100.00", "BRL"],
    ]
    # Act / Assert
    assert _ledger(raw).content_hash == batch_content_hash(SOURCE, expected_rows)


def test_rn20_source_takes_part_in_the_hash() -> None:
    # Arrange
    raw = _csv(LEDGER_HEADER, LEDGER_ROW)
    # Act / Assert
    assert _ledger(raw).content_hash != _ledger(raw, source="ACQUIRER_B").content_hash


def test_rn20_source_with_inner_spaces_is_kept_as_given() -> None:
    # Act
    parsed = _ledger(_csv(LEDGER_HEADER, LEDGER_ROW), source="ACQ A")
    # Assert
    assert parsed.records == (make_ledger_entry(source="ACQ A"),)


def test_rn41_columns_may_come_in_any_order() -> None:
    # Arrange
    raw = _csv(
        "currency,gross_amount,transaction_date,transaction_id", "BRL,100.00,2026-03-10,TX-1"
    )
    # Act / Assert
    assert _ledger(raw).records == (make_ledger_entry(),)


def test_rn41_settlement_gross_amount_column_is_optional() -> None:
    # Arrange
    raw = _csv(
        "transaction_id,settlement_id,settlement_date,net_amount,currency",
        "TX-1,ST-1,2026-03-12,97.51,BRL",
    )
    # Act / Assert
    assert _settlements(raw).records == (make_settlement(gross_amount=None),)


def test_rn41_empty_settlement_gross_amount_is_none() -> None:
    # Act
    parsed = _settlements(_csv(SETTLEMENT_HEADER, "TX-1,ST-1,2026-03-12,97.51,BRL,"))
    # Assert
    assert parsed.records == (make_settlement(gross_amount=None),)


def test_rn21_repeated_key_in_the_same_file_is_left_to_the_import() -> None:
    # Arrange: same (source, transaction_id) twice; RN-21 is applied by ImportBatch
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, "TX-1,2026-03-10,1.00,BRL")
    # Act
    parsed = _ledger(raw)
    # Assert
    assert parsed.records == (make_ledger_entry(), make_ledger_entry(gross_amount=brl("1.00")))


# ================================================================ size and source


def test_rn41_file_exactly_at_the_maximum_size_is_accepted() -> None:
    # Arrange
    raw = _csv(LEDGER_HEADER, LEDGER_ROW)
    # Act
    parsed = parse_batch_csv(raw, SOURCE, BatchType.LEDGER_ENTRIES, max_bytes=len(raw))
    # Assert
    assert parsed.records == (make_ledger_entry(),)


def test_rn41_file_one_byte_above_the_maximum_size_is_rejected_before_decoding() -> None:
    # Arrange: the content is not even UTF-8; only the size issue shows it was not decoded
    raw = b"\xff" * 11
    # Act
    issues = _issues(raw, BatchType.LEDGER_ENTRIES, max_bytes=10)
    # Assert
    assert issues == (
        BatchValidationIssue(None, None, "file exceeds the maximum size of 10 bytes"),
    )


def test_rn41_default_maximum_size_is_10_mib() -> None:
    # Assert
    assert DEFAULT_MAX_BYTES == 10_485_760  # 10 * 1024 * 1024


def test_rn41_default_maximum_size_applies_when_not_given() -> None:
    # Arrange
    raw = b" " * (10_485_760 + 1)
    # Act
    issues = _issues(raw, BatchType.LEDGER_ENTRIES)
    # Assert
    assert issues == (
        BatchValidationIssue(None, None, "file exceeds the maximum size of 10485760 bytes"),
    )


@pytest.mark.parametrize("source", [" ACQ", "ACQ ", "\tACQ", "ACQ\t", " ACQ "])
def test_rn20_source_with_space_or_tab_at_the_edges_is_rejected_not_fixed(source: str) -> None:
    # Act
    with pytest.raises(BatchValidationError) as caught:
        parse_batch_csv(_csv(LEDGER_HEADER, LEDGER_ROW), source, BatchType.LEDGER_ENTRIES)
    # Assert
    assert caught.value.issues == (
        BatchValidationIssue(None, None, "source must not have spaces or tabs at the edges"),
    )


@pytest.mark.parametrize("source", ["", "\xa0", "\u3000"])
def test_rn20_empty_or_blank_source_is_rejected(source: str) -> None:
    # Act
    with pytest.raises(BatchValidationError) as caught:
        parse_batch_csv(_csv(LEDGER_HEADER, LEDGER_ROW), source, BatchType.LEDGER_ENTRIES)
    # Assert
    assert caught.value.issues == (BatchValidationIssue(None, None, "source must not be empty"),)


def test_rn20_rn41_source_and_size_issues_are_reported_together() -> None:
    # Act
    with pytest.raises(BatchValidationError) as caught:
        parse_batch_csv(b"12345", "", BatchType.LEDGER_ENTRIES, max_bytes=4)
    # Assert
    assert caught.value.issues == (
        BatchValidationIssue(None, None, "source must not be empty"),
        BatchValidationIssue(None, None, "file exceeds the maximum size of 4 bytes"),
    )


# ================================================================ decoding


def test_rn41_bytes_that_are_not_utf8_are_rejected_with_the_offset() -> None:
    # Arrange: 0xFF is never valid in UTF-8; header line is 54 bytes (53 + LF), then "TX-"
    raw = _csv(LEDGER_HEADER) + b"TX-\xff,2026-03-10,100.00,BRL\n"
    # Act
    issues = _issues(raw, BatchType.LEDGER_ENTRIES)
    # Assert: offset 54 + 3 = 57
    assert issues == (
        BatchValidationIssue(None, None, "file is not valid UTF-8 (invalid byte at offset 57)"),
    )


def test_rn41_invalid_utf8_offset_counts_the_bom_bytes() -> None:
    # Arrange: BOM (3 bytes) + "ab" + 0xFF
    raw = b"\xef\xbb\xbfab\xff"
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(None, None, "file is not valid UTF-8 (invalid byte at offset 5)"),
    )


def test_rn20_utf8_bom_at_the_start_is_discarded() -> None:
    # Arrange
    raw = _csv(LEDGER_HEADER, LEDGER_ROW)
    # Act
    with_bom = _ledger(b"\xef\xbb\xbf" + raw)
    # Assert
    assert with_bom == _ledger(raw)


def test_rn20_bom_after_the_start_is_content() -> None:
    # Arrange: a second BOM sticks to the first header column, which becomes unknown
    raw = b"\xef\xbb\xbf\xef\xbb\xbf" + _csv(LEDGER_HEADER, LEDGER_ROW)
    # Act / Assert
    assert _located(_issues(raw, BatchType.LEDGER_ENTRIES)) == [(1, None), (1, None)]


# ================================================================ line breaks and quotes


@pytest.mark.parametrize("newline", ["\r\n", "\r"])
def test_rn20_crlf_and_cr_line_breaks_give_the_same_batch_as_lf(newline: str) -> None:
    # Arrange
    lines = (LEDGER_HEADER, LEDGER_ROW, "TX-2,2026-03-11,50.10,BRL")
    # Act / Assert
    assert _ledger(_csv(*lines, newline=newline)) == _ledger(_csv(*lines))


def test_rn41_last_line_without_line_break_is_read() -> None:
    # Act / Assert
    assert _ledger(f"{LEDGER_HEADER}\n{LEDGER_ROW}".encode()).records == (make_ledger_entry(),)


def test_rn20_trailing_empty_lines_are_ignored() -> None:
    # Arrange: empty, space-only and CRLF-only trailing lines
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, "", "  ", "\t", newline="\r\n")
    # Act / Assert
    assert _ledger(raw) == _ledger(_csv(LEDGER_HEADER, LEDGER_ROW))


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        pytest.param('"TX,1"', "TX,1", id="comma"),
        pytest.param('"TX""1"', 'TX"1', id="quote"),
        pytest.param('"TX\n1"', "TX\n1", id="LF"),
        pytest.param('"TX\r\n1"', "TX\n1", id="CRLF-becomes-LF"),
        pytest.param('"TX\r1"', "TX\n1", id="CR-becomes-LF"),
        pytest.param('" TX-1\t"', "TX-1", id="edge-spaces-inside-quotes-stripped"),
        pytest.param("  TX-1\t", "TX-1", id="edge-spaces-unquoted-stripped"),
        pytest.param("TX 1", "TX 1", id="inner-space-kept"),
    ],
)
def test_rn20_records_are_built_from_the_normalized_fields(field: str, expected: str) -> None:
    # Arrange
    raw = _csv(LEDGER_HEADER, f"{field},2026-03-10,100.00,BRL")
    # Act / Assert
    assert _ledger(raw).records == (make_ledger_entry(transaction_id=expected),)


def test_rn20_quoted_fields_are_accepted_in_every_column() -> None:
    # Arrange
    raw = _csv(
        '"transaction_id","transaction_date","gross_amount","currency"',
        '"TX-1","2026-03-10","100.00","BRL"',
    )
    # Act / Assert
    assert _ledger(raw) == _ledger(_csv(LEDGER_HEADER, LEDGER_ROW))


def test_rn20_cr_and_lf_inside_quotes_give_the_same_hash_and_records() -> None:
    # Arrange: a\rb and a\nb normalize to the same field, so the batches are equal
    with_cr = _csv(LEDGER_HEADER, '"A\rB",2026-03-10,100.00,BRL')
    with_lf = _csv(LEDGER_HEADER, '"A\nB",2026-03-10,100.00,BRL')
    # Act / Assert
    assert _ledger(with_cr) == _ledger(with_lf)


def test_rn41_unterminated_quote_is_reported_on_the_line_where_the_record_starts() -> None:
    # Arrange
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, '"TX-2,2026-03-10,100.00,BRL', "TX-3,2026-03-10,1.00,BRL")
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(3, None, "unterminated quoted field"),
    )


@pytest.mark.parametrize("tail", [b'"', b'" \t', b'"\n\n'])
def test_rn41_unterminated_quote_on_a_trailing_blank_line_is_not_ignored(tail: bytes) -> None:
    # Arrange: the unterminated field is blank, so normalization would drop it as a trailing
    # empty line; the quote problem must still reject the file
    raw = _csv(LEDGER_HEADER, LEDGER_ROW) + tail
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(3, None, "unterminated quoted field"),
    )


def test_rn41_unterminated_quote_in_the_first_record_is_not_reported_as_an_empty_file() -> None:
    # Act / Assert
    assert _issues(b'"', BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(1, None, "unterminated quoted field"),
    )


@pytest.mark.parametrize(
    "row",
    [
        pytest.param('"TX"-1,2026-03-10,100.00,BRL', id="dash"),
        pytest.param('"TX" ,2026-03-10,100.00,BRL', id="space"),
        pytest.param('"TX"\t,2026-03-10,100.00,BRL', id="tab"),
    ],
)
def test_rn41_character_after_a_closing_quote_is_rejected(row: str) -> None:
    # Act / Assert: RFC 4180 does not allow spaces outside the quotes either
    assert _ledger_issue(row) == BatchValidationIssue(
        2, None, "unexpected character after a closing quote"
    )


def test_rn41_space_after_the_closing_quote_of_the_last_field_without_line_break() -> None:
    # Arrange: last field of the last line, no final line break
    raw = f'{LEDGER_HEADER}\nTX-1,2026-03-10,100.00,"BRL" '.encode()
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(2, None, "unexpected character after a closing quote"),
    )


@pytest.mark.parametrize("tail", ['"ab""', '"ab""""', '"""'])
def test_rn41_doubled_quote_at_the_end_of_the_file_is_an_unterminated_field(tail: str) -> None:
    # Arrange: `""` is an escaped quote, so the field never closes
    raw = f"{LEDGER_HEADER}\n{LEDGER_ROW}\n{tail}".encode()
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(3, None, "unterminated quoted field"),
    )


@pytest.mark.parametrize(
    "field",
    [
        pytest.param('TX"1', id="inside"),
        pytest.param('TX-1"', id="at-the-end"),
        pytest.param(' "TX-1"', id="space-before-the-opening-quote"),
    ],
)
def test_rn41_quote_inside_an_unquoted_field_is_rejected(field: str) -> None:
    # Act / Assert: RFC 4180 does not allow quotes in unquoted fields
    assert _ledger_issue(f"{field},2026-03-10,100.00,BRL") == BatchValidationIssue(
        2, None, "quote inside an unquoted field"
    )


def test_rn41_quote_error_in_a_row_does_not_hide_errors_of_other_rows() -> None:
    # Arrange
    raw = _csv(
        LEDGER_HEADER,
        'TX"1,2026-03-10,100.00,BRL',
        "TX-2,2026-03-10,0,BRL",
        '"TX-3"x,2026-03-10,100.00,BRL',
    )
    # Act / Assert
    assert _located(_issues(raw, BatchType.LEDGER_ENTRIES)) == [
        (2, None),
        (3, "gross_amount"),
        (4, None),
    ]


def test_rn41_line_is_the_physical_line_where_the_record_starts_after_multiline_fields() -> None:
    # Arrange: the quoted id holds 3 line breaks (CRLF, CR and LF, each one line), so the
    # record spans lines 2 to 5; the next record starts on line 6 and the last on line 7
    raw = _csv(
        LEDGER_HEADER,
        '"TX\r\nA\rB\n",2026-03-10,100.00,BRL',
        "TX-2,2026-03-10,0,BRL",
        "TX-3,2026-03-10,1.000,BRL",
    )
    # Act / Assert
    assert _located(_issues(raw, BatchType.LEDGER_ENTRIES)) == [
        (6, "gross_amount"),
        (7, "gross_amount"),
    ]


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_rn41_crlf_and_cr_count_as_one_line_each(newline: str) -> None:
    # Arrange
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, "TX-2,2026-03-10,0,BRL", newline=newline)
    # Act / Assert
    assert _located(_issues(raw, BatchType.LEDGER_ENTRIES)) == [(3, "gross_amount")]


def test_rn41_multiline_record_with_an_error_reports_its_first_line() -> None:
    # Arrange: the record starts on line 3 and ends on line 4
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, '"TX\n2",2026-03-10,0,BRL')
    # Act / Assert
    assert _located(_issues(raw, BatchType.LEDGER_ENTRIES)) == [(3, "gross_amount")]


def test_rn41_header_issues_are_on_line_1_even_when_the_header_spans_lines() -> None:
    # Arrange: the header record spans lines 1 and 2; an edge LF is content (RN-20), so the
    # third column is unknown and gross_amount is missing
    raw = _csv('transaction_id,transaction_date,"gross_amount\n",currency', "TX-1,2026-03-10,0,BRL")
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(1, None, "header column 3 is not a known column"),
        BatchValidationIssue(1, None, "required header column gross_amount is missing"),
    )


def test_rn41_empty_line_in_the_middle_is_a_row_with_a_wrong_number_of_fields() -> None:
    # Arrange
    raw = _csv(LEDGER_HEADER, "", LEDGER_ROW)
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(2, None, "expected 4 fields, found 0"),
    )


# ================================================================ empty file and header


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(b"", id="no-bytes"),
        pytest.param(b"\xef\xbb\xbf", id="bom-only"),
        pytest.param(b"\n\r\n  \n", id="empty-lines-only"),
    ],
)
def test_rn41_empty_file_is_rejected(raw: bytes) -> None:
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(None, None, "file is empty: a header line is required"),
    )


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(_csv(LEDGER_HEADER), id="header-only"),
        pytest.param(_csv(LEDGER_HEADER, "", " ", '""', "\t"), id="header-and-trailing-blanks"),
        pytest.param(LEDGER_HEADER.encode(), id="header-without-line-break"),
    ],
)
def test_rn20_rn41_file_without_records_is_a_batch_validation_issue(raw: bytes) -> None:
    # Act / Assert: reported by the reader, before the ParsedBatch is built
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(None, None, "file has no records"),
    )


def test_rn20_parsed_batch_built_directly_without_records_is_still_invalid() -> None:
    # Act / Assert: the domain rule of ParsedBatch is unchanged
    with pytest.raises(InvalidBatchError, match="no records"):
        ParsedBatch(SOURCE, BatchType.LEDGER_ENTRIES, "0" * 64, ())


# ================================================================ issue ceiling

_TOO_MANY = BatchValidationIssue(None, None, "too many errors; further errors were not listed")


def _zero_rows(count: int) -> bytes:
    """Ledger file whose rows 2..count+1 each have one issue (gross amount zero)."""
    return _csv(LEDGER_HEADER, *[f"TX-{n},2026-03-10,0,BRL" for n in range(count)])


def _count_tokenized_records(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Spy on the tokenizer: the returned list holds how many events it produced."""
    produced = [0]
    tokenize = batch_reader._iter_records

    def spy(text: str) -> Iterator[object]:
        for event in tokenize(text):
            produced[0] += 1
            yield event

    monkeypatch.setattr(batch_reader, "_iter_records", spy)
    return produced


def test_rn41_ceiling_is_1000_issues() -> None:
    # Assert
    assert batch_reader.MAX_ISSUES == 1000


def test_rn41_exactly_1000_issues_are_all_listed_without_the_final_item() -> None:
    # Act
    issues = _issues(_zero_rows(1000), BatchType.LEDGER_ENTRIES)
    # Assert: rows on lines 2..1001
    assert len(issues) == 1000
    assert issues[-1] == BatchValidationIssue(
        1001, "gross_amount", "amount must be greater than zero"
    )


def test_rn41_one_issue_above_the_ceiling_lists_1000_and_the_final_item() -> None:
    # Act
    issues = _issues(_zero_rows(1001), BatchType.LEDGER_ENTRIES)
    # Assert: 1000 listed (lines 2..1001) + the final item
    assert len(issues) == 1001
    assert issues[-2] == BatchValidationIssue(
        1001, "gross_amount", "amount must be greater than zero"
    )
    assert issues[-1] == _TOO_MANY


def test_rn41_reading_stops_when_the_ceiling_is_exceeded(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange: 5000 rows with an issue each
    produced = _count_tokenized_records(monkeypatch)
    # Act
    issues = _issues(_zero_rows(5000), BatchType.LEDGER_ENTRIES)
    # Assert: header + 1001 rows read (the 1001st issue stops the reading), not 5001
    assert issues[-1] == _TOO_MANY
    assert produced[0] == 1002


def test_rn41_row_with_several_issues_is_cut_at_the_ceiling() -> None:
    # Arrange: 4 issues per row (every field empty), so the 1001st issue is inside row 252
    raw = _csv(LEDGER_HEADER, *[",,,"] * 300)
    # Act
    issues = _issues(raw, BatchType.LEDGER_ENTRIES)
    # Assert: 250 rows x 4 = 1000 listed (lines 2..251), then the final item
    assert len(issues) == 1001
    assert issues[-2] == BatchValidationIssue(251, "currency", "required field is empty")
    assert issues[-1] == _TOO_MANY


def test_rn41_empty_lines_in_the_middle_respect_the_ceiling() -> None:
    # Arrange: 5000 empty lines between two rows (lines 3..5002)
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, *[""] * 5000, "TX-2,2026-03-10,1.00,BRL")
    # Act
    issues = _issues(raw, BatchType.LEDGER_ENTRIES)
    # Assert
    assert len(issues) == 1001
    assert issues[0] == BatchValidationIssue(3, None, "expected 4 fields, found 0")
    assert issues[999] == BatchValidationIssue(1002, None, "expected 4 fields, found 0")
    assert issues[-1] == _TOO_MANY


def test_rn41_blank_lines_in_the_middle_keep_their_number_of_fields() -> None:
    # Arrange: empty line (0 fields), spaces (1 field) and "" (1 field), in the middle
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, "", "  ", '""', "", "TX-2,2026-03-10,1.00,BRL")
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(3, None, "expected 4 fields, found 0"),
        BatchValidationIssue(4, None, "expected 4 fields, found 1"),
        BatchValidationIssue(5, None, "expected 4 fields, found 1"),
        BatchValidationIssue(6, None, "expected 4 fields, found 0"),
    )


def test_rn41_separate_groups_of_blank_lines_in_the_middle_are_each_reported_once() -> None:
    # Arrange: blank lines 3 and 5..6, each group followed by a row
    raw = _csv(
        LEDGER_HEADER,
        LEDGER_ROW,
        "",
        "TX-2,2026-03-10,1.00,BRL",
        " ",
        "",
        "TX-3,2026-03-10,1.00,BRL",
    )
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(3, None, "expected 4 fields, found 0"),
        BatchValidationIssue(5, None, "expected 4 fields, found 1"),
        BatchValidationIssue(6, None, "expected 4 fields, found 0"),
    )


@pytest.mark.parametrize(
    ("first_line", "unknown"),
    [
        pytest.param("", [], id="empty-first-line-has-no-columns"),
        pytest.param(
            "  ",
            [BatchValidationIssue(1, None, "header column 1 is not a known column")],
            id="blank-first-line-has-one-empty-column",
        ),
    ],
)
def test_rn41_blank_first_line_is_the_header(
    first_line: str, unknown: list[BatchValidationIssue]
) -> None:
    # Arrange: the real header comes on line 2
    raw = _csv(first_line, LEDGER_HEADER, LEDGER_ROW)
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        *unknown,
        BatchValidationIssue(1, None, "required header column transaction_id is missing"),
        BatchValidationIssue(1, None, "required header column transaction_date is missing"),
        BatchValidationIssue(1, None, "required header column gross_amount is missing"),
        BatchValidationIssue(1, None, "required header column currency is missing"),
    )


def test_rn41_lines_after_a_run_of_empty_lines_are_numbered_right() -> None:
    # Arrange: empty lines ended by CRLF (line 3), CRLF (line 4) and CR (line 5), in one run;
    # then an invalid row on line 6
    raw = _csv(LEDGER_HEADER, LEDGER_ROW) + b"\r\n\r\n\r" + b"TX-2,2026-03-10,0,BRL\n"
    # Act / Assert
    assert _located(_issues(raw, BatchType.LEDGER_ENTRIES)) == [
        (3, None),
        (4, None),
        (5, None),
        (6, "gross_amount"),
    ]


# ================================================================ trailing empty lines


def test_rn20_trailing_empty_lines_do_not_change_the_hash() -> None:
    # Arrange: trailing empty, space, quoted-empty and TAB lines
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, "", "  ", '""', "\t", newline="\r\n")
    expected_rows = [
        ["transaction_id", "transaction_date", "gross_amount", "currency"],
        ["TX-1", "2026-03-10", "100.00", "BRL"],
        [],
        ["  "],
        [""],
        ["\t"],
    ]
    # Act / Assert: same hash as the domain function over every row, trailing ones included
    assert _ledger(raw).content_hash == batch_content_hash(SOURCE, expected_rows)


# ================================================================ long quoted fields

_DOUBLED_QUOTES = 1_000_000
_MEMORY_BOUND = 40 * 1024 * 1024  # a backtracking regex needs ~146 MiB for 1M `""`


def _peak_memory_of_parsing(raw: bytes) -> tuple[ParsedBatch | BatchValidationError, int]:
    tracemalloc.start()
    try:
        outcome: ParsedBatch | BatchValidationError = _ledger(raw)
    except BatchValidationError as error:
        outcome = error
    finally:
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    return outcome, peak


def test_rn41_long_quoted_field_of_doubled_quotes_is_read_in_bounded_memory() -> None:
    # Arrange: an id made of 1M escaped quotes; read in full by the tokenizer, then rejected
    # by the 128-character limit of identifiers (RN-41)
    field = '"' + '""' * _DOUBLED_QUOTES + '"'
    raw = _csv(LEDGER_HEADER, f"{field},2026-03-10,100.00,BRL")
    # Act
    outcome, peak = _peak_memory_of_parsing(raw)
    _, record = batch_reader._iter_records(raw.decode("utf-8"))
    # Assert: the tokenizer unescapes the field to 1M quotes; the reader then rejects it
    assert isinstance(record, batch_reader._RawRecord)
    assert record.problem is None
    assert record.fields[0] == '"' * _DOUBLED_QUOTES
    assert isinstance(outcome, BatchValidationError)
    assert outcome.issues == (
        BatchValidationIssue(2, "transaction_id", "identifier must not exceed 128 characters"),
    )
    assert peak < _MEMORY_BOUND


def test_rn41_long_unterminated_field_of_doubled_quotes_is_rejected_in_bounded_memory() -> None:
    # Arrange: the same field without its closing quote, at the end of the file
    raw = _csv(LEDGER_HEADER, LEDGER_ROW) + ('"' + '""' * _DOUBLED_QUOTES).encode()
    # Act
    outcome, peak = _peak_memory_of_parsing(raw)
    # Assert
    assert isinstance(outcome, BatchValidationError)
    assert outcome.issues == (BatchValidationIssue(3, None, "unterminated quoted field"),)
    assert peak < _MEMORY_BOUND


# Reference: the previous backtracking regex, kept only as a differential oracle (ADR-0011).
_BACKTRACKING_QUOTED = re.compile(r'"([^"]*(?:""[^"]*)*)"(?!")')


def test_rn20_quoted_field_regex_splits_exactly_like_the_backtracking_reference() -> None:
    # Arrange: every string of up to 7 characters over `a`, `,`, `"` and LF (21845 strings)
    texts = [
        "".join(chars) for size in range(8) for chars in itertools.product('a,"\n', repeat=size)
    ]
    # Act: same match (or none), same span and same content group
    mismatches = [
        text
        for text in texts
        if _match_view(batch_reader._QUOTED.match(text))
        != _match_view(_BACKTRACKING_QUOTED.match(text))
    ]
    # Assert
    assert mismatches == []


def _match_view(match: re.Match[str] | None) -> tuple[tuple[int, int], str] | None:
    return None if match is None else (match.span(), match.group(1))


def test_rn20_trailing_empty_lines_are_not_materialized(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    produced = _count_tokenized_records(monkeypatch)
    raw = _csv(LEDGER_HEADER, LEDGER_ROW) + b"\n" * 100_000 + b"\r\n" * 100_000
    # Act
    parsed = _ledger(raw)
    # Assert: header, row and one event for the whole run of 200000 empty lines
    assert parsed.records == (make_ledger_entry(),)
    assert produced[0] == 3


# ================================================================ NUL (U+0000)


def test_rn41_nul_in_the_source_is_rejected() -> None:
    # Act
    with pytest.raises(BatchValidationError) as caught:
        parse_batch_csv(_csv(LEDGER_HEADER, LEDGER_ROW), "ACQ\x00A", BatchType.LEDGER_ENTRIES)
    # Assert
    assert caught.value.issues == (
        BatchValidationIssue(None, None, "source must not contain a NUL character"),
    )


def test_rn41_nul_in_a_header_column_is_reported_by_position() -> None:
    # Arrange
    raw = _csv("transaction_id,transaction_date,gross_amount,curr\x00ency", LEDGER_ROW)
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(1, None, "header column 4 contains a NUL character"),
        BatchValidationIssue(1, None, "required header column currency is missing"),
    )


@pytest.mark.parametrize(
    ("row", "field"),
    [
        pytest.param("TX\x001,2026-03-10,100.00,BRL", "transaction_id", id="unquoted-id"),
        pytest.param("\x00,2026-03-10,100.00,BRL", "transaction_id", id="nul-only-id"),
        pytest.param('TX-1,2026-03-10,"10\x000",BRL', "gross_amount", id="quoted-amount"),
        pytest.param("TX-1,2026-03-10\x00,100.00,BRL", "transaction_date", id="date"),
        pytest.param("TX-1,2026-03-10,100.00,BR\x00", "currency", id="currency"),
    ],
)
def test_rn41_nul_in_a_data_field_is_rejected_with_line_and_field(row: str, field: str) -> None:
    # Act / Assert: only the NUL issue, not a format issue too
    assert _ledger_issue(row) == BatchValidationIssue(2, field, "field contains a NUL character")


def test_rn41_nul_in_the_optional_settlement_gross_amount_is_rejected() -> None:
    # Act / Assert
    assert _issues(
        _csv(SETTLEMENT_HEADER, "TX-1,ST-1,2026-03-12,97.51,BRL,\x00"), BatchType.SETTLEMENTS
    ) == (BatchValidationIssue(2, "gross_amount", "field contains a NUL character"),)


def test_rn41_nul_does_not_break_line_numbering() -> None:
    # Arrange: a quoted multiline id with NUL spans lines 2..3; NULs on line 4; error on line 5
    raw = _csv(
        LEDGER_HEADER,
        '"TX\x00\n1",2026-03-10,100.00,BRL',
        "\x00\x00,2026-03-10,100.00,BRL",
        "TX-3,2026-03-10,0,BRL",
    )
    # Act / Assert
    assert _located(_issues(raw, BatchType.LEDGER_ENTRIES)) == [
        (2, "transaction_id"),
        (4, "transaction_id"),
        (5, "gross_amount"),
    ]


def test_rn41_file_without_header_is_rejected_on_line_1() -> None:
    # Arrange: the first line is data
    raw = _csv(LEDGER_ROW, "TX-2,2026-03-11,50.10,BRL")
    # Act
    issues = _issues(raw, BatchType.LEDGER_ENTRIES)
    # Assert: 4 unknown columns, then the 4 required ones missing
    assert issues == (
        BatchValidationIssue(1, None, "header column 1 is not a known column"),
        BatchValidationIssue(1, None, "header column 2 is not a known column"),
        BatchValidationIssue(1, None, "header column 3 is not a known column"),
        BatchValidationIssue(1, None, "header column 4 is not a known column"),
        BatchValidationIssue(1, None, "required header column transaction_id is missing"),
        BatchValidationIssue(1, None, "required header column transaction_date is missing"),
        BatchValidationIssue(1, None, "required header column gross_amount is missing"),
        BatchValidationIssue(1, None, "required header column currency is missing"),
    )


def test_rn41_unknown_column_is_rejected_without_echoing_its_name() -> None:
    # Arrange
    raw = _csv(f"{LEDGER_HEADER},{SENSITIVE}", f"{LEDGER_ROW},x")
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(1, None, "header column 5 is not a known column"),
    )


def test_rn41_column_of_the_other_batch_type_is_unknown() -> None:
    # Arrange: settlement_id belongs to settlements, not to ledger entries
    raw = _csv(f"{LEDGER_HEADER},settlement_id", f"{LEDGER_ROW},ST-1")
    # Act / Assert
    assert _located(_issues(raw, BatchType.LEDGER_ENTRIES)) == [(1, None)]


def test_rn41_header_is_case_sensitive() -> None:
    # Arrange
    raw = _csv("transaction_id,transaction_date,gross_amount,Currency", LEDGER_ROW)
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(1, None, "header column 4 is not a known column"),
        BatchValidationIssue(1, None, "required header column currency is missing"),
    )


def test_rn41_repeated_column_is_rejected() -> None:
    # Arrange
    raw = _csv(f"{LEDGER_HEADER},currency", f"{LEDGER_ROW},BRL")
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(1, None, "header column currency is repeated"),
    )


def test_rn41_repeated_optional_gross_amount_column_is_rejected() -> None:
    # Arrange
    raw = _csv(f"{SETTLEMENT_HEADER},gross_amount", f"{SETTLEMENT_ROW},100.00")
    # Act / Assert
    assert _issues(raw, BatchType.SETTLEMENTS) == (
        BatchValidationIssue(1, None, "header column gross_amount is repeated"),
    )


@pytest.mark.parametrize(
    ("header", "missing"),
    [
        ("transaction_date,gross_amount,currency", "transaction_id"),
        ("transaction_id,gross_amount,currency", "transaction_date"),
        ("transaction_id,transaction_date,currency", "gross_amount"),
        ("transaction_id,transaction_date,gross_amount", "currency"),
    ],
)
def test_rn41_missing_required_ledger_column_is_rejected(header: str, missing: str) -> None:
    # Act / Assert
    assert _issues(_csv(header, "a,b,c"), BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(1, None, f"required header column {missing} is missing"),
    )


_SETTLEMENT_REQUIRED = (
    "transaction_id",
    "settlement_id",
    "settlement_date",
    "net_amount",
    "currency",
)


@pytest.mark.parametrize("missing", _SETTLEMENT_REQUIRED)
def test_rn41_missing_required_settlement_column_is_rejected(missing: str) -> None:
    # Arrange
    header = ",".join(column for column in _SETTLEMENT_REQUIRED if column != missing)
    # Act / Assert
    assert _issues(_csv(header, "a,b,c,d"), BatchType.SETTLEMENTS) == (
        BatchValidationIssue(1, None, f"required header column {missing} is missing"),
    )


def test_rn20_header_columns_are_normalized_before_checking() -> None:
    # Arrange
    raw = _csv(' transaction_id ,\ttransaction_date,"gross_amount ",currency', LEDGER_ROW)
    # Act / Assert
    assert _ledger(raw).records == (make_ledger_entry(),)


def test_rn41_header_errors_stop_the_reading_of_the_rows() -> None:
    # Arrange: the rows have errors too, but are not read
    raw = _csv("transaction_id,transaction_date,gross_amount", "TX-1,2026-03-10,0", '"TX-2')
    # Act / Assert
    assert _located(_issues(raw, BatchType.LEDGER_ENTRIES)) == [(1, None)]


def test_rn41_quote_error_in_the_header_stops_the_reading_of_the_rows() -> None:
    # Arrange
    raw = _csv('transaction_id,transaction_date,gross_amount,cur"rency', "TX-1,2026-03-10,0,BRL")
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(1, None, "quote inside an unquoted field"),
    )


# ================================================================ rows


@pytest.mark.parametrize(
    ("row", "found"),
    [("TX-1,2026-03-10,100.00", 3), ("TX-1,2026-03-10,100.00,BRL,", 5), ("TX-1", 1)],
)
def test_rn41_row_with_another_number_of_fields_is_rejected(row: str, found: int) -> None:
    # Act / Assert
    assert _ledger_issue(row) == BatchValidationIssue(2, None, f"expected 4 fields, found {found}")


@pytest.mark.parametrize(
    ("row", "field"),
    [
        (",2026-03-10,100.00,BRL", "transaction_id"),
        ("TX-1,,100.00,BRL", "transaction_date"),
        ("TX-1,2026-03-10,,BRL", "gross_amount"),
        ("TX-1,2026-03-10,100.00,", "currency"),
        (" \t ,2026-03-10,100.00,BRL", "transaction_id"),
        ('"",2026-03-10,100.00,BRL', "transaction_id"),
    ],
)
def test_rn41_empty_required_ledger_field_is_rejected_with_line_and_field(
    row: str, field: str
) -> None:
    # Act / Assert
    assert _ledger_issue(row) == BatchValidationIssue(2, field, "required field is empty")


@pytest.mark.parametrize(
    ("row", "field"),
    [
        (",ST-1,2026-03-12,97.51,BRL,", "transaction_id"),
        ("TX-1,,2026-03-12,97.51,BRL,", "settlement_id"),
        ("TX-1,ST-1,,97.51,BRL,", "settlement_date"),
        ("TX-1,ST-1,2026-03-12,,BRL,", "net_amount"),
        ("TX-1,ST-1,2026-03-12,97.51,,", "currency"),
    ],
)
def test_rn41_empty_required_settlement_field_is_rejected_with_line_and_field(
    row: str, field: str
) -> None:
    # Act / Assert
    assert _issues(_csv(SETTLEMENT_HEADER, row), BatchType.SETTLEMENTS) == (
        BatchValidationIssue(2, field, "required field is empty"),
    )


@pytest.mark.parametrize("blank", ["\xa0", "\u2003", "\u3000", "\xa0 \xa0", '"\n"'])
def test_rn41_id_with_only_unicode_spaces_rejects_the_batch(blank: str) -> None:
    # Arrange: RN-20 keeps NBSP etc. as content, but the field is blank (decision of RN-41)
    raw = _csv(SETTLEMENT_HEADER, f"TX-1,{blank},2026-03-12,97.51,BRL,")
    # Act / Assert
    assert _issues(raw, BatchType.SETTLEMENTS) == (
        BatchValidationIssue(2, "settlement_id", "required field is empty"),
    )


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("100", "100.00"),
        ("100.5", "100.50"),
        ("100.50", "100.50"),
        ("0.01", "0.01"),
        ("007.10", "7.10"),
        ("9999999999999999.99", "9999999999999999.99"),
        ("0009999999999999999.99", "9999999999999999.99"),
        (" 100.00\t", "100.00"),
    ],
)
def test_rn01_rn41_valid_amounts_are_read_exactly(amount: str, expected: str) -> None:
    # Act
    parsed = _ledger(_csv(LEDGER_HEADER, f"TX-1,2026-03-10,{amount},BRL"))
    # Assert
    assert parsed.records == (make_ledger_entry(gross_amount=brl(expected)),)


_FORMAT = "amount must be digits with an optional decimal point and 1 or 2 decimal places"


@pytest.mark.parametrize(
    "amount",
    [
        pytest.param("-1.00", id="minus"),
        pytest.param("+1.00", id="plus"),
        pytest.param("1e2", id="exponent"),
        pytest.param("1.0E+2", id="exponent-upper"),
        pytest.param('"1,000.00"', id="thousands-comma"),
        pytest.param("1.000.00", id="thousands-point"),
        pytest.param('"10,50"', id="decimal-comma"),
        pytest.param("1 000", id="inner-space"),
        pytest.param('"1\n000"', id="inner-line-break"),
        pytest.param('"100.00\n"', id="edge-line-break"),
        pytest.param("\xa0100.00", id="edge-nbsp"),
        pytest.param("1.", id="point-without-decimals"),
        pytest.param(".50", id="point-without-integer"),
        pytest.param("1_000", id="underscore"),
        pytest.param("NaN", id="nan"),
        pytest.param("Infinity", id="infinity"),
        pytest.param("0x10", id="hex"),
        pytest.param("R$10", id="currency-symbol"),
        pytest.param("\u0661\u0660", id="arabic-indic-digits"),
        pytest.param("\uff11\uff10", id="fullwidth-digits"),
        pytest.param(SENSITIVE, id="text"),
    ],
)
def test_rn41_amount_outside_the_strict_format_is_rejected(amount: str) -> None:
    # Act / Assert
    assert _ledger_issue(f"TX-1,2026-03-10,{amount},BRL") == BatchValidationIssue(
        2, "gross_amount", _FORMAT
    )


@pytest.mark.parametrize("amount", ["1.234", "10.250", "0.001", "100.000"])
def test_rn01_amount_with_more_than_2_decimal_places_is_rejected_not_rounded(amount: str) -> None:
    # Act / Assert: places are counted as written, 10.250 included
    assert _ledger_issue(f"TX-1,2026-03-10,{amount},BRL") == BatchValidationIssue(
        2, "gross_amount", "amount must not have more than 2 decimal places"
    )


@pytest.mark.parametrize("amount", ["0", "0.00", "000.0", "0.0"])
def test_rn41_zero_amount_is_rejected(amount: str) -> None:
    # Act / Assert
    assert _ledger_issue(f"TX-1,2026-03-10,{amount},BRL") == BatchValidationIssue(
        2, "gross_amount", "amount must be greater than zero"
    )


@pytest.mark.parametrize("amount", ["10000000000000000", "10000000000000000.00", "1" * 40])
def test_rn41_amount_above_numeric_18_2_is_rejected_not_truncated(amount: str) -> None:
    # Act / Assert: 17 or more integer digits do not fit 16 integer digits
    assert _ledger_issue(f"TX-1,2026-03-10,{amount},BRL") == BatchValidationIssue(
        2, "gross_amount", "amount exceeds 16 integer digits (NUMERIC(18,2))"
    )


def test_rn41_amount_limit_matches_the_money_column_of_the_database() -> None:
    # Assert: 16 integer digits = precision 18 - scale 2
    assert (MONEY.precision, MONEY.scale) == (18, 2)


@pytest.mark.parametrize(
    ("row", "field", "message"),
    [
        ("TX-1,ST-1,2026-03-12,0,BRL,", "net_amount", "amount must be greater than zero"),
        ("TX-1,ST-1,2026-03-12,-97.51,BRL,", "net_amount", _FORMAT),
        ("TX-1,ST-1,2026-03-12,97.51,BRL,0.00", "gross_amount", "amount must be greater than zero"),
        ("TX-1,ST-1,2026-03-12,97.51,BRL,1e2", "gross_amount", _FORMAT),
        (
            "TX-1,ST-1,2026-03-12,97.51,BRL,100.001",
            "gross_amount",
            "amount must not have more than 2 decimal places",
        ),
    ],
)
def test_rn41_settlement_amounts_are_validated(row: str, field: str, message: str) -> None:
    # Act / Assert
    assert _issues(_csv(SETTLEMENT_HEADER, row), BatchType.SETTLEMENTS) == (
        BatchValidationIssue(2, field, message),
    )


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("20260310", id="basic-format"),
        pytest.param("2026-W11-2", id="week-date"),
        pytest.param("2026-069", id="ordinal-date"),
        pytest.param("2026-3-10", id="no-zero-padding"),
        pytest.param("2026/03/10", id="slashes"),
        pytest.param("10/03/2026", id="brazilian"),
        pytest.param("10-03-2026", id="day-first"),
        pytest.param("2026-03-10T00:00", id="datetime"),
        pytest.param("2026-03-10 00:00", id="datetime-space"),
        pytest.param("+2026-03-10", id="sign"),
        pytest.param("\uff12\uff10\uff12\uff16-03-10", id="fullwidth-digits"),
        pytest.param("\u0662\u0660\u0662\u0666-03-10", id="arabic-indic-digits"),
        pytest.param('"2026-03-10\n"', id="edge-line-break"),
        pytest.param(SENSITIVE, id="text"),
    ],
)
def test_rn40_rn41_date_outside_the_strict_iso_format_is_rejected(value: str) -> None:
    # Act / Assert: date.fromisoformat alone would accept 20260310 and 2026-W11-2
    assert _ledger_issue(f"TX-1,{value},100.00,BRL") == BatchValidationIssue(
        2, "transaction_date", "date must be in the format YYYY-MM-DD"
    )


@pytest.mark.parametrize(
    "value", ["2026-02-29", "2026-02-30", "2026-13-01", "2026-00-10", "0000-01-01"]
)
def test_rn40_rn41_date_that_does_not_exist_is_rejected(value: str) -> None:
    # Act / Assert
    assert _ledger_issue(f"TX-1,{value},100.00,BRL") == BatchValidationIssue(
        2, "transaction_date", "date does not exist"
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2024-02-29", date(2024, 2, 29)),
        ("1900-01-01", date(1900, 1, 1)),  # first day of the business range (RN-41)
        ("2999-12-31", date(2999, 12, 31)),  # last day of the business range (RN-41)
    ],
)
def test_rn40_rn41_valid_iso_dates_inside_the_business_range_are_read(
    value: str, expected: date
) -> None:
    # Act
    parsed = _ledger(_csv(LEDGER_HEADER, f"TX-1,{value},100.00,BRL"))
    # Assert
    assert parsed.records == (make_ledger_entry(transaction_date=expected),)


DATE_RANGE = "date must be between 1900-01-01 and 2999-12-31"


@pytest.mark.parametrize("value", ["1899-12-31", "3000-01-01", "0001-01-01", "9999-12-30"])
def test_rn41_transaction_date_outside_the_business_range_is_a_batch_issue(value: str) -> None:
    # Act / Assert: line and field, a fixed message without the value
    assert _ledger_issue(f"TX-1,{value},100.00,BRL") == BatchValidationIssue(
        2, "transaction_date", DATE_RANGE
    )


@pytest.mark.parametrize("value", ["1899-12-31", "3000-01-01"])
def test_rn41_settlement_date_outside_the_business_range_is_a_batch_issue(value: str) -> None:
    # Act / Assert
    assert _issues(
        _csv(SETTLEMENT_HEADER, f"TX-1,ST-1,{value},97.51,BRL,"), BatchType.SETTLEMENTS
    ) == (BatchValidationIssue(2, "settlement_date", DATE_RANGE),)


def test_rn40_settlement_date_is_validated() -> None:
    # Act / Assert
    assert _issues(
        _csv(SETTLEMENT_HEADER, "TX-1,ST-1,20260312,97.51,BRL,"), BatchType.SETTLEMENTS
    ) == (BatchValidationIssue(2, "settlement_date", "date must be in the format YYYY-MM-DD"),)


@pytest.mark.parametrize(
    "currency", ["brl", "Brl", "BR", "BRLL", "BR1", "\xc0BC", "B R", SENSITIVE]
)
def test_rn02_currency_outside_the_iso_4217_format_is_rejected(currency: str) -> None:
    # Act / Assert
    assert _ledger_issue(f"TX-1,2026-03-10,100.00,{currency}") == BatchValidationIssue(
        2, "currency", "currency must be 3 uppercase letters (ISO 4217)"
    )


def test_rn02_currency_applies_to_net_and_gross_settlement_amounts() -> None:
    # Act
    parsed = _settlements(_csv(SETTLEMENT_HEADER, "TX-1,ST-1,2026-03-12,97.51,USD,100.00"))
    # Assert
    assert parsed.records == (
        make_settlement(
            net_amount=Money(Decimal("97.51"), "USD"), gross_amount=Money(Decimal("100.00"), "USD")
        ),
    )


# ================================================================ aggregation


def test_rn41_every_issue_of_the_file_is_reported_together_in_file_and_column_order() -> None:
    # Arrange: columns in a non-standard order; issues follow the header order
    raw = _csv(
        "currency,gross_amount,transaction_date,transaction_id",
        "BRL,100.00,2026-03-10,TX-1",
        "brl,0,20260310,",
        "BRL,1.234,2026-02-30,TX-3",
        "BRL,1.00",
        "USD,1.00,2026-03-10,TX-5",
    )
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(3, "currency", "currency must be 3 uppercase letters (ISO 4217)"),
        BatchValidationIssue(3, "gross_amount", "amount must be greater than zero"),
        BatchValidationIssue(3, "transaction_date", "date must be in the format YYYY-MM-DD"),
        BatchValidationIssue(3, "transaction_id", "required field is empty"),
        BatchValidationIssue(4, "gross_amount", "amount must not have more than 2 decimal places"),
        BatchValidationIssue(4, "transaction_date", "date does not exist"),
        BatchValidationIssue(5, None, "expected 4 fields, found 2"),
    )


def test_rn41_issue_messages_never_echo_field_content() -> None:
    # Arrange: SENSITIVE in an unknown-format amount, date, currency and an NBSP-padded id
    raw = _csv(
        SETTLEMENT_HEADER,
        f"TX-1,ST-1,{SENSITIVE},{SENSITIVE},{SENSITIVE},{SENSITIVE}1",
        f"TX-2,\xa0,2026-03-12,{SENSITIVE}.001,BRL,",
        f'"{SENSITIVE}"x,ST-3,2026-03-12,1.00,BRL,',
    )
    # Act
    with pytest.raises(BatchValidationError) as caught:
        _settlements(raw)
    # Assert
    assert len(caught.value.issues) == 7
    assert SENSITIVE not in str(caught.value)
    assert all(SENSITIVE not in issue.message for issue in caught.value.issues)


def test_rn42_domain_rejection_of_a_record_becomes_an_issue_without_echoing_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange: a stricter entity rule than the reader's checks (defensive conversion)
    def reject(**_: object) -> Settlement:
        raise InvalidSettlementError(f"settlement_id {SENSITIVE!r} is not allowed")

    monkeypatch.setattr(batch_reader, "Settlement", reject)
    raw = _csv(SETTLEMENT_HEADER, SETTLEMENT_ROW)
    # Act
    issues = _issues(raw, BatchType.SETTLEMENTS)
    # Assert
    assert issues == (BatchValidationIssue(2, None, "record rejected by domain validation"),)


# ================================================================ properties (hypothesis)

_LEDGER_COLUMNS = ("transaction_id", "transaction_date", "gross_amount", "currency")
_SETTLEMENT_COLUMNS = (
    "transaction_id",
    "settlement_id",
    "settlement_date",
    "net_amount",
    "currency",
    "gross_amount",
)

# Text that survives the RN-20 normalization unchanged and is a valid required field: no CR
# (it would become LF), no NUL (rejected, RN-41), no space/TAB at the edges and not blank for
# `str.strip()`; at most 128 characters (RN-41).
_ids = (
    st.text(
        st.characters(exclude_categories=["Cs"], exclude_characters="\r\x00"),
        min_size=1,
        max_size=MAX_IDENTIFIER_LENGTH,
    )
    .filter(lambda value: value == value.strip(" \t"))
    .filter(lambda value: value.strip() != "")
)
_sources = _ids
_amounts = st.decimals(
    min_value=Decimal("0.01"),
    max_value=Decimal("9999999999999999.99"),
    places=2,
    allow_nan=False,
    allow_infinity=False,
)
_currencies = st.from_regex(r"[A-Z]{3}", fullmatch=True)
# Business dates accepted at the boundary (RN-41): 1900-01-01 to 2999-12-31.
_business_dates = st.dates(min_value=MIN_BUSINESS_DATE, max_value=MAX_BUSINESS_DATE)


@st.composite
def _ledger_batches(draw: st.DrawFn) -> tuple[str, list[LedgerEntry]]:
    source = draw(_sources)
    currency = draw(_currencies)
    entries = draw(
        st.lists(
            st.builds(
                LedgerEntry,
                source=st.just(source),
                transaction_id=_ids,
                transaction_date=_business_dates,
                gross_amount=st.builds(Money, _amounts, st.just(currency)),
            ),
            min_size=1,
            max_size=5,
        )
    )
    return source, entries


@st.composite
def _settlement_batches(draw: st.DrawFn) -> tuple[str, list[Settlement]]:
    source = draw(_sources)
    currency = draw(_currencies)
    settlements = draw(
        st.lists(
            st.builds(
                Settlement,
                source=st.just(source),
                transaction_id=_ids,
                settlement_id=_ids,
                settlement_date=_business_dates,
                net_amount=st.builds(Money, _amounts, st.just(currency)),
                gross_amount=st.none() | st.builds(Money, _amounts, st.just(currency)),
            ),
            min_size=1,
            max_size=5,
        )
    )
    return source, settlements


def _ledger_values(entry: LedgerEntry) -> dict[str, str]:
    return {
        "transaction_id": entry.transaction_id,
        "transaction_date": entry.transaction_date.isoformat(),
        "gross_amount": format(entry.gross_amount.amount, "f"),
        "currency": entry.gross_amount.currency,
    }


def _settlement_values(settlement: Settlement) -> dict[str, str]:
    gross = settlement.gross_amount
    return {
        "transaction_id": settlement.transaction_id,
        "settlement_id": settlement.settlement_id,
        "settlement_date": settlement.settlement_date.isoformat(),
        "net_amount": format(settlement.net_amount.amount, "f"),
        "currency": settlement.net_amount.currency,
        "gross_amount": "" if gross is None else format(gross.amount, "f"),
    }


def _table(columns: list[str], values: list[dict[str, str]]) -> list[list[str]]:
    """Header line plus one line per record, with the fields in the order of `columns`."""
    return [columns, *[[row[column] for column in columns] for row in values]]


def _write_csv(rows: list[list[str]], lineterminator: str = "\n") -> str:
    """Write a CSV with the standard library writer (RFC 4180 quoting where needed)."""
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator=lineterminator).writerows(rows)
    return buffer.getvalue()


def _stdlib_rows(text: str) -> list[list[str]]:
    """Independent oracle for splitting fields: the standard library reader."""
    return list(csv.reader(io.StringIO(text, newline="")))


@given(batch=_ledger_batches(), order=st.permutations(_LEDGER_COLUMNS))
def test_rn20_reading_a_written_ledger_csv_gives_back_the_same_records_and_hash(
    batch: tuple[str, list[LedgerEntry]], order: list[str]
) -> None:
    # Arrange
    source, entries = batch
    text = _write_csv(_table(order, [_ledger_values(entry) for entry in entries]))
    # Act
    parsed = parse_batch_csv(text.encode("utf-8"), source, BatchType.LEDGER_ENTRIES)
    # Assert
    assert parsed.records == tuple(entries)
    assert parsed.content_hash == batch_content_hash(source, normalize_rows(_stdlib_rows(text)))


@given(batch=_settlement_batches(), order=st.permutations(_SETTLEMENT_COLUMNS))
def test_rn20_reading_a_written_settlement_csv_gives_back_the_same_records_and_hash(
    batch: tuple[str, list[Settlement]], order: list[str]
) -> None:
    # Arrange
    source, settlements = batch
    text = _write_csv(_table(order, [_settlement_values(settlement) for settlement in settlements]))
    # Act
    parsed = parse_batch_csv(text.encode("utf-8"), source, BatchType.SETTLEMENTS)
    # Assert
    assert parsed.records == tuple(settlements)
    assert parsed.content_hash == batch_content_hash(source, normalize_rows(_stdlib_rows(text)))


_padding = st.text(st.sampled_from(" \t"), max_size=3)


@given(
    batch=_settlement_batches(),
    paddings=st.lists(st.tuples(_padding, _padding), min_size=36, max_size=36),
    bom=st.booleans(),
    trailing_lines=st.integers(min_value=0, max_value=2),
)
def test_rn20_crlf_edge_spaces_bom_and_trailing_lines_give_the_same_batch(
    batch: tuple[str, list[Settlement]],
    paddings: list[tuple[str, str]],
    bom: bool,
    trailing_lines: int,
) -> None:
    # Arrange: the plain file, and a variant with CRLF (also inside quoted fields), space/TAB
    # around every field (header included), an optional BOM and trailing empty lines
    source, settlements = batch
    rows = _table(
        list(_SETTLEMENT_COLUMNS), [_settlement_values(settlement) for settlement in settlements]
    )
    pads = iter(paddings)  # at most 6 lines x 6 fields

    def pad(value: str) -> str:
        before, after = next(pads)
        return before + value.replace("\n", "\r\n") + after

    plain = _write_csv(rows).encode("utf-8")
    variant_text = _write_csv([[pad(value) for value in row] for row in rows], "\r\n")
    variant_text += "\r\n" * trailing_lines
    variant = (b"\xef\xbb\xbf" if bom else b"") + variant_text.encode("utf-8")
    # Act
    expected = parse_batch_csv(plain, source, BatchType.SETTLEMENTS)
    actual = parse_batch_csv(variant, source, BatchType.SETTLEMENTS)
    # Assert
    assert actual == expected


# ================================================================ fields per record (RN-41)

_TOO_MANY_FIELDS = "record has more than 32 fields"


def _fields(count: int) -> str:
    """An unquoted record with `count` fields (`f1,f2,...`)."""
    return ",".join(f"f{n}" for n in range(1, count + 1))


def test_rn41_field_limit_is_32() -> None:
    # Assert
    assert batch_reader.MAX_FIELDS == 32


def test_rn41_data_record_with_exactly_32_fields_is_read_as_a_field_count_issue() -> None:
    # Act / Assert: 32 is within the limit; the record only has the wrong number of fields
    assert _ledger_issue(_fields(32)) == BatchValidationIssue(
        2, None, "expected 4 fields, found 32"
    )


def test_rn41_data_record_with_33_fields_is_a_single_issue() -> None:
    # Act / Assert
    assert _ledger_issue(_fields(33)) == BatchValidationIssue(2, None, _TOO_MANY_FIELDS)


def test_rn41_header_with_exactly_32_columns_is_checked_as_a_header() -> None:
    # Arrange: the 4 known columns and 28 unknown ones (32 fields)
    raw = _csv(LEDGER_HEADER + "," + _fields(28), LEDGER_ROW)
    # Act
    issues = _issues(raw, BatchType.LEDGER_ENTRIES)
    # Assert: one issue per unknown column (columns 5..32), no field-limit issue
    assert len(issues) == 28
    assert issues[0] == BatchValidationIssue(1, None, "header column 5 is not a known column")
    assert issues[-1] == BatchValidationIssue(1, None, "header column 32 is not a known column")


def test_rn41_header_with_33_columns_is_one_issue_and_stops_the_reading() -> None:
    # Arrange: the 4 known columns, 29 more, then rows that would each have an issue
    raw = _csv(LEDGER_HEADER + "," + _fields(29), "TX-1,2026-03-10,0,BRL", _fields(40))
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(1, None, _TOO_MANY_FIELDS),
    )


def test_rn41_header_with_thousands_of_columns_is_one_issue() -> None:
    # Arrange: 5001 empty columns
    raw = b"," * 5000 + b"\n"
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(1, None, _TOO_MANY_FIELDS),
    )


def test_rn41_reading_recovers_after_a_record_above_the_field_limit() -> None:
    # Arrange: line 3 has 40 fields, among the excess ones a quoted comma, a quoted field
    # spanning lines 3..5 (CRLF and LF inside) and a malformed quote; line 6 has an issue
    excess = '"a,b","x\r\ny\nz",c"d,' + _fields(4)
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, _fields(33) + "," + excess, "TX-2,2026-03-10,0,BRL")
    # Act / Assert
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(3, None, _TOO_MANY_FIELDS),
        BatchValidationIssue(6, "gross_amount", "amount must be greater than zero"),
    )


def test_rn41_quoted_field_followed_by_characters_after_the_limit_stays_in_the_record() -> None:
    # Arrange: line 3 has 33 fields and then `"x"y` (a quote problem after the closing quote)
    # and `z`: `y` belongs to the same field, so the record ends at the line break
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, _fields(33) + ',"x"y,z', "TX-2,2026-03-10,0,BRL")
    # Act / Assert: no phantom record starting at `y`
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(3, None, _TOO_MANY_FIELDS),
        BatchValidationIssue(4, "gross_amount", "amount must be greater than zero"),
    )


def test_rn41_record_above_the_limit_ending_in_cr_keeps_the_next_line() -> None:
    # Arrange: records ended by lone CR; line 3 is above the limit, line 4 has an issue
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, _fields(50), "TX-2,2026-03-10,0,BRL", newline="\r")
    # Act / Assert
    assert _located(_issues(raw, BatchType.LEDGER_ENTRIES)) == [(3, None), (4, "gross_amount")]


def test_rn41_unterminated_quote_after_the_field_limit_swallows_the_rest_of_the_file() -> None:
    # Arrange: the excess part opens a quote that is never closed, as the grammar reads it
    raw = _csv(LEDGER_HEADER, LEDGER_ROW, _fields(33) + ',"open', "TX-2,2026-03-10,0,BRL")
    # Act / Assert: the following line is inside the unterminated field
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(3, None, _TOO_MANY_FIELDS),
    )


def test_rn41_first_quote_problem_wins_over_the_field_limit() -> None:
    # Arrange: a quote problem in field 1 and 40 fields
    raw = _csv(LEDGER_HEADER, 'a"b,' + _fields(39), "TX-2,2026-03-10,0,BRL")
    # Act / Assert: still one issue for the record, and line 3 is read
    assert _issues(raw, BatchType.LEDGER_ENTRIES) == (
        BatchValidationIssue(2, None, "quote inside an unquoted field"),
        BatchValidationIssue(3, "gross_amount", "amount must be greater than zero"),
    )


def test_rn41_fields_above_the_limit_are_not_materialized() -> None:
    # Act
    (record,) = batch_reader._iter_records(_fields(10_000))
    # Assert: only the first 32 fields are kept
    assert isinstance(record, batch_reader._RawRecord)
    assert record.fields == tuple(f"f{n}" for n in range(1, 33))
    assert record.problem == _TOO_MANY_FIELDS


def test_rn41_line_with_millions_of_separators_is_rejected_in_bounded_memory() -> None:
    # Arrange: a data line with 5 million `,` (about 5 MB, within the size limit); before
    # the limit, every empty field was materialized (hundreds of MiB)
    raw = _csv(LEDGER_HEADER, "," * 5_000_000)
    # Act
    outcome, peak = _peak_memory_of_parsing(raw)
    # Assert
    assert isinstance(outcome, BatchValidationError)
    assert outcome.issues == (BatchValidationIssue(2, None, _TOO_MANY_FIELDS),)
    assert peak < _MEMORY_BOUND


_RECORD_CHARS = st.sampled_from(["a", ",", '"', "\n", "\r", "\r\n", '""'])


@given(text=st.lists(_RECORD_CHARS, max_size=60).map("".join))
# Quoted fields followed by characters in the excess part (quote problem after the limit),
# also with line breaks inside the quotes, so the skip must keep them in the same field.
@example(text='a,a,a,"x"y,z\na,a')
@example(text='a,a,a,"x"y\r\na,"b\nc"d,a,a\na')
@example(text='a,a,a,a,""a,"\r\n"",b\n"a')
@example(text='a,a,a,"\n"a"b,a\ra')
def test_rn20_rn41_field_limit_keeps_record_boundaries_and_lines(text: str) -> None:
    # Arrange: a small limit, so random texts often exceed it; the reference has no limit
    limit = 3
    # Act
    limited = list(batch_reader._iter_records(text, max_fields=limit))
    reference = list(batch_reader._iter_records(text, max_fields=len(text) + 1))
    # Assert: same events and lines; a record above the limit keeps its first fields and
    # has a problem; every other record is split exactly as without the limit
    assert [(type(e), e.line) for e in limited] == [(type(e), e.line) for e in reference]
    for got, expected in zip(limited, reference, strict=True):
        if isinstance(expected, batch_reader._RawRecord) and len(expected.fields) > limit:
            assert isinstance(got, batch_reader._RawRecord)
            assert got.fields == expected.fields[:limit]
            assert got.problem is not None
        else:
            assert got == expected


def test_rn20_bytearray_input_gives_the_same_batch_as_bytes() -> None:
    # Arrange: the API hands the body over as the bytearray it was read into (no copy)
    raw = b"\xef\xbb\xbf" + _csv(LEDGER_HEADER, LEDGER_ROW, "TX-2,2026-03-11,50.10,BRL")
    # Act / Assert: same records and same hash
    assert parse_batch_csv(bytearray(raw), SOURCE, BatchType.LEDGER_ENTRIES) == _ledger(raw)


# ======================================================= identifiers up to 128 characters (RN-41)

_TOO_LONG_ID = "identifier must not exceed 128 characters"


@pytest.mark.parametrize(
    "identifier",
    [
        pytest.param("T" * 128, id="128-ascii"),
        pytest.param("é" * 128, id="128-two-byte-code-points"),
        pytest.param("\U0001f600" * 128, id="128-astral-code-points"),
        pytest.param(" \t" + "T" * 128 + "\t ", id="128-after-stripping-space-and-tab"),
    ],
)
def test_rn41_transaction_id_of_128_characters_is_accepted(identifier: str) -> None:
    # Act: characters are code points, counted after the normalization (RN-20)
    parsed = _ledger(_csv(LEDGER_HEADER, f"{identifier},2026-03-10,100.00,BRL"))
    # Assert
    assert parsed.records == (make_ledger_entry(transaction_id=identifier.strip(" \t")),)


@pytest.mark.parametrize(
    "identifier",
    [
        pytest.param("T" * 129, id="129-ascii"),
        pytest.param("é" * 129, id="129-two-byte-code-points"),
        pytest.param("\U0001f600" * 129, id="129-astral-code-points"),
    ],
)
def test_rn41_transaction_id_of_129_characters_is_an_issue(identifier: str) -> None:
    # Act / Assert
    assert _ledger_issue(f"{identifier},2026-03-10,100.00,BRL") == BatchValidationIssue(
        2, "transaction_id", _TOO_LONG_ID
    )


def test_rn41_settlement_identifiers_above_128_characters_are_issues() -> None:
    # Arrange: both identifiers with 129 characters, containing SENSITIVE
    long_id = SENSITIVE + "X" * (129 - len(SENSITIVE))
    raw = _csv(SETTLEMENT_HEADER, f"{long_id},{long_id},2026-03-12,97.51,BRL,100.00")
    # Act
    issues = _issues(raw, BatchType.SETTLEMENTS)
    # Assert: one issue per column, no echo of the content
    assert issues == (
        BatchValidationIssue(2, "transaction_id", _TOO_LONG_ID),
        BatchValidationIssue(2, "settlement_id", _TOO_LONG_ID),
    )
    assert SENSITIVE not in repr(issues)


def test_rn41_settlement_identifiers_of_128_characters_are_accepted() -> None:
    # Arrange
    raw = _csv(SETTLEMENT_HEADER, f"{'T' * 128},{'S' * 128},2026-03-12,97.51,BRL,100.00")
    # Act
    parsed = _settlements(raw)
    # Assert
    assert parsed.records == (
        make_settlement(
            transaction_id="T" * 128, settlement_id="S" * 128, gross_amount=brl("100.00")
        ),
    )


def test_rn41_source_of_128_characters_is_accepted() -> None:
    # Act
    parsed = _ledger(_csv(LEDGER_HEADER, LEDGER_ROW), source="A" * 128)
    # Assert
    assert parsed.source == "A" * 128


def test_rn41_source_of_129_characters_is_a_source_issue() -> None:
    # Act
    with pytest.raises(BatchValidationError) as caught:
        _ledger(_csv(LEDGER_HEADER, LEDGER_ROW), source="A" * 129)
    # Assert
    assert caught.value.issues == (
        BatchValidationIssue(None, None, "source must not exceed 128 characters"),
    )


def test_rn41_identifier_limit_is_128() -> None:
    # Assert
    assert MAX_IDENTIFIER_LENGTH == 128
