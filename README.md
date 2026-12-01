# Conciliação e Auditoria de Repasses Financeiros

> 🚧 **Status: em construção.** Documentação, regras de negócio, skills e agentes definidos; implementação em andamento por incrementos.

Sistema que **concilia liquidações financeiras recebidas de adquirentes/parceiros com os registros internos**,
identifica divergências com critérios objetivos e mantém uma **trilha de auditoria imutável e verificável**.

## O problema de negócio

Empresas que recebem por adquirentes, gateways ou marketplaces precisam conferir se o que **foi pago** bate com o que **deveria ter sido pago**,
depois de descontadas comissões e tarifas e no prazo contratado. Feito em planilha, esse processo é lento, sujeito a erro e difícil de auditar.
Problemas comuns:

| Problema | Como o sistema trata |
|---|---|
| Valor pago diferente do esperado | `DIVERGENTE` — tipo `VALOR` |
| Pagamento fora do prazo contratado | `DIVERGENTE` — tipo `PRAZO` |
| Mesma transação cobrada/liquidada duas vezes | `DUPLICADO` — o grupo inteiro vai para análise manual |
| Venda sem pagamento / pagamento sem venda | `PENDENTE` dentro da janela; depois `DIVERGENTE` (`ORFAO_INTERNO` / `ORFAO_EXTERNO`) |
| Reenvio do mesmo arquivo | Importação idempotente — nada é duplicado |
| "Quem mudou esse status?" | Toda transição gera evento de auditoria encadeado por hash |

## Princípios

- **Exatidão financeira:** `Decimal` em todo cálculo, arredondamento bancário (`ROUND_HALF_EVEN`) explícito.
- **Determinismo:** mesmas entradas e mesma data de referência → mesmo resultado.
- **Imutabilidade:** resultados finalizados nunca são alterados; correções são novos eventos registrados.
- **Rastreabilidade:** cada regra tem ID (`RN-xx`) citado em testes e revisões.

## Arquitetura

Hexagonal (Ports & Adapters): o domínio é Python puro, isolado de framework e banco.

```
api/ (FastAPI) ─┐
infrastructure/ ├─► application/ (casos de uso, portas) ─► domain/ (regras, Money, motor)
(SQLAlchemy)   ─┘
```

**Stack:** Python 3.13 · FastAPI · Pydantic v2 · SQLAlchemy 2.x · Alembic · PostgreSQL 17 · pytest · hypothesis · ruff · mypy (strict) · import-linter · Docker.

## Documentação

| Documento | Conteúdo |
|---|---|
| [Regras de Negócio](docs/regras-de-negocio.md) | Regras normativas `RN-xx` |
| [Glossário](docs/glossario.md) | Termos de domínio PT-BR ↔ código |
| [Arquitetura](docs/arquitetura.md) | Camadas, dependências, fluxo |
| [ADRs](docs/adr/) | Decisões arquiteturais registradas |
| [Skills e Agentes](docs/skills-e-agentes.md) | Fluxo de desenvolvimento assistido com Claude Code |

## Desenvolvimento assistido por agentes

O projeto usa dois agentes do Claude Code com papéis separados: um **Implementador** (TDD, regras e skills) e um
**Revisor** somente leitura, que audita cada entrega e emite veredito antes do commit. Detalhes em
[docs/skills-e-agentes.md](docs/skills-e-agentes.md).

## Como rodar

> As instruções completas (Docker Compose, migrações, exemplos de API) serão adicionadas conforme os incrementos forem entregues.

Pré-requisitos: Python 3.13, [uv](https://docs.astral.sh/uv/) e Docker.

```bash
uv sync
uv run pytest                                  # testes + cobertura (falha abaixo de 85%)
uv run pytest tests/unit/domain --no-cov       # execução parcial local, sem checagem de cobertura
```

Os testes de `tests/integration/` e `tests/e2e/` sobem um PostgreSQL com testcontainers (imagem fixada `postgres:17.6`,
definida em `tests/integration/docker_support.py`) e exigem Docker em execução.
Sem Docker, eles são **pulados com o motivo exibido** no resumo do pytest (não passam em silêncio).
Para exigir que rodem (por exemplo, antes de um commit ou na CI), defina `REQUIRE_DOCKER=1`:
a falta de Docker passa a **falhar** a execução.

```bash
REQUIRE_DOCKER=1 uv run pytest
```

### Banco de dados e migrações

O esquema é criado apenas por migrações Alembic. A URL do banco vem da variável de ambiente `DATABASE_URL`,
com o driver psycopg 3:

```bash
export DATABASE_URL="postgresql+psycopg://usuario:senha@localhost:5432/conciliacao"
uv run alembic upgrade head          # aplica as migrações
uv run alembic upgrade head --sql    # apenas exibe o SQL, sem conectar
```

As migrações não têm `downgrade`: reverter destruiria registros financeiros (RN-34).

As tabelas `reconciliation_results` e `audit_events` são append-only (RN-32): um trigger recusa
`UPDATE`, `DELETE` e `TRUNCATE`. A integridade da trilha de auditoria é verificada pelo caso de uso
`VerifyAuditChain`, que recalcula o hash encadeado de todos os eventos (RN-33,
[ADR-0014](docs/adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md)), exposto em
`GET /audit-events/verification`.

### Layout dos arquivos CSV de lote

UTF-8 (BOM opcional), cabeçalho obrigatório, separador `,`, aspas RFC 4180, datas `AAAA-MM-DD`,
valores com ponto decimal e até 2 casas (`1500`, `1500.5`, `1500.50`), sempre `> 0`. A origem não é
coluna: é informada na importação. As colunas podem vir em qualquer ordem (RN-41).

Liquidações (`gross_amount` é opcional, como coluna ou como campo vazio):

```csv
transaction_id,settlement_id,settlement_date,net_amount,currency,gross_amount
TX-1001,ST-9001,2026-03-12,97.51,BRL,100.00
TX-1002,ST-9002,2026-03-12,48.60,BRL,
```

Lançamentos internos:

```csv
transaction_id,transaction_date,gross_amount,currency
TX-1001,2026-03-10,100.00,BRL
```

Um registro (cabeçalho ou linha) tem no máximo 32 campos. `transaction_id`, `settlement_id` e a
origem têm no máximo 128 caracteres (contados depois de remover espaço/TAB das bordas; a origem,
como informada).
Um arquivo inválido é rejeitado inteiro, com os problemas encontrados, até 1.000 (linha física, coluna e
motivo) num `BatchValidationError`; nada é gravado. Reimportar o mesmo conteúdo (inclusive com CRLF,
espaços nas bordas dos campos ou BOM) não grava nada (RN-20).

### API HTTP

> **Atenção: a API NÃO tem autenticação** (decisão do MVP). Não a exponha publicamente nem em rede
> compartilhada sem uma camada de autenticação à frente (por exemplo, um proxy reverso ou gateway
> que autentique as requisições).

Com o banco migrado (seção anterior), suba a API informando `DATABASE_URL` (obrigatória: sem ela, a
inicialização falha com mensagem explicativa):

```bash
export DATABASE_URL="postgresql+psycopg://usuario:senha@localhost:5432/conciliacao"
uv run uvicorn conciliacao.api.main:app
```

O log de acesso do uvicorn registra a linha da requisição com a query, inclusive a `source`. Se
isso não for desejado, desligue-o com `--no-access-log`; os logs JSON da própria API
(`request_finished`, com método, caminho sem query, status e `correlation_id`) continuam:

```bash
uv run uvicorn conciliacao.api.main:app --no-access-log
```

Importar um lote (`POST /batches`): o corpo é o CSV cru, com `Content-Type: text/csv`; a origem e o
tipo do lote (`settlements` ou `ledger_entries`) vão na query.

```bash
curl -i -X POST "http://127.0.0.1:8000/batches?source=ACQUIRER_A&batch_type=ledger_entries" \
  -H "Content-Type: text/csv" \
  --data-binary @lancamentos.csv
```

```http
HTTP/1.1 201 Created
content-type: application/json
x-correlation-id: 6f1c2a9e-1b7d-4c3e-9a51-2f8d0b7e4c10

{"source":"ACQUIRER_A","batch_type":"ledger_entries","content_hash":"<sha-256 do lote>","created":true}
```

| Situação | Status |
|---|---|
| Lote novo | `201`, `created: true` |
| Mesmo conteúdo já importado (inclusive com CRLF, BOM ou espaços nas bordas) | `200`, `created: false`; nada é gravado (RN-20) |
| Registro com a mesma chave e conteúdo diferente | `409`; nada é gravado (RN-21) |
| Corpo acima de 10 MiB | `413` |
| `Content-Type` diferente de `text/csv` | `415` |
| Arquivo inválido | `422` com `errors: [{line, field, message}]` (RN-41) |
| Query inválida (`source` ou `batch_type` ausente ou inválido, `source` com mais de 128 caracteres, parâmetro desconhecido ou repetido) | `422` |

Os status `415` e `413` vêm antes de qualquer `422` da query.

Erros seguem a RFC 9457 (`application/problem+json`, com `type`, `title`, `status`, `detail` e
`instance`) e nunca repetem o conteúdo do arquivo. Toda resposta traz `X-Correlation-ID`, um UUID novo
por requisição (um valor enviado pelo cliente é ignorado), que também aparece nos logs JSON. Um erro
inesperado responde `500` genérico, sem detalhes internos, e fica no log com esse identificador.
A documentação interativa fica em `http://127.0.0.1:8000/docs`.

Cadastrar um contrato (`POST /contracts`): corpo JSON com `Content-Type: application/json`, sem
parâmetros de query. Valores e taxa vão como **string** (número JSON é rejeitado); a taxa tem até 6
casas e `0 ≤ taxa < 1`; `amount_tolerance` é opcional (omitida, vale `0.00`); `valid_until` é
obrigatório, com `null` para vigência indeterminada.

```bash
curl -i -X POST "http://127.0.0.1:8000/contracts" \
  -H "Content-Type: application/json" \
  -d '{"source": "ACQUIRER_A", "currency": "BRL", "fee_rate": "0.0199", "fixed_fee": "0.50",
       "amount_tolerance": "0.05", "settlement_days": 2, "date_tolerance_days": 1,
       "valid_from": "2026-01-01", "valid_until": null}'
```

```http
HTTP/1.1 201 Created
content-type: application/json
x-correlation-id: 0b9e7c41-5d2a-4f8e-8c3b-7a1d6e2f9c55

{"source":"ACQUIRER_A","currency":"BRL","fee_rate":"0.019900","fixed_fee":"0.50","amount_tolerance":"0.05","settlement_days":2,"date_tolerance_days":1,"valid_from":"2026-01-01","valid_until":null}
```

Listar os contratos (`GET /contracts`), em ordem de cadastro, no mesmo formato da resposta do
`POST`:

```bash
curl -i "http://127.0.0.1:8000/contracts"
```

```http
HTTP/1.1 200 OK
content-type: application/json

[{"source":"ACQUIRER_A","currency":"BRL","fee_rate":"0.019900","fixed_fee":"0.50","amount_tolerance":"0.05","settlement_days":2,"date_tolerance_days":1,"valid_from":"2026-01-01","valid_until":null}]
```

| Situação (`POST /contracts`) | Status |
|---|---|
| Contrato válido (inclusive duplicado ou com vigência sobreposta) | `201` |
| Corpo acima de 64 KiB (com ou sem `Content-Length`) | `413` |
| `Content-Type` diferente de `application/json` (inclusive outros `+json`) | `415` |
| JSON inválido, chave repetida, campo desconhecido, ausente ou fora do formato, prazo acima de 2147483647, moeda fora de `^[A-Z]{3}$`, qualquer parâmetro de query | `422` |

A ordem é `415` → `413` → `422`. Os `422` citam o campo (nomes longos cortados em 64 caracteres,
caracteres de controle escapados), nunca o valor enviado. `GET /contracts` com qualquer parâmetro de
query também responde `422`.

#### Reenvio seguro com `Idempotency-Key` (RN-22)

`POST /batches` e `POST /contracts` aceitam o cabeçalho opcional `Idempotency-Key` (de 1 a 128
caracteres ASCII de `!` a `~`, sem espaço; um UUID serve). Reenviar a **mesma requisição** com a
mesma chave — por exemplo, numa retentativa depois de um timeout — devolve a resposta guardada
(mesmo status e mesmo corpo), sem gravar de novo:

```bash
curl -i -X POST "http://127.0.0.1:8000/contracts" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: 8b1f3c2e-6a4d-4f0e-9b7a-1c2d3e4f5a6b" \
  --data-binary @contrato.json
```

| Situação (com `Idempotency-Key`) | Resposta |
|---|---|
| Primeira requisição com a chave | a da rota (`201`, `200` ou `409` de registro conflitante), guardada para a chave |
| Mesma chave e mesma requisição (corpo byte a byte, query e media type) | a resposta guardada, sem novo efeito; só o `X-Correlation-ID` é novo |
| Mesma chave e outra requisição (inclusive o mesmo JSON com outra ordem de chaves ou outros espaços) | `409`, não guardado |
| Chave fora do formato ou cabeçalho repetido | `422` (o valor nunca é ecoado) |
| `413`, `415` e `422` da requisição | não são guardados: corrija e reenvie com a mesma chave |

- A chave vale por rota: a mesma chave em `POST /batches` e em `POST /contracts` são entradas diferentes.
- Duas requisições simultâneas com a mesma chave: a segunda espera a primeira e repete a resposta dela.
- No MVP, as chaves não expiram.
- Sem o cabeçalho, nada muda: reenviar o mesmo arquivo continua seguro pelo hash do lote (RN-20), mas
  reenviar o mesmo contrato sem chave grava um contrato duplicado (a conciliação da vigência repetida
  fica `PENDENTE` por contrato ambíguo, RN-06). Para contratos, envie sempre uma `Idempotency-Key`.

#### Conciliação e auditoria

Executar a conciliação para uma data de referência (`POST /reconciliations`): corpo JSON com
`Content-Type: application/json`, só com `reference_date` no formato `AAAA-MM-DD`, sem parâmetros
de query. A resposta tem uma entrada por chave `(source, transaction_id)`, em ordem de chave, com o
status vigente depois da execução e o que a execução fez com a chave (`outcome`):

```bash
curl -i -X POST "http://127.0.0.1:8000/reconciliations" \
  -H "Content-Type: application/json" \
  -d '{"reference_date": "2026-03-13"}'
```

```http
HTTP/1.1 200 OK
content-type: application/json
x-correlation-id: 2c7d9e14-8a3b-4f61-9d0e-5b6a7c8d9e0f

[{"source":"ACQUIRER_A","transaction_id":"TX-1001","status":"CONCILIADO","outcome":"CREATED"},{"source":"ACQUIRER_A","transaction_id":"TX-1002","status":"PENDENTE","outcome":"CREATED"}]
```

| `outcome` | Significado |
|---|---|
| `CREATED` | primeiro resultado da chave gravado |
| `TRANSITIONED` | o vigente era `PENDENTE` e passou a finalizado |
| `UNCHANGED` | nada foi gravado (reprocessamento sem dados novos, RN-23) |
| `FINALIZED_DIFFERS_FROM_ENGINE` | o vigente é finalizado e foi mantido (RN-30), mas o motor agora classifica a chave de outro jeito; a correção é manual |

| Situação (`POST /reconciliations`) | Status |
|---|---|
| Execução concluída (inclusive sem nada a gravar ou sem registros: `[]`) | `200` |
| Outra transação gravou um resultado durante a execução; nada foi gravado, pode repetir | `409` |
| Corpo acima de 64 KiB | `413` |
| `Content-Type` diferente de `application/json` | `415` |
| JSON inválido, chave repetida, campo desconhecido, `reference_date` ausente, nula, fora de `AAAA-MM-DD` ou inexistente, qualquer parâmetro de query | `422` |

A rota **não** usa `Idempotency-Key` (RN-22 vale só para `/batches` e `/contracts`): o cabeçalho é
ignorado. Repetir a mesma execução é seguro: sem dados novos, nada é gravado (RN-23). Os eventos de
auditoria gerados guardam o `X-Correlation-ID` da requisição.

Ler o resultado **vigente** de cada chave (`GET /reconciliation-results`), em ordem de chave; os
resultados anteriores continuam guardados, mas não são listados:

```bash
curl -i "http://127.0.0.1:8000/reconciliation-results"
```

```http
HTTP/1.1 200 OK
content-type: application/json

[{"result_id":"5d0e6f7a-8b9c-4d1e-a2f3-b4c5d6e7f809","source":"ACQUIRER_A","transaction_id":"TX-1001","status":"CONCILIADO","discrepancies":[],"reference_date":"2026-03-13","previous_result_id":null}]
```

Ler a trilha de auditoria (`GET /audit-events`), em ordem de inserção, com todos os campos do
evento; `occurred_at` vai em UTC no formato do JSON canônico do hash (RN-33):

```bash
curl -i "http://127.0.0.1:8000/audit-events"
```

```http
HTTP/1.1 200 OK
content-type: application/json

[{"event_id":"9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d","event_type":"TRANSICAO_AUTOMATICA","entity_type":"RESULTADO_CONCILIACAO","entity_id":"5d0e6f7a-8b9c-4d1e-a2f3-b4c5d6e7f809","previous_state":null,"new_state":"CONCILIADO","reason":null,"author":"sistema","occurred_at":"2026-11-30T12:34:56.123456Z","correlation_id":"2c7d9e14-8a3b-4f61-9d0e-5b6a7c8d9e0f","previous_hash":"0000000000000000000000000000000000000000000000000000000000000000","hash":"<sha-256 do evento>"}]
```

Verificar a cadeia de hash (`GET /audit-events/verification`). A resposta é sempre `200`, porque é
um relatório; com a cadeia quebrada, ela aponta o primeiro evento inconsistente, a posição (a partir
de 1) e o motivo (`INVALID_GENESIS`, `PREVIOUS_HASH_MISMATCH`, `HASH_MISMATCH` ou
`INVALID_CONTENT`):

```bash
curl -i "http://127.0.0.1:8000/audit-events/verification"
```

```http
HTTP/1.1 200 OK
content-type: application/json

{"intact":true,"event_id":null,"position":null,"issue":null}
```

```json
{"intact":false,"event_id":"9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d","position":1,"issue":"HASH_MISMATCH"}
```

As três leituras não aceitam parâmetros de query (`422`) e não têm paginação
([ADR-0016](docs/adr/0016-borda-http-da-conciliacao-e-da-auditoria.md)).

## Roadmap

- [x] 1. Regras de negócio, arquitetura, ADRs, skills e agentes
- [x] 2. Value object `Money` e tipos de domínio
- [x] 3. Motor de conciliação (domínio puro)
- [x] 4. Persistência e migrações
- [x] 5. Importação CSV idempotente
- [x] 6. API REST (6a — base da API e `POST /batches`; 6b — cadastro e listagem de contratos; 6c — `Idempotency-Key`)
- [ ] 7. Auditoria com hash encadeado e estorno/ajuste (7a — entregue: resultados persistidos, trilha append-only com hash encadeado e verificação da cadeia; 7b1 — entregue: caso de uso `RunReconciliation`, que grava os resultados e as transições automáticas numa transação; 7b2 — entregue: rotas `POST /reconciliations`, `GET /reconciliation-results`, `GET /audit-events` e `GET /audit-events/verification`; 7c1 — entregue: casos de uso de ajuste, resolução e estorno manuais, sem rotas; 7c2 pendente: rotas HTTP das ações manuais e consulta de um resultado por id)
- [ ] 8. Docker, CI e exemplos de uso
