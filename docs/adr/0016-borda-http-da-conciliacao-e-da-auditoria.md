# ADR-0016 — Borda HTTP da conciliação e da auditoria

- **Status:** Aceito
- **Data:** 2026-12-01
- **Regras relacionadas:** RN-16, RN-22, RN-23, RN-30, RN-31, RN-32, RN-33, RN-40, RN-41, RN-42

## Contexto
O incremento 7b2 expõe por HTTP os casos de uso que já existiam sem rota: `RunReconciliation`
(7b1, [ADR-0015](0015-execucao-da-conciliacao-persistida.md)), `ListAuditEvents` e
`VerifyAuditChain` (7a, [ADR-0014](0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md)).
O ADR-0015 e `docs/arquitetura.md` deixaram o formato HTTP para este incremento. Faltava também
uma leitura dos resultados persistidos. O motor e as regras de transição não mudam.

A borda segue o que já existe ([ADR-0012](0012-borda-http-corpo-em-streaming-problem-details-e-correlation-id.md),
[ADR-0013](0013-idempotency-key-reivindicada-na-transacao-do-efeito.md)): corpo JSON lido em
streaming até 64 KiB, Pydantic estrito com `extra="forbid"`, chave JSON repetida recusada,
Problem Details (RFC 9457) e `X-Correlation-ID` gerado pela API. A usuária decidiu os pontos
Q1 a Q7 antes do incremento.

## Decisão

### 1. Rotas (Q7)

| Rota | Caso de uso | Sucesso |
|---|---|---|
| `POST /reconciliations` | `RunReconciliation` | `200` |
| `GET /reconciliation-results` | `ListReconciliationResults` (novo) | `200` |
| `GET /audit-events` | `ListAuditEvents` | `200` |
| `GET /audit-events/verification` | `VerifyAuditChain` | `200` |

Caminhos e campos em inglês; valores de status, de tipo de evento e de entidade em português
(os valores dos enums do domínio); valores de `KeyOutcome` e `AuditChainIssue` como estão nos
enums da aplicação. Rotas finas e síncronas (`def`, ADR-0006), em `api/routes/reconciliations.py`
e `api/routes/audit.py`.

### 2. `POST /reconciliations`
- **Corpo:** `{"reference_date": "AAAA-MM-DD"}` (`ReconciliationIn`), obrigatório. A data passa
  pelo mesmo `parse_iso_date` de contratos e do CSV: só `AAAA-MM-DD` de data existente. `null`,
  número, lista, data com hora ou fuso, semana ISO, outro formato, data inexistente e campo
  desconhecido → `422` (RN-40, RN-41), sem eco do valor.
- **Leitura do corpo:** a mesma de `POST /contracts` (`read_json_body` + `parse_json_body`). A
  ordem é `415` → `413` → `422` da query → `422` do corpo. Qualquer parâmetro de query → `422`
  (`reject_query_parameters`).
- **`correlation_id`:** o `X-Correlation-ID` desta requisição (gerado pelo middleware; o valor do
  cliente continua ignorado) vai para o caso de uso e fica em todos os eventos da execução
  (RN-31, RN-33).
- **Sucesso: `200` (Q2)**, sem `Location` (não há recurso de execução). Corpo: lista JSON, uma
  entrada por chave, na ordem devolvida pelo caso de uso (ordem de chave, RN-16):
  `{"source", "transaction_id", "status", "outcome"}`. `status` é o do resultado vigente depois
  da execução; `outcome` é `CREATED`, `TRANSITIONED`, `UNCHANGED` ou
  `FINALIZED_DIFFERS_FROM_ENGINE`. **Sem resumo agregado (Q3).** Sem registros, `[]`.
- **Sem `Idempotency-Key` (Q1):** a RN-22 lista só `POST /batches` e `POST /contracts`, e a
  RN-23 já torna o reprocessamento seguro (sem dados novos, nada é gravado). O cabeçalho, se
  enviado, é **ignorado**, como em `GET /contracts` e nas demais rotas sem idempotência: não é
  validado (nem formato nem repetição), não é guardado e não muda a resposta. Uma retentativa
  executa de novo e responde pelo estado atual (por exemplo, `UNCHANGED` em vez de `CREATED`).
  O OpenAPI não documenta o cabeçalho nessa rota.
- **`StaleReconciliationResultError` → `409` (Q6)**, Problem Details com texto fixo
  (`another transaction stored a reconciliation result meanwhile; nothing was stored and the
  run can be repeated`), sem a mensagem do erro, que cita a chave. A execução inteira já foi
  desfeita pelo caso de uso. O `409` não é guardado (não há chave de idempotência).
- **`InvalidReferenceDateError`:** inalcançável pela API: o schema só aceita o texto, e o
  mapeador devolve um `date` puro. Por isso não tem mapeamento próprio; se um dia for alcançado,
  é erro de programação e sai como `500` genérico.
- **Demais erros:** pelo handler central existente (RN-42); um erro de domínio não mapeado sai
  como `500` genérico, sem detalhes internos, registrado com o `correlation_id`. É o caso de
  `DateOutOfRangeError`, que o motor lança quando a data prevista (`transaction_date` +
  `settlement_days` do contrato vigente) passa de 9999-12-31. Dois gatilhos: um contrato com
  prazo muito grande (`settlement_days` acima de cerca de 2,9 milhões para datas atuais, aceito
  pela API de contratos até 2.147.483.647) ou basta **uma** linha importada com data perto de
  9999-12-31 (por exemplo, `transaction_date` 9999-12-30 com um contrato D+2 comum, aceita pelo
  CSV). O erro interrompe a execução inteira, não só a chave: nada é gravado e a resposta é
  `500` para todas as chaves. Como os registros não são excluídos (RN-34), isso se repete em
  toda execução seguinte, de forma permanente. Pendência P1 em Consequências.

### 3. `GET /reconciliation-results` (Q4)
- Novo caso de uso de leitura `ListReconciliationResults` (`application/reconciliation.py`):
  devolve **só o resultado vigente de cada chave**, em ordem de chave (RN-16, RN-30). O histórico
  continua guardado, mas não é listado.
- **A porta não mudou.** `ReconciliationResultRepository.list_all` devolve o histórico inteiro em
  ordem de inserção (fake e SQLAlchemy, `ORDER BY id`); o vigente de uma chave é o último dela
  nessa ordem, o mesmo que `current(key)` devolve (`ORDER BY id DESC LIMIT 1`). O caso de uso lê
  `list_all` uma vez e fica com o último de cada chave.
- Campos: todos os do `StoredReconciliationResult`: `result_id`, `source`, `transaction_id`,
  `status`, `discrepancies` (lista na ordem fixa de `DiscrepancyType`, possivelmente vazia),
  `reference_date` (`AAAA-MM-DD`) e `previous_result_id` (`null` no primeiro). O `result_id` é o
  `entity_id` dos eventos, o que liga resultado e trilha. Um resultado persistido não tem valor
  monetário; se tiver no futuro, ele trafega como string (RN-01).

### 4. `GET /audit-events`
- `ListAuditEvents`, em ordem de inserção (ordem da cadeia, RN-33). Campos: todos os do
  `AuditEvent` (RN-31): `event_id`, `event_type`, `entity_type`, `entity_id`, `previous_state`
  (`null` quando não havia), `new_state`, `reason` (`null` quando ausente), `author`,
  `occurred_at`, `correlation_id`, `previous_hash` e `hash`. Nada além disso (nenhuma chave
  substituta do banco).
- `occurred_at` vai como texto no formato do JSON canônico do hash (RN-33): ISO 8601 em UTC,
  sempre com 6 casas de microssegundos e `Z`, ano com 4 dígitos
  (`2026-11-30T12:34:56.123456Z`). Com os campos da resposta, um cliente consegue recalcular o
  `hash`: os nomes e formatos dos campos são os do JSON canônico, sem mapeamento
  (`test_rn33_client_recomputes_every_hash_from_the_listed_fields`).

### 5. `GET /audit-events/verification`
- `VerifyAuditChain`. Responde **`200` nos dois casos**: é um relatório, não um erro.
  - Íntegra (inclusive vazia): `{"intact": true, "event_id": null, "position": null, "issue": null}`.
  - Quebrada: `{"intact": false, "event_id": "<uuid>", "position": <a partir de 1>, "issue":
    "INVALID_GENESIS" | "PREVIOUS_HASH_MISMATCH" | "HASH_MISMATCH" | "INVALID_CONTENT"}`.

### 6. Sem query e sem paginação (Q5)
As quatro rotas recusam qualquer parâmetro de query com `422` (o nome, nunca o valor), como
`GET /contracts`. Não há filtros nem paginação.

### 7. Composição
`Wiring` ganhou `clock` (`SystemClock`) e `ids` (`Uuid4Generator`), entregues pelas dependências
`get_clock` e `get_id_generator`. Os testes trocam as duas por `FakeClock` e
`SequentialIdGenerator` via `app.dependency_overrides`, como já faziam com a UnitOfWork. Os
schemas de resposta usam os próprios enums do domínio e da aplicação como tipo dos campos (o
valor vai no JSON); os schemas continuam sem uso no domínio.

## Alternativas consideradas
- **`201 Created` ou `202 Accepted` no `POST`:** descartadas (Q2). A execução é síncrona
  (ADR-0006) e não cria um recurso endereçável; `202` sugeriria processamento posterior.
- **Resumo agregado (contagem por status ou por desfecho):** descartado pela usuária (Q3); o
  cliente agrega a lista se precisar, e não há regra que defina o resumo.
- **`Idempotency-Key` em `POST /reconciliations`:** exigiria mudar a RN-22 e guardar respostas
  que a RN-23 já torna desnecessárias (Q1).
- **Validar o cabeçalho `Idempotency-Key` nessa rota e responder `422` fora do formato:**
  criaria uma regra que nenhuma RN pede e trataria a rota diferente das outras sem idempotência.
- **`GET /reconciliation-results` com o histórico inteiro:** descartada (Q4); o histórico de uma
  chave fica para quando houver uma consulta pedida.
- **Novo método da porta (`list_current`) com `DISTINCT ON` no PostgreSQL:** leria menos linhas,
  mas mudaria a porta, o fake, o repositório e a bateria de contrato sem necessidade no volume do
  MVP; `list_all` já dá o vigente corretamente.
- **Filtros (status, data) e paginação:** não pedidos (Q5).
- **`StaleReconciliationResultError` como `500`, ou com nova tentativa automática:** o `500`
  esconderia que repetir resolve; a nova tentativa automática já foi descartada no ADR-0015.
- **Verificação quebrada como `409` ou `500`:** a cadeia quebrada é o resultado esperado da
  consulta, não falha dela; um status de erro misturaria "a verificação falhou" com "a cadeia
  está adulterada".
- **`occurred_at` no formato padrão do Pydantic:** omite a fração quando os microssegundos são
  zero; o cliente não conseguiria recalcular o hash sem reformatar.
- **Outros caminhos (`/reconciliation-runs`, `/audit-trail`, `/audit-events/verify`):**
  descartados pela usuária (Q7).

## Consequências
- Positivas:
  - A conciliação e a trilha passam a ser usáveis por HTTP, com a mesma validação, os mesmos
    erros e o mesmo `correlation_id` das rotas existentes.
  - O `correlation_id` dos eventos é o da requisição que os causou, então log, resposta e trilha
    se ligam pelo mesmo identificador.
  - A chave sinalizada (`FINALIZED_DIFFERS_FROM_ENGINE`) fica visível na resposta do `POST`.
  - A verificação da cadeia é consultável sem acesso ao banco.
  - Nenhuma porta, nenhum repositório nem o motor foram alterados.
- Negativas / custos:
  - `GET /reconciliation-results` lê o histórico inteiro para devolver só os vigentes, e as
    quatro rotas devolvem tudo de uma vez (sem paginação); aceitável no volume do MVP.
  - O sinal `FINALIZED_DIFFERS_FROM_ENGINE` continua só na resposta do `POST` (ADR-0015): o
    `GET /reconciliation-results` mostra o vigente, não a divergência com o motor.
  - Sem `Idempotency-Key`, a retentativa do `POST` depois de um timeout executa de novo; o efeito
    é seguro pela RN-23, mas a resposta descreve a nova execução, não a primeira.
  - `GET /audit-events` ainda responde `500` se houver uma linha que o domínio não consegue ler
    (`ListAuditEvents` usa `list_all`, ADR-0015); a verificação aponta essa linha como
    `INVALID_CONTENT` (pendência P2).
  - Um `DateOutOfRangeError` do motor responde `500` genérico no `POST /reconciliations`: um
    contrato com prazo muito grande ou uma única linha importada com data perto de 9999-12-31
    (ex.: 9999-12-30 com D+2) basta, e, como os registros não são excluídos (RN-34), toda
    execução passa a responder `500` para todas as chaves, de forma permanente (pendência P1).
- **Pendências** (registradas, não decididas aqui; os dois `500` estão fixados em testes:
  `test_rn42_date_out_of_range_in_the_engine_answers_a_generic_500_and_stores_nothing` e
  `test_rn42_listing_with_an_unreadable_row_answers_a_generic_500`):
  1. **P1 — `DateOutOfRangeError` na execução → `500`.** A resolver em incremento próprio,
     porque exige mudar regra ou motor. Opções levantadas: (a) o motor classifica a chave como
     `PENDENTE` ou `DIVERGENTE`; (b) a RN-41 limita datas e prazos para que data + prazo +
     tolerância ≤ 9999-12-31; (c) um status HTTP próprio. A usuária vê (b) como a mais simples
     (recomendação, não decisão).
  2. **P2 — `GET /audit-events` com linha ilegível → `500`**, herdado do 7a (`ListAuditEvents`
     usa `list_all`, ADR-0015); a verificação aponta a linha como `INVALID_CONTENT`. Para o 7c
     ou um incremento próprio.
- O que precisa ser verdade para revisitarmos esta decisão: volume que exija paginação ou leitura
  só dos vigentes no banco; uma regra que peça idempotência de requisição na conciliação, filtros
  de consulta ou o histórico de uma chave; ou a decisão de mapear `DateOutOfRangeError` para um
  status de cliente.

## Nota (incremento 7c2, acréscimo — a decisão acima não muda)
- **Consulta por id:** o [ADR-0018](0018-rotas-http-das-acoes-manuais.md) acrescentou
  `GET /reconciliation-results/{result_id}` (`GetReconciliationResult`), que devolve qualquer
  resultado, vigente ou não (RN-30), no schema de `GET /reconciliation-results`, sem campo de
  vigência; a listagem continua só com os vigentes.
- **Texto do `409` (Q6):** o `detail` de `StaleReconciliationResultError` passou a ser um texto
  neutro único para todas as rotas, inclusive `POST /reconciliations`: `the reconciliation result
  is not the current result of its key, or it changed meanwhile; nothing was stored`. O texto
  anterior ("... and the run can be repeated") não servia para as ações manuais. O status e a
  ausência de eco não mudam; repetir a execução continua seguro (RN-23).
- A RN-22 passou a listar as três ações manuais; `POST /reconciliations` continua sem
  `Idempotency-Key`.

## Nota (incremento 8a, acréscimo — a decisão acima não muda)
- **P1 resolvida** pelo [ADR-0019](0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md):
  o motor classifica a chave cuja data prevista sai da faixa como `PENDENTE` sem divergências e
  segue com as demais (RN-13, RN-15, RN-17), e a RN-41 passou a limitar datas de negócio de
  entrada (1900-01-01 a 2999-12-31) e prazos do contrato (0 a 3.650 dias). O teste
  `test_rn42_date_out_of_range_in_the_engine_answers_a_generic_500_and_stores_nothing` foi
  substituído pelos testes do novo comportamento. O trecho do item 2 sobre o `500` de
  `DateOutOfRangeError` e o limite de 2.147.483.647 dias deixou de valer.
- **P2 resolvida** pelo mesmo ADR: `GET /audit-events`, `GET /reconciliation-results` e
  `GET /reconciliation-results/{result_id}` respondem `500` com texto fixo próprio quando uma
  linha gravada não pode ser lida (`UnreadableStoredRecordError`), sem eco do conteúdo. O teste
  `test_rn42_listing_with_an_unreadable_row_answers_a_generic_500` foi substituído.
