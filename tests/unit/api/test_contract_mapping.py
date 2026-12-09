"""Schema `ContractIn` and mappers of contracts (RN-01, RN-02, RN-04, RN-05, RN-17, RN-20,
RN-40, RN-41).

The body is validated as JSON (``model_validate_json``), so JSON types (``true``, ``1.0``,
numbers instead of strings) are checked as they arrive. The API decodes with `json.loads` and
validates with ``model_validate`` (to refuse repeated keys); in strict mode both reject the
same JSON types, which `test_contracts_route` checks through the API.
Errors never carry the value sent: only location and a fixed message.
"""

import json
from datetime import date
from decimal import Decimal, Inexact
from typing import Any

import pytest
from pydantic import ValidationError

from conciliacao.api.mappers import to_contract, to_contract_response
from conciliacao.api.schemas import ContractIn
from conciliacao.domain.money import Money
from tests.builders import brl, make_contract

VALID: dict[str, Any] = {
    "source": "ACQUIRER_A",
    "currency": "BRL",
    "fee_rate": "0.0199",
    "fixed_fee": "0.50",
    "amount_tolerance": "0.05",
    "settlement_days": 2,
    "date_tolerance_days": 1,
    "valid_from": "2026-01-01",
    "valid_until": "2026-12-31",
}
SENSITIVE = "PRIVATE-DATA-7Q"


def _body(**changes: Any) -> dict[str, Any]:
    return {**VALID, **changes}


def _without(field: str) -> dict[str, Any]:
    return {key: value for key, value in VALID.items() if key != field}


def _validate(body: dict[str, Any]) -> ContractIn:
    return ContractIn.model_validate_json(json.dumps(body))


def _errors(body: dict[str, Any]) -> list[dict[str, Any]]:
    with pytest.raises(ValidationError) as error:
        _validate(body)
    return [dict(item) for item in error.value.errors(include_input=False, include_url=False)]


def _single_error(body: dict[str, Any]) -> tuple[tuple[str | int, ...], str]:
    errors = _errors(body)
    assert len(errors) == 1
    return tuple(errors[0]["loc"]), errors[0]["msg"]


# ================================================================ valid body → Contract


def test_rn04_rn05_valid_body_maps_to_the_domain_contract() -> None:
    # Act
    contract = to_contract(_validate(VALID))
    # Assert
    assert contract == make_contract(
        fee_rate=Decimal("0.0199"),
        fixed_fee=brl("0.50"),
        amount_tolerance=brl("0.05"),
        settlement_days=2,
        date_tolerance_days=1,
        valid_from=date(2026, 1, 1),
        valid_until=date(2026, 12, 31),
    )
    # The rate keeps the places as written (RN-01); no float on the way
    assert contract.fee_rate.as_tuple() == Decimal("0.0199").as_tuple()


def test_rn05_omitted_amount_tolerance_defaults_to_zero_in_the_contract_currency() -> None:
    # Act
    contract = to_contract(_validate(_without("amount_tolerance") | {"currency": "USD"}))
    # Assert
    assert contract.amount_tolerance == Money(Decimal("0.00"), "USD")


def test_rn06_null_valid_until_means_indefinitely_valid() -> None:
    # Act / Assert
    assert to_contract(_validate(_body(valid_until=None))).valid_until is None


def test_rn06_valid_until_before_valid_from_is_not_checked() -> None:
    # Act: not validated, by decision of increment 3a
    contract = to_contract(_validate(_body(valid_from="2026-12-31", valid_until="2026-01-01")))
    # Assert
    assert contract.valid_until == date(2026, 1, 1)


@pytest.mark.parametrize(
    ("field", "text"),
    [
        ("fixed_fee", "0"),
        ("fixed_fee", "0.00"),
        ("amount_tolerance", "0"),
        ("amount_tolerance", "0.0"),
    ],
)
def test_rn04_rn05_zero_fixed_fee_and_tolerance_are_accepted(field: str, text: str) -> None:
    # Act
    contract = to_contract(_validate(_body(**{field: text})))
    # Assert
    assert getattr(contract, field) == brl("0.00")


@pytest.mark.parametrize(
    ("text", "expected"),
    [("0", "0"), ("0.000000", "0.000000"), ("0.999999", "0.999999"), ("0.5", "0.5")],
)
def test_rn04_fee_rate_in_the_strict_format_is_accepted(text: str, expected: str) -> None:
    # Act / Assert
    assert to_contract(_validate(_body(fee_rate=text))).fee_rate == Decimal(expected)


@pytest.mark.parametrize("days", [0, 1, 365, 3_650])
def test_rn17_rn41_day_counts_from_zero_to_the_business_ceiling_are_accepted(days: int) -> None:
    # Act
    contract = to_contract(_validate(_body(settlement_days=days, date_tolerance_days=days)))
    # Assert
    assert (contract.settlement_days, contract.date_tolerance_days) == (days, days)


def test_rn41_source_of_128_characters_is_accepted() -> None:
    # Act / Assert
    assert to_contract(_validate(_body(source="A" * 128))).source == "A" * 128


# ================================================================ fee_rate


FEE_RATE_FORMAT = "fee_rate must be digits with an optional decimal point and 1 to 6 decimal places"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("0.0199000", "fee_rate must not have more than 6 decimal places"),  # 7 places
        ("0.1234567", "fee_rate must not have more than 6 decimal places"),
        ("1", "fee_rate must be less than 1"),
        ("1.000000", "fee_rate must be less than 1"),
        ("-0.01", FEE_RATE_FORMAT),
        ("+0.01", FEE_RATE_FORMAT),
        ("1e-2", FEE_RATE_FORMAT),
        ("0,0199", FEE_RATE_FORMAT),
        ("1,000.5", FEE_RATE_FORMAT),
        (" 0.01", FEE_RATE_FORMAT),
        ("0.01 ", FEE_RATE_FORMAT),
        ("1.", FEE_RATE_FORMAT),
        (".5", FEE_RATE_FORMAT),
        ("", FEE_RATE_FORMAT),
        ("NaN", FEE_RATE_FORMAT),
    ],
)
def test_rn04_rn41_fee_rate_outside_the_strict_format_is_rejected(text: str, message: str) -> None:
    # Act / Assert
    assert _single_error(_body(fee_rate=text)) == (("fee_rate",), message)


# ================================================================ money terms

AMOUNT_FORMAT = "amount must be digits with an optional decimal point and 1 or 2 decimal places"


@pytest.mark.parametrize("field", ["fixed_fee", "amount_tolerance"])
@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("0.001", "amount must not have more than 2 decimal places"),
        ("10.250", "amount must not have more than 2 decimal places"),
        ("10000000000000000", "amount exceeds 16 integer digits (NUMERIC(18,2))"),
        ("-0.50", AMOUNT_FORMAT),
        ("+0.50", AMOUNT_FORMAT),
        ("5E-1", AMOUNT_FORMAT),
        ("0,50", AMOUNT_FORMAT),
        ("1,000.00", AMOUNT_FORMAT),
        (" 0.50", AMOUNT_FORMAT),
        ("1.", AMOUNT_FORMAT),
        (".5", AMOUNT_FORMAT),
        ("", AMOUNT_FORMAT),
    ],
)
def test_rn01_rn41_money_term_outside_the_strict_format_is_rejected(
    field: str, text: str, message: str
) -> None:
    # Act / Assert
    assert _single_error(_body(**{field: text})) == ((field,), message)


def test_rn05_explicit_null_amount_tolerance_is_rejected() -> None:
    # Act / Assert: the tolerance is optional by omission only
    assert _single_error(_body(amount_tolerance=None)) == (
        ("amount_tolerance",),
        "must be a string when given; omit it for 0.00",
    )


# ================================================================ JSON types (RN-01, strict)


@pytest.mark.parametrize(
    "field", ["source", "currency", "fee_rate", "fixed_fee", "amount_tolerance", "valid_from"]
)
@pytest.mark.parametrize("value", [0.5, 1, True, ["0.5"], {"value": "0.5"}])
def test_rn01_rn41_text_fields_reject_other_json_types(field: str, value: object) -> None:
    # Act
    loc, message = _single_error(_body(**{field: value}))
    # Assert
    assert (loc, message) == ((field,), "Input should be a valid string")


@pytest.mark.parametrize("field", ["settlement_days", "date_tolerance_days"])
@pytest.mark.parametrize("value", [True, False, 1.0, 2.5, "2", None])
def test_rn17_rn41_day_counts_reject_bool_float_and_text(field: str, value: object) -> None:
    # Act
    loc, message = _single_error(_body(**{field: value}))
    # Assert
    assert (loc, message) == ((field,), "Input should be a valid integer")


@pytest.mark.parametrize("field", ["settlement_days", "date_tolerance_days"])
def test_rn17_negative_day_counts_are_rejected(field: str) -> None:
    # Act / Assert
    assert _single_error(_body(**{field: -1})) == (
        (field,),
        "Input should be greater than or equal to 0",
    )


@pytest.mark.parametrize("field", ["settlement_days", "date_tolerance_days"])
@pytest.mark.parametrize("value", [3_651, 2_147_483_648, 2**63])
def test_rn17_rn41_day_counts_above_the_business_ceiling_are_rejected(
    field: str, value: int
) -> None:
    # Act: the business ceiling is 3650 days (RN-41)
    errors = _errors(_body(**{field: value}))
    # Assert
    assert [(tuple(e["loc"]), e["msg"]) for e in errors] == [
        ((field,), "Input should be less than or equal to 3650")
    ]


# ================================================================ dates


@pytest.mark.parametrize("field", ["valid_from", "valid_until"])
@pytest.mark.parametrize(
    "text",
    [
        "20260101",
        "2026-W01-1",
        "2026-001",
        "2026-01-01T00:00:00",
        "2026-01-01T00:00:00Z",
        "2026-1-1",
        "01/01/2026",
        "1767225600",
        "",
    ],
)
def test_rn40_rn41_dates_in_other_formats_are_rejected(field: str, text: str) -> None:
    # Act / Assert
    assert _single_error(_body(**{field: text})) == (
        (field,),
        "date must be in the format YYYY-MM-DD",
    )


@pytest.mark.parametrize("field", ["valid_from", "valid_until"])
@pytest.mark.parametrize("value", [1767225600, 20260101, 1767225600.0])
def test_rn40_rn41_numeric_timestamps_are_rejected(field: str, value: object) -> None:
    # Act / Assert
    assert _single_error(_body(**{field: value})) == ((field,), "Input should be a valid string")


@pytest.mark.parametrize("field", ["valid_from", "valid_until"])
@pytest.mark.parametrize("text", ["1899-12-31", "3000-01-01"])
def test_rn41_dates_outside_the_business_range_are_rejected(field: str, text: str) -> None:
    # Act / Assert
    assert _single_error(_body(**{field: text})) == (
        (field,),
        "date must be between 1900-01-01 and 2999-12-31",
    )


def test_rn41_date_that_does_not_exist_is_rejected() -> None:
    # Act / Assert
    assert _single_error(_body(valid_from="2026-02-29")) == (
        ("valid_from",),
        "date does not exist",
    )


# ================================================================ source


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("", "source must not be empty"),
        ("   ", "source must not be empty"),
        ("\u00a0", "source must not be empty"),
        (" ACQUIRER_A", "source must not have spaces or tabs at the edges"),
        ("ACQUIRER_A ", "source must not have spaces or tabs at the edges"),
        ("\tACQUIRER_A", "source must not have spaces or tabs at the edges"),
        ("ACQUIRER_A\t", "source must not have spaces or tabs at the edges"),
        ("ACQ\x00UIRER", "source must not contain a NUL character"),
        ("A" * 129, "source must not exceed 128 characters"),
        (
            " " + "A" * 128,
            "source must not have spaces or tabs at the edges; "
            "source must not exceed 128 characters",
        ),
    ],
)
def test_rn20_rn41_invalid_source_is_rejected(source: str, message: str) -> None:
    # Act / Assert
    assert _single_error(_body(source=source)) == (("source",), message)


# ================================================================ shape of the body


def test_rn41_unknown_field_is_rejected() -> None:
    # Act / Assert
    assert _single_error(_body(extra="x")) == (("extra",), "Extra inputs are not permitted")


@pytest.mark.parametrize(
    "field",
    [
        "source",
        "currency",
        "fee_rate",
        "fixed_fee",
        "settlement_days",
        "date_tolerance_days",
        "valid_from",
        "valid_until",
    ],
)
def test_rn41_required_field_missing_is_rejected(field: str) -> None:
    # Act / Assert: valid_until may be null, but must be given
    assert _single_error(_without(field)) == ((field,), "Field required")


def test_rn41_errors_never_carry_the_value_sent() -> None:
    # Arrange
    body = _body(
        source=f" {SENSITIVE}",
        fee_rate=f"{SENSITIVE}",
        fixed_fee=f"{SENSITIVE}",
        valid_from=f"{SENSITIVE}",
    )
    # Act
    errors = _errors(body)
    # Assert
    assert len(errors) == 4
    assert SENSITIVE not in repr(errors)


def test_rn41_schema_is_frozen() -> None:
    # Arrange
    body = _validate(VALID)
    # Act / Assert
    with pytest.raises(ValidationError, match="frozen"):
        body.source = "OTHER"  # type: ignore[misc]


# ================================================================ Contract → response


def test_rn04_rn05_response_has_fixed_places_and_explicit_tolerance() -> None:
    # Arrange: tolerance omitted, so the domain default 0.00 applies
    contract = make_contract(
        fee_rate=Decimal("0.0199"),
        fixed_fee=brl("0"),
        valid_until=None,
    )
    # Act
    response = to_contract_response(contract)
    # Assert
    assert response.model_dump(mode="json") == {
        "source": "ACQUIRER_A",
        "currency": "BRL",
        "fee_rate": "0.019900",
        "fixed_fee": "0.00",
        "amount_tolerance": "0.00",
        "settlement_days": 2,
        "date_tolerance_days": 1,
        "valid_from": "2026-01-01",
        "valid_until": None,
    }


@pytest.mark.parametrize(
    ("rate", "text"),
    [
        ("0", "0.000000"),
        ("0.5", "0.500000"),
        ("0.019900", "0.019900"),  # as the database returns NUMERIC(9,6)
        ("0.999999", "0.999999"),
        ("0.000001", "0.000001"),
    ],
)
def test_rn04_fee_rate_is_always_written_with_six_places(rate: str, text: str) -> None:
    # Act
    response = to_contract_response(make_contract(fee_rate=Decimal(rate)))
    # Assert
    assert response.fee_rate == text


@pytest.mark.parametrize(
    ("amount", "text"),
    [("5", "5.00"), ("0.5", "0.50"), ("9999999999999999.99", "9999999999999999.99")],
)
def test_rn01_money_terms_are_always_written_with_two_places(amount: str, text: str) -> None:
    # Act
    response = to_contract_response(
        make_contract(fixed_fee=brl(amount), amount_tolerance=brl(amount))
    )
    # Assert: never in exponent notation
    assert (response.fixed_fee, response.amount_tolerance) == (text, text)


def test_rn06_response_writes_valid_until_as_an_iso_date() -> None:
    # Act
    response = to_contract_response(make_contract(valid_until=date(2026, 12, 31)))
    # Assert
    assert response.model_dump(mode="json")["valid_until"] == "2026-12-31"


def test_rn03_rn04_rate_with_more_than_six_places_is_never_rounded_in_the_response() -> None:
    # Arrange: the domain never holds 7 places (RN-04); forced here past its validation
    contract = make_contract(fee_rate=Decimal("0.0199"))
    object.__setattr__(contract, "fee_rate", Decimal("0.0199005"))
    # Act / Assert: writing it with 6 places would round, so it raises instead
    with pytest.raises(Inexact):
        to_contract_response(contract)


def test_rn04_round_trip_body_to_response_keeps_the_values() -> None:
    # Act
    response = to_contract_response(to_contract(_validate(VALID)))
    # Assert
    assert response.model_dump(mode="json") == {
        **VALID,
        "fee_rate": "0.019900",
    }
