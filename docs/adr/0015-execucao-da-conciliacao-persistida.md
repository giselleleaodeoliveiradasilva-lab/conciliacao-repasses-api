# ADR-0015 — Execução da conciliação persistida (`RunReconciliation`)

- **Status:** Aceito
- **Data:** 2026-12-01
- **Regras relacionadas:** RN-06, RN-13, RN-16, RN-17, RN-23, RN-30, RN-31, RN-32, RN-33, RN-40, RN-42

## Contexto
O incremento 7b1 liga o motor puro (`reconcile`) à persistência do 7a ([ADR-0014](0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md)):
um caso de uso que roda a conciliação para uma data de referência, compara o resultado de cada
chave com o resultado vigente e grava só o que as regras permitem, com os eventos de transição
automática. Ainda sem endpoint (fica para o 7b2), e o motor (`domain/reconciliation.py`,
`domain/matching.py`) não foi alterado.

As regras cobrem a transição `PENDENTE` → finalizado (RN-30) e o reprocessamento sem dados novos
(RN-23), mas não diziam o que fazer com o primeiro resultado de uma chave, com um `PENDENTE` que
continua `PENDENTE` nem com uma chave finalizada que o motor agora classificaria de outro jeito.
A usuária decidiu esses pontos nesta sessão. O ADR-0014 também deixou perguntas em aberto e duas
pendências aceitas para o 7b.

## Decisão

### 1. `RunReconciliation` (aplicação, `application/reconciliation.py`)
`execute(reference_date, correlation_id)`, numa única UnitOfWork:

1. recusa `reference_date` que não seja `date` puro, inclusive `datetime` (RN-40), com o novo
   erro de domínio `InvalidReferenceDateError`. A data nunca vem do relógio (RN-16);
2. toma o lock de execução (§2) antes de qualquer leitura;
3. lê lançamentos, liquidações e contratos e chama `reconcile(...)` com `CalendarDaysCalendar`
   (RN-17);
4. para cada resultado do motor, em ordem de chave (RN-16), compara com o vigente
   (`reconciliation_results.current`) pela tabela abaixo;
5. faz um único commit no fim. Qualquer erro (do motor, `StaleReconciliationResultError`, evento
   inválido) sai da UnitOfWork sem commit e desfaz tudo o que a execução escreveu.

| Vigente | Motor | Grava | Evento | Desfecho (`KeyOutcome`) |
|---|---|---|---|---|
| nenhum | `PENDENTE` | primeiro resultado | nenhum | `CREATED` |
| nenhum | finalizado | primeiro resultado | `TRANSICAO_AUTOMATICA`, `previous_state=None` | `CREATED` |
| `PENDENTE` | `PENDENTE` | nada | nenhum | `UNCHANGED` |
| `PENDENTE` | finalizado | resultado novo apontando o vigente | `TRANSICAO_AUTOMATICA` de `PENDENTE` | `TRANSITIONED` |
| finalizado | mesmo status e mesmas divergências | nada | nenhum | `UNCHANGED` |
| finalizado | outro status ou outras divergências | nada (RN-23, RN-30) | nenhum | `FINALIZED_DIFFERS_FROM_ENGINE` |

- **Regra do primeiro resultado (decisão da usuária):** a chave sem resultado guardado recebe o
  resultado do motor com `previous_result_id=None`. Se for finalizado, gera o evento com
  `previous_state=None`, pois o resultado nasce finalizado. Se for `PENDENTE`, não há evento:
  não houve transição.
- **`PENDENTE` → `PENDENTE` sem registro (decisão da usuária):** nem resultado novo nem evento,
  mesmo com outra data de referência. O resultado guardado mantém a data da execução que o criou.
  Mudança só de divergências mantendo `PENDENTE` não existe: o motor nunca dá divergência a um
  `PENDENTE` (RN-13; conferido em `_classify_*`, que sempre devolvem conjunto vazio com
  `PENDENTE`).
- **Chave finalizada sinalizada e não alterada (decisão da usuária):** nada é gravado (RN-23,
  RN-30). Se o motor agora classificasse diferente (status ou divergências), o desfecho é
  `FINALIZED_DIFFERS_FROM_ENGINE`, e o status devolvido é o do vigente. Por exemplo: uma segunda
  liquidação chega depois de um `CONCILIADO` (pergunta 1 do ADR-0014). A correção é manual, pelo
  7c.
- **`entity_id` (decisão da usuária, pergunta 4 do ADR-0014):** o `result_id` do resultado novo.
  Os demais campos: `entity_type=RESULTADO_CONCILIACAO`, autor `sistema`, `reason=None` e o
  `correlation_id` recebido; a data de referência fica no resultado, não no evento. Os eventos
  são gerados por `AppendAuditEvent` na mesma transação, depois do resultado a que se referem.
- **Transições permitidas (pergunta 3 do ADR-0014):** a tabela só produz `PENDENTE` (ou nenhum)
  → finalizado, a transição automática da RN-30. Não há caminho que gere outra transição, então
  o caso de uso não precisa de `InvalidTransitionError`; a validação das transições manuais fica
  para o 7c.
- **Retorno:** uma tupla imutável de `ReconciledKey(key, status, outcome)`, uma por chave
  conhecida do motor, em ordem de chave; `status` é o do vigente depois da execução. Não há resumo
  agregado; o formato HTTP é decidido no 7b2.
- O ID do resultado e o do evento vêm da mesma porta `IdGenerator`; o instante, da porta `Clock`
  (só os eventos usam instante).

### 2. Lock de execução e sua chave
- Nova porta `ReconciliationRunLock` (`acquire()`), exposta pela UnitOfWork como
  `reconciliation_run_lock`. Não lê nem grava dados. A porta de resultados continua só com
  `add`, `current` e `list_all` (RN-32).
- No PostgreSQL, `SqlAlchemyReconciliationRunLock.acquire` executa
  `pg_advisory_xact_lock(RECONCILIATION_RUN_LOCK_KEY)`, mantido até o fim da transação e
  reentrante na mesma transação.
- **Chave:** `RECONCILIATION_RUN_LOCK_KEY = 0x5245434F4E52554E` (os bytes ASCII de `RECONRUN`,
  5928218492398622030), constante em `infrastructure/db/repositories.py`, distinta de
  `AUDIT_CHAIN_LOCK_KEY` (`AUDITCHN`). Nenhum outro código pode usar essa chave.
- **Ordem dos locks:** sempre execução → cadeia. O caso de uso toma o de execução antes de ler, e
  `AppendAuditEvent` toma o da cadeia depois (`last_for_append`). Os usos futuros (7c) devem
  tomar só o da cadeia, ou os dois nessa ordem: sem ciclo, não há deadlock.
- Efeito: uma segunda execução simultânea espera a primeira terminar e só então lê, vendo o que
  ela confirmou. Com os mesmos dados, todas as chaves ficam `UNCHANGED` e nada é gravado (RN-23),
  em vez de falhar por erro de integridade. Se a primeira for desfeita, a segunda faz o trabalho.
- O fake (`InMemoryReconciliationRunLock`) só conta as aquisições; a bateria de contrato
  (`ReconciliationRunLockContract`) cobre a parte observável numa transação (reentrância, sem
  dados, liberação com a transação, uso fora do `with`). A espera real é testada no PostgreSQL,
  conferindo em `pg_locks` que a segunda execução espera a chave `RECONRUN`.

### 3. Tradução do erro de integridade (pendência 2 do ADR-0014)
- `SqlAlchemyReconciliationResultRepository.add` traduz em `StaleReconciliationResultError`
  (encadeando o `IntegrityError` original em `__cause__`) apenas a violação de unicidade
  (`UniqueViolation`) das duas constraints do histórico linear:
  `uq_reconciliation_results_first_result_per_key` e
  `uq_reconciliation_results_previous_result_id`. Elas só são violadas quando outra transação
  confirmou um resultado da mesma chave depois da leitura do vigente.
- Qualquer outro erro de integridade (por exemplo, `result_id` repetido ou `CHECK`) sai como
  está.
- A transação no banco fica abortada; o chamador só pode desfazê-la, como já faz a UnitOfWork ao
  sair do `with` com exceção.
- Com o lock de execução, a corrida só acontece com um escritor que não tome o lock (hoje, nenhum
  caso de uso; no futuro, possivelmente o 7c). Nesse caso a execução inteira é desfeita e o
  chamador pode repeti-la. Não há nova tentativa automática.

### 4. `INVALID_CONTENT` na verificação da cadeia (pendência 1 do ADR-0014)
- Nova porta de leitura `AuditEventRepository.list_for_verification()`: como `list_all`, mas a
  linha que não pode ser reconstruída como `AuditEvent` válido volta, na sua posição, como
  `UnreadableAuditEvent(event_id)` (registro simples da aplicação, em `application/ports.py`), em
  vez de lançar `InvalidAuditEventError`.
- `verify_audit_chain` aceita `AuditEvent | UnreadableAuditEvent` e aponta a linha ilegível com o
  novo `AuditChainIssue.INVALID_CONTENT`, com `event_id` e posição, como qualquer outra
  inconsistência: a primeira inconsistência, na ordem da cadeia, é a reportada.
  `VerifyAuditChain` passa a ler por `list_for_verification`; `ListAuditEvents` continua com
  `list_all`.
- No PostgreSQL, a leitura lê o instante em UTC como `timestamp` (`timezone('UTC', occurred_at)`)
  e só quando o Python consegue representá-lo (anos 1 a 9999 em UTC); fora disso (`'infinity'`,
  `'-infinity'`, ano 10000 ou mais, antes do ano 1) lê `NULL`. Assim o driver nunca falha na
  linha (o psycopg lança `DataError` ao carregar esses valores), o domínio recusa o instante
  ausente, e a leitura não depende do fuso da sessão.
- **`event_id` da linha ilegível:** a coluna é `uuid NOT NULL`, então o identificador sempre é
  lido; não existe linha sem `event_id` válido no PostgreSQL. Por isso `UnreadableAuditEvent.event_id`
  é `UUID`, nunca `None`.
- Testado no PostgreSQL com adulteração: autor `E' '`, motivo só com `U+00A0`, instante
  `'infinity'`, `'-infinity'`, ano 10000 e antes do ano 1; e, nos limites representáveis (primeiro
  e último instante em UTC, lidos numa sessão em `America/Sao_Paulo`), a linha é lida e o desvio
  aparece como `HASH_MISMATCH`.

## Alternativas consideradas
- **Gravar um resultado novo a cada execução, mesmo sem mudança:** descartada; a RN-23 proíbe
  alterar o histórico sem dados novos, e as linhas repetidas não acrescentariam informação.
- **Gerar evento também para o primeiro `PENDENTE`:** descartada pela usuária; não houve
  transição (RN-31 fala em transição de estado).
- **Alterar ou substituir o resultado finalizado quando o motor diverge:** proibido pela RN-30;
  a sinalização no retorno permite que o 7b2/7c mostrem o caso para correção manual.
- **`SERIALIZABLE` ou lock de tabela em vez do advisory lock de execução:** `SERIALIZABLE` faria
  a segunda execução falhar e ser repetida pelo chamador; um `LOCK TABLE` bloquearia também as
  leituras e as importações. O advisory lock só serializa as execuções e já é o padrão do projeto
  (ADR-0004).
- **Lock de execução como método de `ReconciliationResultRepository`:** descartada; a porta de
  resultados deve expor só inserção e leitura (RN-32), e o lock não é dado.
- **Reusar a chave `AUDITCHN` para a execução:** também serializaria as execuções, e o ganho de
  uma chave própria é pequeno: no desenho atual, a execução já toma o lock da cadeia no primeiro
  evento (`AppendAuditEvent` → `last_for_append`) e o mantém até o commit, então os anexos de
  outras transações (inclusive as ações manuais do 7c) já esperam a execução a partir desse
  ponto. A diferença real é só o trecho antes do primeiro evento (o lock de execução, as
  leituras de lançamentos, liquidações e contratos, o motor e as consultas de vigente das chaves
  que não gravam evento), durante o qual, com a chave própria, os anexos não esperam; e reusar
  `AUDITCHN` misturaria dois propósitos numa chave documentada como exclusiva da cadeia.
- **Traduzir todo `IntegrityError` de `add` em `StaleReconciliationResultError`:** descartada;
  esconderia erros reais (ID repetido, `CHECK`).
- **Repetir automaticamente a execução após `StaleReconciliationResultError`:** não pedido; com o
  lock, a corrida exige outro escritor, e repetir em silêncio esconderia o conflito.
- **Alinhar os `CHECK`s do banco à validação do domínio (pendência 1):** exigiria uma migração
  para a frente e não cobriria valores que o driver não consegue carregar (`'infinity'`); além
  disso, a verificação deve funcionar sobre um banco já adulterado, onde os `CHECK`s podem ter
  sido contornados. Pode ser feito depois, como defesa adicional.
- **Capturar o `DataError` do driver na leitura:** o erro aborta a leitura inteira, sem dizer qual
  linha falhou; ler o instante de forma defensiva no SQL localiza a linha.

## Consequências
- Positivas:
  - Reprocessar a mesma data sem dados novos não grava nada (RN-23), também sob execuções
    simultâneas; o `PENDENTE` transita com dados novos ou com a janela expirada.
  - Resultados finalizados nunca são tocados pelo motor; a divergência entre o guardado e o
    motor fica visível no retorno.
  - Cada transição automática tem seu evento, na mesma transação do resultado, e a cadeia
    continua íntegra.
  - A verificação da cadeia nunca lança por conteúdo adulterado: aponta a linha.
  - O motor não foi alterado.
- Negativas / custos:
  - As execuções da conciliação são serializadas globalmente (aceitável no volume do MVP,
    execução síncrona, ADR-0006).
  - A execução lê todos os registros e faz uma consulta de vigente por chave; não há
    paginação nem leitura em lote (aceitável no MVP).
  - Uma chave finalizada com `FINALIZED_DIFFERS_FROM_ENGINE` não deixa rastro persistido: o
    sinal existe só no retorno da execução (o 7b2 decide como expor; o 7c, como corrigir).
  - Uma chave com resultado guardado que deixasse de aparecer no motor não seria listada no
    retorno; hoje isso não acontece, pois os registros nunca são excluídos (RN-34) e todo
    resultado vem de um registro.
  - `ListAuditEvents` (`list_all`) ainda lança ao encontrar uma linha ilegível; só a verificação
    foi tornada tolerante.
  - As ações manuais do 7c que anexam à cadeia esperarão uma execução em curso a partir do
    primeiro evento dela até o seu commit, pois o lock da cadeia (`AUDITCHN`) fica preso até o
    fim da transação da execução.
  - A execução não lê um retrato único do banco: `settlements.list_all()`,
    `ledger_entries.list_all()` e `contracts.list_all()` são comandos separados em
    `READ COMMITTED`, então uma importação confirmada entre eles pode ser vista pela metade (por
    exemplo, o lançamento sem a liquidação do mesmo lote). O efeito de negócio equivale a uma
    chegada tardia, já aceita no ADR-0014: a chave pode ser finalizada com o dado parcial e, na
    execução seguinte, sair como `FINALIZED_DIFFERS_FROM_ENGINE`, com correção manual (7c).
    `REPEATABLE READ` simples não resolveria: o retrato seria tirado no primeiro comando da
    transação, o próprio `SELECT pg_advisory_xact_lock`, antes da espera, e a segunda execução
    não veria o que a primeira confirmou.
- **Perguntas em aberto para o 7c** (não decididas aqui, pois nenhuma regra as cobre; decisão da
  usuária de deixá-las para o 7c):
  1. É permitida uma execução com data de referência anterior à de uma execução já feita? Nenhuma
     RN trata disso. Hoje ela é aceita: pode sinalizar chaves finalizadas como
     `FINALIZED_DIFFERS_FROM_ENGINE` (por exemplo, um órfão finalizado `DIVERGENTE` com a janela
     expirada, que o motor daria como `PENDENTE` numa data anterior), e um `PENDENTE` guardado
     mantém a data de referência original.
  2. O `PENDENTE` aberto por estorno (RN-30, "novo ciclo a partir de `PENDENTE`") seria
     finalizado de novo automaticamente pela execução seguinte com os mesmos dados e a mesma
     data, pois `_apply` trata todo vigente `PENDENTE` da mesma forma. Isso pode contrariar a
     RN-23 (`PENDENTE` só transita com dados novos ou janela expirada). A decidir no 7c, que
     introduz o estorno.
- O que precisa ser verdade para revisitarmos esta decisão: volume que torne a serialização das
  execuções um gargalo; um escritor concorrente de resultados (7c) que exija repetir a execução;
  ou uma regra que peça registrar a divergência entre o finalizado e o motor.

## Nota (incremento 7b2, acréscimo — a decisão acima não muda)
O [ADR-0016](0016-borda-http-da-conciliacao-e-da-auditoria.md) decide o que este ADR deixou para
o 7b2: o formato HTTP da execução (`POST /reconciliations`, uma entrada por chave, sem resumo
agregado; §1, "Ainda sem endpoint" no Contexto e "Retorno") e a exposição de
`FINALIZED_DIFFERS_FROM_ENGINE`, que aparece no campo `outcome` da resposta do
`POST /reconciliations` (Alternativas, "a sinalização no retorno permite que o 7b2/7c mostrem o
caso", e Consequências, "o 7b2 decide como expor"). A correção da chave sinalizada continua
para o 7c. A pendência de `ListAuditEvents` com linha ilegível (Consequências: `list_all` ainda
lança) segue registrada no ADR-0016, onde `GET /audit-events` responde `500` nesse caso.

## Nota (incremento 7c1, acréscimo — a decisão acima não muda)
- **Pergunta em aberto 1 decidida pela usuária como (a):** a execução com data de referência
  anterior à de uma já feita continua permitida, como hoje. Sem mudança de código; registrada no
  [ADR-0017](0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md).
- **Pergunta em aberto 2 resolvida no ADR-0017 (D9):** o `PENDENTE` aberto por estorno é
  reclassificado pela execução seguinte com os dados atuais, como qualquer `PENDENTE` (o `_apply`
  não mudou); sem dados novos, volta ao mesmo status, com novo resultado e evento
  `TRANSICAO_AUTOMATICA` (o primeiro item da RN-23 não se aplica: o estorno abriu um novo ciclo).
  A RN-23 ganhou um item que explicita essa exceção.
- As ações manuais do 7c1 tomam os dois locks, na ordem execução (`RECONRUN`) → cadeia
  (`AUDITCHN`), como previsto no §2. `RunReconciliation` passou a consultar a tabela de
  transições do domínio (`require_allowed_transition`) antes de gravar a transição
  `PENDENTE` → finalizado, sem mudança de comportamento.
