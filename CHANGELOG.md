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

### Alterado
- RN-01, RN-02 e RN-41 esclarecidas: casas representadas contam (`10.250` rejeitado), moeda validada por formato `^[A-Z]{3}$`, `==` entre moedas retorna `False`, `> 0` fica na borda, limite `NUMERIC(18,2)` na persistência.
- Documentado `--no-cov` para execuções parciais do pytest.
- `pytest` passa a medir cobertura por padrão (`--cov=conciliacao`), aplicando o `fail_under` configurado.
- `ruff format` não reformata mais blocos de código dentro de arquivos Markdown (`*.md`).
