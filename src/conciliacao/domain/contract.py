"""`Contract` entity, expected net amount and contract selection (RN-04 to RN-06, RN-17)."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import cast

from conciliacao.domain._decimal_context import EXACT_CONTEXT
from conciliacao.domain._validation import require_non_blank_str, require_plain_date
from conciliacao.domain.errors import (
    AmbiguousContractError,
    ContractNotFoundError,
    CurrencyMismatchError,
    InvalidContractError,
    InvalidFeeRateError,
    NonPositiveNetAmountError,
)
from conciliacao.domain.money import Money, round_half_even

_FEE_RATE_MIN_EXPONENT = -6
_ZERO = Decimal("0")
_ONE = Decimal("1")

# Sentinel default for `Contract.amount_tolerance`: replaced in `__post_init__` by 0.00 in the
# contract currency (RN-05). Compared by identity only, so an explicitly passed `Money` is never
# mistaken for it. "XXX" is the ISO 4217 code for "no currency".
_DEFAULT_TOLERANCE = Money(_ZERO, "XXX")


def _validate_dates(valid_from: object, valid_until: object) -> None:
    """Raise `InvalidContractError` unless the validity bounds are plain `date` (RN-40)."""
    require_plain_date("valid_from", valid_from, InvalidContractError)
    # `type(...) is date` because `datetime` is a subclass of `date`.
    if valid_until is not None and type(valid_until) is not date:
        raise InvalidContractError(
            f"valid_until must be a date or None, got {type(valid_until).__name__}"
        )


def _validate_fee_rate(fee_rate: object) -> None:
    """Raise `InvalidFeeRateError` unless `fee_rate` satisfies RN-04 (and RN-01)."""
    if not isinstance(fee_rate, Decimal):
        raise InvalidFeeRateError(f"fee_rate must be a Decimal, got {type(fee_rate).__name__}")
    if not fee_rate.is_finite():
        raise InvalidFeeRateError(f"fee_rate must be finite, got {fee_rate!r}")
    exponent = cast(int, fee_rate.as_tuple().exponent)  # int for finite values
    if exponent < _FEE_RATE_MIN_EXPONENT:
        # Represented places count, as for money (RN-01): "0.0199000" is rejected.
        raise InvalidFeeRateError(
            f"fee_rate must not have more than 6 decimal places, got {fee_rate}"
        )
    if not _ZERO <= fee_rate < _ONE:
        raise InvalidFeeRateError(f"fee_rate must satisfy 0 <= fee_rate < 1, got {fee_rate}")


def _validate_day_count(name: str, value: object) -> None:
    """Raise `InvalidContractError` unless `value` is an `int` ``>= 0`` (RN-17)."""
    # `type(...) is int` rejects `bool` (a subclass of `int`): `True` is not "1 day".
    if type(value) is not int:
        raise InvalidContractError(f"{name} must be an int, got {type(value).__name__}")
    if value < 0:
        raise InvalidContractError(f"{name} must be >= 0, got {value}")


def _validate_contract_money(name: str, value: object, currency: str) -> None:
    """Raise unless `value` is non-negative `Money` in the contract currency."""
    if not isinstance(value, Money):
        raise InvalidContractError(f"{name} must be Money, got {type(value).__name__}")
    if value.currency != currency:
        raise CurrencyMismatchError(
            f"{name} currency {value.currency} differs from contract currency {currency}"
        )
    if value.amount < _ZERO:
        raise InvalidContractError(f"{name} must be >= 0, got {value.amount}")


@dataclass(frozen=True, slots=True)
class Contract:
    """Immutable commercial terms of a source for a validity period (RN-04 to RN-06, RN-17).

    Attributes:
        source: Source (acquirer, gateway or partner) the contract belongs to.
        currency: ISO 4217 currency of the contract; money terms must use it.
        fee_rate: Fraction charged on the gross amount (``Decimal``, up to 6 places,
            ``0 <= fee_rate < 1``).
        fixed_fee: Fixed amount deducted per transaction (``>= 0``).
        settlement_days: Settlement term N of D+N, in calendar days (``int >= 0``, RN-17).
        date_tolerance_days: Window in calendar days around the expected date
            (``int >= 0``, RN-11, RN-13, RN-17).
        valid_from: First day of validity (inclusive).
        valid_until: Last day of validity (inclusive); ``None`` means indefinitely valid.
        amount_tolerance: Maximum accepted difference between received and expected net
            amounts (``>= 0``). Defaults to ``0.00`` in the contract currency (RN-05).

    Raises:
        InvalidContractError: If `source` is empty, blank or not a `str` (RN-41); the
            validity bounds are not plain `date` values (`datetime` is rejected, RN-40);
            `fixed_fee` or `amount_tolerance` is not `Money` or is negative; or
            `settlement_days` or `date_tolerance_days` is not an `int` (`bool` is
            rejected) or is negative (RN-17).
        InvalidCurrencyError: If `currency` is not a three-letter uppercase ISO 4217 code.
        InvalidFeeRateError: If `fee_rate` violates RN-04.
        CurrencyMismatchError: If `fixed_fee` or `amount_tolerance` is in another currency.
    """

    source: str
    currency: str
    fee_rate: Decimal
    fixed_fee: Money
    settlement_days: int
    date_tolerance_days: int
    valid_from: date
    valid_until: date | None
    amount_tolerance: Money = _DEFAULT_TOLERANCE

    def __post_init__(self) -> None:
        require_non_blank_str("source", self.source, InvalidContractError)
        # Building the zero amount also validates the currency format (RN-02).
        zero = Money(_ZERO, self.currency)
        _validate_fee_rate(self.fee_rate)
        _validate_contract_money("fixed_fee", self.fixed_fee, self.currency)
        _validate_day_count("settlement_days", self.settlement_days)
        _validate_day_count("date_tolerance_days", self.date_tolerance_days)
        _validate_dates(self.valid_from, self.valid_until)
        if self.amount_tolerance is _DEFAULT_TOLERANCE:
            # Normalized so that the default and an explicit 0.00 are the same contract.
            object.__setattr__(self, "amount_tolerance", zero)
        else:
            _validate_contract_money("amount_tolerance", self.amount_tolerance, self.currency)

    def is_active_on(self, day: date) -> bool:
        """Return whether `day` falls in ``[valid_from, valid_until]`` (RN-06).

        Both ends are inclusive; a contract without `valid_until` is valid indefinitely.
        """
        if day < self.valid_from:
            return False
        return self.valid_until is None or day <= self.valid_until


def expected_net_amount(gross: Money, contract: Contract) -> Money:
    """Compute the expected net amount of a transaction under `contract`.

    Implements RN-03 and RN-04: ``fee = round_half_even(gross x fee_rate)`` is the only
    rounding point (the product keeps full precision and does not depend on the global
    `decimal` context); ``net = gross - fee - fixed_fee``.

    Raises:
        CurrencyMismatchError: If `gross` is not in the contract currency.
        NonPositiveNetAmountError: If the resulting net amount is ``<= 0``.
    """
    if gross.currency != contract.currency:
        raise CurrencyMismatchError(
            f"gross currency {gross.currency} differs from contract currency {contract.currency}"
        )
    fee = Money(
        round_half_even(EXACT_CONTEXT.multiply(gross.amount, contract.fee_rate)),
        contract.currency,
    )
    net = gross - fee - contract.fixed_fee
    if net.amount <= _ZERO:
        raise NonPositiveNetAmountError(
            f"expected net amount must be > 0, got {net.amount} "
            f"(gross {gross.amount}, fee {fee.amount}, fixed_fee {contract.fixed_fee.amount})"
        )
    return net


def net_amounts_match(received: Money, expected: Money, contract: Contract) -> bool:
    """Return whether the received and expected net amounts are considered equal (RN-05).

    The comparison is exact unless the contract defines an amount tolerance; amounts match
    when ``|received - expected| <= amount_tolerance``. Only the comparison result is
    returned; classification into a status is not done here.

    Currencies are not reconciled here: callers classifying a pair (RN-11/RN-12) must check
    the currency first and record a `MOEDA` discrepancy instead of calling this function.

    Raises:
        CurrencyMismatchError: If `received` and `expected` are in different currencies, or
            if they are in a currency other than the contract (tolerance) currency.
    """
    difference = received - expected if received >= expected else expected - received
    return difference <= contract.amount_tolerance


def select_active_contract(
    contracts: Iterable[Contract], source: str, transaction_date: date
) -> Contract:
    """Select the single contract of `source` active on `transaction_date` (RN-06).

    Contracts of other sources are ignored. The date is a parameter: the system clock is
    never consulted (RN-16).

    Raises:
        ContractNotFoundError: If no contract of `source` is active on the date.
        AmbiguousContractError: If more than one contract of `source` is active on the date.
    """
    active = [
        contract
        for contract in contracts
        if contract.source == source and contract.is_active_on(transaction_date)
    ]
    if not active:
        raise ContractNotFoundError(
            f"no active contract for source {source!r} on {transaction_date.isoformat()}"
        )
    if len(active) > 1:
        raise AmbiguousContractError(
            f"{len(active)} active contracts for source {source!r} "
            f"on {transaction_date.isoformat()}"
        )
    return active[0]
