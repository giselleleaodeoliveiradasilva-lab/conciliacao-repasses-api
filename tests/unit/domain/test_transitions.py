"""Unit tests for the RN-30 transition table and the manual corrections (RN-11 to RN-14, RN-30,
RN-31, RN-42; ADR-0017).

Allowed transitions, by kind (RN-30), and nothing else:

- ``TRANSICAO_AUTOMATICA``: ``PENDENTE`` -> ``CONCILIADO`` | ``DIVERGENTE`` | ``DUPLICADO``;
- ``AJUSTE``: ``DIVERGENTE`` -> ``CONCILIADO``;
- ``RESOLUCAO``: ``DUPLICADO`` -> ``CONCILIADO`` | ``DIVERGENTE``;
- ``ESTORNO``: ``CONCILIADO`` -> ``PENDENTE`` (new cycle).
"""

from dataclasses import FrozenInstanceError
from datetime import date
from itertools import product
from typing import Any
from uuid import UUID

import pytest

from conciliacao.domain.audit import SYSTEM_AUTHOR, AuditEventType
from conciliacao.domain.errors import (
    DomainError,
    InvalidManualActionError,
    InvalidTransitionError,
    ReconciliationResultNotFoundError,
)
from conciliacao.domain.matching import MatchKey
from conciliacao.domain.reconciliation import DiscrepancyType, ReconciliationStatus
from conciliacao.domain.stored_result import StoredReconciliationResult
from conciliacao.domain.transitions import (
    MAX_AUTHOR_LENGTH,
    MAX_REASON_LENGTH,
    ManualCorrection,
    corrected_result,
    require_allowed_transition,
)
from tests.builders import make_stored_result

CONCILIADO = ReconciliationStatus.CONCILIADO
DIVERGENTE = ReconciliationStatus.DIVERGENTE
PENDENTE = ReconciliationStatus.PENDENTE
DUPLICADO = ReconciliationStatus.DUPLICADO

AUTOMATIC = AuditEventType.TRANSICAO_AUTOMATICA
AJUSTE = AuditEventType.AJUSTE
RESOLUCAO = AuditEventType.RESOLUCAO
ESTORNO = AuditEventType.ESTORNO

# Written by hand from the RN-30 table: the oracle does not reuse the code's table.
_ALLOWED = {
    (AUTOMATIC, PENDENTE, CONCILIADO),
    (AUTOMATIC, PENDENTE, DIVERGENTE),
    (AUTOMATIC, PENDENTE, DUPLICADO),
    (AJUSTE, DIVERGENTE, CONCILIADO),
    (RESOLUCAO, DUPLICADO, CONCILIADO),
    (RESOLUCAO, DUPLICADO, DIVERGENTE),
    (ESTORNO, CONCILIADO, PENDENTE),
}
_FORBIDDEN = sorted(
    (
        combination
        for combination in product(AuditEventType, ReconciliationStatus, ReconciliationStatus)
        if combination not in _ALLOWED
    ),
    key=lambda combination: tuple(part.value for part in combination),
)


def _name(combination: tuple[AuditEventType, ReconciliationStatus, ReconciliationStatus]) -> str:
    kind, previous, new = combination
    return f"{kind.value}:{previous.value}->{new.value}"


def _field(name: str, value: object) -> dict[str, Any]:
    """Keyword arguments overriding one field with a value of any type (invalid on purpose)."""
    return {name: value}


def _correction(**overrides: Any) -> ManualCorrection:
    fields: dict[str, Any] = {
        "kind": AJUSTE,
        "new_status": CONCILIADO,
        "discrepancies": (),
        "reason": "valor confirmado com a adquirente",
        "author": "ana.souza",
    }
    fields.update(overrides)
    return ManualCorrection(**fields)


# ---------------------------------------------------------------- transition table (RN-30)


def test_rn30_the_table_has_64_combinations_of_which_7_are_allowed() -> None:
    # Assert: 4 kinds x 4 previous statuses x 4 new statuses
    assert len(_ALLOWED) + len(_FORBIDDEN) == 64
    assert len(_ALLOWED) == 7


@pytest.mark.parametrize(
    ("kind", "previous", "new"),
    [
        pytest.param(*combination, id=_name(combination))
        for combination in sorted(
            _ALLOWED, key=lambda combination: tuple(part.value for part in combination)
        )
    ],
)
def test_rn30_allowed_transition_is_accepted(
    kind: AuditEventType, previous: ReconciliationStatus, new: ReconciliationStatus
) -> None:
    # Act / Assert: returns without raising
    require_allowed_transition(kind, previous, new)


@pytest.mark.parametrize(
    ("kind", "previous", "new"),
    [pytest.param(*combination, id=_name(combination)) for combination in _FORBIDDEN],
)
def test_rn30_any_other_transition_raises_invalid_transition_error(
    kind: AuditEventType, previous: ReconciliationStatus, new: ReconciliationStatus
) -> None:
    # Act / Assert
    with pytest.raises(InvalidTransitionError, match=f"{previous.value} to {new.value}"):
        require_allowed_transition(kind, previous, new)


@pytest.mark.parametrize(
    "error",
    [InvalidTransitionError, InvalidManualActionError, ReconciliationResultNotFoundError],
)
def test_rn42_new_errors_are_domain_errors(error: type[Exception]) -> None:
    # Assert
    assert issubclass(error, DomainError)


# ---------------------------------------------------------------- manual correction (input)


def test_rn30_correction_keeps_every_field() -> None:
    # Act
    correction = ManualCorrection(
        kind=RESOLUCAO,
        new_status=DIVERGENTE,
        discrepancies=(DiscrepancyType.VALOR,),
        reason="segunda cobrança indevida",
        author="ana.souza",
    )
    # Assert
    assert (
        correction.kind,
        correction.new_status,
        correction.discrepancies,
        correction.reason,
        correction.author,
    ) == (RESOLUCAO, DIVERGENTE, (DiscrepancyType.VALOR,), "segunda cobrança indevida", "ana.souza")


def test_rn30_correction_is_immutable() -> None:
    # Arrange
    correction = _correction()
    # Act / Assert
    with pytest.raises(FrozenInstanceError):
        correction.reason = "outro"  # type: ignore[misc]


def test_rn30_automatic_kind_is_not_a_manual_correction() -> None:
    # Act / Assert
    with pytest.raises(InvalidManualActionError, match="kind"):
        _correction(kind=AUTOMATIC)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param("kind", "AJUSTE", id="kind-str"),
        pytest.param("new_status", "CONCILIADO", id="status-str"),
        pytest.param("discrepancies", [DiscrepancyType.VALOR], id="discrepancies-list"),
        pytest.param("discrepancies", ("VALOR",), id="discrepancy-str"),
        pytest.param("reason", None, id="reason-none"),
        pytest.param("reason", 1, id="reason-int"),
        pytest.param("author", None, id="author-none"),
        pytest.param("author", b"ana", id="author-bytes"),
    ],
)
def test_rn30_correction_field_of_the_wrong_type_is_rejected(field: str, value: object) -> None:
    # Act / Assert
    with pytest.raises(InvalidManualActionError, match=field):
        _correction(**_field(field, value))


@pytest.mark.parametrize(
    "text", ["", " ", "\t\n", "\N{NO-BREAK SPACE}", "\N{EM SPACE}\N{IDEOGRAPHIC SPACE}"]
)
@pytest.mark.parametrize("field", ["reason", "author"])
def test_rn30_blank_reason_or_author_is_rejected(field: str, text: str) -> None:
    # Act / Assert: blank includes Unicode spaces (NBSP, EM SPACE, IDEOGRAPHIC SPACE)
    with pytest.raises(InvalidManualActionError, match=field):
        _correction(**_field(field, text))


@pytest.mark.parametrize("text", ["a\x00b", "a\ud800b"])
@pytest.mark.parametrize("field", ["reason", "author"])
def test_rn30_rn33_reason_and_author_must_be_storable_text(field: str, text: str) -> None:
    # Act / Assert: NUL cannot be stored in PostgreSQL text; a lone surrogate has no UTF-8
    with pytest.raises(InvalidManualActionError, match=field):
        _correction(**_field(field, text))


def test_rn31_author_at_the_limit_of_128_characters_is_accepted() -> None:
    # Act
    correction = _correction(author="a" * 128)
    # Assert
    assert len(correction.author) == MAX_AUTHOR_LENGTH == 128


def test_rn31_author_with_129_characters_is_rejected() -> None:
    # Act / Assert
    with pytest.raises(InvalidManualActionError, match=r"author.*128"):
        _correction(author="a" * 129)


def test_rn31_author_limit_counts_code_points_not_bytes() -> None:
    # Act: 128 "ç" are 256 bytes in UTF-8, still 128 characters
    correction = _correction(author="ç" * 128)
    # Assert
    assert correction.author == "ç" * 128


def test_rn30_reason_at_the_limit_of_1000_characters_is_accepted() -> None:
    # Act
    correction = _correction(reason="m" * 1000)
    # Assert
    assert len(correction.reason) == MAX_REASON_LENGTH == 1000


def test_rn30_reason_with_1001_characters_is_rejected() -> None:
    # Act / Assert
    with pytest.raises(InvalidManualActionError, match=r"reason.*1000"):
        _correction(reason="m" * 1001)


def test_rn31_reserved_engine_author_is_rejected_for_manual_actions() -> None:
    # Act / Assert: "sistema" is the author of the engine events only
    with pytest.raises(InvalidManualActionError, match="reserved"):
        _correction(author=SYSTEM_AUTHOR)


@pytest.mark.parametrize(
    "author",
    [
        pytest.param("sistema", id="exact"),
        pytest.param(" Sistema ", id="spaces-and-capital"),
        pytest.param("SISTEMA", id="upper"),
        pytest.param("SiStEmA", id="mixed-case"),
        pytest.param("\tsistema\n", id="tab-and-newline"),
        pytest.param("\N{NO-BREAK SPACE}sistema\N{IDEOGRAPHIC SPACE}", id="unicode-spaces"),
    ],
)
def test_rn31_reserved_engine_author_is_rejected_ignoring_case_and_edge_spaces(
    author: str,
) -> None:
    # Act / Assert: compared after str.strip() (Unicode spaces, as the blank check) and casefold
    with pytest.raises(InvalidManualActionError, match="reserved"):
        _correction(author=author)


def test_rn31_author_and_reason_are_kept_as_given() -> None:
    # Act: no trimming nor normalization of what is stored
    correction = _correction(author=" Ana.Souza ", reason="  motivo com espaços  ")
    # Assert
    assert (correction.author, correction.reason) == (" Ana.Souza ", "  motivo com espaços  ")


def test_rn31_author_that_only_contains_the_reserved_word_is_accepted() -> None:
    # Act: only the reserved value itself (ignoring case and edge spaces) is refused
    correction = _correction(author="sistema.financeiro")
    # Assert
    assert correction.author == "sistema.financeiro"


# ---------------------------------------------------------------- discrepancies (RN-11 to RN-14)


@pytest.mark.parametrize(
    ("kind", "status"),
    [
        pytest.param(AJUSTE, CONCILIADO, id="adjustment"),
        pytest.param(RESOLUCAO, CONCILIADO, id="resolution-to-conciliado"),
        pytest.param(ESTORNO, PENDENTE, id="reversal"),
    ],
)
def test_rn11_rn13_conciliado_and_pendente_do_not_accept_discrepancies(
    kind: AuditEventType, status: ReconciliationStatus
) -> None:
    # Act / Assert
    with pytest.raises(InvalidManualActionError, match="discrepancies"):
        _correction(kind=kind, new_status=status, discrepancies=(DiscrepancyType.VALOR,))


def test_rn12_divergente_requires_at_least_one_discrepancy() -> None:
    # Act / Assert
    with pytest.raises(InvalidManualActionError, match="at least one"):
        _correction(kind=RESOLUCAO, new_status=DIVERGENTE, discrepancies=())


def test_rn12_repeated_discrepancy_is_rejected() -> None:
    # Act / Assert
    with pytest.raises(InvalidManualActionError, match="repeated"):
        _correction(
            kind=RESOLUCAO,
            new_status=DIVERGENTE,
            discrepancies=(DiscrepancyType.VALOR, DiscrepancyType.VALOR),
        )


@pytest.mark.parametrize(
    "discrepancies",
    [
        pytest.param((DiscrepancyType.DUPLICIDADE,), id="alone"),
        pytest.param((DiscrepancyType.VALOR, DiscrepancyType.DUPLICIDADE), id="with-another"),
    ],
)
def test_rn14_duplicidade_is_not_accepted_when_resolving_to_divergente(
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Act / Assert: the resolution leaves DUPLICADO, so DUPLICIDADE no longer applies
    with pytest.raises(InvalidManualActionError, match="DUPLICIDADE"):
        _correction(kind=RESOLUCAO, new_status=DIVERGENTE, discrepancies=discrepancies)


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        pytest.param(
            (
                DiscrepancyType.ORFAO_EXTERNO,
                DiscrepancyType.VALOR,
                DiscrepancyType.PRAZO,
                DiscrepancyType.ORFAO_INTERNO,
            ),
            (
                DiscrepancyType.VALOR,
                DiscrepancyType.PRAZO,
                DiscrepancyType.ORFAO_INTERNO,
                DiscrepancyType.ORFAO_EXTERNO,
            ),
            id="with-valor",
        ),
        pytest.param(
            (
                DiscrepancyType.ORFAO_EXTERNO,
                DiscrepancyType.MOEDA,
                DiscrepancyType.ORFAO_INTERNO,
                DiscrepancyType.PRAZO,
            ),
            (
                DiscrepancyType.PRAZO,
                DiscrepancyType.MOEDA,
                DiscrepancyType.ORFAO_INTERNO,
                DiscrepancyType.ORFAO_EXTERNO,
            ),
            id="with-moeda",
        ),
    ],
)
def test_rn12_discrepancies_are_stored_in_the_fixed_order(
    given: tuple[DiscrepancyType, ...], expected: tuple[DiscrepancyType, ...]
) -> None:
    # Act: given out of order (never VALOR together with MOEDA, RN-12)
    correction = _correction(kind=RESOLUCAO, new_status=DIVERGENTE, discrepancies=given)
    # Assert: VALOR, PRAZO, MOEDA, ORFAO_INTERNO, ORFAO_EXTERNO (DiscrepancyType order)
    assert correction.discrepancies == expected


@pytest.mark.parametrize(
    "discrepancies",
    [
        pytest.param((DiscrepancyType.VALOR, DiscrepancyType.MOEDA), id="alone"),
        pytest.param((DiscrepancyType.MOEDA, DiscrepancyType.VALOR), id="reversed"),
        pytest.param(
            (DiscrepancyType.PRAZO, DiscrepancyType.MOEDA, DiscrepancyType.VALOR),
            id="with-prazo",
        ),
    ],
)
def test_rn12_valor_together_with_moeda_is_rejected_when_resolving_to_divergente(
    discrepancies: tuple[DiscrepancyType, ...],
) -> None:
    # Act / Assert: with MOEDA the amount is not compared, so VALOR is never recorded (RN-12)
    with pytest.raises(InvalidManualActionError, match=r"VALOR.*MOEDA"):
        _correction(kind=RESOLUCAO, new_status=DIVERGENTE, discrepancies=discrepancies)


def test_rn12_pair_and_orphan_types_may_be_combined_in_a_manual_resolution() -> None:
    # Act: the engine never produces this mix, but the resolution records the operator's
    # judgment; the user decided to leave it free (ADR-0017, D3)
    correction = _correction(
        kind=RESOLUCAO,
        new_status=DIVERGENTE,
        discrepancies=(DiscrepancyType.ORFAO_EXTERNO, DiscrepancyType.VALOR),
    )
    # Assert
    assert correction.discrepancies == (DiscrepancyType.VALOR, DiscrepancyType.ORFAO_EXTERNO)


# ---------------------------------------------------------------- corrected result


_ORIGINAL = make_stored_result(
    result_id=UUID(int=10, version=4),
    key=MatchKey("ACQUIRER_A", "TX-1"),
    status=DUPLICADO,
    discrepancies=(DiscrepancyType.DUPLICIDADE,),
    reference_date=date(2026, 3, 20),
    previous_result_id=UUID(int=9, version=4),
)


def test_rn30_corrected_result_points_to_the_original_and_keeps_its_reference_date() -> None:
    # Arrange
    correction = _correction(
        kind=RESOLUCAO, new_status=DIVERGENTE, discrepancies=(DiscrepancyType.PRAZO,)
    )
    # Act
    new = corrected_result(_ORIGINAL, correction, UUID(int=11, version=4))
    # Assert
    assert new == StoredReconciliationResult(
        result_id=UUID(int=11, version=4),
        key=MatchKey("ACQUIRER_A", "TX-1"),
        status=DIVERGENTE,
        discrepancies=(DiscrepancyType.PRAZO,),
        reference_date=date(2026, 3, 20),
        previous_result_id=UUID(int=10, version=4),
    )


@pytest.mark.parametrize(
    ("kind", "original", "original_discrepancies", "new_status"),
    [
        pytest.param(AJUSTE, DIVERGENTE, (DiscrepancyType.VALOR,), CONCILIADO, id="adjustment"),
        pytest.param(
            RESOLUCAO, DUPLICADO, (DiscrepancyType.DUPLICIDADE,), CONCILIADO, id="resolution"
        ),
        pytest.param(ESTORNO, CONCILIADO, (), PENDENTE, id="reversal"),
    ],
)
def test_rn11_rn13_corrected_conciliado_or_pendente_has_no_discrepancies(
    kind: AuditEventType,
    original: ReconciliationStatus,
    original_discrepancies: tuple[DiscrepancyType, ...],
    new_status: ReconciliationStatus,
) -> None:
    # Arrange
    stored = make_stored_result(status=original, discrepancies=original_discrepancies)
    # Act
    new = corrected_result(
        stored, _correction(kind=kind, new_status=new_status), UUID(int=11, version=4)
    )
    # Assert
    assert (new.status, new.discrepancies) == (new_status, ())


@pytest.mark.parametrize(
    ("kind", "original", "new_status"),
    [
        pytest.param(AJUSTE, DUPLICADO, CONCILIADO, id="adjustment-of-duplicado"),
        pytest.param(AJUSTE, PENDENTE, CONCILIADO, id="adjustment-of-pendente"),
        pytest.param(RESOLUCAO, DIVERGENTE, CONCILIADO, id="resolution-of-divergente"),
        pytest.param(ESTORNO, DIVERGENTE, PENDENTE, id="reversal-of-divergente"),
        pytest.param(ESTORNO, PENDENTE, PENDENTE, id="reversal-of-pendente"),
    ],
)
def test_rn30_corrected_result_of_a_wrong_original_status_raises_invalid_transition(
    kind: AuditEventType, original: ReconciliationStatus, new_status: ReconciliationStatus
) -> None:
    # Arrange
    stored = make_stored_result(status=original, discrepancies=())
    # Act / Assert
    with pytest.raises(InvalidTransitionError):
        corrected_result(
            stored, _correction(kind=kind, new_status=new_status), UUID(int=11, version=4)
        )
