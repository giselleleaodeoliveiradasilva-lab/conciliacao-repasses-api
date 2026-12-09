"""Tests for status classification of match groups (the reconciliation engine).

Rules: RN-11 (CONCILIADO; non-positive expected net -> PENDENTE), RN-12 (DIVERGENTE, all
discrepancies, MOEDA rule), RN-13 (orphans waiting window), RN-14 (DUPLICADO), RN-15
(precedence), RN-16 (determinism and order), RN-17 (window through the calendar port),
RN-04/RN-05/RN-06 applied to classification.

Default scenario (builders): contract BRL, fee 0.0199, fixed fee 0.50, D+2, date tolerance
1 day; entry on 2026-03-10 with gross 100.00 -> expected net 97.51 (100.00 - 1.99 - 0.50),
expected date 2026-03-12, window [2026-03-11, 2026-03-13].
"""

import dataclasses
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from conciliacao.domain.contract import Contract
from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import (
    DateOutOfRangeError,
    DuplicateLedgerEntryError,
    DuplicateSettlementError,
)
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.money import Money
from conciliacao.domain.reconciliation import (
    DiscrepancyType,
    ReconciliationResult,
    ReconciliationStatus,
    reconcile,
)
from conciliacao.domain.settlement_calendar import CalendarDaysCalendar, SettlementCalendar
from tests.builders import brl, make_contract, make_ledger_entry, make_settlement
from tests.fakes.calendar import FixedCalendar

CONCILIADO = ReconciliationStatus.CONCILIADO
DIVERGENTE = ReconciliationStatus.DIVERGENTE
PENDENTE = ReconciliationStatus.PENDENTE
DUPLICADO = ReconciliationStatus.DUPLICADO
VALOR = DiscrepancyType.VALOR
PRAZO = DiscrepancyType.PRAZO
MOEDA = DiscrepancyType.MOEDA
ORFAO_INTERNO = DiscrepancyType.ORFAO_INTERNO
ORFAO_EXTERNO = DiscrepancyType.ORFAO_EXTERNO
DUPLICIDADE = DiscrepancyType.DUPLICIDADE

KEY = MatchKey("ACQUIRER_A", "TX-1")
REFERENCE = date(2026, 3, 12)


def usd(amount: str) -> Money:
    return Money(Decimal(amount), "USD")


def run(
    *,
    settlements: Sequence[Settlement] = (),
    entries: Sequence[LedgerEntry] = (),
    contracts: Sequence[Contract] | None = None,
    calendar: SettlementCalendar | None = None,
    reference_date: date = REFERENCE,
) -> tuple[ReconciliationResult, ...]:
    """Call `reconcile` with the default contract and the calendar-days calendar."""
    return reconcile(
        settlements,
        entries,
        (make_contract(),) if contracts is None else contracts,
        CalendarDaysCalendar() if calendar is None else calendar,
        reference_date,
    )


# ================================================================ enums and result


def test_rn11_rn15_status_values_are_in_portuguese() -> None:
    assert [status.value for status in ReconciliationStatus] == [
        "CONCILIADO",
        "DIVERGENTE",
        "PENDENTE",
        "DUPLICADO",
    ]


def test_rn12_discrepancy_type_values_are_in_portuguese() -> None:
    assert [kind.value for kind in DiscrepancyType] == [
        "VALOR",
        "PRAZO",
        "MOEDA",
        "ORFAO_INTERNO",
        "ORFAO_EXTERNO",
        "DUPLICIDADE",
    ]


def test_rn30_reconciliation_result_is_immutable() -> None:
    # Arrange
    (result,) = run(entries=[make_ledger_entry()], settlements=[make_settlement()])
    # Act / Assert
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.status = DIVERGENTE  # type: ignore[misc]
    assert not hasattr(result, "__dict__")  # slots: no ad hoc attributes


def test_rn11_result_carries_key_status_discrepancies_and_group_records() -> None:
    # Arrange
    entry = make_ledger_entry()
    settlement = make_settlement()
    # Act
    results = run(entries=[entry], settlements=[settlement])
    # Assert
    assert results == (
        ReconciliationResult(
            key=KEY,
            status=CONCILIADO,
            discrepancies=(),
            ledger_entry=entry,
            settlements=(settlement,),
        ),
    )
    assert [field.name for field in dataclasses.fields(ReconciliationResult)] == [
        "key",
        "status",
        "discrepancies",
        "ledger_entry",
        "settlements",
    ]


# ================================================================ RN-11 / RN-17 — pair window


@pytest.mark.parametrize(
    ("settlement_date", "status", "discrepancies"),
    [
        (date(2026, 3, 10), DIVERGENTE, (PRAZO,)),  # one day before the window
        (date(2026, 3, 11), CONCILIADO, ()),  # lower limit (expected - 1), included
        (date(2026, 3, 12), CONCILIADO, ()),  # expected date
        (date(2026, 3, 13), CONCILIADO, ()),  # upper limit (expected + 1), included
        (date(2026, 3, 14), DIVERGENTE, (PRAZO,)),  # one day after the window
    ],
)
def test_rn11_rn17_pair_date_window_is_inclusive_at_both_ends(
    settlement_date: date,
    status: ReconciliationStatus,
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Arrange
    entry = make_ledger_entry()
    settlement = make_settlement(settlement_date=settlement_date)
    # Act
    (result,) = run(entries=[entry], settlements=[settlement])
    # Assert
    assert (result.status, result.discrepancies) == (status, discrepancies)


@pytest.mark.parametrize(
    ("settlement_date", "status", "discrepancies"),
    [
        (date(2026, 3, 11), DIVERGENTE, (PRAZO,)),
        (date(2026, 3, 12), CONCILIADO, ()),  # only the expected date itself
        (date(2026, 3, 13), DIVERGENTE, (PRAZO,)),
    ],
)
def test_rn11_rn17_pair_with_zero_date_tolerance_accepts_only_the_expected_date(
    settlement_date: date,
    status: ReconciliationStatus,
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Arrange
    contract = make_contract(date_tolerance_days=0)
    settlement = make_settlement(settlement_date=settlement_date)
    # Act
    (result,) = run(entries=[make_ledger_entry()], settlements=[settlement], contracts=[contract])
    # Assert
    assert (result.status, result.discrepancies) == (status, discrepancies)


def test_rn17_pair_dates_are_computed_through_the_calendar_port() -> None:
    # Arrange: the settlement is months late in calendar days, but the fake calendar says it
    # is 0 days away from the expected date; only routing through the port yields CONCILIADO.
    calendar = FixedCalendar(add_days_result=date(2026, 3, 12), days_between_result=0)
    settlement = make_settlement(settlement_date=date(2026, 6, 1))
    # Act
    (result,) = run(entries=[make_ledger_entry()], settlements=[settlement], calendar=calendar)
    # Assert
    assert (result.status, result.discrepancies) == (CONCILIADO, ())
    assert calendar.add_days_calls == [(date(2026, 3, 10), 2)]  # transaction date + D+2
    assert calendar.days_between_calls == [(date(2026, 3, 12), date(2026, 6, 1))]


def test_rn17_pair_outside_window_according_to_calendar_port_is_prazo() -> None:
    # Arrange: on time in calendar days, but the fake calendar says 2 days (> tolerance 1).
    calendar = FixedCalendar(add_days_result=date(2026, 3, 12), days_between_result=2)
    # Act
    (result,) = run(
        entries=[make_ledger_entry()], settlements=[make_settlement()], calendar=calendar
    )
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (PRAZO,))


# ================================================================ RN-11 / RN-04 / RN-06 — pair


def test_rn04_rn06_pair_uses_contract_active_on_transaction_date() -> None:
    # Arrange: the contract changes between the transaction (03-10) and the settlement
    # (03-12). With the 0.0199 contract the expected net is 97.51 (100.00 - 1.99 - 0.50);
    # with the 0.05 contract it would be 94.50 (100.00 - 5.00 - 0.50).
    old = make_contract(fee_rate=Decimal("0.0199"), valid_until=date(2026, 3, 10))
    new = make_contract(fee_rate=Decimal("0.05"), valid_from=date(2026, 3, 11))
    settlement = make_settlement(net_amount=brl("97.51"))
    # Act
    (result,) = run(entries=[make_ledger_entry()], settlements=[settlement], contracts=[new, old])
    # Assert
    assert (result.status, result.discrepancies) == (CONCILIADO, ())


@pytest.mark.parametrize(
    "gross",
    [
        "0.51",  # fee 0.010149 -> 0.01; net 0.51 - 0.01 - 0.50 = 0.00
        "0.50",  # fee 0.00995 -> 0.01; net 0.50 - 0.01 - 0.50 = -0.01
    ],
)
def test_rn11_rn04_pair_with_non_positive_expected_net_is_pendente(gross: str) -> None:
    # Arrange: settlement inside the window, so no other condition applies.
    entry = make_ledger_entry(gross_amount=brl(gross))
    settlement = make_settlement(net_amount=brl("0.01"))
    # Act
    (result,) = run(entries=[entry], settlements=[settlement])
    # Assert
    assert (result.status, result.discrepancies) == (PENDENTE, ())


def test_rn11_rn15_pair_with_non_positive_net_and_date_outside_window_is_divergente_prazo() -> None:
    # Arrange: RN-11 (decided) defers to RN-15 here: the DIVERGENTE condition (PRAZO) is
    # satisfied before the PENDENTE one (non-positive expected net).
    entry = make_ledger_entry(gross_amount=brl("0.51"))  # expected net 0.00 (see above)
    settlement = make_settlement(net_amount=brl("0.01"), settlement_date=date(2026, 3, 14))
    # Act
    (result,) = run(entries=[entry], settlements=[settlement])
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (PRAZO,))


# ================================================================ RN-12 / RN-05 — VALOR


def test_rn05_rn12_pair_amount_comparison_is_exact_by_default() -> None:
    # Arrange: expected 97.51, received 97.50 (one cent short).
    settlement = make_settlement(net_amount=brl("97.50"))
    # Act
    (result,) = run(entries=[make_ledger_entry()], settlements=[settlement])
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (VALOR,))


@pytest.mark.parametrize(
    ("received", "status", "discrepancies"),
    [
        ("97.56", CONCILIADO, ()),  # +0.05: at the limit, included
        ("97.57", DIVERGENTE, (VALOR,)),  # +0.06: one cent beyond
        ("97.46", CONCILIADO, ()),  # -0.05: at the limit, included
        ("97.45", DIVERGENTE, (VALOR,)),  # -0.06: one cent beyond
    ],
)
def test_rn05_rn12_pair_amount_tolerance_is_inclusive(
    received: str,
    status: ReconciliationStatus,
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Arrange: expected net 97.51, amount tolerance 0.05.
    contract = make_contract(amount_tolerance=brl("0.05"))
    settlement = make_settlement(net_amount=brl(received))
    # Act
    (result,) = run(entries=[make_ledger_entry()], settlements=[settlement], contracts=[contract])
    # Assert
    assert (result.status, result.discrepancies) == (status, discrepancies)


def test_rn12_pair_records_valor_and_prazo_together() -> None:
    # Arrange: wrong amount (97.00 vs 97.51) and late (03-20, window ends 03-13).
    settlement = make_settlement(net_amount=brl("97.00"), settlement_date=date(2026, 3, 20))
    # Act
    (result,) = run(entries=[make_ledger_entry()], settlements=[settlement])
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (VALOR, PRAZO))


# ================================================================ RN-12 — MOEDA


@pytest.mark.parametrize(
    "net_amount",
    [
        "97.51",  # same figure as the expected net: still not compared
        "10.00",  # different figure: still no VALOR
    ],
)
def test_rn12_pair_with_settlement_currency_different_from_contract_is_moeda_only(
    net_amount: str,
) -> None:
    # Arrange
    settlement = make_settlement(net_amount=usd(net_amount))
    # Act
    (result,) = run(entries=[make_ledger_entry()], settlements=[settlement])
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (MOEDA,))


def test_rn12_pair_with_only_ledger_gross_currency_different_from_contract_is_moeda() -> None:
    # Arrange: settlement in BRL like the contract; only the entry gross is in USD.
    entry = make_ledger_entry(gross_amount=usd("100.00"))
    settlement = make_settlement(net_amount=brl("97.51"))
    # Act
    (result,) = run(entries=[entry], settlements=[settlement])
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (MOEDA,))


def test_rn12_pair_with_both_sides_in_another_currency_than_contract_is_moeda() -> None:
    # Arrange: entry and settlement agree with each other (USD) but not with the contract.
    entry = make_ledger_entry(gross_amount=usd("100.00"))
    settlement = make_settlement(net_amount=usd("97.51"))
    # Act
    (result,) = run(entries=[entry], settlements=[settlement])
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (MOEDA,))


def test_rn12_pair_records_moeda_and_prazo_together() -> None:
    # Arrange: settlement in USD and late (03-20, window ends 03-13).
    settlement = make_settlement(net_amount=usd("97.51"), settlement_date=date(2026, 3, 20))
    # Act
    (result,) = run(entries=[make_ledger_entry()], settlements=[settlement])
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (PRAZO, MOEDA))


def test_rn11_rn12_moeda_skips_net_computation_so_non_positive_net_is_not_pendente() -> None:
    # Arrange: gross 0.51 would give expected net 0.00 (RN-11 PENDENTE), but with a currency
    # mismatch the net is not computed at all (RN-12).
    entry = make_ledger_entry(gross_amount=usd("0.51"))
    settlement = make_settlement(net_amount=brl("0.01"))
    # Act
    (result,) = run(entries=[entry], settlements=[settlement])
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (MOEDA,))


# ================================================================ RN-06 — contract not found


def _ambiguous_contracts() -> tuple[Contract, Contract]:
    return (
        make_contract(valid_from=date(2026, 1, 1)),
        make_contract(valid_from=date(2026, 2, 1), fee_rate=Decimal("0.03")),
    )


@pytest.mark.parametrize(
    "contracts",
    [
        pytest.param((), id="no-contract"),
        pytest.param((make_contract(source="ACQUIRER_B"),), id="only-other-source"),
        pytest.param((make_contract(valid_from=date(2026, 3, 11)),), id="not-yet-valid"),
        pytest.param(_ambiguous_contracts(), id="ambiguous"),
    ],
)
def test_rn06_pair_without_single_active_contract_is_pendente(
    contracts: tuple[Contract, ...],
) -> None:
    # Arrange: the settlement is late and in another currency; without a contract none of
    # that can be judged, so the pair waits for the contract fix.
    settlement = make_settlement(net_amount=usd("1.00"), settlement_date=date(2026, 9, 1))
    # Act
    (result,) = run(
        entries=[make_ledger_entry()],
        settlements=[settlement],
        contracts=contracts,
        reference_date=date(2027, 1, 1),
    )
    # Assert
    assert (result.status, result.discrepancies) == (PENDENTE, ())


@pytest.mark.parametrize(
    "contracts",
    [
        pytest.param((), id="no-contract"),
        pytest.param(_ambiguous_contracts(), id="ambiguous"),
    ],
)
def test_rn06_rn13_ledger_only_without_single_active_contract_is_pendente(
    contracts: tuple[Contract, ...],
) -> None:
    # Arrange: reference date long after any plausible waiting window.
    # Act
    (result,) = run(
        entries=[make_ledger_entry()], contracts=contracts, reference_date=date(2027, 1, 1)
    )
    # Assert
    assert (result.status, result.discrepancies) == (PENDENTE, ())


@pytest.mark.parametrize(
    "contracts",
    [
        pytest.param((), id="no-contract"),
        pytest.param(_ambiguous_contracts(), id="ambiguous"),
    ],
)
def test_rn06_rn13_settlement_only_without_single_active_contract_is_pendente(
    contracts: tuple[Contract, ...],
) -> None:
    # Act
    (result,) = run(
        settlements=[make_settlement()], contracts=contracts, reference_date=date(2027, 1, 1)
    )
    # Assert
    assert (result.status, result.discrepancies) == (PENDENTE, ())


# ================================================================ RN-13 — ledger entry orphan


@pytest.mark.parametrize(
    ("reference_date", "status", "discrepancies"),
    [
        (date(2026, 3, 1), PENDENTE, ()),  # before the transaction itself
        (date(2026, 3, 13), PENDENTE, ()),  # last waiting day: expected 03-12 + 1
        (date(2026, 3, 14), DIVERGENTE, (ORFAO_INTERNO,)),  # the day after
    ],
)
def test_rn13_ledger_only_waits_until_expected_date_plus_tolerance(
    reference_date: date,
    status: ReconciliationStatus,
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Act
    (result,) = run(entries=[make_ledger_entry()], reference_date=reference_date)
    # Assert
    assert (result.status, result.discrepancies) == (status, discrepancies)


@pytest.mark.parametrize(
    ("reference_date", "status", "discrepancies"),
    [
        (date(2026, 3, 12), PENDENTE, ()),  # expected date is the last waiting day
        (date(2026, 3, 13), DIVERGENTE, (ORFAO_INTERNO,)),
    ],
)
def test_rn13_ledger_only_with_zero_tolerance_waits_until_expected_date(
    reference_date: date,
    status: ReconciliationStatus,
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Arrange
    contract = make_contract(date_tolerance_days=0)
    # Act
    (result,) = run(
        entries=[make_ledger_entry()], contracts=[contract], reference_date=reference_date
    )
    # Assert
    assert (result.status, result.discrepancies) == (status, discrepancies)


def test_rn13_ledger_only_ignores_currency_and_amount() -> None:
    # Arrange: no rule judges the currency or amount of an orphan; only its waiting window.
    entry = make_ledger_entry(gross_amount=usd("0.51"))
    # Act
    (result,) = run(entries=[entry], reference_date=date(2026, 3, 13))
    # Assert
    assert (result.status, result.discrepancies) == (PENDENTE, ())


def test_rn13_rn17_ledger_only_window_uses_calendar_port() -> None:
    # Arrange: in calendar days the window is still open (reference = transaction date), but
    # the fake calendar says the reference is 2 days after the expected date (> tolerance 1).
    calendar = FixedCalendar(add_days_result=date(2026, 3, 12), days_between_result=2)
    # Act
    (result,) = run(
        entries=[make_ledger_entry()], calendar=calendar, reference_date=date(2026, 3, 10)
    )
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (ORFAO_INTERNO,))
    assert calendar.add_days_calls == [(date(2026, 3, 10), 2)]
    assert calendar.days_between_calls == [(date(2026, 3, 12), date(2026, 3, 10))]


def test_rn04_rn13_ledger_only_uses_contract_active_on_transaction_date() -> None:
    # Arrange: old contract (until 03-10) is D+2 with tolerance 1 -> waits until 03-13;
    # new contract (from 03-11) is D+10 -> would wait until 03-21.
    old = make_contract(valid_until=date(2026, 3, 10))
    new = make_contract(valid_from=date(2026, 3, 11), settlement_days=10)
    # Act
    (result,) = run(
        entries=[make_ledger_entry()], contracts=[new, old], reference_date=date(2026, 3, 14)
    )
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (ORFAO_INTERNO,))


# ================================================================ RN-13 — settlement orphan


@pytest.mark.parametrize(
    ("reference_date", "status", "discrepancies"),
    [
        (date(2026, 3, 13), PENDENTE, ()),  # last waiting day: settlement 03-12 + 1
        (date(2026, 3, 14), DIVERGENTE, (ORFAO_EXTERNO,)),  # the day after
    ],
)
def test_rn13_settlement_only_waits_until_settlement_date_plus_tolerance(
    reference_date: date,
    status: ReconciliationStatus,
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Act
    (result,) = run(settlements=[make_settlement()], reference_date=reference_date)
    # Assert
    assert (result.status, result.discrepancies) == (status, discrepancies)


@pytest.mark.parametrize(
    ("reference_date", "status", "discrepancies"),
    [
        (date(2026, 3, 12), PENDENTE, ()),  # the settlement date is the last waiting day
        (date(2026, 3, 13), DIVERGENTE, (ORFAO_EXTERNO,)),
    ],
)
def test_rn13_settlement_only_with_zero_tolerance_waits_until_settlement_date(
    reference_date: date,
    status: ReconciliationStatus,
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Arrange
    contract = make_contract(date_tolerance_days=0)
    # Act
    (result,) = run(
        settlements=[make_settlement()], contracts=[contract], reference_date=reference_date
    )
    # Assert
    assert (result.status, result.discrepancies) == (status, discrepancies)


def test_rn13_settlement_only_takes_tolerance_from_contract_active_on_settlement_date() -> None:
    # Arrange: settlement on 03-12. Contract until 03-11 has tolerance 5 (would wait until
    # 03-17); contract from 03-12 has tolerance 0 (waits until 03-12 only).
    old = make_contract(valid_until=date(2026, 3, 11), date_tolerance_days=5)
    new = make_contract(valid_from=date(2026, 3, 12), date_tolerance_days=0)
    # Act
    (result,) = run(
        settlements=[make_settlement()], contracts=[old, new], reference_date=date(2026, 3, 13)
    )
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (ORFAO_EXTERNO,))


def test_rn13_settlement_only_ignores_contract_starting_after_settlement_date() -> None:
    # Arrange: settlement on 03-12. Contract until 03-12 has tolerance 5 (waits until 03-17);
    # contract from 03-13, active on the reference date 03-14, has tolerance 0.
    old = make_contract(valid_until=date(2026, 3, 12), date_tolerance_days=5)
    new = make_contract(valid_from=date(2026, 3, 13), date_tolerance_days=0)
    # Act
    (result,) = run(
        settlements=[make_settlement()], contracts=[new, old], reference_date=date(2026, 3, 14)
    )
    # Assert
    assert (result.status, result.discrepancies) == (PENDENTE, ())


def test_rn13_settlement_only_ignores_currency() -> None:
    # Arrange
    settlement = make_settlement(net_amount=usd("97.51"))
    # Act
    (result,) = run(settlements=[settlement], reference_date=date(2026, 3, 13))
    # Assert
    assert (result.status, result.discrepancies) == (PENDENTE, ())


def test_rn13_rn17_settlement_only_window_uses_calendar_port() -> None:
    # Arrange: in calendar days the window is open (reference = settlement date), but the
    # fake calendar says 2 days have passed (> tolerance 1).
    calendar = FixedCalendar(days_between_result=2)
    # Act
    (result,) = run(settlements=[make_settlement()], calendar=calendar, reference_date=REFERENCE)
    # Assert
    assert (result.status, result.discrepancies) == (DIVERGENTE, (ORFAO_EXTERNO,))
    assert calendar.add_days_calls == []
    assert calendar.days_between_calls == [(date(2026, 3, 12), REFERENCE)]


# ================================================================ RN-14 — DUPLICADO


def test_rn14_two_settlements_without_entry_are_duplicado_with_duplicidade_only() -> None:
    # Arrange
    first = make_settlement(settlement_id="ST-1")
    second = make_settlement(settlement_id="ST-2")
    # Act
    results = run(settlements=[second, first])
    # Assert
    assert results == (
        ReconciliationResult(
            key=KEY,
            status=DUPLICADO,
            discrepancies=(DUPLICIDADE,),
            ledger_entry=None,
            settlements=(first, second),
        ),
    )


def test_rn14_three_settlements_with_entry_mark_whole_group_as_duplicado() -> None:
    # Arrange: every settlement would reconcile on its own; the group is still DUPLICADO.
    entry = make_ledger_entry()
    settlements = [make_settlement(settlement_id=f"ST-{n}") for n in (3, 1, 2)]
    # Act
    (result,) = run(entries=[entry], settlements=settlements)
    # Assert
    assert result.status is DUPLICADO
    assert result.discrepancies == (DUPLICIDADE,)
    assert result.ledger_entry == entry
    assert [s.settlement_id for s in result.settlements] == ["ST-1", "ST-2", "ST-3"]


def test_rn14_duplicado_evaluates_neither_contract_nor_amount_nor_dates() -> None:
    # Arrange: no contract, other currency, wrong amounts, late dates; the calendar is never
    # consulted because nothing besides the duplicate is evaluated.
    calendar = FixedCalendar()
    entry = make_ledger_entry(gross_amount=usd("0.51"))
    settlements = [
        make_settlement(settlement_id="ST-1", net_amount=usd("1.00"), settlement_date=REFERENCE),
        make_settlement(settlement_id="ST-2", net_amount=brl("5.00"), settlement_date=REFERENCE),
    ]
    # Act
    (result,) = run(
        entries=[entry],
        settlements=settlements,
        contracts=[],
        calendar=calendar,
        reference_date=date(2030, 1, 1),
    )
    # Assert
    assert (result.status, result.discrepancies) == (DUPLICADO, (DUPLICIDADE,))
    assert calendar.add_days_calls == []
    assert calendar.days_between_calls == []


# ================================================================ RN-16 — determinism and order


def test_rn16_empty_inputs_give_no_results() -> None:
    assert run() == ()


def test_rn16_results_are_ordered_by_key_regardless_of_input_order() -> None:
    # Arrange: one group per shape, given out of order.
    pair_entry = make_ledger_entry(source="A", transaction_id="TX-2")
    pair_settlement = make_settlement(source="A", transaction_id="TX-2")
    orphan_entry = make_ledger_entry(source="B", transaction_id="TX-1")
    orphan_settlement = make_settlement(source="A", transaction_id="TX-10", settlement_id="S9")
    contracts = [make_contract(source="A"), make_contract(source="B")]
    # Act
    results = run(
        entries=[orphan_entry, pair_entry],
        settlements=[pair_settlement, orphan_settlement],
        contracts=contracts,
    )
    # Assert: plain str order, "TX-10" < "TX-2"
    assert [result.key for result in results] == [
        MatchKey("A", "TX-10"),
        MatchKey("A", "TX-2"),
        MatchKey("B", "TX-1"),
    ]
    assert [result.status for result in results] == [PENDENTE, CONCILIADO, PENDENTE]


def test_rn16_shuffled_inputs_and_contracts_give_the_same_result() -> None:
    # Arrange
    entries = [
        make_ledger_entry(transaction_id="TX-1"),
        make_ledger_entry(transaction_id="TX-2"),
        make_ledger_entry(transaction_id="TX-3"),
    ]
    settlements = [
        make_settlement(transaction_id="TX-1"),
        make_settlement(transaction_id="TX-2", net_amount=brl("1.00")),
        make_settlement(transaction_id="TX-4", settlement_id="ST-4"),
        make_settlement(transaction_id="TX-4", settlement_id="ST-5"),
    ]
    contracts = [
        make_contract(valid_until=date(2026, 2, 28)),
        make_contract(valid_from=date(2026, 3, 1)),
    ]
    # Act
    forward = run(entries=entries, settlements=settlements, contracts=contracts)
    backward = run(entries=entries[::-1], settlements=settlements[::-1], contracts=contracts[::-1])
    # Assert
    assert forward == backward
    assert [(r.key.transaction_id, r.status) for r in forward] == [
        ("TX-1", CONCILIADO),
        ("TX-2", DIVERGENTE),
        ("TX-3", PENDENTE),
        ("TX-4", DUPLICADO),
    ]


def test_rn16_accepts_one_shot_iterables() -> None:
    # Arrange: generators can be consumed only once, but the contract is needed by both
    # groups. Reference 03-20 is past both waiting windows (03-13 for each orphan), so each
    # group is DIVERGENTE only if it still finds the contract.
    entries = (e for e in [make_ledger_entry(transaction_id="TX-1")])
    settlements = (s for s in [make_settlement(transaction_id="TX-2", settlement_id="S2")])
    contracts = (c for c in [make_contract()])
    # Act
    results = reconcile(settlements, entries, contracts, CalendarDaysCalendar(), date(2026, 3, 20))
    # Assert
    assert [(r.key.transaction_id, r.discrepancies) for r in results] == [
        ("TX-1", (ORFAO_INTERNO,)),
        ("TX-2", (ORFAO_EXTERNO,)),
    ]


# ================================================================ data errors propagate


def test_rn21_duplicate_ledger_entry_error_propagates() -> None:
    with pytest.raises(DuplicateLedgerEntryError):
        run(entries=[make_ledger_entry(), make_ledger_entry()])


def test_rn21_duplicate_settlement_error_propagates() -> None:
    with pytest.raises(DuplicateSettlementError):
        run(settlements=[make_settlement(), make_settlement()])


# ================================================================ expected date out of range


@pytest.mark.parametrize(
    ("entries", "settlements"),
    [
        pytest.param([make_ledger_entry()], [make_settlement()], id="pair"),
        pytest.param([make_ledger_entry()], [], id="ledger-only"),
    ],
)
def test_rn13_rn17_huge_term_makes_the_key_pendente_without_discrepancies(
    entries: list[LedgerEntry], settlements: list[Settlement]
) -> None:
    # Arrange: an absurd term pushes the expected date beyond year 9999
    contract = make_contract(settlement_days=10_000_000)
    # Act
    (result,) = run(entries=entries, settlements=settlements, contracts=[contract])
    # Assert
    assert (result.status, result.discrepancies) == (PENDENTE, ())


@pytest.mark.parametrize(
    ("transaction_date", "settlement_days"),
    [
        pytest.param(date(9999, 12, 30), 2, id="one-day-beyond-date-max"),
        pytest.param(date(9999, 12, 31), 1, id="last-day-plus-one"),
        pytest.param(date(2026, 3, 10), 10**12, id="beyond-the-timedelta-range"),
    ],
)
def test_rn13_rn17_ledger_orphan_with_expected_date_out_of_range_is_pendente(
    transaction_date: date, settlement_days: int
) -> None:
    # Arrange
    entry = make_ledger_entry(transaction_date=transaction_date)
    contract = make_contract(settlement_days=settlement_days, valid_from=date(2026, 1, 1))
    # Act: whatever the reference date, the window cannot be computed
    (result,) = run(entries=[entry], contracts=[contract], reference_date=date.max)
    # Assert
    assert (result.status, result.discrepancies) == (PENDENTE, ())


def test_rn13_rn17_expected_date_exactly_on_date_max_is_still_computed() -> None:
    # Arrange: 9999-12-29 + D+2 = 9999-12-31, the last representable date (in range)
    entry = make_ledger_entry(transaction_date=date(9999, 12, 29))
    settlement = make_settlement(settlement_date=date(2026, 3, 12))
    # Act
    (result,) = run(entries=[entry], settlements=[settlement])
    # Assert: computed normally, so the far-away settlement date is a PRAZO discrepancy
    assert (result.status, result.discrepancies) == (DIVERGENTE, (PRAZO,))


def test_rn13_rn15_pair_with_expected_date_out_of_range_records_no_discrepancy_at_all() -> None:
    # Arrange: the currency and the amount would be MOEDA (USD vs BRL) on their own
    entry = make_ledger_entry(transaction_date=date(9999, 12, 31))
    settlement = make_settlement(net_amount=usd("1.00"))
    # Act
    (result,) = run(entries=[entry], settlements=[settlement])
    # Assert: PENDENTE without MOEDA nor any other discrepancy (RN-13 exception to RN-15)
    assert (result.status, result.discrepancies) == (PENDENTE, ())
    assert result.ledger_entry == entry
    assert result.settlements == (settlement,)


def test_rn13_rn14_duplicate_group_stays_duplicado_with_an_out_of_range_entry() -> None:
    # Arrange: DUPLICADO never computes dates and keeps the top precedence (RN-15)
    entry = make_ledger_entry(transaction_date=date(9999, 12, 31))
    settlements = [make_settlement(settlement_id="S-1"), make_settlement(settlement_id="S-2")]
    # Act
    (result,) = run(entries=[entry], settlements=settlements)
    # Assert
    assert (result.status, result.discrepancies) == (DUPLICADO, (DUPLICIDADE,))


def test_rn13_rn16_out_of_range_key_does_not_stop_the_other_keys() -> None:
    # Arrange: TX-0 is out of range; TX-1 is the default CONCILIADO pair; TX-2 an orphan
    # entry whose window [.., 2026-03-13] expired on 2026-03-14
    entries = [
        make_ledger_entry(transaction_id="TX-0", transaction_date=date(9999, 12, 30)),
        make_ledger_entry(),
        make_ledger_entry(transaction_id="TX-2"),
    ]
    # Act
    results = run(
        entries=entries, settlements=[make_settlement()], reference_date=date(2026, 3, 14)
    )
    # Assert
    assert [(r.key.transaction_id, r.status, r.discrepancies) for r in results] == [
        ("TX-0", PENDENTE, ()),
        ("TX-1", CONCILIADO, ()),
        ("TX-2", DIVERGENTE, (ORFAO_INTERNO,)),
    ]


class _AlwaysOutOfRangeCalendar:
    """Calendar whose `add_days` always leaves the supported range (any future calendar)."""

    def add_days(self, start: date, days: int) -> date:
        raise DateOutOfRangeError("out of range")

    def days_between(self, start: date, end: date) -> int:
        return (end - start).days


def test_rn13_rn17_out_of_range_from_any_calendar_is_isolated_per_key() -> None:
    # Arrange: a settlement orphan does not call add_days and is classified as usual
    orphan = make_settlement(transaction_id="TX-9", settlement_date=date(2026, 3, 1))
    # Act
    results = run(
        entries=[make_ledger_entry()],
        settlements=[make_settlement(), orphan],
        calendar=_AlwaysOutOfRangeCalendar(),
        reference_date=date(2026, 3, 12),
    )
    # Assert: TX-9 waited 1 day (tolerance) after 2026-03-01: expired, ORFAO_EXTERNO
    assert [(r.key.transaction_id, r.status, r.discrepancies) for r in results] == [
        ("TX-1", PENDENTE, ()),
        ("TX-9", DIVERGENTE, (ORFAO_EXTERNO,)),
    ]


# ================================================================ properties (hypothesis)

_TX_IDS = ("TX-1", "TX-2", "TX-3")
_SOURCES = ("A", "B")


@st.composite
def _records(draw: st.DrawFn) -> tuple[list[LedgerEntry], list[Settlement]]:
    """Draw entries and settlements over a few keys, covering every group shape."""
    entries: list[LedgerEntry] = []
    settlements: list[Settlement] = []
    for source in _SOURCES:
        for tx in _TX_IDS:
            if draw(st.booleans()):
                entries.append(
                    make_ledger_entry(
                        source=source,
                        transaction_id=tx,
                        transaction_date=date(2026, 3, draw(st.integers(1, 20))),
                        gross_amount=brl(draw(st.sampled_from(["0.51", "100.00", "250.00"]))),
                    )
                )
            for n in range(draw(st.integers(0, 3))):
                settlements.append(
                    make_settlement(
                        source=source,
                        transaction_id=tx,
                        settlement_id=f"S-{n}",
                        settlement_date=date(2026, 3, draw(st.integers(1, 28))),
                        net_amount=draw(st.sampled_from([brl("97.51"), brl("1.00"), usd("97.51")])),
                    )
                )
    return entries, settlements


_PROPERTY_CONTRACTS = (
    make_contract(source="A"),
    make_contract(source="B", valid_until=date(2026, 3, 10)),
    make_contract(source="B", valid_from=date(2026, 3, 11), settlement_days=0),
)


@given(data=st.data(), records=_records())
def test_rn16_property_input_order_never_changes_the_result(
    data: st.DataObject, records: tuple[list[LedgerEntry], list[Settlement]]
) -> None:
    # Arrange
    entries, settlements = records
    shuffled_entries = data.draw(st.permutations(entries))
    shuffled_settlements = data.draw(st.permutations(settlements))
    shuffled_contracts = data.draw(st.permutations(_PROPERTY_CONTRACTS))
    reference = date(2026, 3, data.draw(st.integers(1, 31)))
    # Act
    baseline = run(
        entries=entries,
        settlements=settlements,
        contracts=_PROPERTY_CONTRACTS,
        reference_date=reference,
    )
    shuffled = run(
        entries=shuffled_entries,
        settlements=shuffled_settlements,
        contracts=shuffled_contracts,
        reference_date=reference,
    )
    # Assert
    assert shuffled == baseline
    assert [r.key for r in baseline] == sorted(r.key for r in baseline)


@given(records=_records(), reference_day=st.integers(1, 31))
def test_rn12_rn15_property_status_is_consistent_with_discrepancies(
    records: tuple[list[LedgerEntry], list[Settlement]], reference_day: int
) -> None:
    # Arrange
    entries, settlements = records
    # Act
    results = run(
        entries=entries,
        settlements=settlements,
        contracts=_PROPERTY_CONTRACTS,
        reference_date=date(2026, 3, reference_day),
    )
    # Assert
    order = list(DiscrepancyType)
    for result in results:
        kinds = result.discrepancies
        assert list(kinds) == sorted(set(kinds), key=order.index)  # unique, fixed order
        if len(result.settlements) > 1:
            assert (result.status, kinds) == (DUPLICADO, (DUPLICIDADE,))
        elif kinds:
            assert result.status is DIVERGENTE
            assert DUPLICIDADE not in kinds
            assert not {VALOR, MOEDA} <= set(kinds)  # MOEDA suppresses VALOR
        else:
            assert result.status in {PENDENTE, CONCILIADO}
        if result.status is CONCILIADO:
            assert result.ledger_entry is not None
            assert len(result.settlements) == 1


@given(
    offset=st.integers(-6, 6),
    tolerance=st.integers(0, 3),
    received=st.decimals(
        places=2, min_value=Decimal("90.00"), max_value=Decimal("100.00"), allow_nan=False
    ),
    settlement_currency=st.sampled_from(["BRL", "USD"]),
    gross_currency=st.sampled_from(["BRL", "USD"]),
)
def test_rn11_rn12_rn15_property_pair_discrepancies_follow_each_condition(
    offset: int,
    tolerance: int,
    received: Decimal,
    settlement_currency: str,
    gross_currency: str,
) -> None:
    # Arrange: expected net 97.51 in BRL, expected date 2026-03-12.
    contract = make_contract(date_tolerance_days=tolerance)
    entry = make_ledger_entry(gross_amount=Money(Decimal("100.00"), gross_currency))
    settlement = make_settlement(
        net_amount=Money(received, settlement_currency),
        settlement_date=date(2026, 3, 12) + timedelta(days=offset),
    )
    currency_differs = "USD" in {settlement_currency, gross_currency}
    late_or_early = abs(offset) > tolerance
    amount_differs = received != Decimal("97.51")
    # Act
    (result,) = run(entries=[entry], settlements=[settlement], contracts=[contract])
    # Assert
    assert (MOEDA in result.discrepancies) is currency_differs
    assert (PRAZO in result.discrepancies) is late_or_early
    assert (VALOR in result.discrepancies) is (amount_differs and not currency_differs)
    expected_status = DIVERGENTE if result.discrepancies else CONCILIADO
    assert result.status is expected_status


@given(
    transaction_date=st.dates(),
    settlement_date=st.dates(),
    reference_date=st.dates(),
    settlement_days=st.integers(0, 10**12),
    tolerance=st.integers(0, 10**12),
    with_settlement=st.booleans(),
)
def test_rn13_rn17_property_engine_never_raises_date_out_of_range(
    transaction_date: date,
    settlement_date: date,
    reference_date: date,
    settlement_days: int,
    tolerance: int,
    with_settlement: bool,
) -> None:
    # Arrange: a contract valid on every date, any term, any dates of the `date` range
    contract = make_contract(
        settlement_days=settlement_days,
        date_tolerance_days=tolerance,
        valid_from=date.min,
    )
    entry = make_ledger_entry(transaction_date=transaction_date)
    settlements = [make_settlement(settlement_date=settlement_date)] if with_settlement else []
    # Oracle independent of the calendar: the expected date fits iff its ordinal does
    fits = transaction_date.toordinal() + settlement_days <= date.max.toordinal()
    # Act: never raises
    (result,) = run(
        entries=[entry],
        settlements=settlements,
        contracts=[contract],
        reference_date=reference_date,
    )
    # Assert: out of range -> PENDENTE without discrepancies (RN-13)
    if not fits:
        assert (result.status, result.discrepancies) == (PENDENTE, ())
