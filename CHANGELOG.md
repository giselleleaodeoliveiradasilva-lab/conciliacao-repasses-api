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
- Porta `SettlementCalendar` (Protocol, no domínio) com `add_days` e `days_between` (sinal `fim − início`) e implementação `CalendarDaysCalendar` em dias corridos; `expected_date` calcula `data_transacao + settlement_days` sempre via calendário (RN-17).
- `Contract` ganha `settlement_days` e `date_tolerance_days` obrigatórios: `int ≥ 0`, rejeitando `bool`, outros tipos e negativos com `InvalidContractError` (RN-17).
- Entidades imutáveis `LedgerEntry` e `Settlement` (`conciliacao.domain.entities`): campos obrigatórios não vazios (RN-41), datas de negócio `date` puro (RN-40), valores `Money` e `gross_amount` da liquidação opcional e apenas informativo (RN-05). A validação `> 0` permanece na borda (RN-41).
- Correspondência exata `match_by_key` por `(source, transaction_id)` (`conciliacao.domain.matching`): grupos `MatchGroup` com formato `MatchShape` (`PAIR`, `LEDGER_ONLY`, `SETTLEMENT_ONLY`, `MULTIPLE_SETTLEMENTS`), ordenados pela chave e com liquidações ordenadas por `settlement_id`, sem atribuir status (RN-10, RN-16).
- Erros de domínio `InvalidLedgerEntryError`, `InvalidSettlementError`, `DuplicateLedgerEntryError` (dois lançamentos com a mesma chave) e `DuplicateSettlementError` (mesma chave e mesmo `settlement_id`, RN-21) (RN-42); builders `make_ledger_entry` e `make_settlement`; fake `FixedCalendar` em `tests/fakes/`.
- Erro de domínio `DateOutOfRangeError`: `CalendarDaysCalendar.add_days` (e, portanto, `expected_date`) converte o `OverflowError` de datas fora do intervalo de `date` nesse erro, encadeando a causa (RN-17, RN-42). Não há teto para `settlement_days`.
- `Settlement` exige que o `gross_amount` informativo, quando presente, esteja na moeda do `net_amount`, senão lança `CurrencyMismatchError` (RN-02, RN-05).
- Motor de conciliação `reconcile(settlements, ledger_entries, contracts, calendar, reference_date)` em domínio puro (`conciliacao.domain.reconciliation`), com os enums `ReconciliationStatus` (`CONCILIADO`, `DIVERGENTE`, `PENDENTE`, `DUPLICADO`) e `DiscrepancyType` (`VALOR`, `PRAZO`, `MOEDA`, `ORFAO_INTERNO`, `ORFAO_EXTERNO`, `DUPLICIDADE`) e o `ReconciliationResult` imutável (chave, status, divergências em ordem fixa e registros do grupo), um por chave e ordenado pela chave (RN-11 a RN-16).
  - Mais de uma liquidação na chave → `DUPLICADO` com apenas `DUPLICIDADE`, sem buscar contrato nem avaliar valor ou prazo (RN-14).
  - Par 1:1: contrato vigente na data da transação; `MOEDA` quando a moeda da liquidação ou a do bruto do lançamento difere da do contrato (sem comparar valor), senão `VALOR` pelo líquido esperado e pela tolerância de valor; `PRAZO` fora da janela inclusiva `[prevista − tolerância, prevista + tolerância]`; todas as divergências registradas (RN-04, RN-05, RN-11, RN-12, RN-17). Líquido esperado `≤ 0` → `PENDENTE`; se, além disso, a data estiver fora da janela, o par é `DIVERGENTE` com `PRAZO` pela precedência da RN-15, conforme decidido na RN-11.
  - Órfãos: `PENDENTE` enquanto `reference_date ≤ prevista + tolerância` (lançamento) ou `≤ data de liquidação + tolerância` (liquidação, com o contrato vigente na data de liquidação); depois, `DIVERGENTE` com `ORFAO_INTERNO` / `ORFAO_EXTERNO` (RN-13).
  - Contrato não encontrado ou ambíguo → `PENDENTE` (RN-06). `reference_date` é parâmetro, sem relógio; todo cálculo de data passa pelo `SettlementCalendar` (RN-16, RN-17). `DuplicateLedgerEntryError`, `DuplicateSettlementError` e `DateOutOfRangeError` se propagam.
- ADR-0007: portas consumidas pelo motor puro (como `SettlementCalendar`) ficam no domínio como `typing.Protocol`; portas de I/O e tempo real ficam na aplicação.
- Persistência PostgreSQL (`conciliacao.infrastructure.db`): modelos SQLAlchemy 2.x tipados para `contracts`, `ledger_entries` e `settlements`, com chave substituta, valores em `NUMERIC(18,2)`, `fee_rate` em `NUMERIC(9,6)`, datas em `DATE` e uma única coluna `currency` por tabela (em `settlements`, vale para o líquido e o bruto) (RN-02, RN-41).
- Migração Alembic `0001` escrita à mão (`alembic.ini` e `migrations/` na raiz), com constraints nomeadas: `UNIQUE (source, transaction_id)` em lançamentos e `UNIQUE (source, settlement_id)` em liquidações (RN-21); valores de entrada `> 0` (RN-41); `0 ≤ fee_rate < 1`, `fixed_fee ≥ 0`, `amount_tolerance ≥ 0` (RN-04, RN-05); prazos e tolerância de dias `≥ 0` (RN-17); `currency ~ '^[A-Z]{3}$'` (RN-02); nenhuma FK com `ON DELETE CASCADE` (RN-34). O `downgrade` lança erro explicativo, pois a reversão destruiria registros financeiros (RN-34). A URL do banco vem da variável `DATABASE_URL`.
- Mapeadores explícitos domínio ↔ modelo (`conciliacao.infrastructure.db.mappers`) para `Contract`, `LedgerEntry` e `Settlement`; na volta, as entidades são reconstruídas pelos construtores do domínio e, portanto, revalidadas.
- ADR-0008: decisões de persistência do esquema financeiro (ordenação pelo domínio, sem `COLLATE "C"`; sem `CHECK` de vigência nem exclusion constraint; `downgrade` irreversível; PK substituta; moeda única em `settlements`; migração escrita à mão e conferida por testes; `migrations/` fora da cobertura; arredondamento de escala do `NUMERIC` e gravação só via domínio e mapeadores como requisito do 4b).
- `REQUIRE_DOCKER=1` transforma em falha o pulo dos testes de integração quando o Docker não está disponível (sem a variável, continuam pulados com motivo explícito).
- Imagem do PostgreSQL dos testes de integração fixada em `postgres:17.6`, definida num único lugar (`tests/integration/docker_support.py`).
- Teste de caracterização do arredondamento silencioso de casas decimais extras pelo PostgreSQL num `INSERT` direto (RN-01, RN-41).
- Testes de integração com PostgreSQL 17 via testcontainers (`tests/integration/`, marker `integration`): pulados com motivo explícito quando o Docker não está disponível. A migração também é verificada sem banco, em modo offline (`alembic upgrade head --sql`).

### Alterado
- Skill `padrao-api-persistencia` §2: migrações podem ser geradas com autogenerate ou escritas à mão, sempre revisadas e com modelo × migração conferidos por teste.
- Texto sobre o limite do `NUMERIC` corrigido (docstring de `models.py` e `docs/arquitetura.md`): magnitude acima do limite é rejeitada, nunca truncada, mas casas decimais extras são arredondadas pelo PostgreSQL; a proteção da RN-01 é gravar só via domínio e mapeadores.
- `mypy` passa a verificar também `migrations/`; override `ignore_missing_imports` apenas para o SDK `docker` (sem tipagem), usado só para detectar o daemon nos testes de integração.
- RN-06, RN-11, RN-12 e RN-13 complementadas para a classificação: contrato não encontrado ou ambíguo → `PENDENTE`; líquido esperado `≤ 0` → `PENDENTE` (com data fora da janela, `DIVERGENTE` com `PRAZO` pela RN-15); regra da `MOEDA` (moeda da liquidação ou do bruto do lançamento diferente da do contrato, sem `VALOR`, com verificação de `PRAZO`); tolerância do órfão externo pelo contrato vigente na data de liquidação.
- Docstring de `SettlementCalendar` declara a premissa de monotonicidade usada pelo cálculo de janelas do motor; skill `padrao-testes` §6 registra a exceção para iteração em testes de propriedade.
- `docs/arquitetura.md`: `reconcile` devolve `tuple[ReconciliationResult, ...]` (imutável), e não `list`.
- `SettlementCalendar` passa a ser porta do domínio, e não da camada de aplicação (`docs/arquitetura.md`), porque o motor puro a recebe como parâmetro (RN-17, ADR-0007).
- Docstrings de `match_by_key` e `DuplicateSettlementError` explicitam a ordem de saída (comparação de `str` por code point) e que a unicidade global por `(source, settlement_id)` é da aplicação, da idempotência e da constraint (RN-16, RN-21).
- Validadores de `source` e de data pura extraídos para `conciliacao.domain._validation`, compartilhados por `Contract` e pelas entidades, sem mudança de comportamento.
- RN-21 e RN-41 esclarecidas: o motor verifica a unicidade de liquidação apenas dentro da chave (a global é da aplicação, idempotência e constraint); `> 0` é validado na borda (API/importação), não nas entidades.
- RN-04 esclarecida: na `taxa_percentual` contam as casas representadas (`0.0199000` é rejeitada).
- Contexto `decimal` exato centralizado em `conciliacao.domain._decimal_context` (usado por `Money` e pelo cálculo da comissão), sem mudança de comportamento.
- RN-01, RN-02 e RN-41 esclarecidas: casas representadas contam (`10.250` rejeitado), moeda validada por formato `^[A-Z]{3}$`, `==` entre moedas retorna `False`, `> 0` fica na borda, limite `NUMERIC(18,2)` na persistência.
- Documentado `--no-cov` para execuções parciais do pytest.
- `pytest` passa a medir cobertura por padrão (`--cov=conciliacao`), aplicando o `fail_under` configurado.
- `ruff format` não reformata mais blocos de código dentro de arquivos Markdown (`*.md`).
