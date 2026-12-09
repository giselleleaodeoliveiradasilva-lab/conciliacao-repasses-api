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
- Enum do domínio num modelo strict: em modo estrito o Pydantic só aceita instâncias do enum, nunca a string do JSON; anote só esse campo com `Field(strict=False)` (ex.: `Annotated[DiscrepancyType, Field(strict=False)]`), que continua recusando qualquer valor fora dos exatos (`"valor"` minúsculo → `422`). O resto do modelo segue strict (ADR-0018).
- Quando a rota aceita só **parte** dos valores de um enum (ex.: `new_status` da resolução: `CONCILIADO` ou `DIVERGENTE`), restrinja no schema com `Literal["A", "B"]` de strings e converta para o enum na rota. Um `Literal` de membros do enum recusa a string do JSON e não admite `strict=False`; e um alias `type X = Literal[...]` vira um componente próprio no OpenAPI (escreva o alias simples ou em linha). Valor fora do subconjunto é `422` do corpo, antes do domínio, da `Idempotency-Key` e de locks; o domínio mantém a recusa como defesa (ADR-0018 D7).

### Rotas
- Rotas são finas: validam, chamam **um** caso de uso, mapeiam a resposta. Nenhuma regra de negócio na rota.
- Endpoints `def` (síncronos — ADR-0006).
- Os endpoints de escrita listados na RN-22 (hoje `POST /batches`, `POST /contracts` e as três ações manuais em `/reconciliation-results/{result_id}/...`) aceitam `Idempotency-Key`: mesma chave + mesmo corpo → mesma resposta; corpo diferente → `409`. O escopo é método + caminho **concreto**, com o parâmetro de caminho validado em forma canônica (`run_idempotently(..., path_params=...)`, ADR-0018 D10). `POST /reconciliations` não aceita (o cabeçalho é ignorado): o reprocessamento já é seguro pela RN-23 (ADR-0016).
- Corpo JSON de escrita é lido como o de `POST /contracts`: `read_json_body` como dependência da rota (`415`, `413` em streaming até 64 KiB) e `parse_json_body(Modelo, raw)` no endpoint (chave repetida e corpo inválido → `422` sem eco); o corpo é descrito no OpenAPI por `openapi_extra` (ADR-0018 D7).
- Resposta guardada pela RN-22 tem só status, media type e corpo: rota com `Idempotency-Key` responde `201` **sem `Location`** (a repetição seria diferente da primeira resposta); o id novo vai no corpo (ADR-0018 D7).
- A ordem de validação é fixada em teste: `415` → `413` → `422` query → `422` parâmetro de caminho → `422` `Idempotency-Key` → `422` corpo → `422` domínio → só então reivindicação da chave, locks e leitura (ADR-0018 D8).

### Erros (RN-42)
- Respostas de erro no formato **RFC 9457** (`application/problem+json`): `type`, `title`, `status`, `detail`, `instance`.
- Um handler central mapeia cada `DomainError` para um status:

| Erro | HTTP |
|---|---|
| validação de entrada | 422 |
| `ConflictingRecordError`, `Idempotency-Key` com corpo diferente | 409 |
| `ContractNotFoundError` / recurso inexistente | 404 |
| `InvalidTransitionError` | 409 |
| `StaleReconciliationResultError` | 409 |
| inesperado | 500 (logado com `correlation_id`, sem stack trace na resposta) |

- O `detail` é um **texto fixo** por tipo de erro, sem ecoar a mensagem da exceção (que pode citar ids, chaves, status ou valores) nem o valor recebido; o log registra só o tipo do erro e o `correlation_id`. Mensagens do Pydantic que citam o valor (ex.: `uuid_parsing`, que mostra um caractere) são trocadas por texto fixo no handler central (ADR-0018 D8).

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
