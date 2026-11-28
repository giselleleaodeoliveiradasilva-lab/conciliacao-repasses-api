# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/).

## [Não lançado]

### Adicionado
- Regras de negócio normativas (`RN-01` a `RN-43`), glossário e documento de arquitetura.
- ADRs 0001 a 0006 (arquitetura hexagonal, Decimal/ROUND_HALF_EVEN, PostgreSQL/Alembic, auditoria com hash encadeado, idempotência, execução síncrona).
- Skills: `dominio-financeiro`, `padrao-testes`, `padrao-api-persistencia`, `padrao-documentacao-adr`.
- Agentes: `implementador` e `revisor`.
- Estrutura de pastas e configuração de ferramentas (`pyproject.toml`).
- Value object `Money` imutável no domínio (`conciliacao.domain.money`): aceita apenas `Decimal` finito com até 2 casas, sem arredondar (RN-01); moeda no formato ISO 4217 e `CurrencyMismatchError` entre moedas diferentes (RN-02); soma, subtração e comparação exatas, independentes da precisão do contexto global de `decimal`.
- Ponto único de arredondamento `round_half_even` (`ROUND_HALF_EVEN`, 2 casas) (RN-03).
- Valores que não podem ser representados com 2 casas (expoente gigantesco) são rejeitados com `InvalidAmountError`, em `Money` e em `round_half_even` (RN-42).
- Testes de propriedade (hypothesis) determinísticos por padrão (`tests/conftest.py`; `HYPOTHESIS_PROFILE=explore` para exploração aleatória).
- Hierarquia de erros de domínio: `DomainError`, `InvalidAmountError`, `InvalidCurrencyError`, `CurrencyMismatchError` (RN-42).
- Entidade imutável `Contract` no domínio (`conciliacao.domain.contract`): origem, moeda, taxa percentual (`Decimal`, até 6 casas representadas, `0 ≤ taxa < 1`), tarifa fixa e tolerância de valor (`Money ≥ 0` na moeda do contrato; tolerância padrão `0,00`) e vigência inclusiva `[valid_from, valid_until]` (RN-04, RN-05, RN-06).
- Cálculo do valor líquido esperado `expected_net_amount`: comissão arredondada com `ROUND_HALF_EVEN` como único ponto de arredondamento, produto em precisão total e independente do contexto global de `decimal`; líquido `≤ 0` lança `NonPositiveNetAmountError` (RN-03, RN-04).
- Comparação de valores líquidos `net_amounts_match` (exata por padrão, `|recebido − esperado| ≤ tolerância`), sem atribuir status (RN-05).
- Seleção do contrato vigente `select_active_contract` por origem e data da transação: `ContractNotFoundError` / `AmbiguousContractError` (RN-06).
- Erros de domínio `InvalidContractError`, `InvalidFeeRateError`, `NonPositiveNetAmountError`, `ContractNotFoundError` e `AmbiguousContractError` (RN-42); builder de testes `make_contract`.
- `Contract` rejeita `source` vazio, só com espaços em branco ou não-`str` (RN-41) e vigência que não seja `date` puro, incluindo `datetime` (RN-40), com `InvalidContractError`.

### Alterado
- RN-04 esclarecida: na `taxa_percentual` contam as casas representadas (`0.0199000` é rejeitada).
- Contexto `decimal` exato centralizado em `conciliacao.domain._decimal_context` (usado por `Money` e pelo cálculo da comissão), sem mudança de comportamento.
- RN-01, RN-02 e RN-41 esclarecidas: casas representadas contam (`10.250` rejeitado), moeda validada por formato `^[A-Z]{3}$`, `==` entre moedas retorna `False`, `> 0` fica na borda, limite `NUMERIC(18,2)` na persistência.
- Documentado `--no-cov` para execuções parciais do pytest.
- `pytest` passa a medir cobertura por padrão (`--cov=conciliacao`), aplicando o `fail_under` configurado.
- `ruff format` não reformata mais blocos de código dentro de arquivos Markdown (`*.md`).
