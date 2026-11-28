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
