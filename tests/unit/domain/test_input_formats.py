"""Shared formats of external input: amounts, fee rates, ISO dates and source (RN-01, RN-04,
RN-05, RN-20, RN-40, RN-41).

Used by the CSV reader and by the API, so both reject the same texts with the same reasons.
Reasons are fixed texts and never echo the value.
"""

from datetime import date
from decimal import Decimal

import pytest

from conciliacao.domain.input_formats import (
    InvalidInputFormatError,
    parse_amount,
    parse_fee_rate,
    parse_iso_date,
    source_problems,
)

AMOUNT_FORMAT = "amount must be digits with an optional decimal point and 1 or 2 decimal places"
AMOUNT_PLACES = "amount must not have more than 2 decimal places"
FEE_RATE_FORMAT = "fee_rate must be digits with an optional decimal point and 1 to 6 decimal places"
FEE_RATE_PLACES = "fee_rate must not have more than 6 decimal places"

# ================================================================ amounts


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1500", Decimal("1500")),
        ("1500.5", Decimal("1500.5")),
        ("1500.50", Decimal("1500.50")),
        ("007.10", Decimal("7.10")),  # leading zeros are accepted (RN-41)
        ("9999999999999999.99", Decimal("9999999999999999.99")),  # 16 integer digits
    ],
)
def test_rn41_amount_accepts_digits_with_up_to_two_places(text: str, expected: Decimal) -> None:
    # Act
    amount = parse_amount(text, allow_zero=False)
    # Assert: built from the text, the represented places are kept (RN-01)
    assert amount == expected
    assert amount.as_tuple() == expected.as_tuple()


@pytest.mark.parametrize("text", ["0", "0.00", "000.0"])
def test_rn04_rn05_amount_accepts_zero_when_allowed(text: str) -> None:
    # Act / Assert
    assert parse_amount(text, allow_zero=True) == Decimal("0")


@pytest.mark.parametrize("text", ["0", "0.00"])
def test_rn41_amount_rejects_zero_when_not_allowed(text: str) -> None:
    # Act / Assert
    with pytest.raises(InvalidInputFormatError, match=r"^amount must be greater than zero$"):
        parse_amount(text, allow_zero=False)


@pytest.mark.parametrize("allow_zero", [True, False])
@pytest.mark.parametrize("text", ["10.250", "0.001", "1.0000"])
def test_rn01_amount_with_more_than_two_places_is_rejected_not_rounded(
    text: str, allow_zero: bool
) -> None:
    # Act / Assert
    with pytest.raises(InvalidInputFormatError) as error:
        parse_amount(text, allow_zero=allow_zero)
    assert error.value.reason == AMOUNT_PLACES


@pytest.mark.parametrize(
    "text",
    [
        "",
        "-1.00",
        "+1.00",
        "1e2",
        "1E+2",
        "1,000.00",
        "1.000,00",
        "10,50",
        " 1.00",
        "1.00 ",
        "1 000",
        "1.",
        ".5",
        "NaN",
        "Infinity",
        "\u0661\u0662",  # Arabic-Indic digits: `Decimal` would read them
        "1.0\n",
    ],
)
def test_rn41_amount_rejects_texts_outside_the_strict_format(text: str) -> None:
    # Act / Assert
    with pytest.raises(InvalidInputFormatError) as error:
        parse_amount(text, allow_zero=True)
    assert error.value.reason == AMOUNT_FORMAT


@pytest.mark.parametrize("text", ["10000000000000000", "10000000000000000.00"])
def test_rn41_amount_above_16_integer_digits_is_rejected(text: str) -> None:
    # Act / Assert: NUMERIC(18,2) holds up to 16 integer digits
    with pytest.raises(InvalidInputFormatError) as error:
        parse_amount(text, allow_zero=True)
    assert error.value.reason == "amount exceeds 16 integer digits (NUMERIC(18,2))"


# ================================================================ fee rate


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0", Decimal("0")),
        ("0.0", Decimal("0.0")),
        ("0.0199", Decimal("0.0199")),
        ("0.019900", Decimal("0.019900")),  # 6 represented places
        ("0.999999", Decimal("0.999999")),  # just below 1
        ("00.5", Decimal("0.5")),
    ],
)
def test_rn04_fee_rate_accepts_digits_with_up_to_six_places(text: str, expected: Decimal) -> None:
    # Act
    rate = parse_fee_rate(text)
    # Assert
    assert rate == expected
    assert rate.as_tuple() == expected.as_tuple()


@pytest.mark.parametrize("text", ["0.0199000", "0.1234567"])
def test_rn04_fee_rate_with_seven_places_is_rejected_not_rounded(text: str) -> None:
    # Act / Assert
    with pytest.raises(InvalidInputFormatError) as error:
        parse_fee_rate(text)
    assert error.value.reason == FEE_RATE_PLACES


@pytest.mark.parametrize("text", ["1", "1.0", "1.000000", "2.5", "10"])
def test_rn04_fee_rate_of_one_or_more_is_rejected(text: str) -> None:
    # Act / Assert
    with pytest.raises(InvalidInputFormatError) as error:
        parse_fee_rate(text)
    assert error.value.reason == "fee_rate must be less than 1"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "-0.01",
        "+0.01",
        "1e-2",
        "1E-2",
        "0,0199",
        "0.019,9",
        "1,000.5",
        " 0.01",
        "0.01 ",
        "0. 01",
        "1.",
        ".5",
        "NaN",
        "\u0660.\u0665",  # Arabic-Indic digits
    ],
)
def test_rn41_fee_rate_rejects_texts_outside_the_strict_format(text: str) -> None:
    # Act / Assert
    with pytest.raises(InvalidInputFormatError) as error:
        parse_fee_rate(text)
    assert error.value.reason == FEE_RATE_FORMAT


# ================================================================ dates


def test_rn40_iso_date_is_parsed() -> None:
    # Act / Assert
    assert parse_iso_date("2026-02-28") == date(2026, 2, 28)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "20260101",  # accepted by `date.fromisoformat` alone
        "2026-W01-1",  # ISO week date, accepted by `date.fromisoformat` alone
        "2026-001",  # ordinal date
        "2026-01-01T00:00:00",
        "2026-1-01",
        "01/01/2026",
        "1767225600",  # timestamp
        " 2026-01-01",
        "\uff12\uff10\uff12\uff16-01-01",  # fullwidth digits
    ],
)
def test_rn41_iso_date_rejects_other_formats(text: str) -> None:
    # Act / Assert
    with pytest.raises(InvalidInputFormatError) as error:
        parse_iso_date(text)
    assert error.value.reason == "date must be in the format YYYY-MM-DD"


@pytest.mark.parametrize("text", ["2026-02-29", "2026-13-01", "2026-00-10", "0000-01-01"])
def test_rn41_iso_date_that_does_not_exist_is_rejected(text: str) -> None:
    # Act / Assert
    with pytest.raises(InvalidInputFormatError) as error:
        parse_iso_date(text)
    assert error.value.reason == "date does not exist"


DATE_RANGE = "date must be between 1900-01-01 and 2999-12-31"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1900-01-01", date(1900, 1, 1)),  # first day of the range (included)
        ("2999-12-31", date(2999, 12, 31)),  # last day of the range (included)
        ("2000-02-29", date(2000, 2, 29)),
    ],
)
def test_rn41_iso_date_inside_the_business_range_is_accepted(text: str, expected: date) -> None:
    # Act / Assert
    assert parse_iso_date(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "1899-12-31",  # one day before the range
        "3000-01-01",  # one day after the range
        "0001-01-01",  # date.min
        "9999-12-31",  # date.max
        "9999-12-30",
    ],
)
def test_rn41_iso_date_outside_the_business_range_is_rejected_without_echo(text: str) -> None:
    # Act / Assert
    with pytest.raises(InvalidInputFormatError) as error:
        parse_iso_date(text)
    assert error.value.reason == DATE_RANGE
    assert text not in str(error.value)


def test_rn41_date_that_does_not_exist_outside_the_range_reports_nonexistence() -> None:
    # Act / Assert: existence is checked first (3000-02-29 does not exist)
    with pytest.raises(InvalidInputFormatError) as error:
        parse_iso_date("3000-02-29")
    assert error.value.reason == "date does not exist"


# ================================================================ source


@pytest.mark.parametrize("source", ["ACQUIRER_A", "a", "A" * 128, "adquirente ç", "A B"])
def test_rn41_valid_source_has_no_problems(source: str) -> None:
    # Act / Assert
    assert source_problems(source) == ()


@pytest.mark.parametrize(
    ("source", "problems"),
    [
        ("", ("source must not be empty",)),
        ("   ", ("source must not be empty",)),
        ("\u00a0", ("source must not be empty",)),  # NBSP only counts as empty (RN-41)
        (" ACQUIRER_A", ("source must not have spaces or tabs at the edges",)),
        ("ACQUIRER_A\t", ("source must not have spaces or tabs at the edges",)),
        ("ACQ\x00", ("source must not contain a NUL character",)),
        ("A" * 129, ("source must not exceed 128 characters",)),
        (
            " " + "\x00" * 128,
            (
                "source must not have spaces or tabs at the edges",
                "source must not contain a NUL character",
                "source must not exceed 128 characters",
            ),
        ),
    ],
)
def test_rn20_rn41_invalid_source_problems_are_reported_together(
    source: str, problems: tuple[str, ...]
) -> None:
    # Act / Assert
    assert source_problems(source) == problems


def test_rn41_input_format_error_message_is_its_reason() -> None:
    # Act
    error = InvalidInputFormatError("date does not exist")
    # Assert
    assert str(error) == error.reason == "date does not exist"


@pytest.mark.parametrize("code_point", [0xD800, 0xDBFF, 0xDC00, 0xDFFF])
def test_rn41_source_with_a_lone_surrogate_is_rejected(code_point: int) -> None:
    # Arrange: a JSON escape such as "A\ud800" decodes to a lone surrogate, which no UTF-8
    # encoder (the database, the JSON response) accepts
    source = "ACQ" + chr(code_point)
    # Act / Assert: fixed reason, no echo of the value
    assert source_problems(source) == ("source must not contain a surrogate code point",)


def test_rn41_surrogate_is_reported_with_the_other_source_problems() -> None:
    # Arrange
    source = " " + chr(0) + chr(0xD800) * 127
    # Act / Assert: fixed order, every problem together
    assert source_problems(source) == (
        "source must not have spaces or tabs at the edges",
        "source must not contain a NUL character",
        "source must not contain a surrogate code point",
        "source must not exceed 128 characters",
    )


def test_rn41_characters_outside_the_bmp_are_not_surrogates() -> None:
    # Act / Assert: an emoji is one code point above U+FFFF, valid in UTF-8
    assert source_problems("ACQ" + chr(0x1F600)) == ()
