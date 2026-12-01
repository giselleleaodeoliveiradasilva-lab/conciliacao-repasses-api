---
name: padrao-api-persistencia
description: Padrões para as camadas de borda (FastAPI + Pydantic v2 strict, erros RFC 9457, Idempotency-Key) e de persistência (SQLAlchemy 2.x síncrono, Unit of Work, migrações Alembic, constraints e trigger append-only no PostgreSQL). Use ao criar ou alterar código em src/conciliacao/api, src/conciliacao/infrastructure ou migrações.
---

# Skill: API e Persistência

## 1. API (FastAPI + Pydantic v2)

### Schemas
```python
from pydantic import BaseModel, ConfigDict

class SettlementIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    source: str
    settlement_id: str
    transaction_id: str
    net_amount: str          # dinheiro trafega como string (RN-01)
    currency: str
    settlement_date: date
```
- Sempre `strict=True` e `extra="forbid"` (RN-41).
- Dinheiro entra e sai como **string decimal**; a conversão para `Money` acontece num mapper explícito, que rejeita `float` e mais de 2 casas.
- Schemas da API **nunca** são usados no domínio nem como modelos ORM. Mapeamento explícito em `api/mappers.py`.

### Rotas
- Rotas são finas: validam, chamam **um** caso de uso, mapeiam a resposta. Nenhuma regra de negócio na rota.
- Endpoints `def` (síncronos — ADR-0006).
- Os endpoints de escrita listados na RN-22 (hoje `POST /batches` e `POST /contracts`) aceitam `Idempotency-Key`: mesma chave + mesmo corpo → mesma resposta; corpo diferente → `409`. `POST /reconciliations` não aceita (o cabeçalho é ignorado): o reprocessamento já é seguro pela RN-23 (ADR-0016).

### Erros (RN-42)
- Respostas de erro no formato **RFC 9457** (`application/problem+json`): `type`, `title`, `status`, `detail`, `instance`.
- Um handler central mapeia cada `DomainError` para um status:

| Erro | HTTP |
|---|---|
| validação de entrada | 422 |
| `ConflictingRecordError`, `Idempotency-Key` com corpo diferente | 409 |
| `ContractNotFoundError` / recurso inexistente | 404 |
| `InvalidTransitionError` | 409 |
| inesperado | 500 (logado com `correlation_id`, sem stack trace na resposta) |

## 2. Persistência (SQLAlchemy 2.x + PostgreSQL)

### Modelos
- API tipada: `Mapped[...]` e `mapped_column(...)`.
- Dinheiro: `Numeric(18, 2)`; taxas: `Numeric(9, 6)`; instantes: `DateTime(timezone=True)`.
- Modelos ORM ficam em `infrastructure/db/models.py` e são convertidos para entidades de domínio no repositório. **Nunca** retorne modelo ORM para fora da infraestrutura.

### Invariantes no banco
Toda regra de integridade relevante existe **também** no banco:
- `UNIQUE (source, settlement_id)` e `UNIQUE (source, transaction_id)` em lançamentos (RN-21);
- `UNIQUE (content_hash)` em lotes (RN-20);
- `CHECK (net_amount > 0)` (RN-41);
- trigger que lança erro em `UPDATE`/`DELETE` de `audit_events` (RN-32);
- nenhum `ON DELETE CASCADE` em tabelas financeiras (RN-34).

### Unit of Work e transações
- Casos de uso recebem um `UnitOfWork` (porta). Um caso de uso = uma transação.
- Commit explícito no fim do caso de uso; qualquer exceção → rollback. Lote com erro é rejeitado inteiro (RN-21).
- Inserção de eventos de auditoria usa `pg_advisory_xact_lock` para serializar a cadeia de hash (RN-33).

### Migrações (Alembic)
- Toda mudança de modelo gera migração, com autogenerate (`uv run alembic revision --autogenerate -m "descricao"`) **ou escrita à mão**.
- Sempre **revise** a migração (autogenerate não detecta triggers, checks nomeados nem dados) e confira modelo × migração por teste (ADR-0008).
- Migrações têm `downgrade` funcional, exceto quando a reversão destruiria dados financeiros — nesse caso, `downgrade` lança erro explicando o motivo.
- Proibido `metadata.create_all()` fora de testes.

## 3. Segurança e configuração
- Configuração via `pydantic-settings` e variáveis de ambiente; nenhum segredo no código ou no repositório.
- Apenas consultas parametrizadas (SQLAlchemy); nunca SQL montado com f-string a partir de entrada.
- Limite de tamanho de upload aplicado antes de ler o arquivo (RN-41).
- Exportação CSV com proteção contra injection (RN-43).
- Logs estruturados (structlog) com `correlation_id`; nunca logar o conteúdo integral de lotes.
