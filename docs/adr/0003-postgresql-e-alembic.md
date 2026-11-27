# ADR-0003 — PostgreSQL com SQLAlchemy 2.x e Alembic

- **Status:** Aceito
- **Data:** 2026-11-27
- **Regras relacionadas:** RN-01, RN-21, RN-32, RN-34

## Contexto
O sistema precisa de tipos numéricos exatos, constraints de unicidade confiáveis, transações ACID
e meios de impedir alteração da trilha de auditoria no próprio banco.

## Decisão
- **PostgreSQL 17** como banco, acessado via **SQLAlchemy 2.x** (API tipada `Mapped[...]`) e driver **psycopg 3**.
- Esquema versionado exclusivamente por **migrações Alembic**, revisadas como código. Nada de `create_all()` em produção.
- Invariantes críticas duplicadas no banco: `UNIQUE` (RN-21), `CHECK` para valores positivos (RN-41), trigger que bloqueia `UPDATE`/`DELETE` na auditoria (RN-32).
- Testes de integração rodam contra PostgreSQL real (testcontainers), não SQLite.

## Alternativas consideradas
- **SQLite** — simples, mas `NUMERIC` não é exato e não há triggers/locks equivalentes.
- **SQLModel** — acopla modelos de API e ORM, contrariando o ADR-0001.

## Consequências
- Positivas: invariantes protegidas mesmo contra bugs de aplicação; testes fiéis à produção.
- Negativas: exige Docker para rodar testes de integração localmente.
