"""Tests for batches: content normalization, batch hash, `Batch` and `ParsedBatch` (RN-20).

Rules: RN-20 (batch identified by SHA-256 of source + normalized content; header included;
single type and single source; empty batch rejected), RN-42 (typed `InvalidBatchError`).

Golden hashes were computed outside Python, with ``printf '<bytes>' | sha256sum``, over the
canonical bytes written next to each test, so they are an independent oracle.
"""

import dataclasses
from collections.abc import Sequence
from typing import Any

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from conciliacao.domain.batch import (
    Batch,
    BatchType,
    ParsedBatch,
    batch_content_hash,
    normalize_rows,
    normalized_content,
)
from conciliacao.domain.errors import DomainError, InvalidBatchError
from tests.builders import make_ledger_entry, make_settlement

_HASH = "a2a653d2e232d14c8dfe8f9957077664ea1c24c9473f816b8c7bdb0b6e1f1248"

type _Rows = list[list[str]]

# ================================================================ normalization


def test_rn20_normalize_strips_spaces_at_the_edges_of_each_field() -> None:
    # Act
    rows = normalize_rows([["  id ", "\tamount\t"], [" TX 1 ", "10.00  "]])
    # Assert: inner spaces are content and stay
    assert rows == (("id", "amount"), ("TX 1", "10.00"))


@pytest.mark.parametrize("char", [pytest.param(" ", id="space"), pytest.param("\t", id="tab")])
def test_rn20_normalize_strips_space_and_tab_at_the_edges_only(char: str) -> None:
    # Arrange: inner occurrences are content and stay
    field = f"{char}{char}x{char}y{char}"
    # Act / Assert
    assert normalize_rows([[field]]) == ((f"x{char}y",),)


@pytest.mark.parametrize(
    "char",
    [
        pytest.param("\n", id="LF"),
        pytest.param("\x0b", id="VT"),
        pytest.param("\x0c", id="FF"),
        pytest.param("\x1c", id="U+001C"),
        pytest.param("\x1d", id="U+001D"),
        pytest.param("\x1e", id="U+001E"),
        pytest.param("\x1f", id="U+001F"),
        pytest.param("\x85", id="NEL"),
        pytest.param("\xa0", id="NBSP"),
        pytest.param("\u2000", id="EN-QUAD"),
        pytest.param("\u2028", id="LINE-SEPARATOR"),
        pytest.param("\u2029", id="PARAGRAPH-SEPARATOR"),
        pytest.param("\u3000", id="IDEOGRAPHIC-SPACE"),
        pytest.param("\u200b", id="ZERO-WIDTH-SPACE"),
        pytest.param("\ufeff", id="BOM"),
    ],
)
def test_rn20_normalize_keeps_other_whitespace_and_invisible_characters_at_the_edges(
    char: str,
) -> None:
    # Act / Assert: only space and TAB are "spaces" for RN-20
    assert normalize_rows([[f"{char}x{char}"]]) == ((f"{char}x{char}",),)


def test_rn20_normalize_keeps_a_cr_left_at_the_edges_as_lf() -> None:
    # Act / Assert: CR and CRLF become LF, which is content and is not stripped
    assert normalize_rows([["\r\nx\r"]]) == (("\nx\n",),)


def test_rn20_normalize_strips_only_space_and_tab_in_the_whole_unicode_range() -> None:
    # Act: every code point that disappears from both edges of a field
    stripped = {
        chr(code)
        for code in range(0x110000)
        if normalize_rows([[f"{chr(code)}x{chr(code)}"]]) == (("x",),)
    }
    # Assert: independent of the Python version's notion of whitespace
    assert stripped == {" ", "\t"}


def test_rn20_normalize_preserves_every_other_code_point_except_cr() -> None:
    # Act: every code point whose edge occurrences do not survive unchanged
    changed = {
        chr(code)
        for code in range(0x110000)
        if normalize_rows([[f"{chr(code)}x{chr(code)}"]]) != ((f"{chr(code)}x{chr(code)}",),)
    }
    # Assert: space and TAB are stripped; CR becomes LF; everything else is content
    assert changed == {" ", "\t", "\r"}


def test_rn20_hash_does_not_apply_unicode_normalization() -> None:
    # Arrange: composed U+00E9 versus decomposed "e" + U+0301; no NFC is applied
    composed, decomposed = "caf\u00e9", "cafe\u0301"
    # Act / Assert
    assert batch_content_hash("ACQUIRER_A", [[composed]]) != batch_content_hash(
        "ACQUIRER_A", [[decomposed]]
    )


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        pytest.param("a\r\nb", "a\nb", id="crlf"),
        pytest.param("a\rb", "a\nb", id="lone-cr"),
        pytest.param("a\nb", "a\nb", id="lf-unchanged"),
        pytest.param("a\r\n\r\nb", "a\n\nb", id="two-crlf"),
    ],
)
def test_rn20_normalize_converts_line_breaks_inside_fields_to_lf(field: str, expected: str) -> None:
    # Act
    rows = normalize_rows([[field]])
    # Assert
    assert rows == ((expected,),)


@pytest.mark.parametrize(
    "trailing",
    [
        pytest.param([[]], id="no-fields"),
        pytest.param([[""]], id="one-empty-field"),
        pytest.param([["   "]], id="spaces-only"),
        pytest.param([[" \t"], [], [""]], id="several"),
        pytest.param([["\t \t"]], id="tabs-and-spaces"),
    ],
)
def test_rn20_normalize_removes_trailing_empty_lines(trailing: _Rows) -> None:
    # Act
    rows = normalize_rows([["id"], ["TX-1"], *trailing])
    # Assert
    assert rows == (("id",), ("TX-1",))


def test_rn20_normalize_keeps_empty_lines_that_are_not_trailing() -> None:
    # Act
    rows = normalize_rows([["id"], [], ["  "], ["TX-1"]])
    # Assert: only trailing empty lines are removed
    assert rows == (("id",), (), ("",), ("TX-1",))


@pytest.mark.parametrize(
    ("trailing", "kept"),
    [
        pytest.param(["\xa0"], ("\xa0",), id="nbsp"),
        pytest.param(["\n"], ("\n",), id="lf"),
        pytest.param(["\r\n"], ("\n",), id="crlf"),
        pytest.param(["\u2028"], ("\u2028",), id="line-separator"),
        pytest.param(["\x0c"], ("\x0c",), id="form-feed"),
    ],
)
def test_rn20_normalize_keeps_a_trailing_line_of_other_whitespace_as_content(
    trailing: list[str], kept: tuple[str, ...]
) -> None:
    # Act: only space and TAB are stripped, so these lines are not empty
    rows = normalize_rows([["id"], trailing])
    # Assert
    assert rows == (("id",), kept)


def test_rn20_normalize_keeps_a_trailing_line_of_empty_fields_with_separators() -> None:
    # Act: ",," is three empty fields, not an empty line
    rows = normalize_rows([["id"], ["", "", ""]])
    # Assert
    assert rows == (("id",), ("", "", ""))


def test_rn20_normalize_of_only_empty_lines_is_empty() -> None:
    # Act / Assert
    assert normalize_rows([[], [" "]]) == ()


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param("id,amount", id="rows-as-str"),
        pytest.param(["id,amount"], id="row-as-str"),
        pytest.param([["id", 1]], id="non-str-field"),
        pytest.param([["id", None]], id="none-field"),
        pytest.param([None], id="none-row"),
        pytest.param(None, id="none-rows"),
    ],
)
def test_rn20_normalize_rejects_rows_not_split_into_str_fields(rows: Any) -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="fields"):
        normalize_rows(rows)


@pytest.mark.parametrize(
    ("rows", "index"),
    [
        pytest.param([["id"], ["SECRET-1", 1]], 1, id="non-str-field"),
        pytest.param([["id"], ["TX-1"], "SECRET-1,10.00"], 2, id="row-as-str"),
        pytest.param([("SECRET-1", None)], 0, id="header"),
    ],
)
def test_rn20_invalid_row_error_names_the_row_index_and_not_its_content(
    rows: Any, index: int
) -> None:
    # Act
    with pytest.raises(InvalidBatchError) as error:
        normalize_rows(rows)
    # Assert: content may be sensitive and must not reach a future API response
    assert f"row index {index} " in str(error.value)
    assert "SECRET" not in str(error.value)


# ================================================================ canonical content


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        pytest.param([["id", "amount"], ["TX-1", "10.00"]], '"id","amount"\n"TX-1","10.00"'),
        pytest.param([['x"y', "a,b"]], '"x""y","a,b"', id="quote-doubled-separator-quoted"),
        pytest.param([["c\r\nd"]], '"c\nd"', id="line-break-inside-field"),
        pytest.param([["a"], [], ["b"]], '"a"\n\n"b"', id="inner-empty-line"),
        pytest.param([["a"], [""], ["b"]], '"a"\n""\n"b"', id="inner-empty-field"),
        pytest.param([[" a "], ["  "]], '"a"', id="normalized-first"),
        pytest.param([], "", id="empty"),
    ],
)
def test_rn20_normalized_content_quotes_every_field_and_joins_lines_with_lf(
    rows: _Rows, expected: str
) -> None:
    # Act / Assert
    assert normalized_content(rows) == expected


# ================================================================ hash: golden values


def test_rn20_hash_is_sha256_of_quoted_source_lf_and_normalized_content() -> None:
    # Arrange: bytes hashed = '"ACQUIRER_A"\n"id","amount"\n"TX-1","10.00"'
    rows = [["id", "amount"], ["TX-1", "10.00"]]
    # Act
    digest = batch_content_hash("ACQUIRER_A", rows)
    # Assert
    assert digest == _HASH


def test_rn20_hash_encodes_source_and_content_in_utf8() -> None:
    # Arrange: bytes hashed = '"ADQUIRENTE_SÃO"\n"descrição"' in UTF-8
    # Act
    digest = batch_content_hash("ADQUIRENTE_SÃO", [["descrição"]])
    # Assert
    assert digest == "205a7156fa5953c3e93002262977ef27a3699f0589a53dfe25a794d0042219b0"


def test_rn20_hash_escapes_quotes_separators_and_line_breaks() -> None:
    # Arrange: bytes hashed = '"A"\n"x""y","a,b"\n\n"c\nd"'
    rows = [['x"y', "a,b"], [], ["c\r\nd"]]
    # Act
    digest = batch_content_hash("A", rows)
    # Assert
    assert digest == "fa324b1db71539c8e194d7deea1d36fc611df032240380d511f129cf8ec75b41"


def test_rn20_hash_is_lowercase_hex_with_64_characters() -> None:
    # Act
    digest = batch_content_hash("ACQUIRER_A", [["id"], ["TX-1"]])
    # Assert
    assert len(digest) == 64
    assert set(digest) <= set("0123456789abcdef")


def test_rn20_hash_of_the_same_input_is_stable() -> None:
    # Act / Assert
    assert batch_content_hash("ACQUIRER_A", [["id"], ["TX-1"]]) == batch_content_hash(
        "ACQUIRER_A", (("id",), ("TX-1",))
    )


def test_rn20_hash_includes_the_header_line() -> None:
    # Act / Assert
    assert batch_content_hash("ACQUIRER_A", [["id"], ["TX-1"]]) != batch_content_hash(
        "ACQUIRER_A", [["transaction_id"], ["TX-1"]]
    )


def test_rn20_hash_does_not_strip_the_source() -> None:
    # Act / Assert: normalization applies to the content only
    assert batch_content_hash("ACQUIRER_A", [["id"]]) != batch_content_hash(" ACQUIRER_A", [["id"]])


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("", id="empty"),
        pytest.param("   ", id="blank"),
        pytest.param(None, id="none"),
        pytest.param(1, id="int"),
    ],
)
def test_rn20_hash_rejects_blank_or_non_str_source(source: Any) -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="source"):
        batch_content_hash(source, [["id"]])


@pytest.mark.parametrize(
    ("source", "rows"),
    [
        pytest.param("ACQUIRER_\ud800", [["id"]], id="surrogate-in-source"),
        pytest.param("ACQUIRER_A", [["id\udfff"]], id="surrogate-in-field"),
    ],
)
def test_rn20_hash_rejects_text_that_cannot_be_encoded_in_utf8(source: str, rows: _Rows) -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="UTF-8"):
        batch_content_hash(source, rows)


# ================================================================ hash: no collisions


@pytest.mark.parametrize(
    ("left", "right"),
    [
        pytest.param([["a,b"]], [["a", "b"]], id="separator-inside-field"),
        pytest.param([["a\nb"]], [["a"], ["b"]], id="line-break-inside-field"),
        pytest.param([['a","b']], [["a", "b"]], id="quote-separator-quote-inside-field"),
        pytest.param([[","]], [["", ""]], id="separator-vs-two-empty-fields"),
        pytest.param([['"']], [['""']], id="one-vs-two-quotes"),
        pytest.param([[], ["a"]], [[""], ["a"]], id="no-fields-vs-one-empty-field"),
        pytest.param([["a"], []], [["a", ""]], id="trailing-empty-line-vs-empty-field"),
    ],
)
def test_rn20_different_field_divisions_never_collide(left: _Rows, right: _Rows) -> None:
    # Act / Assert
    assert batch_content_hash("ACQUIRER_A", left) != batch_content_hash("ACQUIRER_A", right)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        # Plain concatenation: 'x' + '"y"' == 'x"y"' + ''
        pytest.param(("x", [["y"]]), ('x"y"', []), id="no-separator"),
        # Unquoted source + LF: 'a' LF '"b"\n"c"' == 'a\n"b"' LF '"c"'
        pytest.param(("a", [["b"], ["c"]]), ('a\n"b"', [["c"]]), id="source-with-line-break"),
        # "A" + "BC" vs "AB" + "C"
        pytest.param(("A", [["BC"]]), ("AB", [["C"]]), id="shifted-boundary"),
    ],
)
def test_rn20_source_and_content_boundary_never_collides(
    left: tuple[str, _Rows], right: tuple[str, _Rows]
) -> None:
    # Act / Assert
    assert batch_content_hash(*left) != batch_content_hash(*right)


# ---------------------------------------------------------------- properties

# Small alphabets make separators, quotes and line breaks frequent, which is where a
# non-canonical encoding would collide.
_TRICKY_TEXT = st.text(alphabet='a,"\n\r ', max_size=4)
_TRICKY_ROWS = st.lists(st.lists(_TRICKY_TEXT, max_size=3), max_size=4)
_TRICKY_SOURCE = st.text(alphabet='aA,"\n', min_size=1, max_size=4).filter(str.strip)

# Normalized fields: no space or TAB at the edges and LF-only line breaks.
_NORMALIZED_TEXT = st.text(alphabet=st.characters(exclude_categories=["Cs"]), max_size=8).map(
    lambda text: text.replace("\r", "").strip(" \t")
)
_NORMALIZED_ROWS = st.lists(st.lists(_NORMALIZED_TEXT, max_size=4), min_size=1, max_size=5)
_EDGE_SPACES = st.text(alphabet=" \t", max_size=3)
_TRAILING_EMPTY_LINES = st.lists(st.sampled_from([[], [""], ["  "], ["\t"]]), max_size=3)


@st.composite
def _rows_and_noisy_variant(draw: st.DrawFn) -> tuple[_Rows, _Rows]:
    """Rows, plus the same rows with edge spaces, CRLF and trailing empty lines added."""
    rows = draw(_NORMALIZED_ROWS)
    noisy = [
        [draw(_EDGE_SPACES) + field.replace("\n", "\r\n") + draw(_EDGE_SPACES) for field in row]
        for row in rows
    ]
    return rows, noisy + draw(_TRAILING_EMPTY_LINES)


@given(_rows_and_noisy_variant())
def test_rn20_property_edge_spaces_crlf_and_trailing_empty_lines_keep_the_hash(
    pair: tuple[_Rows, _Rows],
) -> None:
    # Arrange
    rows, noisy = pair
    # Act / Assert
    assert batch_content_hash("ACQUIRER_A", noisy) == batch_content_hash("ACQUIRER_A", rows)


@given(_TRICKY_ROWS, _TRICKY_ROWS)
def test_rn20_property_any_content_change_changes_the_hash(left: _Rows, right: _Rows) -> None:
    # Arrange
    assume(normalize_rows(left) != normalize_rows(right))
    # Act / Assert
    assert batch_content_hash("ACQUIRER_A", left) != batch_content_hash("ACQUIRER_A", right)


@given(_TRICKY_SOURCE, _TRICKY_SOURCE, _TRICKY_ROWS)
def test_rn20_property_any_source_change_changes_the_hash(
    left: str, right: str, rows: _Rows
) -> None:
    # Arrange
    assume(left != right)
    # Act / Assert
    assert batch_content_hash(left, rows) != batch_content_hash(right, rows)


@given(_TRICKY_SOURCE, _TRICKY_ROWS, _TRICKY_SOURCE, _TRICKY_ROWS)
def test_rn20_property_source_and_content_never_collide_across_the_boundary(
    left_source: str, left_rows: _Rows, right_source: str, right_rows: _Rows
) -> None:
    # Arrange
    assume((left_source, normalize_rows(left_rows)) != (right_source, normalize_rows(right_rows)))
    # Act / Assert
    assert batch_content_hash(left_source, left_rows) != batch_content_hash(
        right_source, right_rows
    )


@given(_TRICKY_ROWS)
def test_rn20_property_normalization_is_idempotent(rows: _Rows) -> None:
    # Act
    once = normalize_rows(rows)
    # Assert
    assert normalize_rows(once) == once


# ================================================================ Batch


def test_rn20_batch_keeps_its_fields() -> None:
    # Act
    batch = Batch(source="ACQUIRER_A", batch_type=BatchType.SETTLEMENTS, content_hash=_HASH)
    # Assert
    assert (batch.source, batch.batch_type, batch.content_hash) == (
        "ACQUIRER_A",
        BatchType.SETTLEMENTS,
        _HASH,
    )


def test_rn20_batch_has_only_source_type_and_hash() -> None:
    # Act
    names = [field.name for field in dataclasses.fields(Batch)]
    # Assert
    assert names == ["source", "batch_type", "content_hash"]


def test_rn20_batch_is_immutable() -> None:
    # Arrange
    batch = Batch(source="ACQUIRER_A", batch_type=BatchType.SETTLEMENTS, content_hash=_HASH)
    # Act / Assert
    with pytest.raises(dataclasses.FrozenInstanceError):
        batch.source = "ACQUIRER_B"  # type: ignore[misc]


def test_rn20_batch_type_values() -> None:
    # Act / Assert
    assert [member.value for member in BatchType] == ["SETTLEMENTS", "LEDGER_ENTRIES"]


_INVALID_HASHES = [
    pytest.param(_HASH.upper(), id="uppercase"),
    pytest.param(_HASH[:-1], id="63-chars"),
    pytest.param(_HASH + "0", id="65-chars"),
    pytest.param(_HASH[:-1] + "g", id="non-hex"),
    pytest.param(_HASH + "\n", id="trailing-newline"),
    pytest.param("", id="empty"),
    pytest.param(None, id="none"),
    pytest.param(bytes.fromhex(_HASH), id="bytes"),
]


@pytest.mark.parametrize("content_hash", _INVALID_HASHES)
def test_rn20_batch_rejects_hash_not_in_lowercase_sha256_hex(content_hash: Any) -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="content_hash"):
        Batch(source="ACQUIRER_A", batch_type=BatchType.SETTLEMENTS, content_hash=content_hash)


@pytest.mark.parametrize("source", ["", "  ", None, 1])
def test_rn20_batch_rejects_blank_or_non_str_source(source: Any) -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="source"):
        Batch(source=source, batch_type=BatchType.SETTLEMENTS, content_hash=_HASH)


@pytest.mark.parametrize("batch_type", ["SETTLEMENTS", None])
def test_rn20_batch_rejects_batch_type_that_is_not_the_enum(batch_type: Any) -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="batch_type"):
        Batch(source="ACQUIRER_A", batch_type=batch_type, content_hash=_HASH)


def test_rn42_invalid_batch_error_is_a_domain_error() -> None:
    # Act / Assert
    assert issubclass(InvalidBatchError, DomainError)


# ================================================================ ParsedBatch


_ENTRY = make_ledger_entry(source="ACQUIRER_A", transaction_id="TX-1")
_SETTLEMENT = make_settlement(source="ACQUIRER_A", settlement_id="ST-1")


def _parsed(
    records: Sequence[object],
    *,
    batch_type: BatchType = BatchType.LEDGER_ENTRIES,
    source: Any = "ACQUIRER_A",
    content_hash: Any = _HASH,
) -> ParsedBatch:
    return ParsedBatch(
        source=source,
        batch_type=batch_type,
        content_hash=content_hash,
        records=records,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("batch_type", "record"),
    [
        pytest.param(BatchType.LEDGER_ENTRIES, _ENTRY, id="ledger-entries"),
        pytest.param(BatchType.SETTLEMENTS, _SETTLEMENT, id="settlements"),
    ],
)
def test_rn20_parsed_batch_keeps_its_fields_and_exposes_the_batch(
    batch_type: BatchType, record: object
) -> None:
    # Act
    parsed = _parsed((record,), batch_type=batch_type)
    # Assert
    assert parsed.records == (record,)
    assert parsed.batch == Batch(source="ACQUIRER_A", batch_type=batch_type, content_hash=_HASH)


def test_rn20_parsed_batch_is_immutable() -> None:
    # Arrange
    parsed = _parsed((_ENTRY,))
    # Act / Assert
    with pytest.raises(dataclasses.FrozenInstanceError):
        parsed.records = ()  # type: ignore[misc]


@pytest.mark.parametrize(
    ("batch_type", "records"),
    [
        pytest.param(BatchType.LEDGER_ENTRIES, (_SETTLEMENT,), id="settlement-in-ledger-batch"),
        pytest.param(BatchType.SETTLEMENTS, (_ENTRY,), id="ledger-entry-in-settlement-batch"),
        pytest.param(BatchType.SETTLEMENTS, (_SETTLEMENT, _ENTRY), id="mixed-last"),
        pytest.param(BatchType.LEDGER_ENTRIES, ("TX-1",), id="not-a-record"),
    ],
)
def test_rn20_parsed_batch_rejects_records_of_another_type(
    batch_type: BatchType, records: tuple[object, ...]
) -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="type"):
        _parsed(records, batch_type=batch_type)


@pytest.mark.parametrize(
    ("batch_type", "records"),
    [
        pytest.param(
            BatchType.LEDGER_ENTRIES,
            (_ENTRY, make_ledger_entry(source="ACQUIRER_B", transaction_id="TX-2")),
            id="ledger-entry",
        ),
        pytest.param(
            BatchType.SETTLEMENTS,
            (make_settlement(source="ACQUIRER_B"),),
            id="settlement",
        ),
    ],
)
def test_rn20_parsed_batch_rejects_records_of_another_source(
    batch_type: BatchType, records: tuple[object, ...]
) -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="ACQUIRER_B"):
        _parsed(records, batch_type=batch_type)


def test_rn20_parsed_batch_without_records_is_rejected() -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="no records"):
        _parsed(())


def test_rn20_parsed_batch_records_must_be_a_tuple() -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="tuple"):
        _parsed([_ENTRY])


@pytest.mark.parametrize("content_hash", _INVALID_HASHES)
def test_rn20_parsed_batch_rejects_invalid_hash(content_hash: Any) -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="content_hash"):
        _parsed((_ENTRY,), content_hash=content_hash)


@pytest.mark.parametrize("source", ["", None])
def test_rn20_parsed_batch_rejects_blank_or_non_str_source(source: Any) -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="source"):
        _parsed((_ENTRY,), source=source)


def test_rn20_parsed_batch_rejects_batch_type_that_is_not_the_enum() -> None:
    # Act / Assert
    with pytest.raises(InvalidBatchError, match="batch_type"):
        _parsed((_ENTRY,), batch_type="LEDGER_ENTRIES")  # type: ignore[arg-type]
