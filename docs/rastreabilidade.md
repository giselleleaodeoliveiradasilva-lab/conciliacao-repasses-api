# Matriz de rastreabilidade

> **Gerado por `scripts/gerar_rastreabilidade.py`; não edite à mão.** Depois de mudar
> regras, testes, ADRs ou código, rode `uv run python scripts/gerar_rastreabilidade.py`;
> a CI roda o mesmo script com `--check` e falha se este arquivo estiver desatualizado.

Critérios (ver [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md)):

- **Testes:** funções e métodos de `tests/` cujo nome começa com `test_rnXX_` (um teste
  pode citar várias regras: `test_rn11_rn17_...`), no formato `arquivo::teste`.
- **ADRs e código:** arquivos de `docs/adr/` (exceto o template), `src/` e `migrations/`
  que mencionam a regra no texto; um intervalo `RN-30 a RN-33` conta para todas as regras
  dentro dele. Menção não é prova de implementação.

## Resumo

| Regra | Título | Testes | ADRs | Arquivos de código |
|---|---|---|---|---|
| RN-01 | Somente `Decimal`, nunca `float` | 32 | 0002, 0003, 0008, 0016, 0020 | 10 |
| RN-02 | Value Object `Money` | 36 | 0002, 0008, 0020 | 9 |
| RN-03 | Arredondamento bancário em pontos definidos | 14 | 0002, 0022 | 4 |
| RN-04 | Valor líquido esperado | 51 | 0002, 0008 | 14 |
| RN-05 | Comparação de valores | 47 | 0002, 0008, 0022 | 12 |
| RN-06 | Contrato vigente | 33 | 0008, 0013, 0015, 0019, 0022 | 8 |
| RN-10 | Chave de correspondência | 18 | — | 4 |
| RN-11 | `CONCILIADO` | 13 | 0017, 0018 | 9 |
| RN-12 | `DIVERGENTE` | 26 | 0014, 0017, 0018, 0022 | 12 |
| RN-13 | `PENDENTE` | 29 | 0015, 0016, 0017, 0018, 0019, 0022 | 11 |
| RN-14 | `DUPLICADO` (política conservadora) | 14 | 0005, 0017, 0018, 0019, 0022 | 9 |
| RN-15 | Precedência de status | 5 | 0016, 0019 | 3 |
| RN-16 | Determinismo | 28 | 0001, 0007, 0008, 0009, 0014, 0015, 0016, 0017, 0019, 0020 | 15 |
| RN-17 | Prazos em dias corridos, com calendário abstraído | 46 | 0001, 0007, 0008, 0015, 0016, 0019 | 10 |
| RN-20 | Lote idempotente | 129 | 0005, 0009, 0010, 0011, 0012, 0013, 0022 | 16 |
| RN-21 | Unicidade de registros | 51 | 0003, 0005, 0008, 0009, 0010, 0011, 0012, 0013, 0014 | 15 |
| RN-22 | `Idempotency-Key` na API | 105 | 0005, 0013, 0016, 0017, 0018, 0019, 0022, 0023 | 17 |
| RN-23 | Reprocessamento da conciliação | 32 | 0005, 0015, 0016, 0017, 0018, 0019 | 7 |
| RN-30 | Imutabilidade de resultados finalizados | 127 | 0004, 0005, 0014, 0015, 0016, 0017, 0018, 0020, 0022, 0023 | 19 |
| RN-31 | Evento de auditoria para toda transição | 56 | 0004, 0012, 0014, 0015, 0016, 0017, 0018, 0019, 0020, 0022, 0023 | 18 |
| RN-32 | Trilha append-only | 17 | 0003, 0004, 0014, 0015, 0016, 0017 | 11 |
| RN-33 | Hash encadeado (evidência de adulteração) | 71 | 0004, 0010, 0014, 0015, 0016, 0017, 0018, 0019, 0020, 0022, 0023 | 17 |
| RN-34 | Sem exclusão física | 10 | 0003, 0004, 0008, 0009, 0010, 0011, 0014, 0015, 0016, 0019 | 10 |
| RN-40 | Datas e horas | 30 | 0013, 0014, 0015, 0016, 0019, 0020 | 20 |
| RN-41 | Validação de entrada | 286 | 0003, 0008, 0009, 0011, 0012, 0013, 0014, 0016, 0017, 0018, 0019, 0020, 0021, 0022, 0023 | 27 |
| RN-42 | Erros tipados | 59 | 0009, 0012, 0013, 0015, 0016, 0017, 0018, 0019, 0020, 0021, 0023 | 13 |
| RN-43 | Exportação segura de CSV | 31 | 0020, 0022, 0023 | 2 |

## Regras sem teste

Nenhuma.

## Identificadores citados que não existem nas regras

Nenhum.

## RN-01 — Somente `Decimal`, nunca `float`

**ADRs:** [ADR-0002](adr/0002-decimal-e-arredondamento.md), [ADR-0003](adr/0003-postgresql-e-alembic.md), [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0020](adr/0020-exportacao-csv-segura.md)

**Arquivos de código:**

- `src/conciliacao/api/mappers.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/domain/_decimal_context.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/input_formats.py`
- `src/conciliacao/domain/money.py`
- `src/conciliacao/infrastructure/csv/batch_reader.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/db/models.py`

**Testes (32):**

- `tests/integration/test_constraints.py::test_rn01_rn41_database_silently_rounds_extra_decimal_places_on_direct_insert`
- `tests/integration/test_round_trip.py::test_rn01_rn02_rn41_ledger_entry_round_trip_is_unchanged`
- `tests/unit/api/test_contract_mapping.py::test_rn01_money_terms_are_always_written_with_two_places`
- `tests/unit/api/test_contract_mapping.py::test_rn01_rn41_money_term_outside_the_strict_format_is_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn01_rn41_text_fields_reject_other_json_types`
- `tests/unit/api/test_contracts_route.py::test_rn01_rn41_json_types_are_strict_through_the_api`
- `tests/unit/domain/test_contract.py::test_rn01_rn04_rejects_non_decimal_fee_rate`
- `tests/unit/domain/test_entities.py::test_rn01_rn02_ledger_entry_rejects_gross_amount_that_is_not_money`
- `tests/unit/domain/test_entities.py::test_rn01_rn02_settlement_rejects_net_amount_that_is_not_money`
- `tests/unit/domain/test_input_formats.py::test_rn01_amount_with_more_than_two_places_is_rejected_not_rounded`
- `tests/unit/domain/test_money.py::test_rn01_accepts_decimal_with_two_places`
- `tests/unit/domain/test_money.py::test_rn01_accepts_exponent_or_fewer_places_and_normalizes_to_two_places`
- `tests/unit/domain/test_money.py::test_rn01_accepts_negative_amount`
- `tests/unit/domain/test_money.py::test_rn01_accepts_very_large_amount_without_precision_loss`
- `tests/unit/domain/test_money.py::test_rn01_accepts_zero`
- `tests/unit/domain/test_money.py::test_rn01_addition_of_very_large_amounts_is_exact`
- `tests/unit/domain/test_money.py::test_rn01_negative_zero_is_normalized_to_zero`
- `tests/unit/domain/test_money.py::test_rn01_rejects_more_than_two_decimal_places_without_rounding`
- `tests/unit/domain/test_money.py::test_rn01_rejects_non_decimal_amount`
- `tests/unit/domain/test_money.py::test_rn01_rejects_non_finite_decimal`
- `tests/unit/domain/test_money.py::test_rn01_rn02_errors_are_domain_errors`
- `tests/unit/domain/test_money.py::test_rn01_rn02_money_is_immutable`
- `tests/unit/domain/test_money.py::test_rn01_rn02_operations_with_non_money_are_not_supported`
- `tests/unit/domain/test_money.py::test_rn01_rn02_property_results_always_have_two_places`
- `tests/unit/domain/test_money.py::test_rn01_rn03_results_do_not_depend_on_global_decimal_context`
- `tests/unit/domain/test_money.py::test_rn01_rn03_round_half_even_rejects_non_decimal`
- `tests/unit/domain/test_money.py::test_rn01_rn42_rejects_amount_not_representable_with_two_places`
- `tests/unit/domain/test_money.py::test_rn01_subtraction_of_very_large_amounts_is_exact`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn01_amount_with_more_than_2_decimal_places_is_rejected_not_rounded`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn01_rn41_valid_amounts_are_read_exactly`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn01_rn02_ledger_entry_round_trip_returns_equal_entry`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn01_rn02_ledger_entry_to_model_copies_every_field`

## RN-02 — Value Object `Money`

**ADRs:** [ADR-0002](adr/0002-decimal-e-arredondamento.md), [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md), [ADR-0020](adr/0020-exportacao-csv-segura.md)

**Arquivos de código:**

- `migrations/versions/0001_financial_tables.py`
- `src/conciliacao/api/mappers.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/entities.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/money.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/db/models.py`

**Testes (36):**

- `tests/integration/test_constraints.py::test_rn02_currency_longer_than_three_letters_is_rejected`
- `tests/integration/test_constraints.py::test_rn02_rn04_rn05_rn17_rn41_check_constraint_accepts_limit_value`
- `tests/integration/test_constraints.py::test_rn02_rn04_rn05_rn17_rn41_check_constraint_rejects_invalid_value`
- `tests/integration/test_migration_schema.py::test_rn02_rn04_rn05_rn17_rn20_rn41_upgrade_head_creates_named_check_constraints`
- `tests/integration/test_round_trip.py::test_rn01_rn02_rn41_ledger_entry_round_trip_is_unchanged`
- `tests/unit/api/test_contracts_route.py::test_rn02_invalid_currency_answers_422_with_a_fixed_text`
- `tests/unit/domain/test_contract.py::test_rn02_rn04_rejects_contract_currency_outside_iso_4217_format`
- `tests/unit/domain/test_entities.py::test_rn01_rn02_ledger_entry_rejects_gross_amount_that_is_not_money`
- `tests/unit/domain/test_entities.py::test_rn01_rn02_settlement_rejects_net_amount_that_is_not_money`
- `tests/unit/domain/test_entities.py::test_rn02_rn05_settlement_accepts_gross_amount_in_net_amount_currency`
- `tests/unit/domain/test_entities.py::test_rn02_rn05_settlement_rejects_gross_amount_in_other_currency`
- `tests/unit/domain/test_money.py::test_rn01_rn02_errors_are_domain_errors`
- `tests/unit/domain/test_money.py::test_rn01_rn02_money_is_immutable`
- `tests/unit/domain/test_money.py::test_rn01_rn02_operations_with_non_money_are_not_supported`
- `tests/unit/domain/test_money.py::test_rn01_rn02_property_results_always_have_two_places`
- `tests/unit/domain/test_money.py::test_rn02_accepts_iso_4217_currency_code`
- `tests/unit/domain/test_money.py::test_rn02_adds_same_currency`
- `tests/unit/domain/test_money.py::test_rn02_equal_amounts_compare_equal_and_hash_equal`
- `tests/unit/domain/test_money.py::test_rn02_money_never_equals_plain_decimal`
- `tests/unit/domain/test_money.py::test_rn02_operations_between_different_currencies_raise`
- `tests/unit/domain/test_money.py::test_rn02_orders_same_currency_amounts`
- `tests/unit/domain/test_money.py::test_rn02_property_add_then_subtract_returns_original`
- `tests/unit/domain/test_money.py::test_rn02_property_addition_is_commutative`
- `tests/unit/domain/test_money.py::test_rn02_rejects_currency_outside_iso_4217_format`
- `tests/unit/domain/test_money.py::test_rn02_rejects_non_str_currency`
- `tests/unit/domain/test_money.py::test_rn02_same_amount_different_currency_is_not_equal`
- `tests/unit/domain/test_money.py::test_rn02_subtraction_can_produce_negative_result`
- `tests/unit/domain/test_money.py::test_rn02_subtracts_same_currency`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn02_currency_applies_to_net_and_gross_settlement_amounts`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn02_currency_outside_the_iso_4217_format_is_rejected`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn01_rn02_ledger_entry_round_trip_returns_equal_entry`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn01_rn02_ledger_entry_to_model_copies_every_field`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn02_contract_from_model_revalidates_currency`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn21_rn41_upgrade_declares_named_constraint`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn41_model_checks_match_the_migration`
- `tests/unit/infrastructure/db/test_models.py::test_rn02_rn04_rn05_rn17_rn20_rn41_check_constraints_are_named`

## RN-03 — Arredondamento bancário em pontos definidos

**ADRs:** [ADR-0002](adr/0002-decimal-e-arredondamento.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md)

**Arquivos de código:**

- `src/conciliacao/api/mappers.py`
- `src/conciliacao/domain/_decimal_context.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/money.py`

**Testes (14):**

- `tests/unit/api/test_contract_mapping.py::test_rn03_rn04_rate_with_more_than_six_places_is_never_rounded_in_the_response`
- `tests/unit/domain/test_contract.py::test_rn03_rn04_fee_is_rounded_half_even_only_once`
- `tests/unit/domain/test_contract.py::test_rn03_rn04_property_fee_is_within_half_cent_of_exact_fee`
- `tests/unit/domain/test_contract.py::test_rn03_rn04_result_does_not_depend_on_global_decimal_context`
- `tests/unit/domain/test_money.py::test_rn01_rn03_results_do_not_depend_on_global_decimal_context`
- `tests/unit/domain/test_money.py::test_rn01_rn03_round_half_even_rejects_non_decimal`
- `tests/unit/domain/test_money.py::test_rn03_property_rounding_is_within_half_cent_and_has_two_places`
- `tests/unit/domain/test_money.py::test_rn03_rn42_round_half_even_rejects_value_not_representable_with_two_places`
- `tests/unit/domain/test_money.py::test_rn03_round_half_even_has_no_tie_bias`
- `tests/unit/domain/test_money.py::test_rn03_round_half_even_keeps_precision_of_very_large_values`
- `tests/unit/domain/test_money.py::test_rn03_round_half_even_negative_zero_result_is_zero`
- `tests/unit/domain/test_money.py::test_rn03_round_half_even_rejects_non_finite`
- `tests/unit/domain/test_money.py::test_rn03_round_half_even_to_two_places`
- `tests/unit/domain/test_money.py::test_rn03_rounded_value_builds_valid_money`

## RN-04 — Valor líquido esperado

**ADRs:** [ADR-0002](adr/0002-decimal-e-arredondamento.md), [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md)

**Arquivos de código:**

- `migrations/versions/0001_financial_tables.py`
- `src/conciliacao/api/mappers.py`
- `src/conciliacao/api/routes/contracts.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/contracts.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/entities.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/input_formats.py`
- `src/conciliacao/domain/money.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/domain/settlement_calendar.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/db/models.py`

**Testes (51):**

- `tests/e2e/test_contracts_api.py::test_rn04_rn05_post_then_get_answer_the_same_json`
- `tests/integration/test_constraints.py::test_rn02_rn04_rn05_rn17_rn41_check_constraint_accepts_limit_value`
- `tests/integration/test_constraints.py::test_rn02_rn04_rn05_rn17_rn41_check_constraint_rejects_invalid_value`
- `tests/integration/test_migration_schema.py::test_rn02_rn04_rn05_rn17_rn20_rn41_upgrade_head_creates_named_check_constraints`
- `tests/integration/test_round_trip.py::test_rn04_rn05_rn06_rn17_contract_round_trip_is_unchanged`
- `tests/unit/api/test_contract_mapping.py::test_rn03_rn04_rate_with_more_than_six_places_is_never_rounded_in_the_response`
- `tests/unit/api/test_contract_mapping.py::test_rn04_fee_rate_in_the_strict_format_is_accepted`
- `tests/unit/api/test_contract_mapping.py::test_rn04_fee_rate_is_always_written_with_six_places`
- `tests/unit/api/test_contract_mapping.py::test_rn04_rn05_response_has_fixed_places_and_explicit_tolerance`
- `tests/unit/api/test_contract_mapping.py::test_rn04_rn05_valid_body_maps_to_the_domain_contract`
- `tests/unit/api/test_contract_mapping.py::test_rn04_rn05_zero_fixed_fee_and_tolerance_are_accepted`
- `tests/unit/api/test_contract_mapping.py::test_rn04_rn41_fee_rate_outside_the_strict_format_is_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn04_round_trip_body_to_response_keeps_the_values`
- `tests/unit/api/test_contracts_route.py::test_rn04_post_and_get_give_the_same_json`
- `tests/unit/api/test_contracts_route.py::test_rn04_rn05_post_contract_answers_201_with_the_stored_contract`
- `tests/unit/api/test_contracts_route.py::test_rn04_zero_fixed_fee_and_zero_rate_are_accepted`
- `tests/unit/domain/test_contract.py::test_rn01_rn04_rejects_non_decimal_fee_rate`
- `tests/unit/domain/test_contract.py::test_rn02_rn04_rejects_contract_currency_outside_iso_4217_format`
- `tests/unit/domain/test_contract.py::test_rn03_rn04_fee_is_rounded_half_even_only_once`
- `tests/unit/domain/test_contract.py::test_rn03_rn04_property_fee_is_within_half_cent_of_exact_fee`
- `tests/unit/domain/test_contract.py::test_rn03_rn04_result_does_not_depend_on_global_decimal_context`
- `tests/unit/domain/test_contract.py::test_rn04_accepts_fee_rate_with_up_to_six_places_between_zero_and_one`
- `tests/unit/domain/test_contract.py::test_rn04_accepts_zero_fixed_fee`
- `tests/unit/domain/test_contract.py::test_rn04_gross_in_other_currency_raises`
- `tests/unit/domain/test_contract.py::test_rn04_net_amount_is_in_contract_currency`
- `tests/unit/domain/test_contract.py::test_rn04_net_amount_subtracts_rounded_fee_and_fixed_fee`
- `tests/unit/domain/test_contract.py::test_rn04_non_positive_net_amount_raises`
- `tests/unit/domain/test_contract.py::test_rn04_rejects_fee_rate_outside_zero_inclusive_one_exclusive`
- `tests/unit/domain/test_contract.py::test_rn04_rejects_fee_rate_with_more_than_six_places`
- `tests/unit/domain/test_contract.py::test_rn04_rejects_fixed_fee_in_other_currency`
- `tests/unit/domain/test_contract.py::test_rn04_rejects_fixed_fee_that_is_not_money`
- `tests/unit/domain/test_contract.py::test_rn04_rejects_negative_fixed_fee`
- `tests/unit/domain/test_contract.py::test_rn04_rejects_non_finite_fee_rate`
- `tests/unit/domain/test_contract.py::test_rn04_smallest_positive_net_amount_is_accepted`
- `tests/unit/domain/test_contract.py::test_rn04_very_large_gross_amount_is_computed_without_precision_loss`
- `tests/unit/domain/test_contract.py::test_rn04_zero_fee_rate_subtracts_only_fixed_fee`
- `tests/unit/domain/test_contract.py::test_rn04_zero_fixed_fee_subtracts_only_fee`
- `tests/unit/domain/test_input_formats.py::test_rn04_fee_rate_accepts_digits_with_up_to_six_places`
- `tests/unit/domain/test_input_formats.py::test_rn04_fee_rate_of_one_or_more_is_rejected`
- `tests/unit/domain/test_input_formats.py::test_rn04_fee_rate_with_seven_places_is_rejected_not_rounded`
- `tests/unit/domain/test_input_formats.py::test_rn04_rn05_amount_accepts_zero_when_allowed`
- `tests/unit/domain/test_reconciliation.py::test_rn04_rn06_pair_uses_contract_active_on_transaction_date`
- `tests/unit/domain/test_reconciliation.py::test_rn04_rn13_ledger_only_uses_contract_active_on_transaction_date`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn04_pair_with_non_positive_expected_net_is_pendente`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn04_contract_from_model_revalidates_fee_rate`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn04_rn05_contract_from_model_accepts_numeric_scale_padded_by_database`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn04_rn05_rn06_contract_round_trip_returns_equal_contract`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn04_rn05_rn06_rn17_contract_to_model_copies_every_term`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn21_rn41_upgrade_declares_named_constraint`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn41_model_checks_match_the_migration`
- `tests/unit/infrastructure/db/test_models.py::test_rn02_rn04_rn05_rn17_rn20_rn41_check_constraints_are_named`

## RN-05 — Comparação de valores

**ADRs:** [ADR-0002](adr/0002-decimal-e-arredondamento.md), [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md)

**Arquivos de código:**

- `migrations/versions/0001_financial_tables.py`
- `src/conciliacao/api/mappers.py`
- `src/conciliacao/api/routes/contracts.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/contracts.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/entities.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/input_formats.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/db/models.py`

**Testes (47):**

- `tests/e2e/test_contracts_api.py::test_rn04_rn05_post_then_get_answer_the_same_json`
- `tests/integration/test_constraints.py::test_rn02_rn04_rn05_rn17_rn41_check_constraint_accepts_limit_value`
- `tests/integration/test_constraints.py::test_rn02_rn04_rn05_rn17_rn41_check_constraint_rejects_invalid_value`
- `tests/integration/test_migration_schema.py::test_rn02_rn04_rn05_rn17_rn20_rn41_upgrade_head_creates_named_check_constraints`
- `tests/integration/test_round_trip.py::test_rn04_rn05_rn06_rn17_contract_round_trip_is_unchanged`
- `tests/integration/test_round_trip.py::test_rn05_settlement_round_trip_is_unchanged`
- `tests/unit/api/test_contract_mapping.py::test_rn04_rn05_response_has_fixed_places_and_explicit_tolerance`
- `tests/unit/api/test_contract_mapping.py::test_rn04_rn05_valid_body_maps_to_the_domain_contract`
- `tests/unit/api/test_contract_mapping.py::test_rn04_rn05_zero_fixed_fee_and_tolerance_are_accepted`
- `tests/unit/api/test_contract_mapping.py::test_rn05_explicit_null_amount_tolerance_is_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn05_omitted_amount_tolerance_defaults_to_zero_in_the_contract_currency`
- `tests/unit/api/test_contracts_route.py::test_rn04_rn05_post_contract_answers_201_with_the_stored_contract`
- `tests/unit/api/test_contracts_route.py::test_rn05_explicit_null_amount_tolerance_is_still_rejected_through_the_api`
- `tests/unit/api/test_contracts_route.py::test_rn05_explicit_tolerance_and_valid_until_are_answered`
- `tests/unit/api/test_contracts_route.py::test_rn05_openapi_documents_amount_tolerance_as_an_optional_string_never_null`
- `tests/unit/domain/test_contract.py::test_rn05_comparison_between_different_currencies_raises`
- `tests/unit/domain/test_contract.py::test_rn05_default_amount_tolerance_is_zero_in_contract_currency`
- `tests/unit/domain/test_contract.py::test_rn05_default_tolerance_contract_equals_explicit_zero_tolerance_contract`
- `tests/unit/domain/test_contract.py::test_rn05_exact_comparison_by_default_matches_equal_amounts`
- `tests/unit/domain/test_contract.py::test_rn05_exact_comparison_by_default_rejects_one_cent_difference`
- `tests/unit/domain/test_contract.py::test_rn05_property_comparison_is_symmetric_and_follows_absolute_difference`
- `tests/unit/domain/test_contract.py::test_rn05_rejects_amount_tolerance_in_other_currency`
- `tests/unit/domain/test_contract.py::test_rn05_rejects_amount_tolerance_that_is_not_money`
- `tests/unit/domain/test_contract.py::test_rn05_rejects_explicit_zero_tolerance_in_xxx_currency`
- `tests/unit/domain/test_contract.py::test_rn05_rejects_negative_amount_tolerance`
- `tests/unit/domain/test_contract.py::test_rn05_same_currency_amounts_in_currency_other_than_contract_raise`
- `tests/unit/domain/test_contract.py::test_rn05_tolerance_includes_limit_and_excludes_one_cent_beyond`
- `tests/unit/domain/test_entities.py::test_rn02_rn05_settlement_accepts_gross_amount_in_net_amount_currency`
- `tests/unit/domain/test_entities.py::test_rn02_rn05_settlement_rejects_gross_amount_in_other_currency`
- `tests/unit/domain/test_entities.py::test_rn05_settlement_keeps_informative_gross_amount`
- `tests/unit/domain/test_entities.py::test_rn05_settlement_rejects_gross_amount_that_is_neither_money_nor_none`
- `tests/unit/domain/test_input_formats.py::test_rn04_rn05_amount_accepts_zero_when_allowed`
- `tests/unit/domain/test_reconciliation.py::test_rn05_rn12_pair_amount_comparison_is_exact_by_default`
- `tests/unit/domain/test_reconciliation.py::test_rn05_rn12_pair_amount_tolerance_is_inclusive`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn04_rn05_contract_from_model_accepts_numeric_scale_padded_by_database`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn04_rn05_rn06_contract_round_trip_returns_equal_contract`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn04_rn05_rn06_rn17_contract_to_model_copies_every_term`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn05_contract_default_tolerance_is_stored_as_zero_in_contract_currency`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn05_contract_from_model_revalidates_amount_tolerance`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn05_settlement_from_model_with_null_gross_has_no_gross_amount`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn05_settlement_round_trip_returns_equal_settlement`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn05_settlement_to_model_copies_every_field_with_gross_amount`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn05_settlement_without_gross_amount_is_stored_as_null`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn21_rn41_upgrade_declares_named_constraint`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn41_model_checks_match_the_migration`
- `tests/unit/infrastructure/db/test_models.py::test_rn02_rn04_rn05_rn17_rn20_rn41_check_constraints_are_named`
- `tests/unit/infrastructure/db/test_models.py::test_rn05_rn06_only_optional_domain_fields_are_nullable`

## RN-06 — Contrato vigente

**ADRs:** [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md), [ADR-0013](adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md)

**Arquivos de código:**

- `migrations/versions/0001_financial_tables.py`
- `src/conciliacao/api/routes/contracts.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/contracts.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/domain/settlement_calendar.py`

**Testes (33):**

- `tests/e2e/test_contracts_api.py::test_rn06_duplicated_contract_is_accepted_and_listed_in_insertion_order`
- `tests/integration/test_constraints.py::test_rn06_contract_validity_bounds_are_not_checked_by_the_database`
- `tests/integration/test_round_trip.py::test_rn04_rn05_rn06_rn17_contract_round_trip_is_unchanged`
- `tests/unit/api/test_contract_mapping.py::test_rn06_null_valid_until_means_indefinitely_valid`
- `tests/unit/api/test_contract_mapping.py::test_rn06_response_writes_valid_until_as_an_iso_date`
- `tests/unit/api/test_contract_mapping.py::test_rn06_valid_until_before_valid_from_is_not_checked`
- `tests/unit/api/test_contracts_route.py::test_rn06_contract_stored_directly_is_listed`
- `tests/unit/api/test_contracts_route.py::test_rn06_duplicated_contract_is_accepted`
- `tests/unit/application/test_contracts.py::test_rn06_contract_is_not_stored_when_the_commit_fails`
- `tests/unit/application/test_contracts.py::test_rn06_duplicated_and_overlapping_contracts_are_all_stored`
- `tests/unit/application/test_contracts.py::test_rn06_register_contract_stores_and_commits_it`
- `tests/unit/application/test_run_reconciliation.py::test_rn06_rn23_pendente_without_contract_transitions_once_the_contract_exists`
- `tests/unit/domain/test_contract.py::test_rn06_accepts_any_iterable_of_contracts`
- `tests/unit/domain/test_contract.py::test_rn06_contract_without_end_date_is_active_indefinitely`
- `tests/unit/domain/test_contract.py::test_rn06_contracts_sharing_a_boundary_day_are_ambiguous_on_that_day`
- `tests/unit/domain/test_contract.py::test_rn06_date_outside_every_validity_period_raises_contract_not_found`
- `tests/unit/domain/test_contract.py::test_rn06_ignores_contracts_of_other_sources`
- `tests/unit/domain/test_contract.py::test_rn06_no_contracts_raises_contract_not_found`
- `tests/unit/domain/test_contract.py::test_rn06_only_other_source_contract_raises_contract_not_found`
- `tests/unit/domain/test_contract.py::test_rn06_overlap_outside_transaction_date_is_not_ambiguous`
- `tests/unit/domain/test_contract.py::test_rn06_overlapping_contract_of_other_source_is_not_ambiguous`
- `tests/unit/domain/test_contract.py::test_rn06_overlapping_contracts_raise_ambiguous_contract`
- `tests/unit/domain/test_contract.py::test_rn06_selects_correct_contract_among_consecutive_periods`
- `tests/unit/domain/test_contract.py::test_rn06_selects_the_single_active_contract_of_the_source`
- `tests/unit/domain/test_contract.py::test_rn06_validity_period_is_inclusive_on_both_ends`
- `tests/unit/domain/test_reconciliation.py::test_rn04_rn06_pair_uses_contract_active_on_transaction_date`
- `tests/unit/domain/test_reconciliation.py::test_rn06_pair_without_single_active_contract_is_pendente`
- `tests/unit/domain/test_reconciliation.py::test_rn06_rn13_ledger_only_without_single_active_contract_is_pendente`
- `tests/unit/domain/test_reconciliation.py::test_rn06_rn13_settlement_only_without_single_active_contract_is_pendente`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn04_rn05_rn06_contract_round_trip_returns_equal_contract`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn04_rn05_rn06_rn17_contract_to_model_copies_every_term`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn06_contract_without_valid_until_is_stored_as_null`
- `tests/unit/infrastructure/db/test_models.py::test_rn05_rn06_only_optional_domain_fields_are_nullable`

## RN-10 — Chave de correspondência

**ADRs:** nenhum

**Arquivos de código:**

- `src/conciliacao/domain/entities.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/matching.py`
- `src/conciliacao/domain/reconciliation.py`

**Testes (18):**

- `tests/unit/domain/test_entities.py::test_rn10_ledger_entry_keeps_its_fields`
- `tests/unit/domain/test_entities.py::test_rn10_settlement_keeps_its_fields_and_has_no_gross_amount_by_default`
- `tests/unit/domain/test_matching.py::test_rn10_accepts_one_shot_iterables_and_returns_tuples`
- `tests/unit/domain/test_matching.py::test_rn10_empty_inputs_produce_no_groups`
- `tests/unit/domain/test_matching.py::test_rn10_entry_and_settlement_with_same_key_form_a_pair`
- `tests/unit/domain/test_matching.py::test_rn10_entry_without_settlement_is_ledger_only`
- `tests/unit/domain/test_matching.py::test_rn10_every_record_lands_in_exactly_one_group_with_its_key`
- `tests/unit/domain/test_matching.py::test_rn10_matching_ignores_dates_and_amounts`
- `tests/unit/domain/test_matching.py::test_rn10_no_fuzzy_matching_on_transaction_id`
- `tests/unit/domain/test_matching.py::test_rn10_rn16_settlements_inside_a_group_are_ordered_by_settlement_id`
- `tests/unit/domain/test_matching.py::test_rn10_same_ids_in_different_sources_are_not_multiple_settlements`
- `tests/unit/domain/test_matching.py::test_rn10_same_transaction_id_in_different_sources_does_not_match`
- `tests/unit/domain/test_matching.py::test_rn10_settlement_without_entry_is_settlement_only`
- `tests/unit/domain/test_matching.py::test_rn10_several_settlement_ids_with_entry_are_multiple_settlements`
- `tests/unit/domain/test_matching.py::test_rn10_several_settlement_ids_without_entry_are_multiple_settlements`
- `tests/unit/domain/test_matching.py::test_rn10_two_identical_ledger_entries_also_raise`
- `tests/unit/domain/test_matching.py::test_rn10_two_ledger_entries_with_the_same_key_raise`
- `tests/unit/domain/test_stored_result.py::test_rn10_rn41_key_parts_must_not_be_blank`

## RN-11 — `CONCILIADO`

**ADRs:** [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md)

**Arquivos de código:**

- `src/conciliacao/api/routes/manual_actions.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/manual_actions.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/matching.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/domain/settlement_calendar.py`
- `src/conciliacao/domain/transitions.py`

**Testes (13):**

- `tests/unit/api/test_manual_action_routes.py::test_rn11_rn14_resolution_to_conciliado_without_discrepancies_field`
- `tests/unit/application/test_manual_actions.py::test_rn11_rn12_rn14_resolution_with_discrepancies_that_do_not_fit_is_rejected`
- `tests/unit/application/test_run_reconciliation.py::test_rn11_rn31_first_finalized_result_is_stored_with_an_automatic_transition`
- `tests/unit/domain/test_reconciliation.py::test_rn11_result_carries_key_status_discrepancies_and_group_records`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn04_pair_with_non_positive_expected_net_is_pendente`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn12_moeda_skips_net_computation_so_non_positive_net_is_not_pendente`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn12_rn15_property_pair_discrepancies_follow_each_condition`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn15_pair_with_non_positive_net_and_date_outside_window_is_divergente_prazo`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn15_status_values_are_in_portuguese`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn17_pair_date_window_is_inclusive_at_both_ends`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn17_pair_with_zero_date_tolerance_accepts_only_the_expected_date`
- `tests/unit/domain/test_transitions.py::test_rn11_rn13_conciliado_and_pendente_do_not_accept_discrepancies`
- `tests/unit/domain/test_transitions.py::test_rn11_rn13_corrected_conciliado_or_pendente_has_no_discrepancies`

## RN-12 — `DIVERGENTE`

**ADRs:** [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md)

**Arquivos de código:**

- `migrations/versions/0005_results_and_audit_trail.py`
- `src/conciliacao/api/routes/manual_actions.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/manual_actions.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/matching.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/domain/stored_result.py`
- `src/conciliacao/domain/transitions.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/db/models.py`

**Testes (26):**

- `tests/integration/test_audit_schema.py::test_rn12_result_check_accepts_discrepancies_in_the_fixed_order`
- `tests/integration/test_audit_schema.py::test_rn12_rn30_rn41_result_check_rejects_invalid_value`
- `tests/unit/api/test_manual_action_routes.py::test_rn12_rn14_resolution_to_divergente_answers_the_discrepancies_in_the_fixed_order`
- `tests/unit/application/test_manual_actions.py::test_rn11_rn12_rn14_resolution_with_discrepancies_that_do_not_fit_is_rejected`
- `tests/unit/application/test_manual_actions.py::test_rn12_rn14_resolution_to_divergente_stores_the_discrepancies_in_the_fixed_order`
- `tests/unit/application/test_manual_actions.py::test_rn12_rn30_resolution_with_non_iterable_discrepancies_is_rejected_before_any_lock`
- `tests/unit/application/test_run_reconciliation.py::test_rn12_rn14_rn31_first_finalized_result_keeps_its_discrepancies_and_gets_an_event`
- `tests/unit/domain/test_reconciliation.py::test_rn05_rn12_pair_amount_comparison_is_exact_by_default`
- `tests/unit/domain/test_reconciliation.py::test_rn05_rn12_pair_amount_tolerance_is_inclusive`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn12_moeda_skips_net_computation_so_non_positive_net_is_not_pendente`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn12_rn15_property_pair_discrepancies_follow_each_condition`
- `tests/unit/domain/test_reconciliation.py::test_rn12_discrepancy_type_values_are_in_portuguese`
- `tests/unit/domain/test_reconciliation.py::test_rn12_pair_records_moeda_and_prazo_together`
- `tests/unit/domain/test_reconciliation.py::test_rn12_pair_records_valor_and_prazo_together`
- `tests/unit/domain/test_reconciliation.py::test_rn12_pair_with_both_sides_in_another_currency_than_contract_is_moeda`
- `tests/unit/domain/test_reconciliation.py::test_rn12_pair_with_only_ledger_gross_currency_different_from_contract_is_moeda`
- `tests/unit/domain/test_reconciliation.py::test_rn12_pair_with_settlement_currency_different_from_contract_is_moeda_only`
- `tests/unit/domain/test_reconciliation.py::test_rn12_rn15_property_status_is_consistent_with_discrepancies`
- `tests/unit/domain/test_stored_result.py::test_rn12_discrepancies_in_the_fixed_order_are_accepted`
- `tests/unit/domain/test_stored_result.py::test_rn12_rn16_discrepancies_out_of_the_fixed_order_or_type_are_rejected`
- `tests/unit/domain/test_transitions.py::test_rn12_discrepancies_are_stored_in_the_fixed_order`
- `tests/unit/domain/test_transitions.py::test_rn12_divergente_requires_at_least_one_discrepancy`
- `tests/unit/domain/test_transitions.py::test_rn12_pair_and_orphan_types_may_be_combined_in_a_manual_resolution`
- `tests/unit/domain/test_transitions.py::test_rn12_repeated_discrepancy_is_rejected`
- `tests/unit/domain/test_transitions.py::test_rn12_valor_together_with_moeda_is_rejected_when_resolving_to_divergente`
- `tests/unit/infrastructure/db/test_audit_mappers.py::test_rn12_rn30_stored_result_round_trip_keeps_every_field`

## RN-13 — `PENDENTE`

**ADRs:** [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md)

**Arquivos de código:**

- `src/conciliacao/api/routes/manual_actions.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/manual_actions.py`
- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/matching.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/domain/settlement_calendar.py`
- `src/conciliacao/domain/stored_result.py`
- `src/conciliacao/domain/transitions.py`

**Testes (29):**

- `tests/integration/test_run_reconciliation.py::test_rn23_rn13_pendente_transitions_on_postgresql_when_the_window_expires`
- `tests/unit/api/test_reconciliation_routes.py::test_rn13_rn17_stored_entry_whose_expected_date_is_out_of_range_is_pendente_alone`
- `tests/unit/application/test_run_reconciliation.py::test_rn13_first_pendente_result_is_stored_without_event`
- `tests/unit/application/test_run_reconciliation.py::test_rn13_rn17_key_with_expected_date_out_of_range_is_stored_as_pendente_alone`
- `tests/unit/application/test_run_reconciliation.py::test_rn13_rn30_finalized_result_is_kept_when_an_earlier_date_makes_the_engine_pendente`
- `tests/unit/application/test_run_reconciliation.py::test_rn23_rn13_pendente_transitions_when_its_window_expires`
- `tests/unit/domain/test_reconciliation.py::test_rn04_rn13_ledger_only_uses_contract_active_on_transaction_date`
- `tests/unit/domain/test_reconciliation.py::test_rn06_rn13_ledger_only_without_single_active_contract_is_pendente`
- `tests/unit/domain/test_reconciliation.py::test_rn06_rn13_settlement_only_without_single_active_contract_is_pendente`
- `tests/unit/domain/test_reconciliation.py::test_rn13_ledger_only_ignores_currency_and_amount`
- `tests/unit/domain/test_reconciliation.py::test_rn13_ledger_only_waits_until_expected_date_plus_tolerance`
- `tests/unit/domain/test_reconciliation.py::test_rn13_ledger_only_with_zero_tolerance_waits_until_expected_date`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn14_duplicate_group_stays_duplicado_with_an_out_of_range_entry`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn15_pair_with_expected_date_out_of_range_records_no_discrepancy_at_all`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn16_out_of_range_key_does_not_stop_the_other_keys`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_expected_date_exactly_on_date_max_is_still_computed`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_huge_term_makes_the_key_pendente_without_discrepancies`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_ledger_only_window_uses_calendar_port`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_ledger_orphan_with_expected_date_out_of_range_is_pendente`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_out_of_range_from_any_calendar_is_isolated_per_key`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_property_engine_never_raises_date_out_of_range`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_settlement_only_window_uses_calendar_port`
- `tests/unit/domain/test_reconciliation.py::test_rn13_settlement_only_ignores_contract_starting_after_settlement_date`
- `tests/unit/domain/test_reconciliation.py::test_rn13_settlement_only_ignores_currency`
- `tests/unit/domain/test_reconciliation.py::test_rn13_settlement_only_takes_tolerance_from_contract_active_on_settlement_date`
- `tests/unit/domain/test_reconciliation.py::test_rn13_settlement_only_waits_until_settlement_date_plus_tolerance`
- `tests/unit/domain/test_reconciliation.py::test_rn13_settlement_only_with_zero_tolerance_waits_until_settlement_date`
- `tests/unit/domain/test_transitions.py::test_rn11_rn13_conciliado_and_pendente_do_not_accept_discrepancies`
- `tests/unit/domain/test_transitions.py::test_rn11_rn13_corrected_conciliado_or_pendente_has_no_discrepancies`

## RN-14 — `DUPLICADO` (política conservadora)

**ADRs:** [ADR-0005](adr/0005-idempotencia-por-hash-de-lote.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md)

**Arquivos de código:**

- `src/conciliacao/api/routes/manual_actions.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/manual_actions.py`
- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/domain/entities.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/matching.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/domain/transitions.py`

**Testes (14):**

- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn14_rn21_settlements_with_another_key_are_both_stored`
- `tests/integration/test_constraints.py::test_rn14_rn21_settlements_sharing_transaction_id_with_distinct_ids_are_stored`
- `tests/unit/api/test_manual_action_routes.py::test_rn11_rn14_resolution_to_conciliado_without_discrepancies_field`
- `tests/unit/api/test_manual_action_routes.py::test_rn12_rn14_resolution_to_divergente_answers_the_discrepancies_in_the_fixed_order`
- `tests/unit/application/test_manual_actions.py::test_rn11_rn12_rn14_resolution_with_discrepancies_that_do_not_fit_is_rejected`
- `tests/unit/application/test_manual_actions.py::test_rn12_rn14_resolution_to_divergente_stores_the_discrepancies_in_the_fixed_order`
- `tests/unit/application/test_manual_actions.py::test_rn14_rn30_rn31_resolution_turns_duplicado_into_conciliado`
- `tests/unit/application/test_run_reconciliation.py::test_rn12_rn14_rn31_first_finalized_result_keeps_its_discrepancies_and_gets_an_event`
- `tests/unit/application/test_run_reconciliation.py::test_rn14_rn23_rn30_pendente_transitions_to_duplicado_when_two_settlements_arrive`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn14_duplicate_group_stays_duplicado_with_an_out_of_range_entry`
- `tests/unit/domain/test_reconciliation.py::test_rn14_duplicado_evaluates_neither_contract_nor_amount_nor_dates`
- `tests/unit/domain/test_reconciliation.py::test_rn14_three_settlements_with_entry_mark_whole_group_as_duplicado`
- `tests/unit/domain/test_reconciliation.py::test_rn14_two_settlements_without_entry_are_duplicado_with_duplicidade_only`
- `tests/unit/domain/test_transitions.py::test_rn14_duplicidade_is_not_accepted_when_resolving_to_divergente`

## RN-15 — Precedência de status

**ADRs:** [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)

**Arquivos de código:**

- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/domain/matching.py`
- `src/conciliacao/domain/reconciliation.py`

**Testes (5):**

- `tests/unit/domain/test_reconciliation.py::test_rn11_rn12_rn15_property_pair_discrepancies_follow_each_condition`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn15_pair_with_non_positive_net_and_date_outside_window_is_divergente_prazo`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn15_status_values_are_in_portuguese`
- `tests/unit/domain/test_reconciliation.py::test_rn12_rn15_property_status_is_consistent_with_discrepancies`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn15_pair_with_expected_date_out_of_range_records_no_discrepancy_at_all`

## RN-16 — Determinismo

**ADRs:** [ADR-0001](adr/0001-arquitetura-hexagonal.md), [ADR-0007](adr/0007-portas-do-motor-puro-no-dominio.md), [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md), [ADR-0009](adr/0009-repositorios-idempotentes-e-unit-of-work.md), [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md), [ADR-0020](adr/0020-exportacao-csv-segura.md)

**Arquivos de código:**

- `src/conciliacao/api/app.py`
- `src/conciliacao/api/dependencies.py`
- `src/conciliacao/api/routes/contracts.py`
- `src/conciliacao/api/routes/exports.py`
- `src/conciliacao/api/routes/reconciliations.py`
- `src/conciliacao/application/contracts.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/matching.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/infrastructure/db/__init__.py`
- `src/conciliacao/infrastructure/db/repositories.py`
- `src/conciliacao/infrastructure/system.py`

**Testes (28):**

- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn16_list_all_returns_records_in_insertion_order`
- `tests/unit/api/test_contracts_route.py::test_rn16_get_contracts_lists_every_contract_in_insertion_order`
- `tests/unit/api/test_contracts_route.py::test_rn16_get_contracts_of_an_empty_repository_is_an_empty_list`
- `tests/unit/api/test_export_routes.py::test_rn16_rn30_rn43_results_export_has_the_current_result_of_each_key_in_key_order`
- `tests/unit/api/test_reconciliation_routes.py::test_rn16_keys_are_answered_in_key_order_not_insertion_order`
- `tests/unit/api/test_reconciliation_routes.py::test_rn16_rn23_run_answers_200_with_the_outcome_of_every_key_in_key_order`
- `tests/unit/api/test_reconciliation_routes.py::test_rn16_rn30_get_results_lists_only_the_current_result_of_each_key`
- `tests/unit/api/test_reconciliation_routes.py::test_rn16_run_without_any_record_answers_an_empty_list`
- `tests/unit/api/test_reconciliation_routes.py::test_rn16_run_without_overrides_uses_the_wired_clock_and_ids`
- `tests/unit/api/test_reconciliation_routes.py::test_rn16_the_app_wires_the_system_clock_and_uuid4_generator`
- `tests/unit/application/test_contracts.py::test_rn16_list_contracts_of_an_empty_repository_is_empty`
- `tests/unit/application/test_contracts.py::test_rn16_list_contracts_returns_every_contract_in_insertion_order`
- `tests/unit/application/test_list_reconciliation_results.py::test_rn16_results_are_listed_in_key_order_whatever_the_insertion_order`
- `tests/unit/application/test_ports.py::test_rn16_time_and_identifiers_come_from_injected_ports`
- `tests/unit/application/test_run_reconciliation.py::test_rn16_clock_advances_only_per_event`
- `tests/unit/application/test_run_reconciliation.py::test_rn16_rn23_empty_data_stores_nothing_and_returns_no_key`
- `tests/unit/application/test_run_reconciliation.py::test_rn16_rn31_keys_are_processed_and_returned_in_key_order`
- `tests/unit/domain/test_matching.py::test_rn10_rn16_settlements_inside_a_group_are_ordered_by_settlement_id`
- `tests/unit/domain/test_matching.py::test_rn16_groups_are_ordered_by_source_then_transaction_id`
- `tests/unit/domain/test_matching.py::test_rn16_keys_are_ordered_by_plain_string_comparison`
- `tests/unit/domain/test_matching.py::test_rn16_shuffled_inputs_produce_the_same_groups`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn16_out_of_range_key_does_not_stop_the_other_keys`
- `tests/unit/domain/test_reconciliation.py::test_rn16_accepts_one_shot_iterables`
- `tests/unit/domain/test_reconciliation.py::test_rn16_empty_inputs_give_no_results`
- `tests/unit/domain/test_reconciliation.py::test_rn16_property_input_order_never_changes_the_result`
- `tests/unit/domain/test_reconciliation.py::test_rn16_results_are_ordered_by_key_regardless_of_input_order`
- `tests/unit/domain/test_reconciliation.py::test_rn16_shuffled_inputs_and_contracts_give_the_same_result`
- `tests/unit/domain/test_stored_result.py::test_rn12_rn16_discrepancies_out_of_the_fixed_order_or_type_are_rejected`

## RN-17 — Prazos em dias corridos, com calendário abstraído

**ADRs:** [ADR-0001](adr/0001-arquitetura-hexagonal.md), [ADR-0007](adr/0007-portas-do-motor-puro-no-dominio.md), [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)

**Arquivos de código:**

- `migrations/versions/0001_financial_tables.py`
- `src/conciliacao/api/mappers.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/contracts.py`
- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/domain/settlement_calendar.py`
- `src/conciliacao/infrastructure/db/models.py`

**Testes (46):**

- `tests/e2e/test_contracts_api.py::test_rn17_rn41_day_count_above_the_business_ceiling_answers_422_never_500`
- `tests/e2e/test_contracts_api.py::test_rn17_rn41_day_counts_at_the_business_ceiling_are_stored_and_read_back`
- `tests/integration/test_constraints.py::test_rn02_rn04_rn05_rn17_rn41_check_constraint_accepts_limit_value`
- `tests/integration/test_constraints.py::test_rn02_rn04_rn05_rn17_rn41_check_constraint_rejects_invalid_value`
- `tests/integration/test_migration_schema.py::test_rn02_rn04_rn05_rn17_rn20_rn41_upgrade_head_creates_named_check_constraints`
- `tests/integration/test_round_trip.py::test_rn04_rn05_rn06_rn17_contract_round_trip_is_unchanged`
- `tests/unit/api/test_contract_mapping.py::test_rn17_negative_day_counts_are_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn17_rn41_day_counts_above_the_business_ceiling_are_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn17_rn41_day_counts_from_zero_to_the_business_ceiling_are_accepted`
- `tests/unit/api/test_contract_mapping.py::test_rn17_rn41_day_counts_reject_bool_float_and_text`
- `tests/unit/api/test_contracts_route.py::test_rn17_rn41_day_count_above_the_business_ceiling_answers_422_without_echo`
- `tests/unit/api/test_contracts_route.py::test_rn17_rn41_day_count_at_the_bounds_of_the_business_range_is_accepted`
- `tests/unit/api/test_reconciliation_routes.py::test_rn13_rn17_stored_entry_whose_expected_date_is_out_of_range_is_pendente_alone`
- `tests/unit/application/test_run_reconciliation.py::test_rn13_rn17_key_with_expected_date_out_of_range_is_stored_as_pendente_alone`
- `tests/unit/domain/test_contract.py::test_rn17_contract_accepts_non_negative_date_tolerance_days`
- `tests/unit/domain/test_contract.py::test_rn17_contract_accepts_non_negative_settlement_days`
- `tests/unit/domain/test_contract.py::test_rn17_contract_rejects_day_counts_that_are_not_int`
- `tests/unit/domain/test_contract.py::test_rn17_contract_rejects_negative_day_counts`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn17_pair_date_window_is_inclusive_at_both_ends`
- `tests/unit/domain/test_reconciliation.py::test_rn11_rn17_pair_with_zero_date_tolerance_accepts_only_the_expected_date`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_expected_date_exactly_on_date_max_is_still_computed`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_huge_term_makes_the_key_pendente_without_discrepancies`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_ledger_only_window_uses_calendar_port`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_ledger_orphan_with_expected_date_out_of_range_is_pendente`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_out_of_range_from_any_calendar_is_isolated_per_key`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_property_engine_never_raises_date_out_of_range`
- `tests/unit/domain/test_reconciliation.py::test_rn13_rn17_settlement_only_window_uses_calendar_port`
- `tests/unit/domain/test_reconciliation.py::test_rn17_pair_dates_are_computed_through_the_calendar_port`
- `tests/unit/domain/test_reconciliation.py::test_rn17_pair_outside_window_according_to_calendar_port_is_prazo`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_add_days_counts_calendar_days`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_add_days_inverts_days_between`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_add_days_reaching_date_max_exactly_is_valid`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_calendar_days_calendar_satisfies_settlement_calendar_port`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_days_between_inverts_add_days`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_days_between_is_antisymmetric`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_days_between_is_end_minus_start_in_calendar_days`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_expected_date_ignores_date_tolerance_days`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_expected_date_is_computed_through_the_calendar_port`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_expected_date_is_transaction_date_plus_settlement_days`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_rn42_add_days_out_of_date_range_raises_domain_error`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_rn42_add_days_out_of_range_chains_the_original_overflow`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_rn42_expected_date_with_absurd_settlement_days_raises_domain_error`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn04_rn05_rn06_rn17_contract_to_model_copies_every_term`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn21_rn41_upgrade_declares_named_constraint`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn41_model_checks_match_the_migration`
- `tests/unit/infrastructure/db/test_models.py::test_rn02_rn04_rn05_rn17_rn20_rn41_check_constraints_are_named`

## RN-20 — Lote idempotente

**ADRs:** [ADR-0005](adr/0005-idempotencia-por-hash-de-lote.md), [ADR-0009](adr/0009-repositorios-idempotentes-e-unit-of-work.md), [ADR-0010](adr/0010-serializacao-canonica-do-hash-de-lote.md), [ADR-0011](adr/0011-tokenizador-rfc-4180-proprio-para-lotes-csv.md), [ADR-0012](adr/0012-borda-http-corpo-em-streaming-problem-details-e-correlation-id.md), [ADR-0013](adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md)

**Arquivos de código:**

- `migrations/versions/0002_batches.py`
- `migrations/versions/0003_identifier_max_length.py`
- `src/conciliacao/api/routes/batches.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/import_batch.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/domain/_validation.py`
- `src/conciliacao/domain/batch.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/input_formats.py`
- `src/conciliacao/domain/matching.py`
- `src/conciliacao/infrastructure/csv/__init__.py`
- `src/conciliacao/infrastructure/csv/batch_reader.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/db/models.py`
- `src/conciliacao/infrastructure/db/repositories.py`

**Testes (129):**

- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn20_batch_added_without_commit_is_discarded`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn20_batch_is_visible_inside_the_same_unit_of_work`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn20_batch_with_hash_added_in_the_same_transaction_is_not_stored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn20_batch_with_hash_already_committed_is_not_stored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn20_batches_with_other_hashes_are_all_stored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn20_exception_discards_the_batch_and_propagates`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn20_find_by_unknown_hash_returns_none`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn20_new_batch_is_stored_and_found_by_hash`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn20_stored_batch_is_never_overwritten_by_one_with_the_same_hash`
- `tests/e2e/test_batches_api.py::test_rn20_post_batches_stores_the_batch_and_its_records`
- `tests/e2e/test_batches_api.py::test_rn20_reimport_with_crlf_answers_200_and_writes_nothing`
- `tests/integration/test_batches_schema.py::test_rn20_batch_is_unique_by_content_hash`
- `tests/integration/test_batches_schema.py::test_rn20_batch_round_trip_is_unchanged`
- `tests/integration/test_batches_schema.py::test_rn20_check_constraint_accepts_every_batch_type`
- `tests/integration/test_batches_schema.py::test_rn20_check_constraint_rejects_invalid_value`
- `tests/integration/test_csv_import.py::test_rn20_ledger_csv_is_read_and_stored_in_key_order`
- `tests/integration/test_csv_import.py::test_rn20_reimporting_the_same_file_creates_nothing`
- `tests/integration/test_csv_import.py::test_rn20_settlement_csv_with_bom_and_multiline_id_is_read_and_stored`
- `tests/integration/test_import_batch.py::test_rn20_concurrent_batches_with_overlapping_keys_in_opposite_order_do_not_deadlock`
- `tests/integration/test_import_batch.py::test_rn20_concurrent_import_of_the_same_batch_stores_it_when_the_first_one_rolls_back`
- `tests/integration/test_import_batch.py::test_rn20_concurrent_import_of_the_same_batch_waits_and_returns_already_existing`
- `tests/integration/test_import_batch.py::test_rn20_new_ledger_entries_batch_is_stored_in_key_order`
- `tests/integration/test_import_batch.py::test_rn20_new_settlements_batch_is_stored_in_key_order`
- `tests/integration/test_import_batch.py::test_rn20_reimport_returns_the_existing_batch_and_writes_nothing`
- `tests/integration/test_migration_schema.py::test_rn02_rn04_rn05_rn17_rn20_rn41_upgrade_head_creates_named_check_constraints`
- `tests/integration/test_migration_schema.py::test_rn20_rn21_rn41_upgrade_head_creates_the_financial_tables`
- `tests/integration/test_migration_schema.py::test_rn20_rn21_upgrade_head_creates_named_unique_constraints`
- `tests/unit/api/test_batches_route.py::test_rn20_invalid_batch_answers_422_without_echoing_its_message`
- `tests/unit/api/test_batches_route.py::test_rn20_new_batch_is_imported_with_201`
- `tests/unit/api/test_batches_route.py::test_rn20_reimport_answers_200_and_writes_nothing`
- `tests/unit/api/test_batches_route.py::test_rn20_settlement_batch_answers_its_type_in_lowercase`
- `tests/unit/api/test_contract_mapping.py::test_rn20_rn41_invalid_source_is_rejected`
- `tests/unit/api/test_idempotency_routes.py::test_rn20_rn22_reimport_answered_200_is_stored_and_replayed`
- `tests/unit/application/test_import_batch.py::test_rn20_batch_reported_as_existing_but_not_found_is_an_error`
- `tests/unit/application/test_import_batch.py::test_rn20_batch_stored_concurrently_after_the_lookup_is_returned_as_not_created`
- `tests/unit/application/test_import_batch.py::test_rn20_ledger_entries_are_written_in_source_and_transaction_id_order`
- `tests/unit/application/test_import_batch.py::test_rn20_new_ledger_entries_batch_is_stored_with_its_records`
- `tests/unit/application/test_import_batch.py::test_rn20_new_settlements_batch_is_stored_with_its_records`
- `tests/unit/application/test_import_batch.py::test_rn20_reimport_does_not_even_attempt_to_insert_the_batch`
- `tests/unit/application/test_import_batch.py::test_rn20_reimport_returns_the_existing_batch_as_not_created`
- `tests/unit/application/test_import_batch.py::test_rn20_reimport_returns_the_stored_batch_not_the_parsed_one`
- `tests/unit/application/test_import_batch.py::test_rn20_reimport_writes_no_record`
- `tests/unit/application/test_import_batch.py::test_rn20_rn21_batch_rejected_by_conflict_can_be_imported_after_the_fix`
- `tests/unit/application/test_import_batch.py::test_rn20_settlements_are_written_in_source_and_settlement_id_order`
- `tests/unit/domain/test_batch.py::test_rn20_batch_has_only_source_type_and_hash`
- `tests/unit/domain/test_batch.py::test_rn20_batch_is_immutable`
- `tests/unit/domain/test_batch.py::test_rn20_batch_keeps_its_fields`
- `tests/unit/domain/test_batch.py::test_rn20_batch_rejects_batch_type_that_is_not_the_enum`
- `tests/unit/domain/test_batch.py::test_rn20_batch_rejects_blank_or_non_str_source`
- `tests/unit/domain/test_batch.py::test_rn20_batch_rejects_hash_not_in_lowercase_sha256_hex`
- `tests/unit/domain/test_batch.py::test_rn20_batch_type_values`
- `tests/unit/domain/test_batch.py::test_rn20_different_field_divisions_never_collide`
- `tests/unit/domain/test_batch.py::test_rn20_hash_does_not_apply_unicode_normalization`
- `tests/unit/domain/test_batch.py::test_rn20_hash_does_not_strip_the_source`
- `tests/unit/domain/test_batch.py::test_rn20_hash_encodes_source_and_content_in_utf8`
- `tests/unit/domain/test_batch.py::test_rn20_hash_escapes_quotes_separators_and_line_breaks`
- `tests/unit/domain/test_batch.py::test_rn20_hash_includes_the_header_line`
- `tests/unit/domain/test_batch.py::test_rn20_hash_is_lowercase_hex_with_64_characters`
- `tests/unit/domain/test_batch.py::test_rn20_hash_is_sha256_of_quoted_source_lf_and_normalized_content`
- `tests/unit/domain/test_batch.py::test_rn20_hash_of_the_same_input_is_stable`
- `tests/unit/domain/test_batch.py::test_rn20_hash_rejects_blank_or_non_str_source`
- `tests/unit/domain/test_batch.py::test_rn20_hash_rejects_text_that_cannot_be_encoded_in_utf8`
- `tests/unit/domain/test_batch.py::test_rn20_invalid_row_error_names_the_row_index_and_not_its_content`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_converts_line_breaks_inside_fields_to_lf`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_keeps_a_cr_left_at_the_edges_as_lf`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_keeps_a_trailing_line_of_empty_fields_with_separators`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_keeps_a_trailing_line_of_other_whitespace_as_content`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_keeps_empty_lines_that_are_not_trailing`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_keeps_other_whitespace_and_invisible_characters_at_the_edges`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_of_only_empty_lines_is_empty`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_preserves_every_other_code_point_except_cr`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_rejects_rows_not_split_into_str_fields`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_removes_trailing_empty_lines`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_strips_only_space_and_tab_in_the_whole_unicode_range`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_strips_space_and_tab_at_the_edges_only`
- `tests/unit/domain/test_batch.py::test_rn20_normalize_strips_spaces_at_the_edges_of_each_field`
- `tests/unit/domain/test_batch.py::test_rn20_normalized_content_quotes_every_field_and_joins_lines_with_lf`
- `tests/unit/domain/test_batch.py::test_rn20_parsed_batch_is_immutable`
- `tests/unit/domain/test_batch.py::test_rn20_parsed_batch_keeps_its_fields_and_exposes_the_batch`
- `tests/unit/domain/test_batch.py::test_rn20_parsed_batch_records_must_be_a_tuple`
- `tests/unit/domain/test_batch.py::test_rn20_parsed_batch_rejects_batch_type_that_is_not_the_enum`
- `tests/unit/domain/test_batch.py::test_rn20_parsed_batch_rejects_blank_or_non_str_source`
- `tests/unit/domain/test_batch.py::test_rn20_parsed_batch_rejects_invalid_hash`
- `tests/unit/domain/test_batch.py::test_rn20_parsed_batch_rejects_records_of_another_source`
- `tests/unit/domain/test_batch.py::test_rn20_parsed_batch_rejects_records_of_another_type`
- `tests/unit/domain/test_batch.py::test_rn20_parsed_batch_without_records_is_rejected`
- `tests/unit/domain/test_batch.py::test_rn20_property_any_content_change_changes_the_hash`
- `tests/unit/domain/test_batch.py::test_rn20_property_any_source_change_changes_the_hash`
- `tests/unit/domain/test_batch.py::test_rn20_property_edge_spaces_crlf_and_trailing_empty_lines_keep_the_hash`
- `tests/unit/domain/test_batch.py::test_rn20_property_normalization_is_idempotent`
- `tests/unit/domain/test_batch.py::test_rn20_property_source_and_content_never_collide_across_the_boundary`
- `tests/unit/domain/test_batch.py::test_rn20_source_and_content_boundary_never_collides`
- `tests/unit/domain/test_input_formats.py::test_rn20_rn41_invalid_source_problems_are_reported_together`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_bom_after_the_start_is_content`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_bytearray_input_gives_the_same_batch_as_bytes`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_cr_and_lf_inside_quotes_give_the_same_hash_and_records`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_crlf_and_cr_line_breaks_give_the_same_batch_as_lf`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_crlf_edge_spaces_bom_and_trailing_lines_give_the_same_batch`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_empty_or_blank_source_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_hash_is_the_batch_hash_of_the_normalized_rows_header_included`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_header_columns_are_normalized_before_checking`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_parsed_batch_built_directly_without_records_is_still_invalid`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_quoted_field_regex_splits_exactly_like_the_backtracking_reference`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_quoted_fields_are_accepted_in_every_column`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_reading_a_written_ledger_csv_gives_back_the_same_records_and_hash`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_reading_a_written_settlement_csv_gives_back_the_same_records_and_hash`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_reads_ledger_entries_with_the_source_parameter_in_file_order`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_reads_settlements_with_gross_amount`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_records_are_built_from_the_normalized_fields`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_rn41_field_limit_keeps_record_boundaries_and_lines`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_rn41_file_without_records_is_a_batch_validation_issue`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_rn41_source_and_size_issues_are_reported_together`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_source_takes_part_in_the_hash`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_source_with_inner_spaces_is_kept_as_given`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_source_with_space_or_tab_at_the_edges_is_rejected_not_fixed`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_trailing_empty_lines_are_ignored`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_trailing_empty_lines_are_not_materialized`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_trailing_empty_lines_do_not_change_the_hash`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_utf8_bom_at_the_start_is_discarded`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn20_batch_from_model_revalidates_every_field`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn20_batch_round_trip_returns_equal_batch`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn20_batch_to_model_copies_every_field_with_the_type_value`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn21_rn41_upgrade_declares_named_constraint`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn41_model_checks_match_the_migration`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn20_upgrade_creates_the_batches_table_with_required_columns`
- `tests/unit/infrastructure/db/test_models.py::test_rn02_rn04_rn05_rn17_rn20_rn41_check_constraints_are_named`
- `tests/unit/infrastructure/db/test_models.py::test_rn20_batch_type_check_lists_exactly_the_enum_values`
- `tests/unit/infrastructure/db/test_models.py::test_rn20_rn21_rn41_metadata_declares_only_the_financial_tables`
- `tests/unit/infrastructure/db/test_models.py::test_rn20_rn21_unique_constraints_are_named`

## RN-21 — Unicidade de registros

**ADRs:** [ADR-0003](adr/0003-postgresql-e-alembic.md), [ADR-0005](adr/0005-idempotencia-por-hash-de-lote.md), [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md), [ADR-0009](adr/0009-repositorios-idempotentes-e-unit-of-work.md), [ADR-0010](adr/0010-serializacao-canonica-do-hash-de-lote.md), [ADR-0011](adr/0011-tokenizador-rfc-4180-proprio-para-lotes-csv.md), [ADR-0012](adr/0012-borda-http-corpo-em-streaming-problem-details-e-correlation-id.md), [ADR-0013](adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md), [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md)

**Arquivos de código:**

- `migrations/versions/0001_financial_tables.py`
- `src/conciliacao/api/errors.py`
- `src/conciliacao/api/routes/batches.py`
- `src/conciliacao/application/idempotency.py`
- `src/conciliacao/application/import_batch.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/domain/entities.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/matching.py`
- `src/conciliacao/domain/stored_result.py`
- `src/conciliacao/infrastructure/csv/batch_reader.py`
- `src/conciliacao/infrastructure/db/models.py`
- `src/conciliacao/infrastructure/db/repositories.py`
- `src/conciliacao/infrastructure/db/session.py`
- `src/conciliacao/infrastructure/db/unit_of_work.py`

**Testes (51):**

- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn21_rn22_conflict_in_a_savepoint_keeps_the_key_claimed_before_it`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn14_rn21_settlements_with_another_key_are_both_stored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_conflict_in_the_middle_of_a_batch_rejects_the_whole_batch`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_conflicting_ledger_entry_does_not_overwrite_the_stored_one`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_conflicting_settlement_does_not_overwrite_the_stored_one`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_exception_after_commit_keeps_only_what_was_committed`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_exception_discards_every_write_and_propagates`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_identical_ledger_entry_already_committed_is_ignored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_identical_ledger_entry_in_the_same_transaction_is_ignored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_identical_settlement_already_committed_is_ignored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_identical_settlement_in_the_same_transaction_is_ignored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_leaving_without_commit_discards_every_write`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_ledger_entries_with_same_transaction_id_and_other_source_are_both_stored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_ledger_entry_with_same_key_and_different_content_raises_conflict`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_new_ledger_entry_is_stored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_new_settlement_is_stored`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_settlement_with_same_key_and_different_content_raises_conflict`
- `tests/contracts/unit_of_work_contract.py::UnitOfWorkContract::test_rn21_writes_are_visible_inside_the_same_unit_of_work`
- `tests/e2e/test_batches_api.py::test_rn21_conflicting_batch_answers_409_and_writes_nothing`
- `tests/e2e/test_idempotency_api.py::test_rn21_rn22_conflicting_batch_409_is_stored_with_nothing_written`
- `tests/integration/test_constraints.py::test_rn14_rn21_settlements_sharing_transaction_id_with_distinct_ids_are_stored`
- `tests/integration/test_constraints.py::test_rn21_ledger_entry_is_unique_by_source_and_transaction_id`
- `tests/integration/test_constraints.py::test_rn21_same_settlement_id_in_another_source_is_accepted`
- `tests/integration/test_constraints.py::test_rn21_same_transaction_id_in_another_source_is_accepted`
- `tests/integration/test_constraints.py::test_rn21_settlement_is_unique_by_source_and_settlement_id`
- `tests/integration/test_csv_import.py::test_rn21_file_with_a_conflicting_record_writes_nothing`
- `tests/integration/test_idempotency.py::test_rn21_rn22_conflicting_batch_is_undone_by_the_savepoint_and_its_409_stored`
- `tests/integration/test_import_batch.py::test_rn21_conflict_in_the_middle_of_the_batch_writes_nothing_not_even_the_batch`
- `tests/integration/test_migration_schema.py::test_rn20_rn21_rn41_upgrade_head_creates_the_financial_tables`
- `tests/integration/test_migration_schema.py::test_rn20_rn21_upgrade_head_creates_named_unique_constraints`
- `tests/integration/test_migration_schema.py::test_rn21_rn41_models_match_the_migrated_schema`
- `tests/integration/test_sqlalchemy_unit_of_work.py::test_rn21_concurrent_identical_insert_is_a_noop`
- `tests/integration/test_sqlalchemy_unit_of_work.py::test_rn21_concurrent_insert_is_stored_when_the_first_transaction_rolls_back`
- `tests/integration/test_sqlalchemy_unit_of_work.py::test_rn21_concurrent_insert_with_different_content_raises_conflict`
- `tests/integration/test_sqlalchemy_unit_of_work.py::test_rn21_rn41_check_violation_with_existing_key_is_not_reported_as_conflict`
- `tests/unit/api/test_batches_route.py::test_rn21_conflicting_record_answers_409_and_writes_nothing`
- `tests/unit/api/test_idempotency_routes.py::test_rn21_rn22_conflicting_record_409_is_stored_and_replayed`
- `tests/unit/application/test_idempotency.py::test_rn21_rn22_conflicting_record_undoes_the_effect_and_stores_its_409`
- `tests/unit/application/test_idempotency.py::test_rn21_rn22_stored_409_is_replayed_without_running_the_effect_again`
- `tests/unit/application/test_import_batch.py::test_rn20_rn21_batch_rejected_by_conflict_can_be_imported_after_the_fix`
- `tests/unit/application/test_import_batch.py::test_rn21_conflicting_record_is_not_caught_and_nothing_is_committed`
- `tests/unit/application/test_import_batch.py::test_rn21_conflicting_record_rejects_the_whole_batch_and_the_batch_itself`
- `tests/unit/application/test_import_batch.py::test_rn21_identical_record_already_stored_is_a_noop_in_a_new_batch`
- `tests/unit/domain/test_matching.py::test_rn21_repeated_settlement_id_raises_among_distinct_settlement_ids`
- `tests/unit/domain/test_matching.py::test_rn21_two_settlements_with_same_key_and_settlement_id_raise`
- `tests/unit/domain/test_reconciliation.py::test_rn21_duplicate_ledger_entry_error_propagates`
- `tests/unit/domain/test_reconciliation.py::test_rn21_duplicate_settlement_error_propagates`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn21_repeated_key_in_the_same_file_is_left_to_the_import`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn21_rn41_upgrade_declares_named_constraint`
- `tests/unit/infrastructure/db/test_models.py::test_rn20_rn21_rn41_metadata_declares_only_the_financial_tables`
- `tests/unit/infrastructure/db/test_models.py::test_rn20_rn21_unique_constraints_are_named`

## RN-22 — `Idempotency-Key` na API

**ADRs:** [ADR-0005](adr/0005-idempotencia-por-hash-de-lote.md), [ADR-0013](adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md), [ADR-0023](adr/0023-interface-web-estatica-servida-pela-api.md)

**Arquivos de código:**

- `migrations/versions/0004_idempotency_keys.py`
- `src/conciliacao/api/dependencies.py`
- `src/conciliacao/api/errors.py`
- `src/conciliacao/api/idempotency.py`
- `src/conciliacao/api/routes/batches.py`
- `src/conciliacao/api/routes/contracts.py`
- `src/conciliacao/api/routes/manual_actions.py`
- `src/conciliacao/api/routes/reconciliations.py`
- `src/conciliacao/application/contracts.py`
- `src/conciliacao/application/idempotency.py`
- `src/conciliacao/application/import_batch.py`
- `src/conciliacao/application/manual_actions.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/infrastructure/db/models.py`
- `src/conciliacao/infrastructure/db/repositories.py`
- `src/conciliacao/infrastructure/db/unit_of_work.py`

**Testes (105):**

- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn21_rn22_conflict_in_a_savepoint_keeps_the_key_claimed_before_it`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_claim_inside_a_failed_savepoint_is_undone`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_claim_without_commit_is_discarded`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_claimed_key_is_pending_inside_its_transaction`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_complete_without_a_pending_claim_is_an_error`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_completed_key_cannot_be_completed_again`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_completed_key_is_stored_with_its_response`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_every_stored_response_comes_back_unchanged`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_idempotency_keys_and_savepoint_are_unusable_outside_the_block`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_idempotency_repository_kept_after_leaving_is_unusable`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_key_already_committed_is_not_claimed_again_nor_overwritten`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_key_claimed_in_the_same_transaction_is_not_claimed_again`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_same_key_on_another_route_is_another_entry`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_savepoint_error_undoes_only_its_writes_and_propagates`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_savepoint_without_error_keeps_its_writes`
- `tests/contracts/unit_of_work_contract.py::IdempotencyContract::test_rn22_unknown_key_is_not_found`
- `tests/e2e/test_idempotency_api.py::test_rn21_rn22_conflicting_batch_409_is_stored_with_nothing_written`
- `tests/e2e/test_idempotency_api.py::test_rn22_batch_replay_answers_the_stored_201_and_writes_once`
- `tests/e2e/test_idempotency_api.py::test_rn22_contract_replay_stores_one_contract_and_reuse_answers_409`
- `tests/e2e/test_manual_actions_api.py::test_rn22_action_replay_with_a_key_on_postgresql`
- `tests/e2e/test_manual_actions_api.py::test_rn22_concurrent_requests_with_the_same_key_store_one_result`
- `tests/e2e/test_manual_actions_api.py::test_rn22_rn30_concurrent_actions_with_different_keys_answer_201_and_409`
- `tests/integration/test_idempotency.py::test_rn21_rn22_conflicting_batch_is_undone_by_the_savepoint_and_its_409_stored`
- `tests/integration/test_idempotency.py::test_rn22_concurrent_same_key_and_another_request_waits_and_answers_reused_key`
- `tests/integration/test_idempotency.py::test_rn22_concurrent_same_key_and_same_request_waits_and_replays_one_effect`
- `tests/integration/test_idempotency.py::test_rn22_concurrent_same_key_takes_the_key_over_when_the_first_rolls_back`
- `tests/integration/test_idempotency_keys_schema.py::test_rn22_check_constraint_rejects_invalid_value`
- `tests/integration/test_idempotency_keys_schema.py::test_rn22_check_constraints_accept_valid_rows`
- `tests/integration/test_idempotency_keys_schema.py::test_rn22_empty_key_is_rejected`
- `tests/integration/test_idempotency_keys_schema.py::test_rn22_key_is_unique_by_route`
- `tests/integration/test_idempotency_keys_schema.py::test_rn22_upgrade_head_creates_the_named_constraints`
- `tests/unit/api/test_export_routes.py::test_rn22_rn43_idempotency_key_is_ignored_by_the_exports`
- `tests/unit/api/test_health_routes.py::test_rn22_health_checks_ignore_the_idempotency_key`
- `tests/unit/api/test_idempotency_routes.py::test_rn20_rn22_reimport_answered_200_is_stored_and_replayed`
- `tests/unit/api/test_idempotency_routes.py::test_rn21_rn22_conflicting_record_409_is_stored_and_replayed`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_batch_replay_answers_the_same_status_and_body_without_a_new_effect`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_batch_with_a_key_is_imported_and_its_response_stored`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_contract_invalid_key_is_reported_before_an_invalid_body`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_contract_query_is_reported_before_an_invalid_key`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_contract_replay_answers_the_same_201_and_stores_one_contract`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_contract_with_a_key_answers_the_same_bytes_as_without_one`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_contract_with_the_same_key_and_another_body_answers_409`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_invalid_key_is_reported_before_an_invalid_file`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_invalid_query_is_reported_before_an_invalid_key`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_key_inside_the_format_is_accepted`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_key_outside_the_format_answers_422_without_echo_and_stores_nothing`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_media_type_and_size_are_checked_before_the_key`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_media_type_is_compared_normalized`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_openapi_documents_the_optional_key_header_and_the_409`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_query_is_compared_as_sorted_decoded_pairs`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_rejected_batch_request_is_not_stored_and_the_key_can_be_used_again`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_rejected_contract_request_is_not_stored_and_the_key_can_be_used_again`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_repeated_key_header_answers_422`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_same_key_on_both_routes_is_two_entries`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_same_key_with_another_request_answers_409_and_writes_nothing`
- `tests/unit/api/test_idempotency_routes.py::test_rn22_the_key_is_never_logged`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_action_replay_answers_the_same_201_bytes_and_stores_one_result`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_action_with_a_key_answers_the_same_bytes_as_without_one`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_after_a_422_the_same_key_with_the_corrected_body_answers_201`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_after_an_error_the_same_key_reevaluates_the_request`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_business_and_validation_errors_are_not_stored`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_get_by_id_ignores_the_idempotency_key`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_key_outside_the_format_answers_422_without_echo`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_key_scope_is_the_method_and_the_concrete_path`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_percent_encoded_path_is_the_same_scope`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_repeated_key_header_answers_422`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_rn31_rn33_event_with_a_key_carries_the_correlation_id_of_the_first_request`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_rn41_openapi_documents_each_action`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_rn41_order_of_the_checks`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_rn42_unreadable_result_answers_its_own_500_and_leaves_the_key_free`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_same_key_on_another_result_id_is_another_entry_and_runs_the_action`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_same_key_with_another_body_answers_409_and_writes_nothing`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_scope_of_the_routes_without_path_parameters_is_unchanged`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_scope_uses_the_canonical_uuid_so_other_spellings_replay`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_stale_409_is_not_stored`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_the_key_is_never_logged`
- `tests/unit/api/test_reconciliation_routes.py::test_rn22_repeated_idempotency_key_header_is_ignored_on_reconciliations`
- `tests/unit/api/test_reconciliation_routes.py::test_rn22_rn23_idempotency_key_is_ignored_on_reconciliations`
- `tests/unit/api/test_ui_static_files.py::test_rn22_script_sends_a_browser_generated_idempotency_key`
- `tests/unit/application/test_idempotency.py::test_rn21_rn22_conflicting_record_undoes_the_effect_and_stores_its_409`
- `tests/unit/application/test_idempotency.py::test_rn21_rn22_stored_409_is_replayed_without_running_the_effect_again`
- `tests/unit/application/test_idempotency.py::test_rn22_fingerprint_accepts_a_bytearray_body_as_bytes`
- `tests/unit/application/test_idempotency.py::test_rn22_fingerprint_changes_with_any_part_of_the_request`
- `tests/unit/application/test_idempotency.py::test_rn22_fingerprint_does_not_depend_on_the_order_of_the_query_pairs`
- `tests/unit/application/test_idempotency.py::test_rn22_fingerprint_escapes_non_ascii_query_values_in_the_json_line`
- `tests/unit/application/test_idempotency.py::test_rn22_fingerprint_hashes_the_canonical_serialization`
- `tests/unit/application/test_idempotency.py::test_rn22_fingerprint_of_a_lone_surrogate_in_the_query_is_a_sha256_hex_digest`
- `tests/unit/application/test_idempotency.py::test_rn22_first_request_runs_the_effect_and_stores_its_response`
- `tests/unit/application/test_idempotency.py::test_rn22_key_committed_without_a_response_is_an_error`
- `tests/unit/application/test_idempotency.py::test_rn22_key_of_a_request_that_failed_unexpectedly_can_be_used_again`
- `tests/unit/application/test_idempotency.py::test_rn22_key_outside_the_format_is_invalid`
- `tests/unit/application/test_idempotency.py::test_rn22_key_reported_as_taken_but_not_found_is_an_error`
- `tests/unit/application/test_idempotency.py::test_rn22_key_with_1_to_128_printable_ascii_characters_is_valid`
- `tests/unit/application/test_idempotency.py::test_rn22_maximum_key_length_is_128`
- `tests/unit/application/test_idempotency.py::test_rn22_same_key_and_another_request_raises_and_changes_nothing`
- `tests/unit/application/test_idempotency.py::test_rn22_same_key_and_same_request_replays_the_response_without_a_new_effect`
- `tests/unit/application/test_idempotency.py::test_rn22_same_key_on_another_route_runs_the_effect_again`
- `tests/unit/application/test_idempotency.py::test_rn22_unexpected_error_stores_nothing_and_propagates`
- `tests/unit/application/test_manual_actions.py::test_rn22_rn30_apply_runs_inside_an_open_unit_of_work_and_does_not_commit`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn22_downgrade_of_0004_is_refused`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn22_model_checks_of_idempotency_keys_match_the_migration`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn22_upgrade_creates_the_idempotency_keys_table`
- `tests/unit/infrastructure/db/test_models.py::test_rn22_idempotency_keys_constraints_are_named`
- `tests/unit/infrastructure/db/test_models.py::test_rn22_idempotency_keys_has_no_foreign_key`
- `tests/unit/infrastructure/db/test_models.py::test_rn22_only_the_response_of_a_pending_claim_is_nullable`

## RN-23 — Reprocessamento da conciliação

**ADRs:** [ADR-0005](adr/0005-idempotencia-por-hash-de-lote.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)

**Arquivos de código:**

- `src/conciliacao/api/routes/manual_actions.py`
- `src/conciliacao/api/routes/reconciliations.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/manual_actions.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/infrastructure/db/repositories.py`

**Testes (32):**

- `tests/contracts/unit_of_work_contract.py::ReconciliationRunLockContract::test_rn23_run_lock_is_reentrant_inside_one_transaction_and_writes_nothing`
- `tests/contracts/unit_of_work_contract.py::ReconciliationRunLockContract::test_rn23_run_lock_is_released_with_the_transaction`
- `tests/contracts/unit_of_work_contract.py::ReconciliationRunLockContract::test_rn23_run_lock_is_unusable_outside_the_block`
- `tests/contracts/unit_of_work_contract.py::ReconciliationRunLockContract::test_rn23_run_lock_kept_after_leaving_is_unusable`
- `tests/e2e/test_reconciliation_api.py::test_rn23_rerun_through_http_writes_nothing`
- `tests/e2e/test_reconciliation_api.py::test_rn23_rn31_post_reconciliations_persists_results_and_events_end_to_end`
- `tests/integration/test_manual_actions.py::test_rn23_rn30_manual_action_waits_for_a_run_in_progress_on_the_run_lock`
- `tests/integration/test_manual_actions.py::test_rn23_rn30_reversal_reopens_the_key_and_the_next_run_reclassifies_it_with_new_data`
- `tests/integration/test_manual_actions.py::test_rn23_rn30_reversal_without_new_data_goes_back_to_the_same_status_on_postgresql`
- `tests/integration/test_run_reconciliation.py::test_rn23_concurrent_run_does_the_work_when_the_first_run_rolls_back`
- `tests/integration/test_run_reconciliation.py::test_rn23_concurrent_run_waits_on_the_run_lock_and_sees_the_committed_results`
- `tests/integration/test_run_reconciliation.py::test_rn23_rn13_pendente_transitions_on_postgresql_when_the_window_expires`
- `tests/integration/test_run_reconciliation.py::test_rn23_rn31_run_writes_results_and_events_and_a_rerun_writes_nothing`
- `tests/integration/test_run_reconciliation.py::test_rn23_rn33_lock_keys_are_distinct`
- `tests/unit/api/test_reconciliation_routes.py::test_rn16_rn23_run_answers_200_with_the_outcome_of_every_key_in_key_order`
- `tests/unit/api/test_reconciliation_routes.py::test_rn22_rn23_idempotency_key_is_ignored_on_reconciliations`
- `tests/unit/api/test_reconciliation_routes.py::test_rn23_rerun_without_new_data_answers_unchanged_and_writes_nothing`
- `tests/unit/api/test_reconciliation_routes.py::test_rn23_rn30_second_run_answers_transitioned_and_unchanged`
- `tests/unit/application/test_manual_actions.py::test_rn23_rn30_reversal_opens_pendente_that_the_next_run_reclassifies_with_new_data`
- `tests/unit/application/test_manual_actions.py::test_rn23_rn30_reversal_without_new_data_goes_back_to_the_same_status_on_the_next_run`
- `tests/unit/application/test_manual_actions.py::test_rn23_rn30_run_lock_is_taken_before_any_read_and_there_is_a_single_commit`
- `tests/unit/application/test_ports.py::test_rn23_run_lock_port_only_acquires_the_lock`
- `tests/unit/application/test_run_reconciliation.py::test_rn06_rn23_pendente_without_contract_transitions_once_the_contract_exists`
- `tests/unit/application/test_run_reconciliation.py::test_rn14_rn23_rn30_pendente_transitions_to_duplicado_when_two_settlements_arrive`
- `tests/unit/application/test_run_reconciliation.py::test_rn16_rn23_empty_data_stores_nothing_and_returns_no_key`
- `tests/unit/application/test_run_reconciliation.py::test_rn23_pendente_that_stays_pendente_writes_nothing`
- `tests/unit/application/test_run_reconciliation.py::test_rn23_pendente_transitions_when_new_data_arrives`
- `tests/unit/application/test_run_reconciliation.py::test_rn23_rerun_of_the_same_reference_date_without_new_data_writes_nothing`
- `tests/unit/application/test_run_reconciliation.py::test_rn23_rn13_pendente_transitions_when_its_window_expires`
- `tests/unit/application/test_run_reconciliation.py::test_rn23_rn30_finalized_result_equal_to_the_engine_on_a_later_date_is_unchanged`
- `tests/unit/application/test_run_reconciliation.py::test_rn23_rn30_finalized_result_is_kept_and_flagged_when_the_engine_now_differs`
- `tests/unit/application/test_run_reconciliation.py::test_rn23_run_lock_is_taken_before_any_read_and_there_is_a_single_commit`

## RN-30 — Imutabilidade de resultados finalizados

**ADRs:** [ADR-0004](adr/0004-auditoria-append-only-com-hash-encadeado.md), [ADR-0005](adr/0005-idempotencia-por-hash-de-lote.md), [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md), [ADR-0020](adr/0020-exportacao-csv-segura.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md), [ADR-0023](adr/0023-interface-web-estatica-servida-pela-api.md)

**Arquivos de código:**

- `migrations/versions/0005_results_and_audit_trail.py`
- `src/conciliacao/api/errors.py`
- `src/conciliacao/api/routes/exports.py`
- `src/conciliacao/api/routes/manual_actions.py`
- `src/conciliacao/api/routes/reconciliations.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/audit.py`
- `src/conciliacao/application/manual_actions.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/domain/audit.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/domain/stored_result.py`
- `src/conciliacao/domain/transitions.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/db/models.py`
- `src/conciliacao/infrastructure/db/repositories.py`
- `src/conciliacao/infrastructure/db/unit_of_work.py`

**Testes (127):**

- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_each_key_has_its_own_current_result`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_first_result_of_a_key_is_stored_and_current`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_first_result_pointing_to_a_previous_one_is_rejected`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_history_written_in_one_transaction_is_kept_in_order`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_key_without_results_has_no_current_result`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_new_result_becomes_current_and_the_previous_is_preserved`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_result_added_in_the_transaction_is_found_by_its_id_only_inside_it`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_result_is_found_by_its_id_current_or_not`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_result_not_pointing_to_the_current_one_is_rejected`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_results_are_unusable_outside_the_block`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_results_repository_kept_after_leaving_is_unusable`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_results_without_commit_are_discarded`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_savepoint_error_undoes_its_results`
- `tests/contracts/unit_of_work_contract.py::ReconciliationResultContract::test_rn30_unknown_result_id_is_not_found`
- `tests/e2e/test_manual_actions_api.py::test_rn22_rn30_concurrent_actions_with_different_keys_answer_201_and_409`
- `tests/e2e/test_manual_actions_api.py::test_rn30_errors_through_http_write_nothing`
- `tests/e2e/test_manual_actions_api.py::test_rn30_rn31_rn33_each_action_through_http_keeps_the_original_and_the_chain`
- `tests/e2e/test_reconciliation_api.py::test_rn30_empty_database_lists_nothing`
- `tests/e2e/test_reconciliation_api.py::test_rn30_readable_result_is_still_found_by_id_next_to_an_unreadable_one`
- `tests/e2e/test_reconciliation_api.py::test_rn30_rn31_rn33_post_then_get_results_events_and_an_intact_chain`
- `tests/integration/test_audit_schema.py::test_rn12_rn30_rn41_result_check_rejects_invalid_value`
- `tests/integration/test_audit_schema.py::test_rn30_history_of_a_key_is_linear_in_the_database`
- `tests/integration/test_audit_schema.py::test_rn30_next_result_of_the_same_key_is_accepted`
- `tests/integration/test_audit_schema.py::test_rn30_rn33_upgrade_head_creates_the_named_constraints`
- `tests/integration/test_manual_actions.py::test_rn23_rn30_manual_action_waits_for_a_run_in_progress_on_the_run_lock`
- `tests/integration/test_manual_actions.py::test_rn23_rn30_reversal_reopens_the_key_and_the_next_run_reclassifies_it_with_new_data`
- `tests/integration/test_manual_actions.py::test_rn23_rn30_reversal_without_new_data_goes_back_to_the_same_status_on_postgresql`
- `tests/integration/test_manual_actions.py::test_rn30_failed_manual_action_writes_nothing_on_postgresql`
- `tests/integration/test_manual_actions.py::test_rn30_older_result_of_the_key_raises_stale_on_postgresql`
- `tests/integration/test_manual_actions.py::test_rn30_rn31_rn33_manual_action_is_stored_with_its_event_and_the_chain_stays_intact`
- `tests/integration/test_manual_actions.py::test_rn30_second_concurrent_action_on_the_same_result_raises_stale`
- `tests/integration/test_run_reconciliation.py::test_rn30_concurrent_result_is_stored_when_the_first_transaction_rolls_back`
- `tests/integration/test_run_reconciliation.py::test_rn30_concurrent_results_of_a_key_raise_stale_instead_of_an_integrity_error`
- `tests/integration/test_run_reconciliation.py::test_rn30_other_integrity_errors_of_the_results_are_not_translated`
- `tests/integration/test_run_reconciliation.py::test_rn30_run_racing_a_writer_without_the_run_lock_rolls_back_as_stale`
- `tests/integration/test_unreadable_stored_records.py::test_rn30_readable_rows_are_found_by_id_next_to_an_unreadable_one`
- `tests/integration/test_unreadable_stored_records.py::test_rn30_reference_dates_at_the_limits_of_python_are_read`
- `tests/unit/api/test_export_routes.py::test_rn16_rn30_rn43_results_export_has_the_current_result_of_each_key_in_key_order`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_author_of_128_and_reason_of_1000_characters_are_accepted`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_domain_422_comes_before_the_lookup_of_the_result`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_get_by_id_answers_a_result_that_is_no_longer_current_without_is_current`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_get_by_id_answers_the_current_result`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_get_by_unknown_id_answers_404_without_echo`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_openapi_documents_get_by_id`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_openapi_documents_only_conciliado_and_divergente_as_new_status`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_other_spellings_of_the_uuid_reach_the_same_result`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn31_adjustment_answers_201_with_the_new_conciliado_result`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn31_reversal_answers_201_with_the_new_pendente_result`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn41_resolution_to_pendente_or_duplicado_answers_422_of_the_body_before_any_effect`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn41_rn42_input_the_domain_refuses_answers_422_without_echo`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn42_forbidden_transition_answers_409_with_a_fixed_text`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn42_result_that_is_no_longer_current_answers_409_with_the_neutral_text`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn42_unknown_result_answers_404_without_echoing_the_id`
- `tests/unit/api/test_reconciliation_routes.py::test_rn16_rn30_get_results_lists_only_the_current_result_of_each_key`
- `tests/unit/api/test_reconciliation_routes.py::test_rn23_rn30_second_run_answers_transitioned_and_unchanged`
- `tests/unit/api/test_reconciliation_routes.py::test_rn30_finalized_key_the_engine_now_classifies_otherwise_is_flagged`
- `tests/unit/api/test_reconciliation_routes.py::test_rn30_get_results_of_an_empty_repository_is_an_empty_list`
- `tests/unit/api/test_reconciliation_routes.py::test_rn30_rn42_stale_result_answers_409_with_a_fixed_text_and_stores_nothing`
- `tests/unit/application/test_audit_use_cases.py::test_rn30_rn31_manual_event_without_reason_is_rejected_and_not_stored`
- `tests/unit/application/test_get_reconciliation_result.py::test_rn30_returns_the_result_of_the_id_current_or_not`
- `tests/unit/application/test_get_reconciliation_result.py::test_rn30_unknown_id_raises_not_found`
- `tests/unit/application/test_list_reconciliation_results.py::test_rn30_empty_repository_lists_nothing`
- `tests/unit/application/test_list_reconciliation_results.py::test_rn30_listing_writes_nothing`
- `tests/unit/application/test_list_reconciliation_results.py::test_rn30_only_the_current_result_of_each_key_is_listed`
- `tests/unit/application/test_manual_actions.py::test_rn12_rn30_resolution_with_non_iterable_discrepancies_is_rejected_before_any_lock`
- `tests/unit/application/test_manual_actions.py::test_rn14_rn30_rn31_resolution_turns_duplicado_into_conciliado`
- `tests/unit/application/test_manual_actions.py::test_rn22_rn30_apply_runs_inside_an_open_unit_of_work_and_does_not_commit`
- `tests/unit/application/test_manual_actions.py::test_rn23_rn30_reversal_opens_pendente_that_the_next_run_reclassifies_with_new_data`
- `tests/unit/application/test_manual_actions.py::test_rn23_rn30_reversal_without_new_data_goes_back_to_the_same_status_on_the_next_run`
- `tests/unit/application/test_manual_actions.py::test_rn23_rn30_run_lock_is_taken_before_any_read_and_there_is_a_single_commit`
- `tests/unit/application/test_manual_actions.py::test_rn30_action_on_a_status_it_does_not_apply_to_raises_invalid_transition`
- `tests/unit/application/test_manual_actions.py::test_rn30_apply_followed_by_the_callers_commit_stores_result_and_event`
- `tests/unit/application/test_manual_actions.py::test_rn30_apply_of_a_forbidden_transition_raises_invalid_transition`
- `tests/unit/application/test_manual_actions.py::test_rn30_apply_refuses_a_correction_of_another_action_before_any_lock`
- `tests/unit/application/test_manual_actions.py::test_rn30_apply_with_an_unknown_id_raises_not_found`
- `tests/unit/application/test_manual_actions.py::test_rn30_correction_builders_fix_the_kind_and_the_new_status_of_each_action`
- `tests/unit/application/test_manual_actions.py::test_rn30_correction_of_a_later_result_of_the_key_points_to_it`
- `tests/unit/application/test_manual_actions.py::test_rn30_current_result_of_another_key_does_not_make_it_stale`
- `tests/unit/application/test_manual_actions.py::test_rn30_failed_commit_keeps_neither_the_result_nor_the_event`
- `tests/unit/application/test_manual_actions.py::test_rn30_new_result_keeps_the_key_and_the_reference_date_of_the_original`
- `tests/unit/application/test_manual_actions.py::test_rn30_resolution_builder_defaults_to_no_discrepancies`
- `tests/unit/application/test_manual_actions.py::test_rn30_resolution_to_a_status_other_than_conciliado_or_divergente_is_invalid`
- `tests/unit/application/test_manual_actions.py::test_rn30_result_that_is_not_the_current_one_raises_stale_and_writes_nothing`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_adjustment_turns_divergente_into_conciliado_with_an_ajuste_event`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_author_of_128_and_reason_of_1000_characters_are_accepted`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_correction_builders_reject_invalid_input_without_a_unit_of_work`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_invalid_author_or_reason_is_rejected_before_any_lock_or_write`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_invalid_event_rolls_back_the_new_result`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_reversal_turns_conciliado_into_pendente_with_an_estorno_event`
- `tests/unit/application/test_manual_actions.py::test_rn30_stale_error_on_insert_writes_nothing`
- `tests/unit/application/test_manual_actions.py::test_rn30_the_result_of_an_adjustment_cannot_be_adjusted_again`
- `tests/unit/application/test_manual_actions.py::test_rn30_unknown_result_id_raises_not_found_and_writes_nothing`
- `tests/unit/application/test_run_reconciliation.py::test_rn13_rn30_finalized_result_is_kept_when_an_earlier_date_makes_the_engine_pendente`
- `tests/unit/application/test_run_reconciliation.py::test_rn14_rn23_rn30_pendente_transitions_to_duplicado_when_two_settlements_arrive`
- `tests/unit/application/test_run_reconciliation.py::test_rn23_rn30_finalized_result_equal_to_the_engine_on_a_later_date_is_unchanged`
- `tests/unit/application/test_run_reconciliation.py::test_rn23_rn30_finalized_result_is_kept_and_flagged_when_the_engine_now_differs`
- `tests/unit/application/test_run_reconciliation.py::test_rn30_stale_result_rolls_back_the_whole_run`
- `tests/unit/domain/test_audit.py::test_rn30_event_is_immutable`
- `tests/unit/domain/test_audit.py::test_rn30_rn31_manual_event_requires_a_non_blank_reason`
- `tests/unit/domain/test_audit.py::test_rn30_rn31_only_the_automatic_transition_is_not_manual`
- `tests/unit/domain/test_contract.py::test_rn30_contract_is_immutable`
- `tests/unit/domain/test_entities.py::test_rn30_ledger_entry_is_immutable`
- `tests/unit/domain/test_entities.py::test_rn30_settlement_is_immutable`
- `tests/unit/domain/test_matching.py::test_rn30_match_group_is_immutable`
- `tests/unit/domain/test_reconciliation.py::test_rn30_reconciliation_result_is_immutable`
- `tests/unit/domain/test_stored_result.py::test_rn30_first_result_of_a_key_has_no_previous`
- `tests/unit/domain/test_stored_result.py::test_rn30_result_cannot_point_to_itself`
- `tests/unit/domain/test_stored_result.py::test_rn30_rn40_field_of_the_wrong_type_is_rejected`
- `tests/unit/domain/test_stored_result.py::test_rn30_stored_result_is_immutable`
- `tests/unit/domain/test_stored_result.py::test_rn30_stored_result_keeps_every_field`
- `tests/unit/domain/test_transitions.py::test_rn30_allowed_transition_is_accepted`
- `tests/unit/domain/test_transitions.py::test_rn30_any_other_transition_raises_invalid_transition_error`
- `tests/unit/domain/test_transitions.py::test_rn30_automatic_kind_is_not_a_manual_correction`
- `tests/unit/domain/test_transitions.py::test_rn30_blank_reason_or_author_is_rejected`
- `tests/unit/domain/test_transitions.py::test_rn30_corrected_result_of_a_wrong_original_status_raises_invalid_transition`
- `tests/unit/domain/test_transitions.py::test_rn30_corrected_result_points_to_the_original_and_keeps_its_reference_date`
- `tests/unit/domain/test_transitions.py::test_rn30_correction_field_of_the_wrong_type_is_rejected`
- `tests/unit/domain/test_transitions.py::test_rn30_correction_is_immutable`
- `tests/unit/domain/test_transitions.py::test_rn30_correction_keeps_every_field`
- `tests/unit/domain/test_transitions.py::test_rn30_reason_at_the_limit_of_1000_characters_is_accepted`
- `tests/unit/domain/test_transitions.py::test_rn30_reason_with_1001_characters_is_rejected`
- `tests/unit/domain/test_transitions.py::test_rn30_rn33_reason_and_author_must_be_storable_text`
- `tests/unit/domain/test_transitions.py::test_rn30_the_table_has_64_combinations_of_which_7_are_allowed`
- `tests/unit/infrastructure/db/test_audit_mappers.py::test_rn12_rn30_stored_result_round_trip_keeps_every_field`
- `tests/unit/infrastructure/db/test_audit_mappers.py::test_rn30_stored_result_from_model_revalidates_the_row`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn30_rn31_rn33_model_checks_of_0005_match_the_migration`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn30_rn32_rn33_upgrade_creates_results_and_audit_tables`

## RN-31 — Evento de auditoria para toda transição

**ADRs:** [ADR-0004](adr/0004-auditoria-append-only-com-hash-encadeado.md), [ADR-0012](adr/0012-borda-http-corpo-em-streaming-problem-details-e-correlation-id.md), [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md), [ADR-0020](adr/0020-exportacao-csv-segura.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md), [ADR-0023](adr/0023-interface-web-estatica-servida-pela-api.md)

**Arquivos de código:**

- `migrations/versions/0005_results_and_audit_trail.py`
- `src/conciliacao/api/correlation.py`
- `src/conciliacao/api/mappers.py`
- `src/conciliacao/api/routes/audit.py`
- `src/conciliacao/api/routes/manual_actions.py`
- `src/conciliacao/api/routes/reconciliations.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/audit.py`
- `src/conciliacao/application/manual_actions.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/domain/audit.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/transitions.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/db/models.py`
- `src/conciliacao/infrastructure/db/repositories.py`
- `src/conciliacao/infrastructure/db/unit_of_work.py`

**Testes (56):**

- `tests/contracts/unit_of_work_contract.py::AuditEventContract::test_rn31_events_are_stored_unchanged_in_insertion_order`
- `tests/contracts/unit_of_work_contract.py::AuditEventContract::test_rn31_events_without_commit_are_discarded`
- `tests/contracts/unit_of_work_contract.py::AuditEventContract::test_rn31_savepoint_error_undoes_its_events`
- `tests/e2e/test_manual_actions_api.py::test_rn30_rn31_rn33_each_action_through_http_keeps_the_original_and_the_chain`
- `tests/e2e/test_reconciliation_api.py::test_rn23_rn31_post_reconciliations_persists_results_and_events_end_to_end`
- `tests/e2e/test_reconciliation_api.py::test_rn30_rn31_rn33_post_then_get_results_events_and_an_intact_chain`
- `tests/integration/test_audit_schema.py::test_rn31_event_check_accepts_valid_rows`
- `tests/integration/test_audit_schema.py::test_rn31_rn33_event_check_rejects_invalid_value`
- `tests/integration/test_manual_actions.py::test_rn30_rn31_rn33_manual_action_is_stored_with_its_event_and_the_chain_stays_intact`
- `tests/integration/test_run_reconciliation.py::test_rn23_rn31_run_writes_results_and_events_and_a_rerun_writes_nothing`
- `tests/unit/api/test_audit_routes.py::test_rn31_automatic_event_has_null_previous_state_and_reason`
- `tests/unit/api/test_audit_routes.py::test_rn31_empty_trail_is_an_empty_list`
- `tests/unit/api/test_audit_routes.py::test_rn31_rn40_every_field_of_the_event_is_exposed`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_rn31_rn33_event_with_a_key_carries_the_correlation_id_of_the_first_request`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn31_adjustment_answers_201_with_the_new_conciliado_result`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn31_reversal_answers_201_with_the_new_pendente_result`
- `tests/unit/api/test_manual_action_routes.py::test_rn31_event_carries_the_correlation_id_of_the_request`
- `tests/unit/api/test_reconciliation_routes.py::test_rn31_client_correlation_id_is_ignored_in_the_events`
- `tests/unit/api/test_reconciliation_routes.py::test_rn31_events_carry_the_correlation_id_of_the_request`
- `tests/unit/api/test_reconciliation_routes.py::test_rn31_every_run_response_has_a_new_correlation_id`
- `tests/unit/application/test_audit_use_cases.py::test_rn30_rn31_manual_event_without_reason_is_rejected_and_not_stored`
- `tests/unit/application/test_audit_use_cases.py::test_rn31_rn33_first_event_takes_ports_values_and_the_genesis_hash`
- `tests/unit/application/test_manual_actions.py::test_rn14_rn30_rn31_resolution_turns_duplicado_into_conciliado`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_adjustment_turns_divergente_into_conciliado_with_an_ajuste_event`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_author_of_128_and_reason_of_1000_characters_are_accepted`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_correction_builders_reject_invalid_input_without_a_unit_of_work`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_invalid_author_or_reason_is_rejected_before_any_lock_or_write`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_invalid_event_rolls_back_the_new_result`
- `tests/unit/application/test_manual_actions.py::test_rn30_rn31_reversal_turns_conciliado_into_pendente_with_an_estorno_event`
- `tests/unit/application/test_run_reconciliation.py::test_rn11_rn31_first_finalized_result_is_stored_with_an_automatic_transition`
- `tests/unit/application/test_run_reconciliation.py::test_rn12_rn14_rn31_first_finalized_result_keeps_its_discrepancies_and_gets_an_event`
- `tests/unit/application/test_run_reconciliation.py::test_rn16_rn31_keys_are_processed_and_returned_in_key_order`
- `tests/unit/application/test_run_reconciliation.py::test_rn31_invalid_event_rolls_back_every_result_of_the_run`
- `tests/unit/domain/test_audit.py::test_rn30_rn31_manual_event_requires_a_non_blank_reason`
- `tests/unit/domain/test_audit.py::test_rn30_rn31_only_the_automatic_transition_is_not_manual`
- `tests/unit/domain/test_audit.py::test_rn31_author_must_be_a_non_blank_str`
- `tests/unit/domain/test_audit.py::test_rn31_automatic_event_rejects_a_blank_reason`
- `tests/unit/domain/test_audit.py::test_rn31_automatic_transition_may_have_no_previous_state_nor_reason`
- `tests/unit/domain/test_audit.py::test_rn31_engine_author_and_genesis_hash_constants`
- `tests/unit/domain/test_audit.py::test_rn31_equal_events_built_separately_are_equal`
- `tests/unit/domain/test_audit.py::test_rn31_event_keeps_every_field`
- `tests/unit/domain/test_audit.py::test_rn31_event_types_and_entity_keep_their_portuguese_values`
- `tests/unit/domain/test_audit.py::test_rn31_field_of_the_wrong_type_is_rejected`
- `tests/unit/domain/test_audit.py::test_rn31_reason_with_any_unicode_text_is_kept_as_is`
- `tests/unit/domain/test_audit.py::test_rn31_rn33_text_must_be_storable_and_encodable_in_utf8`
- `tests/unit/domain/test_transitions.py::test_rn31_author_and_reason_are_kept_as_given`
- `tests/unit/domain/test_transitions.py::test_rn31_author_at_the_limit_of_128_characters_is_accepted`
- `tests/unit/domain/test_transitions.py::test_rn31_author_limit_counts_code_points_not_bytes`
- `tests/unit/domain/test_transitions.py::test_rn31_author_that_only_contains_the_reserved_word_is_accepted`
- `tests/unit/domain/test_transitions.py::test_rn31_author_with_129_characters_is_rejected`
- `tests/unit/domain/test_transitions.py::test_rn31_reserved_engine_author_is_rejected_for_manual_actions`
- `tests/unit/domain/test_transitions.py::test_rn31_reserved_engine_author_is_rejected_ignoring_case_and_edge_spaces`
- `tests/unit/infrastructure/db/test_audit_mappers.py::test_rn31_audit_event_from_model_revalidates_the_row`
- `tests/unit/infrastructure/db/test_audit_mappers.py::test_rn31_rn33_audit_event_round_trip_keeps_every_field`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn30_rn31_rn33_model_checks_of_0005_match_the_migration`
- `tests/unit/infrastructure/test_system.py::test_rn31_identifier_generator_returns_new_uuid4_values`

## RN-32 — Trilha append-only

**ADRs:** [ADR-0003](adr/0003-postgresql-e-alembic.md), [ADR-0004](adr/0004-auditoria-append-only-com-hash-encadeado.md), [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md)

**Arquivos de código:**

- `migrations/versions/0005_results_and_audit_trail.py`
- `src/conciliacao/api/routes/audit.py`
- `src/conciliacao/application/audit.py`
- `src/conciliacao/application/manual_actions.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/domain/audit.py`
- `src/conciliacao/domain/stored_result.py`
- `src/conciliacao/infrastructure/db/models.py`
- `src/conciliacao/infrastructure/db/repositories.py`
- `src/conciliacao/infrastructure/db/unit_of_work.py`

**Testes (17):**

- `tests/contracts/unit_of_work_contract.py::AuditEventContract::test_rn32_append_only_implementations_expose_only_insert_and_read`
- `tests/contracts/unit_of_work_contract.py::AuditEventContract::test_rn32_events_are_unusable_outside_the_block`
- `tests/contracts/unit_of_work_contract.py::AuditEventContract::test_rn32_events_repository_kept_after_leaving_is_unusable`
- `tests/integration/test_audit_schema.py::test_rn32_refused_update_leaves_the_row_unchanged`
- `tests/integration/test_audit_schema.py::test_rn32_replica_role_skips_the_trigger_truncate_included`
- `tests/integration/test_audit_schema.py::test_rn32_rn34_truncate_is_refused_by_the_database`
- `tests/integration/test_audit_schema.py::test_rn32_rn34_update_and_delete_are_refused_by_the_database`
- `tests/integration/test_audit_schema.py::test_rn32_test_cleanup_empties_the_tables_and_keeps_the_protection`
- `tests/integration/test_audit_schema.py::test_rn32_update_and_delete_are_refused_even_without_matching_rows`
- `tests/integration/test_audit_schema.py::test_rn32_upgrade_head_creates_the_append_only_trigger`
- `tests/unit/api/test_audit_routes.py::test_rn32_audit_routes_are_read_only`
- `tests/unit/application/test_audit_use_cases.py::test_rn32_list_audit_events_returns_every_event_in_insertion_order`
- `tests/unit/application/test_audit_use_cases.py::test_rn32_rn33_events_are_stored_in_insertion_order`
- `tests/unit/application/test_get_reconciliation_result.py::test_rn32_reading_writes_nothing`
- `tests/unit/application/test_ports.py::test_rn32_append_only_repositories_expose_only_insert_and_read`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn30_rn32_rn33_upgrade_creates_results_and_audit_tables`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn32_rn34_downgrade_of_0005_is_refused`

## RN-33 — Hash encadeado (evidência de adulteração)

**ADRs:** [ADR-0004](adr/0004-auditoria-append-only-com-hash-encadeado.md), [ADR-0010](adr/0010-serializacao-canonica-do-hash-de-lote.md), [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md), [ADR-0020](adr/0020-exportacao-csv-segura.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md), [ADR-0023](adr/0023-interface-web-estatica-servida-pela-api.md)

**Arquivos de código:**

- `migrations/versions/0005_results_and_audit_trail.py`
- `src/conciliacao/api/csv_export.py`
- `src/conciliacao/api/mappers.py`
- `src/conciliacao/api/routes/audit.py`
- `src/conciliacao/api/routes/exports.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/audit.py`
- `src/conciliacao/application/manual_actions.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/domain/_validation.py`
- `src/conciliacao/domain/audit.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/db/models.py`
- `src/conciliacao/infrastructure/db/repositories.py`
- `src/conciliacao/infrastructure/db/unit_of_work.py`

**Testes (71):**

- `tests/contracts/unit_of_work_contract.py::AuditEventContract::test_rn33_empty_trail_has_no_event_for_verification`
- `tests/contracts/unit_of_work_contract.py::AuditEventContract::test_rn33_empty_trail_has_no_last_event`
- `tests/contracts/unit_of_work_contract.py::AuditEventContract::test_rn33_events_for_verification_are_every_event_in_insertion_order`
- `tests/contracts/unit_of_work_contract.py::AuditEventContract::test_rn33_last_event_is_the_most_recently_inserted`
- `tests/e2e/test_manual_actions_api.py::test_rn30_rn31_rn33_each_action_through_http_keeps_the_original_and_the_chain`
- `tests/e2e/test_reconciliation_api.py::test_rn30_rn31_rn33_post_then_get_results_events_and_an_intact_chain`
- `tests/e2e/test_reconciliation_api.py::test_rn33_tampered_event_appears_in_the_verification_through_http`
- `tests/e2e/test_reconciliation_api.py::test_rn33_unreadable_row_appears_as_invalid_content_through_http`
- `tests/integration/test_audit_schema.py::test_rn30_rn33_upgrade_head_creates_the_named_constraints`
- `tests/integration/test_audit_schema.py::test_rn31_rn33_event_check_rejects_invalid_value`
- `tests/integration/test_audit_schema.py::test_rn33_chain_cannot_fork_nor_repeat_in_the_database`
- `tests/integration/test_audit_schema.py::test_rn33_rn40_instant_is_stored_in_utc_with_microseconds`
- `tests/integration/test_audit_trail.py::test_rn33_chain_continues_across_transactions_and_stays_intact`
- `tests/integration/test_audit_trail.py::test_rn33_concurrent_appends_form_a_single_intact_chain`
- `tests/integration/test_audit_trail.py::test_rn33_empty_chain_in_the_database_is_intact`
- `tests/integration/test_audit_trail.py::test_rn33_offset_instant_from_the_clock_round_trips`
- `tests/integration/test_audit_trail.py::test_rn33_removing_the_last_event_is_not_detectable_by_the_chain`
- `tests/integration/test_audit_trail.py::test_rn33_rn40_event_read_back_gives_the_same_canonical_json_and_hash`
- `tests/integration/test_audit_trail.py::test_rn33_rn40_tampered_instant_at_the_limits_is_read_and_reported_as_hash_mismatch`
- `tests/integration/test_audit_trail.py::test_rn33_tampered_event_with_recomputed_hash_is_detected_at_the_next_event`
- `tests/integration/test_audit_trail.py::test_rn33_tampered_row_that_cannot_be_read_is_reported_as_invalid_content`
- `tests/integration/test_audit_trail.py::test_rn33_tampering_in_the_database_is_detected_at_the_first_inconsistent_event`
- `tests/integration/test_manual_actions.py::test_rn30_rn31_rn33_manual_action_is_stored_with_its_event_and_the_chain_stays_intact`
- `tests/integration/test_run_reconciliation.py::test_rn23_rn33_lock_keys_are_distinct`
- `tests/integration/test_unreadable_stored_records.py::test_rn33_listing_events_still_reads_instants_at_the_limits_of_utc`
- `tests/unit/api/test_audit_routes.py::test_rn33_broken_link_in_the_middle_is_reported_at_its_position`
- `tests/unit/api/test_audit_routes.py::test_rn33_chain_built_by_the_application_is_reported_intact`
- `tests/unit/api/test_audit_routes.py::test_rn33_client_recomputes_every_hash_from_the_listed_fields`
- `tests/unit/api/test_audit_routes.py::test_rn33_empty_chain_is_reported_intact`
- `tests/unit/api/test_audit_routes.py::test_rn33_events_are_listed_in_insertion_order`
- `tests/unit/api/test_audit_routes.py::test_rn33_first_event_without_genesis_hash_is_reported`
- `tests/unit/api/test_audit_routes.py::test_rn33_tampered_hash_is_reported_as_a_200_report`
- `tests/unit/api/test_audit_routes.py::test_rn33_unreadable_row_is_reported_as_invalid_content`
- `tests/unit/api/test_export_routes.py::test_rn33_rn43_audit_export_has_every_event_in_insertion_order`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_rn31_rn33_event_with_a_key_carries_the_correlation_id_of_the_first_request`
- `tests/unit/api/test_unreadable_stored_records.py::test_rn33_verification_is_not_affected_by_the_listing_error`
- `tests/unit/application/test_audit_hash.py::test_rn33_canonical_json_is_the_fixed_literal`
- `tests/unit/application/test_audit_hash.py::test_rn33_canonical_json_is_utf8_without_ascii_escapes`
- `tests/unit/application/test_audit_hash.py::test_rn33_hash_changes_with_every_field`
- `tests/unit/application/test_audit_hash.py::test_rn33_hash_does_not_depend_on_the_stored_hash`
- `tests/unit/application/test_audit_hash.py::test_rn33_hash_is_deterministic`
- `tests/unit/application/test_audit_hash.py::test_rn33_hash_is_sha256_of_previous_hash_and_canonical_json`
- `tests/unit/application/test_audit_hash.py::test_rn33_rn40_instant_is_iso_8601_utc_with_microseconds_and_z`
- `tests/unit/application/test_audit_hash.py::test_rn33_rn40_same_instant_in_another_offset_has_the_same_hash`
- `tests/unit/application/test_audit_hash.py::test_rn33_stored_hash_is_not_part_of_its_own_input`
- `tests/unit/application/test_audit_use_cases.py::test_rn31_rn33_first_event_takes_ports_values_and_the_genesis_hash`
- `tests/unit/application/test_audit_use_cases.py::test_rn32_rn33_events_are_stored_in_insertion_order`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_append_does_not_commit`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_chain_built_by_append_is_intact`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_chain_continues_across_transactions`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_empty_chain_is_intact`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_first_event_without_the_64_zeros_is_detected`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_inconsistency_before_an_unreadable_event_is_the_one_reported`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_next_event_points_to_the_hash_of_the_last_one`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_only_the_first_of_several_inconsistencies_is_reported`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_previous_hash_not_matching_the_previous_event_is_detected`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_removed_event_in_the_middle_is_detected_at_the_next_one`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_single_event_chain_is_intact`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_tampered_content_in_the_middle_is_the_first_inconsistent_event`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_tampered_event_with_recomputed_hash_breaks_the_next_link`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_unreadable_event_is_reported_as_invalid_content_at_its_position`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_unreadable_first_event_is_reported_as_invalid_content`
- `tests/unit/application/test_audit_use_cases.py::test_rn33_verify_reads_the_chain_from_the_unit_of_work`
- `tests/unit/application/test_manual_actions.py::test_rn33_manual_events_keep_the_chain_intact`
- `tests/unit/application/test_run_reconciliation.py::test_rn33_events_of_several_runs_form_an_intact_chain`
- `tests/unit/domain/test_audit.py::test_rn31_rn33_text_must_be_storable_and_encodable_in_utf8`
- `tests/unit/domain/test_audit.py::test_rn33_hashes_must_be_64_lowercase_hex_chars`
- `tests/unit/domain/test_transitions.py::test_rn30_rn33_reason_and_author_must_be_storable_text`
- `tests/unit/infrastructure/db/test_audit_mappers.py::test_rn31_rn33_audit_event_round_trip_keeps_every_field`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn30_rn31_rn33_model_checks_of_0005_match_the_migration`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn30_rn32_rn33_upgrade_creates_results_and_audit_tables`

## RN-34 — Sem exclusão física

**ADRs:** [ADR-0003](adr/0003-postgresql-e-alembic.md), [ADR-0004](adr/0004-auditoria-append-only-com-hash-encadeado.md), [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md), [ADR-0009](adr/0009-repositorios-idempotentes-e-unit-of-work.md), [ADR-0010](adr/0010-serializacao-canonica-do-hash-de-lote.md), [ADR-0011](adr/0011-tokenizador-rfc-4180-proprio-para-lotes-csv.md), [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)

**Arquivos de código:**

- `migrations/versions/0001_financial_tables.py`
- `migrations/versions/0002_batches.py`
- `migrations/versions/0003_identifier_max_length.py`
- `migrations/versions/0004_idempotency_keys.py`
- `migrations/versions/0005_results_and_audit_trail.py`
- `src/conciliacao/application/import_batch.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/domain/stored_result.py`
- `src/conciliacao/infrastructure/db/models.py`
- `src/conciliacao/infrastructure/db/repositories.py`

**Testes (10):**

- `tests/integration/test_audit_schema.py::test_rn32_rn34_truncate_is_refused_by_the_database`
- `tests/integration/test_audit_schema.py::test_rn32_rn34_update_and_delete_are_refused_by_the_database`
- `tests/integration/test_migration_schema.py::test_rn34_downgrade_is_refused_and_keeps_the_schema`
- `tests/integration/test_migration_schema.py::test_rn34_schema_has_no_cascading_delete`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn32_rn34_downgrade_of_0005_is_refused`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn34_downgrade_of_0002_refuses_to_drop_batches`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn34_downgrade_of_0003_is_refused`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn34_downgrade_refuses_to_drop_financial_data`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn34_upgrade_creates_no_cascading_delete`
- `tests/unit/infrastructure/db/test_models.py::test_rn34_no_foreign_key_deletes_in_cascade`

## RN-40 — Datas e horas

**ADRs:** [ADR-0013](adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md), [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md), [ADR-0020](adr/0020-exportacao-csv-segura.md)

**Arquivos de código:**

- `migrations/versions/0004_idempotency_keys.py`
- `migrations/versions/0005_results_and_audit_trail.py`
- `src/conciliacao/api/dependencies.py`
- `src/conciliacao/api/mappers.py`
- `src/conciliacao/api/routes/reconciliations.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/audit.py`
- `src/conciliacao/application/contracts.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/application/reconciliation.py`
- `src/conciliacao/domain/_validation.py`
- `src/conciliacao/domain/audit.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/entities.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/input_formats.py`
- `src/conciliacao/domain/reconciliation.py`
- `src/conciliacao/domain/stored_result.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/system.py`

**Testes (30):**

- `tests/integration/test_audit_schema.py::test_rn33_rn40_instant_is_stored_in_utc_with_microseconds`
- `tests/integration/test_audit_trail.py::test_rn33_rn40_event_read_back_gives_the_same_canonical_json_and_hash`
- `tests/integration/test_audit_trail.py::test_rn33_rn40_tampered_instant_at_the_limits_is_read_and_reported_as_hash_mismatch`
- `tests/integration/test_audit_trail.py::test_rn40_database_returns_the_instant_in_the_session_time_zone`
- `tests/unit/api/test_audit_routes.py::test_rn31_rn40_every_field_of_the_event_is_exposed`
- `tests/unit/api/test_audit_routes.py::test_rn40_instant_is_iso_8601_utc_with_microseconds_and_z`
- `tests/unit/api/test_contract_mapping.py::test_rn40_rn41_dates_in_other_formats_are_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn40_rn41_numeric_timestamps_are_rejected`
- `tests/unit/api/test_reconciliation_routes.py::test_rn40_rn41_any_existing_date_of_the_business_range_is_accepted`
- `tests/unit/api/test_reconciliation_routes.py::test_rn40_rn41_invalid_body_answers_422_and_runs_nothing`
- `tests/unit/application/test_audit_hash.py::test_rn33_rn40_instant_is_iso_8601_utc_with_microseconds_and_z`
- `tests/unit/application/test_audit_hash.py::test_rn33_rn40_same_instant_in_another_offset_has_the_same_hash`
- `tests/unit/application/test_audit_use_cases.py::test_rn40_naive_instant_from_the_clock_is_rejected`
- `tests/unit/application/test_run_reconciliation.py::test_rn40_reference_date_that_is_not_a_plain_date_is_rejected`
- `tests/unit/domain/test_audit.py::test_rn40_instant_in_another_offset_is_stored_in_utc`
- `tests/unit/domain/test_audit.py::test_rn40_instant_outside_the_utc_range_is_rejected`
- `tests/unit/domain/test_audit.py::test_rn40_naive_or_non_datetime_instant_is_rejected`
- `tests/unit/domain/test_contract.py::test_rn40_accepts_plain_dates_and_open_ended_validity`
- `tests/unit/domain/test_contract.py::test_rn40_rejects_valid_from_that_is_not_plain_date`
- `tests/unit/domain/test_contract.py::test_rn40_rejects_valid_until_that_is_not_plain_date`
- `tests/unit/domain/test_entities.py::test_rn40_ledger_entry_rejects_transaction_date_that_is_not_plain_date`
- `tests/unit/domain/test_entities.py::test_rn40_settlement_rejects_settlement_date_that_is_not_plain_date`
- `tests/unit/domain/test_input_formats.py::test_rn40_iso_date_is_parsed`
- `tests/unit/domain/test_stored_result.py::test_rn30_rn40_field_of_the_wrong_type_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn40_rn41_date_outside_the_strict_iso_format_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn40_rn41_date_that_does_not_exist_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn40_rn41_valid_iso_dates_inside_the_business_range_are_read`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn40_settlement_date_is_validated`
- `tests/unit/infrastructure/db/test_audit_mappers.py::test_rn40_instant_read_in_another_offset_comes_back_in_utc`
- `tests/unit/infrastructure/test_system.py::test_rn40_system_clock_returns_an_aware_utc_instant`

## RN-41 — Validação de entrada

**ADRs:** [ADR-0003](adr/0003-postgresql-e-alembic.md), [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md), [ADR-0009](adr/0009-repositorios-idempotentes-e-unit-of-work.md), [ADR-0011](adr/0011-tokenizador-rfc-4180-proprio-para-lotes-csv.md), [ADR-0012](adr/0012-borda-http-corpo-em-streaming-problem-details-e-correlation-id.md), [ADR-0013](adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md), [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md), [ADR-0020](adr/0020-exportacao-csv-segura.md), [ADR-0021](adr/0021-configuracao-health-checks-e-docker.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md), [ADR-0023](adr/0023-interface-web-estatica-servida-pela-api.md)

**Arquivos de código:**

- `migrations/versions/0001_financial_tables.py`
- `migrations/versions/0003_identifier_max_length.py`
- `migrations/versions/0005_results_and_audit_trail.py`
- `src/conciliacao/api/app.py`
- `src/conciliacao/api/dependencies.py`
- `src/conciliacao/api/errors.py`
- `src/conciliacao/api/main.py`
- `src/conciliacao/api/mappers.py`
- `src/conciliacao/api/routes/audit.py`
- `src/conciliacao/api/routes/batches.py`
- `src/conciliacao/api/routes/contracts.py`
- `src/conciliacao/api/routes/exports.py`
- `src/conciliacao/api/routes/health.py`
- `src/conciliacao/api/routes/manual_actions.py`
- `src/conciliacao/api/routes/reconciliations.py`
- `src/conciliacao/api/routes/ui.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/api/settings.py`
- `src/conciliacao/domain/_validation.py`
- `src/conciliacao/domain/contract.py`
- `src/conciliacao/domain/entities.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/input_formats.py`
- `src/conciliacao/infrastructure/csv/__init__.py`
- `src/conciliacao/infrastructure/csv/batch_reader.py`
- `src/conciliacao/infrastructure/db/mappers.py`
- `src/conciliacao/infrastructure/db/models.py`

**Testes (286):**

- `tests/e2e/test_batches_api.py::test_rn41_file_above_the_limit_answers_413_and_writes_nothing`
- `tests/e2e/test_batches_api.py::test_rn41_invalid_file_answers_422_with_errors_and_writes_nothing`
- `tests/e2e/test_batches_api.py::test_rn41_transaction_id_above_128_characters_answers_422_and_writes_nothing`
- `tests/e2e/test_batches_api.py::test_rn41_transaction_id_of_128_characters_is_stored`
- `tests/e2e/test_contracts_api.py::test_rn17_rn41_day_count_above_the_business_ceiling_answers_422_never_500`
- `tests/e2e/test_contracts_api.py::test_rn17_rn41_day_counts_at_the_business_ceiling_are_stored_and_read_back`
- `tests/e2e/test_contracts_api.py::test_rn41_largest_money_terms_of_numeric_18_2_are_stored_and_read_back`
- `tests/e2e/test_contracts_api.py::test_rn41_lone_surrogate_in_source_answers_422_never_500`
- `tests/e2e/test_contracts_api.py::test_rn41_source_longer_than_128_characters_answers_422_and_stores_nothing`
- `tests/integration/test_audit_schema.py::test_rn12_rn30_rn41_result_check_rejects_invalid_value`
- `tests/integration/test_constraints.py::test_rn01_rn41_database_silently_rounds_extra_decimal_places_on_direct_insert`
- `tests/integration/test_constraints.py::test_rn02_rn04_rn05_rn17_rn41_check_constraint_accepts_limit_value`
- `tests/integration/test_constraints.py::test_rn02_rn04_rn05_rn17_rn41_check_constraint_rejects_invalid_value`
- `tests/integration/test_constraints.py::test_rn41_amount_above_numeric_18_2_is_rejected_not_truncated`
- `tests/integration/test_constraints.py::test_rn41_identifier_above_128_characters_is_rejected_by_the_database`
- `tests/integration/test_constraints.py::test_rn41_identifier_of_128_characters_is_stored_unchanged`
- `tests/integration/test_constraints.py::test_rn41_identifier_with_trailing_spaces_beyond_128_is_rejected_not_truncated`
- `tests/integration/test_constraints.py::test_rn41_largest_numeric_18_2_amount_is_stored_exactly`
- `tests/integration/test_migration_schema.py::test_rn02_rn04_rn05_rn17_rn20_rn41_upgrade_head_creates_named_check_constraints`
- `tests/integration/test_migration_schema.py::test_rn20_rn21_rn41_upgrade_head_creates_the_financial_tables`
- `tests/integration/test_migration_schema.py::test_rn21_rn41_models_match_the_migrated_schema`
- `tests/integration/test_round_trip.py::test_rn01_rn02_rn41_ledger_entry_round_trip_is_unchanged`
- `tests/integration/test_round_trip.py::test_rn41_money_above_numeric_18_2_is_rejected_by_the_database`
- `tests/integration/test_sqlalchemy_unit_of_work.py::test_rn21_rn41_check_violation_with_existing_key_is_not_reported_as_conflict`
- `tests/integration/test_sqlalchemy_unit_of_work.py::test_rn41_amount_above_numeric_18_2_is_rejected_by_add_itself`
- `tests/integration/test_sqlalchemy_unit_of_work.py::test_rn41_check_violation_is_not_reported_as_conflict`
- `tests/unit/api/test_audit_routes.py::test_rn41_any_query_parameter_answers_422`
- `tests/unit/api/test_batches_route.py::test_rn41_body_above_the_limit_answers_413`
- `tests/unit/api/test_batches_route.py::test_rn41_body_above_the_limit_answers_413_before_a_repeated_query_parameter`
- `tests/unit/api/test_batches_route.py::test_rn41_body_larger_than_its_declared_content_length_is_cut_while_streaming`
- `tests/unit/api/test_batches_route.py::test_rn41_body_of_exactly_the_limit_is_accepted`
- `tests/unit/api/test_batches_route.py::test_rn41_body_without_content_length_is_cut_while_streaming`
- `tests/unit/api/test_batches_route.py::test_rn41_content_type_other_than_text_csv_answers_415`
- `tests/unit/api/test_batches_route.py::test_rn41_declared_content_length_above_the_limit_answers_413_without_reading`
- `tests/unit/api/test_batches_route.py::test_rn41_declared_content_length_equal_to_the_limit_gives_no_early_413`
- `tests/unit/api/test_batches_route.py::test_rn41_declared_content_length_with_leading_zeros_is_its_value`
- `tests/unit/api/test_batches_route.py::test_rn41_declared_content_length_with_thousands_of_digits_answers_413_without_reading`
- `tests/unit/api/test_batches_route.py::test_rn41_errors_are_listed_up_to_the_ceiling_of_1001_items`
- `tests/unit/api/test_batches_route.py::test_rn41_file_problem_without_line_has_null_line_and_field`
- `tests/unit/api/test_batches_route.py::test_rn41_invalid_file_answers_422_with_every_issue`
- `tests/unit/api/test_batches_route.py::test_rn41_invalid_query_answers_422`
- `tests/unit/api/test_batches_route.py::test_rn41_media_type_parameters_are_ignored`
- `tests/unit/api/test_batches_route.py::test_rn41_repeated_query_parameter_answers_422`
- `tests/unit/api/test_batches_route.py::test_rn41_repeated_query_parameter_with_a_valid_body_answers_422_and_reads_it_once`
- `tests/unit/api/test_batches_route.py::test_rn41_source_of_128_characters_in_the_query_is_accepted`
- `tests/unit/api/test_batches_route.py::test_rn41_source_of_129_characters_in_the_query_answers_422`
- `tests/unit/api/test_batches_route.py::test_rn41_wrong_media_type_answers_415_before_a_repeated_query_parameter`
- `tests/unit/api/test_batches_route.py::test_rn41_wrong_media_type_answers_415_before_an_invalid_query`
- `tests/unit/api/test_contract_mapping.py::test_rn01_rn41_money_term_outside_the_strict_format_is_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn01_rn41_text_fields_reject_other_json_types`
- `tests/unit/api/test_contract_mapping.py::test_rn04_rn41_fee_rate_outside_the_strict_format_is_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn17_rn41_day_counts_above_the_business_ceiling_are_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn17_rn41_day_counts_from_zero_to_the_business_ceiling_are_accepted`
- `tests/unit/api/test_contract_mapping.py::test_rn17_rn41_day_counts_reject_bool_float_and_text`
- `tests/unit/api/test_contract_mapping.py::test_rn20_rn41_invalid_source_is_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn40_rn41_dates_in_other_formats_are_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn40_rn41_numeric_timestamps_are_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn41_date_that_does_not_exist_is_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn41_dates_outside_the_business_range_are_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn41_errors_never_carry_the_value_sent`
- `tests/unit/api/test_contract_mapping.py::test_rn41_required_field_missing_is_rejected`
- `tests/unit/api/test_contract_mapping.py::test_rn41_schema_is_frozen`
- `tests/unit/api/test_contract_mapping.py::test_rn41_source_of_128_characters_is_accepted`
- `tests/unit/api/test_contract_mapping.py::test_rn41_unknown_field_is_rejected`
- `tests/unit/api/test_contracts_route.py::test_rn01_rn41_json_types_are_strict_through_the_api`
- `tests/unit/api/test_contracts_route.py::test_rn17_rn41_day_count_above_the_business_ceiling_answers_422_without_echo`
- `tests/unit/api/test_contracts_route.py::test_rn17_rn41_day_count_at_the_bounds_of_the_business_range_is_accepted`
- `tests/unit/api/test_contracts_route.py::test_rn41_any_query_parameter_answers_422`
- `tests/unit/api/test_contracts_route.py::test_rn41_body_above_64_kib_answers_413_before_a_query_parameter`
- `tests/unit/api/test_contracts_route.py::test_rn41_body_above_64_kib_answers_413_before_malformed_json`
- `tests/unit/api/test_contracts_route.py::test_rn41_body_that_is_not_a_json_object_answers_422_with_a_fixed_text`
- `tests/unit/api/test_contracts_route.py::test_rn41_body_that_is_not_an_object_answers_422`
- `tests/unit/api/test_contracts_route.py::test_rn41_content_type_other_than_json_answers_415`
- `tests/unit/api/test_contracts_route.py::test_rn41_contract_dates_at_the_bounds_of_the_business_range_are_accepted`
- `tests/unit/api/test_contracts_route.py::test_rn41_contract_dates_outside_the_business_range_answer_422_without_echo`
- `tests/unit/api/test_contracts_route.py::test_rn41_declared_content_length_above_64_kib_answers_413_without_reading`
- `tests/unit/api/test_contracts_route.py::test_rn41_declared_content_length_of_exactly_64_kib_gives_no_early_413`
- `tests/unit/api/test_contracts_route.py::test_rn41_empty_body_answers_422`
- `tests/unit/api/test_contracts_route.py::test_rn41_every_repeated_key_is_named_in_alphabetical_order`
- `tests/unit/api/test_contracts_route.py::test_rn41_invalid_body_answers_422_problem_details`
- `tests/unit/api/test_contracts_route.py::test_rn41_invalid_json_answers_422_without_echo`
- `tests/unit/api/test_contracts_route.py::test_rn41_invalid_values_are_never_echoed`
- `tests/unit/api/test_contracts_route.py::test_rn41_json_body_larger_than_its_declared_content_length_is_cut_while_streaming`
- `tests/unit/api/test_contracts_route.py::test_rn41_json_body_of_exactly_64_kib_is_accepted`
- `tests/unit/api/test_contracts_route.py::test_rn41_json_body_one_byte_above_64_kib_answers_413`
- `tests/unit/api/test_contracts_route.py::test_rn41_json_body_that_is_not_utf8_answers_422`
- `tests/unit/api/test_contracts_route.py::test_rn41_json_body_without_content_length_is_cut_while_streaming`
- `tests/unit/api/test_contracts_route.py::test_rn41_json_media_type_parameters_are_ignored`
- `tests/unit/api/test_contracts_route.py::test_rn41_json_the_decoder_refuses_answers_422_never_500`
- `tests/unit/api/test_contracts_route.py::test_rn41_largest_amount_of_numeric_18_2_is_accepted_in_money_terms`
- `tests/unit/api/test_contracts_route.py::test_rn41_lone_surrogate_in_an_unknown_key_answers_422`
- `tests/unit/api/test_contracts_route.py::test_rn41_lone_surrogate_in_any_other_text_field_answers_422_and_stores_nothing`
- `tests/unit/api/test_contracts_route.py::test_rn41_lone_surrogate_in_source_answers_422_and_stores_nothing`
- `tests/unit/api/test_contracts_route.py::test_rn41_nbsp_and_nul_in_terms_and_currency_answer_422_without_echo`
- `tests/unit/api/test_contracts_route.py::test_rn41_other_json_media_type_answers_415_even_with_malformed_json`
- `tests/unit/api/test_contracts_route.py::test_rn41_post_contracts_documents_its_json_body_in_openapi`
- `tests/unit/api/test_contracts_route.py::test_rn41_query_parameter_value_is_never_echoed`
- `tests/unit/api/test_contracts_route.py::test_rn41_repeated_key_in_a_nested_object_is_rejected`
- `tests/unit/api/test_contracts_route.py::test_rn41_repeated_key_with_an_equal_valid_value_is_still_rejected`
- `tests/unit/api/test_contracts_route.py::test_rn41_repeated_top_level_key_answers_422_naming_only_the_key`
- `tests/unit/api/test_contracts_route.py::test_rn41_unknown_field_answers_422`
- `tests/unit/api/test_contracts_route.py::test_rn41_wrong_media_type_answers_415_before_413`
- `tests/unit/api/test_contracts_route.py::test_rn41_wrong_media_type_answers_415_before_an_unknown_query_parameter`
- `tests/unit/api/test_export_routes.py::test_rn41_rn42_export_takes_no_query_parameters`
- `tests/unit/api/test_health_routes.py::test_rn41_health_checks_take_no_query_parameters`
- `tests/unit/api/test_main.py::test_rn41_main_fails_without_the_password_with_an_invalid_upload_limit`
- `tests/unit/api/test_main.py::test_rn41_main_injects_the_configured_upload_limit`
- `tests/unit/api/test_main.py::test_rn41_main_uses_10_mib_when_the_upload_limit_is_not_set`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_rn41_openapi_documents_each_action`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_rn41_order_of_the_checks`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn41_resolution_to_pendente_or_duplicado_answers_422_of_the_body_before_any_effect`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn41_rn42_input_the_domain_refuses_answers_422_without_echo`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_any_query_parameter_answers_422`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_body_that_is_not_a_json_object_answers_422`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_content_type_other_than_json_answers_415`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_get_by_id_that_is_not_a_uuid_answers_422_without_echo`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_get_by_id_with_a_query_parameter_answers_422_before_the_id`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_invalid_body_answers_422_and_writes_nothing`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_invalid_values_of_the_body_are_never_echoed`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_json_body_of_exactly_64_kib_is_accepted`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_json_body_one_byte_above_64_kib_answers_413`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_repeated_key_answers_422_naming_only_the_key`
- `tests/unit/api/test_manual_action_routes.py::test_rn41_result_id_that_is_not_a_uuid_answers_422_without_echo`
- `tests/unit/api/test_reconciliation_routes.py::test_rn40_rn41_any_existing_date_of_the_business_range_is_accepted`
- `tests/unit/api/test_reconciliation_routes.py::test_rn40_rn41_invalid_body_answers_422_and_runs_nothing`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_any_query_parameter_answers_422_and_runs_nothing`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_body_above_64_kib_answers_413_before_a_query_parameter`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_body_that_is_not_a_json_object_answers_422`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_content_type_other_than_json_answers_415`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_csv_entry_outside_the_business_date_range_is_rejected_at_import`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_get_results_with_a_query_parameter_answers_422`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_invalid_reference_date_is_never_echoed`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_json_body_of_exactly_64_kib_is_accepted`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_json_body_one_byte_above_64_kib_answers_413_and_runs_nothing`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_json_media_type_parameters_are_ignored`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_json_the_decoder_refuses_answers_422_without_echo`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_post_reconciliations_documents_its_json_body_in_openapi`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_query_parameter_answers_422_before_an_invalid_body`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_repeated_key_answers_422_naming_only_the_key`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_repeated_key_with_equal_values_is_still_rejected`
- `tests/unit/api/test_reconciliation_routes.py::test_rn41_wrong_media_type_answers_415_before_413`
- `tests/unit/api/test_settings.py::test_rn41_ceiling_is_100_mib_and_the_same_as_the_app_ceiling`
- `tests/unit/api/test_settings.py::test_rn41_ceiling_message_does_not_echo_the_value`
- `tests/unit/api/test_settings.py::test_rn41_default_max_upload_bytes_is_the_csv_reader_default`
- `tests/unit/api/test_settings.py::test_rn41_invalid_max_upload_bytes_fails_with_a_fixed_message`
- `tests/unit/api/test_settings.py::test_rn41_invalid_max_upload_bytes_message_does_not_echo_the_value`
- `tests/unit/api/test_settings.py::test_rn41_max_upload_bytes_defaults_to_10_mib`
- `tests/unit/api/test_settings.py::test_rn41_max_upload_bytes_is_read_from_the_environment`
- `tests/unit/api/test_ui_routes.py::test_rn41_query_parameters_are_refused_with_422_as_in_the_other_routes`
- `tests/unit/api/test_ui_routes.py::test_rn41_query_refused_under_the_interface_still_carries_the_security_headers`
- `tests/unit/api/test_upload_limit.py::test_rn41_a_limit_above_10_mib_also_reaches_the_csv_reader`
- `tests/unit/api/test_upload_limit.py::test_rn41_body_above_a_configured_limit_answers_413`
- `tests/unit/api/test_upload_limit.py::test_rn41_body_of_exactly_a_configured_limit_is_accepted`
- `tests/unit/api/test_upload_limit.py::test_rn41_create_app_accepts_a_limit_at_the_edges`
- `tests/unit/api/test_upload_limit.py::test_rn41_create_app_refuses_a_limit_outside_1_to_100_mib`
- `tests/unit/api/test_upload_limit.py::test_rn41_wiring_parser_checks_the_configured_limit`
- `tests/unit/api/test_upload_limit.py::test_rn41_without_a_configured_limit_the_app_uses_10_mib`
- `tests/unit/domain/test_batch_validation_error.py::test_rn41_batch_validation_error_issues_cannot_be_replaced`
- `tests/unit/domain/test_batch_validation_error.py::test_rn41_batch_validation_error_keeps_every_issue_in_order_as_a_tuple`
- `tests/unit/domain/test_batch_validation_error.py::test_rn41_batch_validation_error_keeps_issues_and_message_when_copied_or_pickled`
- `tests/unit/domain/test_batch_validation_error.py::test_rn41_batch_validation_error_message_has_count_line_field_and_reason`
- `tests/unit/domain/test_batch_validation_error.py::test_rn41_batch_validation_error_message_lists_at_most_20_issues_but_keeps_all`
- `tests/unit/domain/test_batch_validation_error.py::test_rn41_batch_validation_error_requires_at_least_one_issue`
- `tests/unit/domain/test_batch_validation_error.py::test_rn41_batch_validation_issue_is_immutable`
- `tests/unit/domain/test_contract.py::test_rn41_rejects_empty_or_non_str_source`
- `tests/unit/domain/test_entities.py::test_rn41_ledger_entry_leaves_positive_amount_check_to_the_boundary`
- `tests/unit/domain/test_entities.py::test_rn41_ledger_entry_rejects_empty_or_non_str_required_field`
- `tests/unit/domain/test_entities.py::test_rn41_settlement_leaves_positive_amount_check_to_the_boundary`
- `tests/unit/domain/test_entities.py::test_rn41_settlement_rejects_empty_or_non_str_required_field`
- `tests/unit/domain/test_input_formats.py::test_rn20_rn41_invalid_source_problems_are_reported_together`
- `tests/unit/domain/test_input_formats.py::test_rn41_amount_above_16_integer_digits_is_rejected`
- `tests/unit/domain/test_input_formats.py::test_rn41_amount_accepts_digits_with_up_to_two_places`
- `tests/unit/domain/test_input_formats.py::test_rn41_amount_rejects_texts_outside_the_strict_format`
- `tests/unit/domain/test_input_formats.py::test_rn41_amount_rejects_zero_when_not_allowed`
- `tests/unit/domain/test_input_formats.py::test_rn41_characters_outside_the_bmp_are_not_surrogates`
- `tests/unit/domain/test_input_formats.py::test_rn41_date_that_does_not_exist_outside_the_range_reports_nonexistence`
- `tests/unit/domain/test_input_formats.py::test_rn41_fee_rate_rejects_texts_outside_the_strict_format`
- `tests/unit/domain/test_input_formats.py::test_rn41_input_format_error_message_is_its_reason`
- `tests/unit/domain/test_input_formats.py::test_rn41_iso_date_inside_the_business_range_is_accepted`
- `tests/unit/domain/test_input_formats.py::test_rn41_iso_date_outside_the_business_range_is_rejected_without_echo`
- `tests/unit/domain/test_input_formats.py::test_rn41_iso_date_rejects_other_formats`
- `tests/unit/domain/test_input_formats.py::test_rn41_iso_date_that_does_not_exist_is_rejected`
- `tests/unit/domain/test_input_formats.py::test_rn41_source_with_a_lone_surrogate_is_rejected`
- `tests/unit/domain/test_input_formats.py::test_rn41_surrogate_is_reported_with_the_other_source_problems`
- `tests/unit/domain/test_input_formats.py::test_rn41_valid_source_has_no_problems`
- `tests/unit/domain/test_stored_result.py::test_rn10_rn41_key_parts_must_not_be_blank`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn01_rn41_valid_amounts_are_read_exactly`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_rn41_field_limit_keeps_record_boundaries_and_lines`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_rn41_file_without_records_is_a_batch_validation_issue`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn20_rn41_source_and_size_issues_are_reported_together`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn40_rn41_date_outside_the_strict_iso_format_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn40_rn41_date_that_does_not_exist_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn40_rn41_valid_iso_dates_inside_the_business_range_are_read`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_amount_above_numeric_18_2_is_rejected_not_truncated`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_amount_limit_matches_the_money_column_of_the_database`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_amount_outside_the_strict_format_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_blank_first_line_is_the_header`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_blank_lines_in_the_middle_keep_their_number_of_fields`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_bytes_that_are_not_utf8_are_rejected_with_the_offset`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_ceiling_is_1000_issues`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_character_after_a_closing_quote_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_column_of_the_other_batch_type_is_unknown`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_columns_may_come_in_any_order`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_crlf_and_cr_count_as_one_line_each`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_data_record_with_33_fields_is_a_single_issue`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_data_record_with_exactly_32_fields_is_read_as_a_field_count_issue`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_default_maximum_size_applies_when_not_given`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_default_maximum_size_is_10_mib`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_doubled_quote_at_the_end_of_the_file_is_an_unterminated_field`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_empty_file_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_empty_line_in_the_middle_is_a_row_with_a_wrong_number_of_fields`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_empty_lines_in_the_middle_respect_the_ceiling`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_empty_required_ledger_field_is_rejected_with_line_and_field`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_empty_required_settlement_field_is_rejected_with_line_and_field`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_empty_settlement_gross_amount_is_none`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_every_issue_of_the_file_is_reported_together_in_file_and_column_order`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_exactly_1000_issues_are_all_listed_without_the_final_item`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_field_limit_is_32`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_fields_above_the_limit_are_not_materialized`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_file_exactly_at_the_maximum_size_is_accepted`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_file_one_byte_above_the_maximum_size_is_rejected_before_decoding`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_file_without_header_is_rejected_on_line_1`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_first_quote_problem_wins_over_the_field_limit`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_header_errors_stop_the_reading_of_the_rows`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_header_is_case_sensitive`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_header_issues_are_on_line_1_even_when_the_header_spans_lines`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_header_with_33_columns_is_one_issue_and_stops_the_reading`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_header_with_exactly_32_columns_is_checked_as_a_header`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_header_with_thousands_of_columns_is_one_issue`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_id_with_only_unicode_spaces_rejects_the_batch`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_identifier_limit_is_128`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_invalid_utf8_offset_counts_the_bom_bytes`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_issue_messages_never_echo_field_content`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_last_line_without_line_break_is_read`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_line_is_the_physical_line_where_the_record_starts_after_multiline_fields`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_line_with_millions_of_separators_is_rejected_in_bounded_memory`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_lines_after_a_run_of_empty_lines_are_numbered_right`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_long_quoted_field_of_doubled_quotes_is_read_in_bounded_memory`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_long_unterminated_field_of_doubled_quotes_is_rejected_in_bounded_memory`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_missing_required_ledger_column_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_missing_required_settlement_column_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_multiline_record_with_an_error_reports_its_first_line`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_nul_does_not_break_line_numbering`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_nul_in_a_data_field_is_rejected_with_line_and_field`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_nul_in_a_header_column_is_reported_by_position`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_nul_in_the_optional_settlement_gross_amount_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_nul_in_the_source_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_one_issue_above_the_ceiling_lists_1000_and_the_final_item`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_quote_error_in_a_row_does_not_hide_errors_of_other_rows`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_quote_error_in_the_header_stops_the_reading_of_the_rows`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_quote_inside_an_unquoted_field_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_quoted_field_followed_by_characters_after_the_limit_stays_in_the_record`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_reading_recovers_after_a_record_above_the_field_limit`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_reading_stops_when_the_ceiling_is_exceeded`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_record_above_the_limit_ending_in_cr_keeps_the_next_line`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_repeated_column_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_repeated_optional_gross_amount_column_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_row_with_another_number_of_fields_is_rejected`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_row_with_several_issues_is_cut_at_the_ceiling`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_separate_groups_of_blank_lines_in_the_middle_are_each_reported_once`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_settlement_amounts_are_validated`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_settlement_date_outside_the_business_range_is_a_batch_issue`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_settlement_gross_amount_column_is_optional`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_settlement_identifiers_above_128_characters_are_issues`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_settlement_identifiers_of_128_characters_are_accepted`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_source_of_128_characters_is_accepted`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_source_of_129_characters_is_a_source_issue`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_space_after_the_closing_quote_of_the_last_field_without_line_break`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_transaction_date_outside_the_business_range_is_a_batch_issue`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_transaction_id_of_128_characters_is_accepted`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_transaction_id_of_129_characters_is_an_issue`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_unknown_column_is_rejected_without_echoing_its_name`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_unterminated_quote_after_the_field_limit_swallows_the_rest_of_the_file`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_unterminated_quote_in_the_first_record_is_not_reported_as_an_empty_file`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_unterminated_quote_is_reported_on_the_line_where_the_record_starts`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_unterminated_quote_on_a_trailing_blank_line_is_not_ignored`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn41_zero_amount_is_rejected`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn41_ledger_entry_from_model_revalidates_required_fields`
- `tests/unit/infrastructure/db/test_mappers.py::test_rn41_settlement_from_model_revalidates_required_fields`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn21_rn41_upgrade_declares_named_constraint`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn02_rn04_rn05_rn17_rn20_rn41_model_checks_match_the_migration`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn41_identifier_columns_keep_their_type_and_are_not_truncated`
- `tests/unit/infrastructure/db/test_migrations_offline.py::test_rn41_upgrade_uses_fixed_numeric_storage`
- `tests/unit/infrastructure/db/test_models.py::test_rn02_rn04_rn05_rn17_rn20_rn41_check_constraints_are_named`
- `tests/unit/infrastructure/db/test_models.py::test_rn20_rn21_rn41_metadata_declares_only_the_financial_tables`
- `tests/unit/infrastructure/db/test_models.py::test_rn41_monetary_and_rate_columns_use_fixed_numeric_storage`

## RN-42 — Erros tipados

**ADRs:** [ADR-0009](adr/0009-repositorios-idempotentes-e-unit-of-work.md), [ADR-0012](adr/0012-borda-http-corpo-em-streaming-problem-details-e-correlation-id.md), [ADR-0013](adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md), [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md), [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md), [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md), [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md), [ADR-0020](adr/0020-exportacao-csv-segura.md), [ADR-0021](adr/0021-configuracao-health-checks-e-docker.md), [ADR-0023](adr/0023-interface-web-estatica-servida-pela-api.md)

**Arquivos de código:**

- `src/conciliacao/api/correlation.py`
- `src/conciliacao/api/errors.py`
- `src/conciliacao/api/routes/batches.py`
- `src/conciliacao/api/routes/contracts.py`
- `src/conciliacao/api/routes/exports.py`
- `src/conciliacao/api/routes/manual_actions.py`
- `src/conciliacao/api/routes/reconciliations.py`
- `src/conciliacao/api/schemas.py`
- `src/conciliacao/application/ports.py`
- `src/conciliacao/domain/errors.py`
- `src/conciliacao/domain/money.py`
- `src/conciliacao/domain/settlement_calendar.py`
- `src/conciliacao/infrastructure/csv/batch_reader.py`

**Testes (59):**

- `tests/e2e/test_exports_api.py::test_rn42_export_with_an_unreadable_row_answers_the_own_500`
- `tests/e2e/test_health_api.py::test_rn42_ready_answers_503_when_the_database_refuses_the_connection`
- `tests/e2e/test_reconciliation_api.py::test_rn42_listing_events_with_an_unreadable_row_answers_its_own_500`
- `tests/e2e/test_reconciliation_api.py::test_rn42_reading_an_unreadable_result_answers_its_own_500`
- `tests/integration/test_database_probe.py::test_rn42_ping_turns_a_refused_connection_into_database_unavailable`
- `tests/integration/test_unreadable_stored_records.py::test_rn42_finding_an_unreadable_result_by_id_raises_unreadable_stored_record`
- `tests/integration/test_unreadable_stored_records.py::test_rn42_listing_events_with_an_unreadable_row_raises_unreadable_stored_record`
- `tests/integration/test_unreadable_stored_records.py::test_rn42_listing_results_with_an_unreadable_row_raises_unreadable_stored_record`
- `tests/unit/api/test_batches_route.py::test_rn42_500_also_has_a_correlation_id`
- `tests/unit/api/test_batches_route.py::test_rn42_correlation_id_sent_by_the_client_is_ignored`
- `tests/unit/api/test_batches_route.py::test_rn42_every_request_is_logged_with_its_correlation_id`
- `tests/unit/api/test_batches_route.py::test_rn42_every_response_has_a_new_correlation_id`
- `tests/unit/api/test_batches_route.py::test_rn42_logs_never_echo_batch_content`
- `tests/unit/api/test_batches_route.py::test_rn42_unexpected_error_answers_500_without_internals_and_is_logged`
- `tests/unit/api/test_batches_route.py::test_rn42_unknown_route_answers_problem_details`
- `tests/unit/api/test_batches_route.py::test_rn42_wrong_method_answers_problem_details`
- `tests/unit/api/test_contracts_route.py::test_rn42_control_characters_of_a_query_parameter_name_are_escaped`
- `tests/unit/api/test_contracts_route.py::test_rn42_domain_errors_of_the_contract_answer_422_without_their_message`
- `tests/unit/api/test_contracts_route.py::test_rn42_every_contract_response_has_a_new_correlation_id`
- `tests/unit/api/test_contracts_route.py::test_rn42_literal_backslash_in_a_name_is_escaped`
- `tests/unit/api/test_contracts_route.py::test_rn42_logs_never_echo_the_values_sent`
- `tests/unit/api/test_contracts_route.py::test_rn42_lone_surrogate_in_a_repeated_key_name_is_escaped_in_the_detail`
- `tests/unit/api/test_contracts_route.py::test_rn42_long_body_key_is_truncated_and_its_control_characters_escaped`
- `tests/unit/api/test_contracts_route.py::test_rn42_long_query_parameter_name_is_truncated_to_64_characters`
- `tests/unit/api/test_contracts_route.py::test_rn42_long_repeated_key_is_truncated`
- `tests/unit/api/test_contracts_route.py::test_rn42_name_of_exactly_64_characters_is_not_truncated`
- `tests/unit/api/test_contracts_route.py::test_rn42_non_printable_characters_of_a_name_are_escaped`
- `tests/unit/api/test_correlation.py::test_rn42_error_after_the_response_started_is_logged_and_propagated`
- `tests/unit/api/test_export_routes.py::test_rn41_rn42_export_takes_no_query_parameters`
- `tests/unit/api/test_export_routes.py::test_rn42_rn43_openapi_documents_the_csv_200_and_the_problem_details_errors`
- `tests/unit/api/test_export_routes.py::test_rn42_unreadable_stored_row_answers_the_own_500_and_no_csv`
- `tests/unit/api/test_health_routes.py::test_rn42_ready_answers_503_problem_details_with_a_fixed_text`
- `tests/unit/api/test_health_routes.py::test_rn42_ready_logs_only_the_error_types`
- `tests/unit/api/test_health_routes.py::test_rn42_unexpected_probe_error_is_the_generic_500`
- `tests/unit/api/test_manual_action_routes.py::test_rn22_rn42_unreadable_result_answers_its_own_500_and_leaves_the_key_free`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn41_rn42_input_the_domain_refuses_answers_422_without_echo`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn42_forbidden_transition_answers_409_with_a_fixed_text`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn42_result_that_is_no_longer_current_answers_409_with_the_neutral_text`
- `tests/unit/api/test_manual_action_routes.py::test_rn30_rn42_unknown_result_answers_404_without_echoing_the_id`
- `tests/unit/api/test_reconciliation_routes.py::test_rn30_rn42_stale_result_answers_409_with_a_fixed_text_and_stores_nothing`
- `tests/unit/api/test_ui_routes.py::test_rn42_unknown_names_and_path_traversal_are_404_problem_details`
- `tests/unit/api/test_unreadable_stored_records.py::test_rn42_error_message_names_only_the_kind_and_the_id`
- `tests/unit/api/test_unreadable_stored_records.py::test_rn42_unreadable_stored_row_answers_500_with_a_fixed_text_of_its_own`
- `tests/unit/domain/test_audit.py::test_rn42_invalid_audit_event_error_is_a_domain_error`
- `tests/unit/domain/test_batch.py::test_rn42_invalid_batch_error_is_a_domain_error`
- `tests/unit/domain/test_batch_validation_error.py::test_rn42_batch_validation_error_is_a_domain_error`
- `tests/unit/domain/test_contract.py::test_rn42_contract_errors_are_domain_errors`
- `tests/unit/domain/test_contract.py::test_rn42_invalid_fee_rate_is_an_invalid_contract_error`
- `tests/unit/domain/test_entities.py::test_rn42_entity_errors_are_domain_errors`
- `tests/unit/domain/test_matching.py::test_rn42_matching_errors_are_domain_errors`
- `tests/unit/domain/test_money.py::test_rn01_rn42_rejects_amount_not_representable_with_two_places`
- `tests/unit/domain/test_money.py::test_rn03_rn42_round_half_even_rejects_value_not_representable_with_two_places`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_rn42_add_days_out_of_date_range_raises_domain_error`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_rn42_add_days_out_of_range_chains_the_original_overflow`
- `tests/unit/domain/test_settlement_calendar.py::test_rn17_rn42_expected_date_with_absurd_settlement_days_raises_domain_error`
- `tests/unit/domain/test_settlement_calendar.py::test_rn42_date_out_of_range_error_is_a_domain_error`
- `tests/unit/domain/test_stored_result.py::test_rn42_result_errors_are_domain_errors`
- `tests/unit/domain/test_transitions.py::test_rn42_new_errors_are_domain_errors`
- `tests/unit/infrastructure/csv/test_batch_reader.py::test_rn42_domain_rejection_of_a_record_becomes_an_issue_without_echoing_content`

## RN-43 — Exportação segura de CSV

**ADRs:** [ADR-0020](adr/0020-exportacao-csv-segura.md), [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md), [ADR-0023](adr/0023-interface-web-estatica-servida-pela-api.md)

**Arquivos de código:**

- `src/conciliacao/api/csv_export.py`
- `src/conciliacao/api/routes/exports.py`

**Testes (31):**

- `tests/e2e/test_exports_api.py::test_rn43_audit_export_end_to_end_protects_reason_and_author_written_through_the_api`
- `tests/e2e/test_exports_api.py::test_rn43_empty_database_exports_only_the_headers`
- `tests/e2e/test_exports_api.py::test_rn43_results_export_end_to_end_protects_texts_written_through_the_api`
- `tests/unit/api/test_csv_export.py::test_rn43_audit_event_columns_mirror_the_json_listing`
- `tests/unit/api/test_csv_export.py::test_rn43_audit_events_export_writes_each_field_as_in_the_json`
- `tests/unit/api/test_csv_export.py::test_rn43_dangerous_character_in_the_middle_of_a_text_cell_is_not_prefixed`
- `tests/unit/api/test_csv_export.py::test_rn43_dangerous_prefixes_are_exactly_the_ones_of_the_rule`
- `tests/unit/api/test_csv_export.py::test_rn43_empty_export_has_only_the_header`
- `tests/unit/api/test_csv_export.py::test_rn43_enum_values_never_need_the_prefix`
- `tests/unit/api/test_csv_export.py::test_rn43_every_cell_is_quoted_and_every_record_ends_with_crlf`
- `tests/unit/api/test_csv_export.py::test_rn43_file_starts_with_the_utf8_bom_and_keeps_non_ascii_text`
- `tests/unit/api/test_csv_export.py::test_rn43_money_and_text_side_by_side_follow_the_column_type`
- `tests/unit/api/test_csv_export.py::test_rn43_money_cell_is_written_with_two_places_and_never_prefixed`
- `tests/unit/api/test_csv_export.py::test_rn43_money_round_trip_keeps_the_value_with_two_places_and_no_prefix`
- `tests/unit/api/test_csv_export.py::test_rn43_no_exported_text_cell_starts_with_a_dangerous_character`
- `tests/unit/api/test_csv_export.py::test_rn43_protect_text`
- `tests/unit/api/test_csv_export.py::test_rn43_quotes_and_line_breaks_inside_text_follow_rfc_4180`
- `tests/unit/api/test_csv_export.py::test_rn43_results_columns_mirror_the_json_listing`
- `tests/unit/api/test_csv_export.py::test_rn43_results_export_writes_each_field_as_in_the_json`
- `tests/unit/api/test_csv_export.py::test_rn43_round_trip_gives_the_text_back_without_the_prefix`
- `tests/unit/api/test_csv_export.py::test_rn43_row_with_a_wrong_number_of_cells_is_refused`
- `tests/unit/api/test_csv_export.py::test_rn43_text_cell_starting_with_a_dangerous_character_gets_a_quote_prefix`
- `tests/unit/api/test_export_routes.py::test_rn16_rn30_rn43_results_export_has_the_current_result_of_each_key_in_key_order`
- `tests/unit/api/test_export_routes.py::test_rn22_rn43_idempotency_key_is_ignored_by_the_exports`
- `tests/unit/api/test_export_routes.py::test_rn33_rn43_audit_export_has_every_event_in_insertion_order`
- `tests/unit/api/test_export_routes.py::test_rn42_rn43_openapi_documents_the_csv_200_and_the_problem_details_errors`
- `tests/unit/api/test_export_routes.py::test_rn43_audit_export_has_the_same_rows_and_values_as_the_json_listing`
- `tests/unit/api/test_export_routes.py::test_rn43_empty_export_is_a_200_csv_attachment_with_only_the_header`
- `tests/unit/api/test_export_routes.py::test_rn43_malicious_reason_and_author_are_exported_protected`
- `tests/unit/api/test_export_routes.py::test_rn43_malicious_texts_of_a_result_are_exported_protected`
- `tests/unit/api/test_export_routes.py::test_rn43_results_export_has_the_same_rows_and_values_as_the_json_listing`
