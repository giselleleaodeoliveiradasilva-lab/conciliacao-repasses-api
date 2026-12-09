# ADR-0018 — Rotas HTTP das ações manuais e consulta de um resultado por id

- **Status:** Aceito
- **Data:** 2026-12-01
- **Regras relacionadas:** RN-11, RN-12, RN-13, RN-14, RN-22, RN-23, RN-30, RN-31, RN-33, RN-41, RN-42

## Contexto
O 7c1 ([ADR-0017](0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md)) entregou as ações
manuais no domínio e na aplicação (`AdjustResult`, `ResolveDuplicate`, `ReverseResult`), sem
rotas, e deixou três decisões para o 7c2: D7 (as rotas), D8 (os status HTTP) e D10
(`Idempotency-Key`, com mudança da RN-22). Faltava também consultar um resultado pelo id: a
RN-30 diz que o original corrigido fica "preservado e consultável", e `GET
/reconciliation-results` ([ADR-0016](0016-borda-http-da-conciliacao-e-da-auditoria.md)) só lista
o vigente de cada chave.

A `Idempotency-Key` do 6c ([ADR-0013](0013-idempotency-key-reivindicada-na-transacao-do-efeito.md))
tinha escopo por **modelo** da rota (`POST /batches`): numa rota com parâmetro de caminho, a
mesma chave usada em dois resultados diferentes cairia na mesma entrada. Os casos de uso das
ações também abriam a própria UnitOfWork, e o `RunIdempotently` precisa executar o efeito
dentro da transação em que reivindica a chave.

A usuária aprovou o escopo e as decisões abaixo antes do incremento. O motor de conciliação, a
tabela de transições e as portas não mudam; não há migração.

## Decisão

### D7. Uma sub-rota por ação, mais a consulta por id
| Rota | Caso de uso | Corpo |
|---|---|---|
| `POST /reconciliation-results/{result_id}/adjustments` | `AdjustResult` | `{"reason", "author"}` |
| `POST /reconciliation-results/{result_id}/resolutions` | `ResolveDuplicate` | `{"new_status", "discrepancies"?, "reason", "author"}` |
| `POST /reconciliation-results/{result_id}/reversals` | `ReverseResult` | `{"reason", "author"}` |
| `GET /reconciliation-results/{result_id}` | `GetReconciliationResult` (novo, leitura por `find_by_id`) | — |

- **Ações:** `201` com o resultado **novo** no formato `ReconciliationResultResponse` (o mesmo da
  listagem), **sem `Location`**: a resposta guardada da RN-22 tem só status, media type e corpo,
  e um `Location` presente só na primeira resposta faria a repetição diferir dela. O evento de
  auditoria não vai na resposta (fica em `GET /audit-events`), e o seu `correlation_id` é o
  `X-Correlation-ID` da requisição, como em `POST /reconciliations`.
- **Corpo:** lido como o de `POST /contracts` (`read_json_body` + `parse_json_body`: strict,
  `extra="forbid"`, até 64 KiB em streaming → `413`, `415`, chave repetida → `422` sem eco). O
  Pydantic valida só tipos e valores fechados (`ManualActionIn`, `ResolutionIn`).
- **`new_status` restrito no schema a `CONCILIADO` ou `DIVERGENTE`** (os destinos da resolução
  na RN-14/RN-30), como string JSON exata (`Literal["CONCILIADO", "DIVERGENTE"]`, convertido
  para `ReconciliationStatus` na rota). Qualquer outro valor, inclusive `PENDENTE`, `DUPLICADO`
  e `conciliado`, é `422` **do corpo**, com a mensagem do Pydantic, que lista só os dois valores
  aceitos e não ecoa o recebido; na ordem de validação (D8) fica antes do `422` do domínio, da
  reivindicação da `Idempotency-Key`, de locks e de leituras. O domínio continua recusando essas
  transições (`InvalidTransitionError`, `409`) como defesa; pela API ele só recebe `CONCILIADO`
  ou `DIVERGENTE`, e o `409` de transição da resolução fica para um resultado de origem que não
  é `DUPLICADO`. É um literal de strings, e não um subconjunto do enum, porque um literal de
  membros do enum recusa a string do JSON e não admite `strict=False`; no OpenAPI aparece como
  `enum` em linha com os dois valores.
- `discrepancies` é **opcional** (padrão `[]`). Os tipos de divergência são o único enum do
  corpo e o único campo não estrito do schema (`Field(strict=False)`), porque em modo estrito o
  Pydantic só aceitaria instâncias do enum, nunca a string do JSON; continua recusando qualquer
  valor fora dos exatos.
- **Regras de entrada no domínio:** os tamanhos de autor (128) e motivo (1.000), a recusa de
  `sistema` e as regras de divergências continuam em `ManualCorrection`
  (`InvalidManualActionError`), sem duplicação no schema.
- **Consulta por id:** devolve **qualquer** resultado, vigente ou não (RN-30), no mesmo schema,
  **sem campo `is_current`**; o cliente compara com a listagem ou segue `previous_result_id`. Id
  inexistente → `404`. Recusa parâmetros de query (`422`) e ignora `Idempotency-Key`.

### D8. Status e mapeamento de erros (RN-42)
| Erro | HTTP | `detail` |
|---|---|---|
| `ReconciliationResultNotFoundError` | `404` | texto fixo, sem o id |
| `InvalidTransitionError` | `409` | texto fixo, sem os status |
| `StaleReconciliationResultError` | `409` | **texto neutro único** para todas as rotas (inclusive `POST /reconciliations`), sem a chave nem o id |
| `InvalidManualActionError` | `422` | texto fixo que resume as regras, sem ecoar autor, motivo ou valores |
| `result_id` que não é UUID | `422` | mensagem fixa `Input should be a valid UUID` |
| `new_status` fora de `CONCILIADO`/`DIVERGENTE` (schema, D7) | `422` | `body.new_status: Input should be 'CONCILIADO' or 'DIVERGENTE'`, sem o valor recebido |

- O texto neutro do `409` de resultado não vigente substitui o do 7b2, que falava em "the run can
  be repeated" e não serve para as ações: `the reconciliation result is not the current result of
  its key, or it changed meanwhile; nothing was stored`.
- O `result_id` é validado pelo FastAPI (`UUID`, que aceita maiúsculas, sem hífens, chaves e
  `urn:uuid:`). A mensagem do Pydantic para UUID inválido cita um caractere do valor
  (``found `P` at 0``), então o handler central troca a mensagem dos erros `uuid_*` por um texto
  fixo.
- **Ordem de validação** (fixada em teste): `415` → `413` → `422` da query → `422` do
  `result_id` → `422` da `Idempotency-Key` → `422` do corpo → `422` do domínio → só então
  reivindicação da chave, locks, leitura e efeito. É a ordem natural do FastAPI: as dependências
  da rota (`read_json_body`, `reject_query_parameters`) rodam antes da validação dos parâmetros
  de caminho, e o endpoint lê a chave, decodifica o corpo e constrói o `ManualCorrection` nessa
  ordem. Sem contornos.

### D10. `Idempotency-Key` nas ações, com escopo pelo caminho concreto (RN-22)
- As três ações aceitam a chave opcional, com o formato e o comportamento das rotas do 6c,
  documentada no OpenAPI (`IDEMPOTENCY_KEY_OPENAPI`). A RN-22 foi emendada: lista as três rotas
  e define que "caminho" no escopo é o caminho **concreto** da requisição. Formato, o que é
  guardado e a concorrência não mudam.
- **Escopo = método + caminho concreto, em forma determinística:** `_route_scope` usa o modelo da
  rota casada (`route.path_format`) com cada parâmetro de caminho substituído pelo valor
  **validado**, em forma canônica (UUID em minúsculas com hífens), ex.:
  `POST /reconciliation-results/0b6f3a52-7c1e-4d8a-9f20-5e4c3b2a1d0f/adjustments`. Assim, grafias
  diferentes do mesmo id (maiúsculas, sem hífens, chaves, `urn:uuid:`, percent-encoding) caem na
  mesma entrada, e o prefixo de proxy (`root_path`) não entra no escopo. Para `/batches` e
  `/contracts`, sem parâmetros, o valor é o mesmo de antes (`POST /batches`, `POST /contracts`),
  fixado em teste: chaves já gravadas continuam válidas. O `CHECK` da coluna
  (`route ~ '^[A-Z]+ /[!-~]*$'`) já aceita o caminho com UUID; sem migração. `request_fingerprint`
  não muda.
- Consequência: a mesma chave em outro `result_id` é outra entrada e **executa** a ação.
- **Só o `201` é guardado.** `404`, `409` (transição proibida, resultado não vigente) e `422` não
  são guardados (a lista de respostas guardadas da RN-22 não muda): o erro desfaz a transação
  inteira, inclusive a reivindicação, e a retentativa com a mesma chave é avaliada de novo.
  `RunIdempotently` não mudou.
- **Aplicação, sem mudança de comportamento:** `_ManualAction` ganhou `apply(transaction,
  result_id, correction, correlation_id)`, que roda numa UnitOfWork já aberta, sem commit (no
  estilo de `RegisterContract.apply`), e cada caso de uso ganhou o construtor estático
  `correction(...)`, que devolve o `ManualCorrection` validado. `execute` continua com a mesma
  assinatura: constrói a correção, abre a UoW, chama `apply` e faz commit. A rota sem chave chama
  `execute`; com chave, constrói a correção **antes** de reivindicar a chave e antes de qualquer
  lock (D5 do ADR-0017) e passa `apply` como efeito do `RunIdempotently`. `apply` recusa com
  `ValueError` (erro de programação, `500`), antes de qualquer lock, uma correção de outra ação.
- **Ordem dos locks:** com chave, linha da chave (`idempotency_keys`, `INSERT ... ON CONFLICT`) →
  `RECONRUN` → `AUDITCHN`; sem chave, `RECONRUN` → `AUDITCHN`. A linha da chave vem sempre
  primeiro e os dois advisory locks sempre na ordem do ADR-0015, então não há ciclo: duas
  requisições com a mesma chave esperam na linha da chave (a segunda repete a resposta); com
  chaves diferentes sobre o mesmo resultado, a segunda espera `RECONRUN` e recebe `409` (não
  vigente), testado no PostgreSQL com o lock esperado lido de `pg_locks`.

### Limitação: autor sem autenticação
O autor vem do corpo e não há autenticação no MVP: **a identidade é responsabilidade do
cliente**. A API registra o que foi declarado; a trilha prova a ordem e a integridade dos
eventos (RN-33), não quem os pediu. A recusa de `sistema` (ADR-0017, D5) é defesa de
apresentação, não de identidade.

## Alternativas consideradas
- **Rota única com campo `action` no corpo** (`POST /reconciliation-results/{id}/actions`):
  descartada; misturaria três schemas num só (com campos que valem para uma ação e não para
  outra) e três conjuntos de transições numa rota, e o OpenAPI não descreveria cada ação.
- **Escopo pelo modelo da rota + `result_id` no fingerprint:** a mesma chave em outro resultado
  daria `409` (requisição diferente) em vez de executar, e a RN-22 continuaria dizendo "caminho"
  sem que o caminho fizesse parte do escopo.
- **Escopo pelo caminho cru da requisição (`scope["path"]`):** dependeria da grafia do id e do
  prefixo de proxy; o mesmo resultado com o id em maiúsculas seria outra entrada.
- **Guardar o `Location`:** exigiria mudar `StoredResponse` e a tabela (migração) para um
  cabeçalho que não há rota para seguir além da consulta por id; o corpo já traz o `result_id`.
- **Guardar os erros de negócio (`404`, `409`, `422`):** a retentativa com o corpo corrigido
  após um `422` continuaria presa à primeira resposta, e a
  lista de respostas guardadas da RN-22 (`201`, `200` e o `409` de `ConflictingRecordError`)
  teria de mudar.
- **`is_current` na consulta por id:** exigiria ler o vigente da chave a cada consulta e
  divergiria do schema da listagem; a pergunta "é o vigente?" já se responde pela listagem.
- **`new_status` com os quatro valores de `ReconciliationStatus`, deixando o domínio recusar
  `PENDENTE`/`DUPLICADO` com `409`:** era a primeira versão do 7c2, descartada na revisão. Um
  destino que a resolução nunca aceita é entrada inválida, não conflito com o estado do
  resultado: o `409` sugeria que outro resultado pudesse aceitá-lo, e o pedido só era recusado
  depois de reivindicar a chave, tomar o lock e ler o resultado. A tabela da RN-30 continua com
  uma só fonte no domínio; o schema apenas descreve os dois destinos possíveis da resolução, e o
  domínio mantém a recusa como defesa.
- **Validar tamanhos de autor e motivo no schema:** duplicaria regras do domínio; o `422` do
  domínio já sai com texto fixo e antes de qualquer lock.

## Consequências
- Positivas:
  - Toda a RN-30 fica utilizável por HTTP: correção com motivo e autor, original preservado e
    consultável por id, evento na trilha com o `correlation_id` da requisição; a cadeia continua
    íntegra (o `hash` dos eventos manuais é recalculado no teste ponta a ponta a partir de
    `GET /audit-events`).
  - A retentativa de uma ação depois de um timeout, com a mesma chave, devolve o mesmo `201` em
    vez de um `409` de resultado não vigente.
  - Os casos de uso não mudaram de comportamento; `apply` é a mesma lógica, só sem a UoW.
- Negativas / custos:
  - **Sem autenticação**, o autor é declarativo (ver Limitação).
  - A chave guarda o `201` para sempre (sem expiração, RN-22); a tabela cresce com cada ação
    feita com chave.
  - Uma ação com chave que falha não deixa rastro na tabela de chaves (nem o fingerprint nem a
    resposta são guardados). Depois de um `422` (do corpo ou do domínio), a mesma chave com o
    corpo corrigido, na mesma rota, executa a ação e responde `201`, e não `409` de requisição
    diferente. Para `404` e `409` no mesmo `result_id` a reavaliação só garante que a resposta
    reflita o estado atual: o escopo inclui o `result_id`, um resultado novo (de uma correção ou
    de uma nova execução) tem outro caminho e outra entrada, e um resultado que deixou de ser o
    vigente não volta a ser, então na prática esses erros são permanentes. É o comportamento
    escolhido ("a retentativa reavalia").
  - O enum de divergências do corpo não é estrito no Pydantic (necessário para ler a string do
    JSON); o conjunto de valores aceitos continua fechado. `new_status` é um literal de strings
    convertido na rota: os dois destinos da resolução aparecem no schema e na tabela da RN-30 do
    domínio, que segue sendo a fonte das transições.
  - `GET /reconciliation-results/{result_id}` não diz se o resultado é o vigente.
- Fora do escopo (não decidido aqui): pendências P1 e P2 do ADR-0016, paginação e filtros,
  histórico de uma chave, `DIVERGENTE` → `DUPLICADO`, `CHECK` de tamanho de autor e motivo no
  banco.
- O que precisa ser verdade para revisitarmos esta decisão: autenticação (o autor passaria a vir
  da identidade autenticada), uma regra que peça guardar erros de negócio ou expirar chaves, uma
  rota com parâmetro de caminho que não seja UUID (a forma canônica precisaria ser definida para
  o novo tipo), ou a necessidade de `Location`/`is_current`.
