"""Tests for exact matching of ledger entries and settlements by key.

Rules: RN-10 (match key ``(source, transaction_id)``, no fuzzy matching), RN-16 (stable
order by key), RN-21 (uniqueness of records). No status is assigned here (RN-11..RN-15).
"""

import dataclasses
from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from conciliacao.domain.entities import LedgerEntry, Settlement
from conciliacao.domain.errors import (
    DomainError,
    DuplicateLedgerEntryError,
    DuplicateSettlementError,
)
from conciliacao.domain.matching import MatchGroup, MatchKey, MatchShape, match_by_key
from tests.builders import brl, make_ledger_entry, make_settlement

# ================================================================ RN-10 — group shapes


def test_rn10_entry_and_settlement_with_same_key_form_a_pair() -> None:
    # Arrange
    entry = make_ledger_entry(source="ACQUIRER_A", transaction_id="TX-1")
    settlement = make_settlement(source="ACQUIRER_A", transaction_id="TX-1")
    # Act
    groups = match_by_key([entry], [settlement])
    # Assert
    assert groups == (
        MatchGroup(
            key=MatchKey("ACQUIRER_A", "TX-1"), ledger_entry=entry, settlements=(settlement,)
        ),
    )
    assert groups[0].shape is MatchShape.PAIR


def test_rn10_entry_without_settlement_is_ledger_only() -> None:
    # Arrange
    entry = make_ledger_entry(transaction_id="TX-1")
    # Act
    groups = match_by_key([entry], [])
    # Assert
    assert groups == (
        MatchGroup(key=MatchKey("ACQUIRER_A", "TX-1"), ledger_entry=entry, settlements=()),
    )
    assert groups[0].shape is MatchShape.LEDGER_ONLY


def test_rn10_settlement_without_entry_is_settlement_only() -> None:
    # Arrange
    settlement = make_settlement(transaction_id="TX-1")
    # Act
    groups = match_by_key([], [settlement])
    # Assert
    assert groups == (
        MatchGroup(
            key=MatchKey("ACQUIRER_A", "TX-1"), ledger_entry=None, settlements=(settlement,)
        ),
    )
    assert groups[0].shape is MatchShape.SETTLEMENT_ONLY


@pytest.mark.parametrize(
    "settlement_ids",
    [pytest.param(("ST-1", "ST-2"), id="two"), pytest.param(("ST-1", "ST-2", "ST-3"), id="three")],
)
def test_rn10_several_settlement_ids_with_entry_are_multiple_settlements(
    settlement_ids: tuple[str, ...],
) -> None:
    # Arrange
    entry = make_ledger_entry(transaction_id="TX-1")
    settlements = tuple(
        make_settlement(transaction_id="TX-1", settlement_id=settlement_id)
        for settlement_id in settlement_ids
    )
    # Act
    groups = match_by_key([entry], settlements)
    # Assert
    assert groups == (
        MatchGroup(key=MatchKey("ACQUIRER_A", "TX-1"), ledger_entry=entry, settlements=settlements),
    )
    assert groups[0].shape is MatchShape.MULTIPLE_SETTLEMENTS


@pytest.mark.parametrize(
    "settlement_ids",
    [pytest.param(("ST-1", "ST-2"), id="two"), pytest.param(("ST-1", "ST-2", "ST-3"), id="three")],
)
def test_rn10_several_settlement_ids_without_entry_are_multiple_settlements(
    settlement_ids: tuple[str, ...],
) -> None:
    # Arrange
    settlements = tuple(
        make_settlement(transaction_id="TX-1", settlement_id=settlement_id)
        for settlement_id in settlement_ids
    )
    # Act
    groups = match_by_key([], settlements)
    # Assert
    assert groups == (
        MatchGroup(key=MatchKey("ACQUIRER_A", "TX-1"), ledger_entry=None, settlements=settlements),
    )
    assert groups[0].shape is MatchShape.MULTIPLE_SETTLEMENTS


def test_rn10_rn16_settlements_inside_a_group_are_ordered_by_settlement_id() -> None:
    # Arrange
    st_b = make_settlement(transaction_id="TX-1", settlement_id="ST-B")
    st_a = make_settlement(transaction_id="TX-1", settlement_id="ST-A")
    st_c = make_settlement(transaction_id="TX-1", settlement_id="ST-C")
    # Act
    groups = match_by_key([], [st_b, st_c, st_a])
    # Assert
    assert groups[0].settlements == (st_a, st_b, st_c)


def test_rn10_empty_inputs_produce_no_groups() -> None:
    assert match_by_key([], []) == ()


# ================================================================ RN-10 — exact key only


def test_rn10_same_transaction_id_in_different_sources_does_not_match() -> None:
    # Arrange
    entry = make_ledger_entry(source="ACQUIRER_A", transaction_id="TX-1")
    settlement = make_settlement(source="ACQUIRER_B", transaction_id="TX-1")
    # Act
    groups = match_by_key([entry], [settlement])
    # Assert
    assert groups == (
        MatchGroup(key=MatchKey("ACQUIRER_A", "TX-1"), ledger_entry=entry, settlements=()),
        MatchGroup(
            key=MatchKey("ACQUIRER_B", "TX-1"), ledger_entry=None, settlements=(settlement,)
        ),
    )


def test_rn10_same_ids_in_different_sources_are_not_multiple_settlements() -> None:
    # Arrange: same transaction_id and settlement_id, but each in its own source.
    st_a = make_settlement(source="ACQUIRER_A", transaction_id="TX-1", settlement_id="ST-1")
    st_b = make_settlement(source="ACQUIRER_B", transaction_id="TX-1", settlement_id="ST-1")
    # Act
    groups = match_by_key([], [st_a, st_b])
    # Assert
    assert groups == (
        MatchGroup(key=MatchKey("ACQUIRER_A", "TX-1"), ledger_entry=None, settlements=(st_a,)),
        MatchGroup(key=MatchKey("ACQUIRER_B", "TX-1"), ledger_entry=None, settlements=(st_b,)),
    )


@pytest.mark.parametrize(
    "settlement_transaction_id",
    [
        pytest.param("tx-1", id="different-case"),
        pytest.param("TX-1 ", id="trailing-space"),
        pytest.param("TX-01", id="similar"),
    ],
)
def test_rn10_no_fuzzy_matching_on_transaction_id(settlement_transaction_id: str) -> None:
    # Arrange
    entry = make_ledger_entry(transaction_id="TX-1")
    settlement = make_settlement(transaction_id=settlement_transaction_id)
    # Act
    groups = match_by_key([entry], [settlement])
    # Assert
    assert {group.shape for group in groups} == {MatchShape.LEDGER_ONLY, MatchShape.SETTLEMENT_ONLY}
    assert len(groups) == 2


def test_rn10_matching_ignores_dates_and_amounts() -> None:
    # Arrange: everything but the key differs; classification is not done here (RN-11/12).
    entry = make_ledger_entry(transaction_date=date(2026, 3, 10), gross_amount=brl("100.00"))
    settlement = make_settlement(settlement_date=date(2027, 1, 1), net_amount=brl("1.00"))
    # Act
    groups = match_by_key([entry], [settlement])
    # Assert
    assert groups[0].shape is MatchShape.PAIR


# ================================================================ RN-16 — stable order


def test_rn16_groups_are_ordered_by_source_then_transaction_id() -> None:
    # Arrange
    entries = [
        make_ledger_entry(source="ACQUIRER_B", transaction_id="TX-1"),
        make_ledger_entry(source="ACQUIRER_A", transaction_id="TX-2"),
    ]
    settlements = [
        make_settlement(source="ACQUIRER_A", transaction_id="TX-3"),
        make_settlement(source="ACQUIRER_A", transaction_id="TX-1"),
    ]
    # Act
    groups = match_by_key(entries, settlements)
    # Assert
    assert [group.key for group in groups] == [
        MatchKey("ACQUIRER_A", "TX-1"),
        MatchKey("ACQUIRER_A", "TX-2"),
        MatchKey("ACQUIRER_A", "TX-3"),
        MatchKey("ACQUIRER_B", "TX-1"),
    ]


def test_rn16_keys_are_ordered_by_plain_string_comparison() -> None:
    # Arrange: "TX-10" < "TX-2" as strings (no natural/numeric ordering).
    entries = [
        make_ledger_entry(transaction_id="TX-2"),
        make_ledger_entry(transaction_id="TX-10"),
    ]
    # Act
    groups = match_by_key(entries, [])
    # Assert
    assert [group.key.transaction_id for group in groups] == ["TX-10", "TX-2"]


_SOURCES = st.sampled_from(["ACQUIRER_A", "ACQUIRER_B", "GATEWAY_C"])
_TRANSACTION_IDS = st.sampled_from(["TX-1", "TX-2", "TX-3", "TX-10"])
_SETTLEMENT_IDS = st.sampled_from(["ST-1", "ST-2", "ST-3"])


@st.composite
def _unique_inputs(draw: st.DrawFn) -> tuple[list[LedgerEntry], list[Settlement]]:
    """Ledger entries unique by key and settlements unique by (key, settlement_id)."""
    entry_keys = draw(st.sets(st.tuples(_SOURCES, _TRANSACTION_IDS), max_size=8))
    settlement_keys = draw(
        st.sets(st.tuples(_SOURCES, _TRANSACTION_IDS, _SETTLEMENT_IDS), max_size=10)
    )
    entries = [make_ledger_entry(source=s, transaction_id=t) for s, t in sorted(entry_keys)]
    settlements = [
        make_settlement(source=s, transaction_id=t, settlement_id=i)
        for s, t, i in sorted(settlement_keys)
    ]
    return entries, settlements


@given(data=st.data(), inputs=_unique_inputs())
def test_rn16_shuffled_inputs_produce_the_same_groups(
    data: st.DataObject, inputs: tuple[list[LedgerEntry], list[Settlement]]
) -> None:
    # Arrange
    entries, settlements = inputs
    shuffled_entries = data.draw(st.permutations(entries))
    shuffled_settlements = data.draw(st.permutations(settlements))
    # Act / Assert
    assert match_by_key(shuffled_entries, shuffled_settlements) == match_by_key(
        entries, settlements
    )


@given(inputs=_unique_inputs())
def test_rn10_every_record_lands_in_exactly_one_group_with_its_key(
    inputs: tuple[list[LedgerEntry], list[Settlement]],
) -> None:
    # Arrange
    entries, settlements = inputs
    # Act
    groups = match_by_key(entries, settlements)
    # Assert
    grouped_entries = [g.ledger_entry for g in groups if g.ledger_entry is not None]
    grouped_settlements = [s for g in groups for s in g.settlements]
    assert sorted(grouped_entries, key=_entry_sort_key) == entries
    assert sorted(grouped_settlements, key=_settlement_sort_key) == settlements
    assert all(_group_is_consistent(group) for group in groups)
    assert len({group.key for group in groups}) == len(groups)


def _entry_sort_key(entry: LedgerEntry) -> tuple[str, str]:
    return entry.source, entry.transaction_id


def _settlement_sort_key(settlement: Settlement) -> tuple[str, str, str]:
    return settlement.source, settlement.transaction_id, settlement.settlement_id


def _group_is_consistent(group: MatchGroup) -> bool:
    keys = {MatchKey(s.source, s.transaction_id) for s in group.settlements}
    if group.ledger_entry is not None:
        keys.add(MatchKey(group.ledger_entry.source, group.ledger_entry.transaction_id))
    return keys == {group.key}


# ================================================================ RN-10 / RN-21 — invalid inputs


def test_rn10_two_ledger_entries_with_the_same_key_raise() -> None:
    # Arrange
    first = make_ledger_entry(transaction_id="TX-1", gross_amount=brl("100.00"))
    second = make_ledger_entry(transaction_id="TX-1", gross_amount=brl("200.00"))
    # Act / Assert
    with pytest.raises(DuplicateLedgerEntryError, match=r"'ACQUIRER_A'.*'TX-1'"):
        match_by_key([first, second], [])


def test_rn10_two_identical_ledger_entries_also_raise() -> None:
    entry = make_ledger_entry(transaction_id="TX-1")
    with pytest.raises(DuplicateLedgerEntryError):
        match_by_key([entry, entry], [])


def test_rn21_two_settlements_with_same_key_and_settlement_id_raise() -> None:
    # Arrange
    first = make_settlement(transaction_id="TX-1", settlement_id="ST-1", net_amount=brl("1.00"))
    second = make_settlement(transaction_id="TX-1", settlement_id="ST-1", net_amount=brl("2.00"))
    # Act / Assert
    with pytest.raises(DuplicateSettlementError, match=r"'ACQUIRER_A'.*'TX-1'.*'ST-1'"):
        match_by_key([], [first, second])


def test_rn21_repeated_settlement_id_raises_among_distinct_settlement_ids() -> None:
    # Arrange
    settlements = [
        make_settlement(transaction_id="TX-1", settlement_id="ST-1"),
        make_settlement(transaction_id="TX-1", settlement_id="ST-2"),
        make_settlement(transaction_id="TX-1", settlement_id="ST-1"),
    ]
    # Act / Assert
    with pytest.raises(DuplicateSettlementError):
        match_by_key([make_ledger_entry(transaction_id="TX-1")], settlements)


@pytest.mark.parametrize("error_type", [DuplicateLedgerEntryError, DuplicateSettlementError])
def test_rn42_matching_errors_are_domain_errors(error_type: type[Exception]) -> None:
    assert issubclass(error_type, DomainError)


# ================================================================ immutability and collections


def test_rn30_match_group_is_immutable() -> None:
    # Arrange
    group = match_by_key([make_ledger_entry()], [make_settlement()])[0]
    # Act / Assert
    with pytest.raises(dataclasses.FrozenInstanceError):
        group.ledger_entry = None  # type: ignore[misc]


def test_rn10_accepts_one_shot_iterables_and_returns_tuples() -> None:
    # Arrange
    entry = make_ledger_entry()
    settlement = make_settlement()
    # Act
    groups = match_by_key(iter([entry]), iter([settlement]))
    # Assert
    assert groups == (
        MatchGroup(
            key=MatchKey("ACQUIRER_A", "TX-1"), ledger_entry=entry, settlements=(settlement,)
        ),
    )
