# ADR-0017 — Ações manuais de ajuste, resolução e estorno

- **Status:** Aceito
- **Data:** 2026-12-01
- **Regras relacionadas:** RN-11, RN-12, RN-13, RN-14, RN-23, RN-30, RN-31, RN-32, RN-33, RN-41, RN-42

## Contexto
A RN-30 diz que um resultado finalizado nunca é alterado: a correção é feita por um evento de
ajuste, resolução ou estorno, com motivo e autor, que cria um resultado novo e preserva o
original. O 7a ([ADR-0014](0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md))
deixou prontos os tipos de evento `AJUSTE`, `RESOLUCAO` e `ESTORNO`, o resultado persistido com
`previous_result_id` e o `AppendAuditEvent`. O 7b1
([ADR-0015](0015-execucao-da-conciliacao-persistida.md)) criou o `RunReconciliation`, o lock de
execução (`RECONRUN`, sempre antes do lock da cadeia `AUDITCHN`) e passou a sinalizar como
`FINALIZED_DIFFERS_FROM_ENGINE` a chave finalizada que o motor classificaria de outro jeito,
deixando a correção para o 7c. Faltavam:

- a tabela de transições da RN-30 em código e o `InvalidTransitionError`;
- os casos de uso das três ações manuais;
- respostas para a pergunta 2 do ADR-0014 e para as perguntas em aberto 1 e 2 do ADR-0015
  (seção "Perguntas em aberto para o 7c").

O 7c foi dividido: o 7c1 (este ADR) entrega domínio e aplicação, **sem rotas HTTP**; o 7c2
entrega as rotas, a consulta de um resultado por id, a `Idempotency-Key` e a mudança da RN-22.
A usuária aprovou as decisões D1 a D11 antes do incremento. D7, D8 e D10 tratam do 7c2 (rotas,
status HTTP — `409` para transição proibida e `404` para id inexistente — e `Idempotency-Key`
com alteração da RN-22) e não são decididas neste ADR. O motor de conciliação não muda.

## Decisão

### D2a. Tabela de transições no domínio (RN-30)
- `require_allowed_transition(kind, previous, new)` (`domain/transitions.py`), função pura. O
  `kind` é o `AuditEventType` que registra a transição:

  | Tipo | De | Para |
  |---|---|---|
  | `TRANSICAO_AUTOMATICA` (motor) | `PENDENTE` | `CONCILIADO`, `DIVERGENTE`, `DUPLICADO` |
  | `AJUSTE` | `DIVERGENTE` | `CONCILIADO` |
  | `RESOLUCAO` | `DUPLICADO` | `CONCILIADO`, `DIVERGENTE` |
  | `ESTORNO` | `CONCILIADO` | `PENDENTE` (novo ciclo) |

- Qualquer outra combinação, inclusive o status de origem errado para a ação ou um destino não
  permitido, lança o novo `InvalidTransitionError` (derivado de `DomainError`, RN-42). São 64
  combinações (4 tipos × 4 × 4), 7 permitidas; todas testadas.
- **`RunReconciliation` passa a consultar a tabela** ao gravar a transição de um vigente
  `PENDENTE` para o resultado do motor. É uma chamada antes do `add`, sem mudança de
  comportamento: pela tabela do ADR-0015, `_apply` só chega a esse ponto com `PENDENTE` →
  finalizado. O primeiro resultado de uma chave (sem anterior) não é transição e não passa pela
  tabela.

### D2b. Três casos de uso sobre um núcleo comum
`application/manual_actions.py`: `AdjustResult` (`DIVERGENTE` → `CONCILIADO`),
`ResolveDuplicate` (`DUPLICADO` → `CONCILIADO` | `DIVERGENTE`) e `ReverseResult`
(`CONCILIADO` → `PENDENTE`), todos sobre `_ManualAction`. Cada um recebe `result_id`, `reason`,
`author` e `correlation_id`; a resolução recebe também `new_status` e `discrepancies`. Todos
devolvem o resultado novo (`StoredReconciliationResult`, imutável).

### D1. Só o resultado vigente recebe ação manual
- `result_id` inexistente → novo `ReconciliationResultNotFoundError` (domínio, `DomainError`).
- `result_id` existente mas que não é o vigente da sua chave → `StaleReconciliationResultError`
  (o erro do histórico linear, já mapeado para `409` na borda).

### D3. Divergências do resultado novo (RN-11 a RN-14)
- `CONCILIADO` e `PENDENTE` novos ficam sem divergências (RN-11, RN-13). Ajuste e estorno não
  recebem divergências; a resolução para `CONCILIADO` recusa divergências informadas.
- Resolução `DUPLICADO` → `DIVERGENTE`: o chamador informa os tipos, pelo menos um, sem
  repetição, **sem `DUPLICIDADE`** (a resolução sai do `DUPLICADO`) e **sem `VALOR` junto de
  `MOEDA`** (RN-12: com `MOEDA` o valor não é comparado e não se registra `VALOR`). São
  guardados na ordem fixa de `DiscrepancyType`, a mesma do motor e do
  `StoredReconciliationResult`, qualquer que seja a ordem informada.
- **Mistura de tipos de par (`VALOR`, `PRAZO`, `MOEDA`) com tipos de órfão (`ORFAO_INTERNO`,
  `ORFAO_EXTERNO`) fica livre**, por decisão consciente da usuária: o motor nunca produz essa
  mistura, mas a resolução manual registra o julgamento do operador sobre o grupo, e o motivo
  documenta a escolha.
- Entrada fora disso → novo `InvalidManualActionError` (domínio). Na aplicação, um valor de
  `discrepancies` que não é iterável (ex.: `None`) também vira `InvalidManualActionError`, com
  mensagem fixa, sem ecoar o valor; o tipo dos elementos é validado pelo `ManualCorrection`.

### D4. Data de referência
O resultado novo herda a `reference_date` do original. A ação não é uma execução da conciliação
e não tem data de referência própria.

### D5. Autor e motivo
- **Autor:** obrigatório, não vazio nem só espaços (inclusive espaços Unicode, por `str.strip`,
  como já valida o `AuditEvent`), até **128 caracteres** (code points), sem NUL e codificável em
  UTF-8 (sem surrogates). O valor reservado `sistema` (`SYSTEM_AUTHOR`) é recusado.
- **Motivo:** obrigatório, não vazio nem só espaços, até **1.000 caracteres**, sem NUL e
  codificável em UTF-8.
- Os dois são guardados como recebidos (sem cortar espaços nas bordas nem normalizar).
- **Recusa de `sistema`:** compara `author.strip().casefold()` com `SYSTEM_AUTHOR.casefold()`,
  então `Sistema`, ` SISTEMA ` e `\tsistema\n` também são recusados. "Espaços nas bordas" são os
  de `str.strip` (inclusive espaços Unicode, como NBSP), o mesmo conceito da validação de texto
  em branco acima. É uma **defesa de apresentação, não de segurança**: evita que um autor manual
  se pareça com o motor na leitura da trilha, mas não cobre homóglifos (ex.: letras cirílicas). A
  separação real entre eventos do motor e manuais é o tipo do evento (`event_type`,
  `is_manual`).
- **Banco:** `audit_events.author` e `audit_events.reason` são `VARCHAR` sem tamanho
  (migração `0005`), então 128 e 1.000 cabem; não há `CHECK` de tamanho no banco (ver
  Consequências).
- **Onde se valida:** no domínio, no value object `ManualCorrection` (tipo, novo status,
  divergências, motivo e autor), coerente com o `AuditEvent` e o `StoredReconciliationResult`,
  que validam os próprios campos. Os casos de uso constroem o `ManualCorrection` **antes** de
  abrir a UnitOfWork: entrada inválida não toma lock nem lê nada. O texto reaproveita
  `require_storable_text` (`domain/_validation.py`), extraído do `AuditEvent` sem mudar as
  mensagens.

### D6. Uma transação por ação
Numa única UnitOfWork:

1. toma o lock de execução (`reconciliation_run_lock.acquire()`, `RECONRUN`) antes de qualquer
   leitura;
2. lê o resultado por `result_id` (novo método de leitura
   `ReconciliationResultRepository.find_by_id`, no fake, no SQLAlchemy e na bateria de
   contrato; a porta continua só com inserção e leitura, RN-32) e o vigente da chave (D1);
3. valida a transição (`corrected_result` → `require_allowed_transition`);
4. grava o resultado novo, com `previous_result_id` = original e a `reference_date` do original;
5. grava o evento manual (`AJUSTE`, `RESOLUCAO` ou `ESTORNO`) por `AppendAuditEvent`, que toma o
   lock da cadeia (`AUDITCHN`), sempre depois do de execução: `entity_type`
   `RESULTADO_CONCILIACAO`, `entity_id` = `result_id` **novo**, `previous_state` = status do
   original, `new_state` = status novo, `reason`, `author` e o `correlation_id` recebido;
6. faz um único commit. Qualquer erro desfaz tudo.

O ID do resultado novo e o do evento vêm da mesma porta `IdGenerator`; o instante, da `Clock`.

### D9. Estorno e a execução seguinte (resolve a pergunta em aberto 2 do ADR-0015)
O `PENDENTE` aberto por estorno é reclassificado pela execução seguinte com os dados atuais, como
qualquer `PENDENTE` (o comportamento atual de `_apply`, sem mudança de código). Sem dados novos,
volta ao mesmo status, com novo resultado e evento `TRANSICAO_AUTOMATICA` de `PENDENTE` (o
primeiro item da RN-23 não se aplica: o estorno abriu um novo ciclo). A RN-23 ganhou um item que
explicita essa exceção. Fluxo típico, testado com fakes e no PostgreSQL:
`CONCILIADO` → chega uma segunda liquidação → a execução sinaliza
`FINALIZED_DIFFERS_FROM_ENGINE` → estorno abre `PENDENTE` → a execução seguinte classifica
`DUPLICADO` (`TRANSITIONED`) → a resolução fecha.

### D11. A resolução não indica a liquidação aceita (resolve a pergunta 2 do ADR-0014)
A resolução de `DUPLICADO` não registra qual liquidação do grupo é aceita; o motivo documenta a
escolha. O resultado continua sem vínculo com os registros do grupo além da chave (ADR-0014).

### Pergunta em aberto 1 do ADR-0015 (decisão da usuária): data de referência anterior
A execução com data de referência anterior à de uma já feita **continua permitida**, como hoje
(opção a). Sem mudança de código.

## Alternativas consideradas
- **Tabela de transições na aplicação, ou só por pares de status (sem o tipo):** descartadas. A
  regra é de domínio (RN-30), e sem o tipo um `AJUSTE` de `DUPLICADO` para `CONCILIADO` seria
  aceito (é par permitido para a resolução).
- **Validar autor e motivo só no `AuditEvent`:** já existe ali uma validação de forma, mas sem
  limites de tamanho, sem a recusa de `sistema` e só depois de tomar os locks e gravar o
  resultado. A validação de entrada no `ManualCorrection` falha antes de tudo, com um erro
  próprio da ação.
- **Validar autor e motivo no caso de uso:** espalharia regra de domínio pela aplicação.
- **Ação manual sobre qualquer resultado da chave (não só o vigente):** criaria bifurcação do
  histórico; o repositório já recusaria com `StaleReconciliationResultError`, mas depois do
  lock e sem distinguir "não existe" de "não é o vigente".
- **Achar o resultado por `list_all` em vez de um método novo:** evitaria mudar a porta, mas
  leria o histórico inteiro a cada ação.
- **Só o lock da cadeia (sem `RECONRUN`):** permitido pelo ADR-0015, mas a ação poderia ler o
  vigente enquanto uma execução grava a mesma chave, e falharia por `StaleReconciliationResultError`
  vindo do banco. Tomar `RECONRUN` antes de ler serializa ações e execuções na ordem já usada.
- **Data de referência da ação (dia da ação, vinda do relógio):** descartada (D4); a ação não é
  execução, e o relógio não entra no domínio (RN-16).
- **Estorno que só "trava" o `PENDENTE` até chegar dado novo:** exigiria registrar a origem do
  `PENDENTE` e mudar `_apply`; a usuária decidiu tratá-lo como qualquer `PENDENTE` (D9).
- **Registrar na resolução qual liquidação é aceita:** exigiria guardar a composição do grupo
  (ADR-0014, pergunta 1) e não há regra que peça (D11).
- **Recusar `sistema` só por igualdade exata:** descartada na revisão; ` Sistema ` passaria e
  pareceria o motor na trilha. A comparação sem maiúsculas e sem espaços nas bordas (D5) é defesa
  de apresentação, não de segurança: não cobre homóglifos, e a separação real é o `event_type`
  (`is_manual`).

## Consequências
- Positivas:
  - Toda correção de resultado finalizado passa por uma das três ações, deixa o original
    intacto e gera um evento com motivo e autor na mesma transação (RN-30, RN-31); a cadeia
    continua íntegra (verificada nos testes por `VerifyAuditChain`).
  - A tabela da RN-30 tem uma só fonte, usada pelas ações e pela execução.
  - Ações e execuções são serializadas pelo mesmo lock, na mesma ordem: sem deadlock, e uma
    segunda ação simultânea sobre o mesmo resultado recebe `StaleReconciliationResultError`.
- Negativas / custos:
  - **Estorno sem dados novos volta ao mesmo status** na execução seguinte, com novo resultado e
    novo evento automático. O estorno só "pega" se os dados mudarem.
  - **Limitação imposta pela RN-30 (sem decisão):** um `DIVERGENTE` que o motor hoje
    classificaria como `DUPLICADO` (por exemplo, uma segunda liquidação depois de um órfão
    finalizado) não tem caminho manual: o ajuste só leva a `CONCILIADO`, e não há estorno de
    `DIVERGENTE`. A chave fica `FINALIZED_DIFFERS_FROM_ENGINE` até que uma regra trate disso.
  - **Ações manuais esperam uma execução em curso** (e vice-versa), do começo ao fim da
    transação dela, pois `RECONRUN` fica preso até o commit.
  - Os limites de 128 e 1.000 caracteres existem só no domínio: o banco aceita textos maiores
    de quem gravar sem passar pela aplicação. Um `CHECK` de tamanho exigiria migração; pode ser
    acrescentado depois como defesa.
  - `InvalidTransitionError`, `ReconciliationResultNotFoundError` e `InvalidManualActionError`
    ainda não têm mapeamento HTTP; sem rotas no 7c1, não são alcançáveis pela API (7c2).
- O que precisa ser verdade para revisitarmos esta decisão: uma regra que trate o
  `DIVERGENTE` → `DUPLICADO`, que peça registrar a liquidação aceita ou a composição do grupo,
  que mude o efeito do estorno na execução seguinte, ou volume que torne a serialização de ações
  e execuções um gargalo.

## Nota (incremento 7c2, acréscimo — a decisão acima não muda)
D7, D8 e D10 foram resolvidas no [ADR-0018](0018-rotas-http-das-acoes-manuais.md): uma sub-rota
por ação (`POST /reconciliation-results/{result_id}/adjustments`, `/resolutions` e `/reversals`),
`201` com o resultado novo e sem `Location`; `ReconciliationResultNotFoundError` → `404`,
`InvalidTransitionError` → `409`, `StaleReconciliationResultError` → `409` (texto neutro único) e
`InvalidManualActionError` → `422`, todos com texto fixo; `Idempotency-Key` opcional nas três
ações, com escopo pelo caminho concreto (RN-22 emendada). Os casos de uso ganharam `apply` (na
UoW já aberta, sem commit) e o construtor `correction`, sem mudança de comportamento: o
`ManualCorrection` continua construído antes de qualquer lock (D5) e, com chave, antes de
reivindicá-la. O item das Consequências sobre os três erros "ainda sem mapeamento HTTP" deixou de
valer.
