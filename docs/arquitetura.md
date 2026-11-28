# Arquitetura

Arquitetura **hexagonal (Ports & Adapters)**, síncrona, com PostgreSQL. Decisões detalhadas em [`adr/`](adr/).

## Camadas

```
┌──────────────────────────────────────────────────────────┐
│ api/            FastAPI: rotas, schemas Pydantic, erros  │──┐
├──────────────────────────────────────────────────────────┤  │
│ infrastructure/ SQLAlchemy, Alembic, parsers CSV, config │──┤
├──────────────────────────────────────────────────────────┤  │ dependem de
│ application/    casos de uso + portas (Protocols)        │◄─┘
├──────────────────────────────────────────────────────────┤
│ domain/         entidades, Money, regras, motor (PURO)   │◄── application depende
└──────────────────────────────────────────────────────────┘
```

| Camada | Pode importar | Não pode importar |
|---|---|---|
| `domain` | biblioteca padrão | `application`, `infrastructure`, `api`, FastAPI, SQLAlchemy, Pydantic |
| `application` | `domain` | `infrastructure`, `api`, FastAPI, SQLAlchemy |
| `infrastructure` | `domain`, `application` | `api` |
| `api` | `application`, `domain`, `infrastructure` (apenas na composição/injeção) | — |

As regras são verificadas automaticamente pelo **import-linter** (contratos em `pyproject.toml`).

## Responsabilidades

- **domain** — `Money`, entidades imutáveis (`@dataclass(frozen=True)`), enums de status/divergência, cálculo do líquido esperado, correspondência por chave, motor de conciliação como função pura:
  `reconcile(settlements, ledger_entries, contracts, calendar, reference_date) -> tuple[ReconciliationResult, ...]` (`conciliacao.domain.reconciliation`).
  - A porta `SettlementCalendar` (Protocol) e sua implementação pura `CalendarDaysCalendar` ficam no domínio (`domain/settlement_calendar.py`), e não na `application`: o motor recebe o calendário como parâmetro e o domínio não pode importar `application` (RN-17, [ADR-0007](adr/0007-portas-do-motor-puro-no-dominio.md)). Uma futura `BusinessDaysCalendar` que dependa de I/O (feriados) poderá ser implementada fora do domínio, apenas satisfazendo o Protocol.
- **application** — casos de uso (`ImportBatch`, `RunReconciliation`, `RegisterAdjustment`, `VerifyAuditChain`), portas (`Repository`, `UnitOfWork`, `Clock`), montagem dos eventos de auditoria e do hash encadeado.
- **infrastructure** — modelos e repositórios SQLAlchemy, migrações Alembic, trigger append-only, parser CSV estrito, `pydantic-settings`.
- **api** — rotas REST, validação de entrada (Pydantic strict), `Idempotency-Key`, conversão de erros para RFC 9457.

## Persistência

Decisões registradas no [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md).

- `infrastructure/db/models.py` — modelos SQLAlchemy 2.x (`contracts`, `ledger_entries`, `settlements`) com chave substituta, `NUMERIC(18,2)` para valores e `NUMERIC(9,6)` para taxas (RN-41) e constraints nomeadas por convenção (`pk_`, `uq_`, `ck_`).
- `infrastructure/db/mappers.py` — mapeamento explícito domínio ↔ modelo nos dois sentidos; na volta, as entidades passam pelos construtores do domínio e são revalidadas. Modelos ORM nunca saem da infraestrutura.
- `alembic.ini` e `migrations/` (na raiz do repositório) — migrações escritas/revisadas à mão; `env.py` lê a URL de `DATABASE_URL`. As expressões de `CHECK` existem no modelo e na migração e são comparadas por teste (o autogenerate não compara `CHECK`).
- Integridade no banco: unicidade (RN-21), valores de entrada `> 0` (RN-41), termos do contrato (RN-04, RN-05, RN-17), formato da moeda (RN-02) e ausência de `ON DELETE CASCADE` (RN-34).
- Limite numérico (RN-41): magnitude acima de `NUMERIC(18,2)` / `NUMERIC(9,6)` é rejeitada pelo banco (`numeric field overflow`), nunca truncada. **Casas decimais extras, porém, são arredondadas em silêncio pelo PostgreSQL** (meio para longe do zero) na coerção ao tipo da coluna, antes de qualquer `CHECK`: um `INSERT` direto de `100.005` vira `100.01`, e `0.0199995` em `fee_rate` vira `0.020000`. A proteção da RN-01 é gravar **exclusivamente via domínio e mapeadores**: `Money` rejeita mais de 2 casas e `Contract` rejeita taxa com mais de 6.
  - **Requisito para os repositórios (incremento 4b):** toda escrita passa pelas entidades de domínio e por `infrastructure/db/mappers.py`; nunca `INSERT`/`UPDATE` com valores crus vindos da borda. O teste de caracterização `test_rn01_rn41_database_silently_rounds_extra_decimal_places_on_direct_insert` documenta esse comportamento do banco.
- Fora do banco, por decisão: não há `CHECK (valid_from <= valid_until)` nem exclusion constraint contra sobreposição de contratos; a unicidade do contrato vigente é garantida pelo domínio (`AmbiguousContractError`, RN-06).
- Ordenação: a ordem determinística vem do domínio (`match_by_key`, RN-16), e não de `ORDER BY` no banco; por isso o esquema não depende de collation e não usa `COLLATE "C"`.

## Fluxo principal (conciliação)

```
POST /reconciliations {reference_date}
  → api valida entrada
  → RunReconciliation (application)
      → carrega dados via repositórios (UnitOfWork)
      → domain.reconcile(...)            # puro, determinístico
      → compara com resultados existentes (RN-23, RN-30)
      → gera AuditEvents + hash encadeado (RN-31..33)
      → persiste tudo em uma transação
  → api responde resumo por status
```

## Stack

Python 3.13 · uv · FastAPI · Pydantic v2 · SQLAlchemy 2.x · Alembic · PostgreSQL 17 · psycopg 3 ·
pytest · hypothesis · testcontainers · ruff · mypy (strict) · import-linter · structlog · Docker · GitHub Actions.
