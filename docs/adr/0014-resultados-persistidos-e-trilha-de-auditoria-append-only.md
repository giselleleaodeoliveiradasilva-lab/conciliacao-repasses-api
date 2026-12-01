# ADR-0014 — Resultados persistidos e trilha de auditoria append-only

- **Status:** Aceito
- **Data:** 2026-11-30
- **Regras relacionadas:** RN-12, RN-16, RN-30, RN-31, RN-32, RN-33, RN-34, RN-40, RN-41

## Contexto
O incremento 7a prepara a persistência que o 7b (conciliação persistida e eventos automáticos) e o
7c (ajuste, resolução e estorno manuais) vão usar. O ADR-0004 já decidiu a trilha append-only com
hash encadeado, a cadeia única serializada por `pg_advisory_xact_lock` e o caso de uso
`VerifyAuditChain`. Faltavam:

- o modelo dos resultados persistidos;
- o formato exato do JSON canônico;
- a extensão da proteção append-only aos resultados e ao `TRUNCATE`;
- uma forma de limpar o banco nos testes sem desligar essa proteção.

A usuária aprovou as decisões de escopo:
- o resultado vigente de uma chave é a linha mais recente;
- o trigger vale também para `reconciliation_results`;
- o `TRUNCATE` também é bloqueado;
- os valores dos enums ficam em português;
- os IDs são UUID4 vindos de uma porta;
- o JSON canônico segue o formato emendado na RN-33;
- não há API no 7a.

## Decisão

### 1. Resultados persistidos (`reconciliation_results`, RN-30)
- `StoredReconciliationResult` (domínio, imutável):
  - `result_id` (UUID4 da porta `IdGenerator`), `key` (`MatchKey`), `status` e `discrepancies`;
  - `reference_date` e `previous_result_id` (`None` no primeiro resultado da chave).
- Cada linha é imutável. O resultado vigente de uma chave é a linha de maior `id` (PK substituta,
  ordem de inserção) da chave.
- Um resultado novo deve apontar o vigente. O repositório lê o vigente e lança
  `StaleReconciliationResultError` (novo erro de domínio) se o resultado não apontar para ele. O
  fake faz o mesmo, pela bateria de contrato.
- Histórico linear garantido também no banco:
  - `UNIQUE (result_id)`;
  - índice único parcial `uq_reconciliation_results_first_result_per_key`, com
    `(source, transaction_id) WHERE previous_result_id IS NULL`: um único primeiro resultado por
    chave;
  - FK composta `(source, transaction_id, previous_result_id)` →
    `UNIQUE (source, transaction_id, result_id)`: o anterior existe e é da mesma chave; sem
    cascata (RN-34);
  - `UNIQUE (previous_result_id)`: um resultado é anterior de no máximo um;
  - `CHECK (previous_result_id <> result_id)`.

  Assim, duas transações concorrentes que apontem o mesmo vigente não confirmam as duas: a segunda
  falha por erro do banco, e o histórico nunca bifurca. O tratamento dessa corrida (repetir ou
  serializar execuções) fica para o 7b.
- **Divergências: um texto com `CHECK`.** Os valores de `DiscrepancyType` vão na ordem fixa,
  unidos por `,`; sem divergência, o texto é vazio. O CHECK
  `discrepancies = '' OR (',' || discrepancies) ~ '^(,VALOR)?(,PRAZO)?(,MOEDA)?(,ORFAO_INTERNO)?(,ORFAO_EXTERNO)?(,DUPLICIDADE)?$'`
  aceita só subconjuntos em ordem, sem repetição e sem vírgula sobrando. Na leitura, o domínio
  revalida.
  - *Array de enum ou `text[]`:* o banco garantiria os valores, mas não a ordem nem a ausência
    de repetição sem uma função própria.
  - *Tabela filha:* mais uma tabela, mais um trigger, uma FK e um join para ler cada resultado.
  - O 7b e o 7c leem o resultado inteiro pela chave e não precisam consultar por divergência.
- **Vínculos com os registros do grupo: nenhum além da chave.** O 7b compara status e divergências
  com o vigente da chave, e o 7c referencia o resultado pelo `result_id`. Nenhum dos dois precisa
  de FK para `ledger_entries`/`settlements`, que são únicos por chave de negócio (RN-21), nunca
  alterados nem excluídos (RN-34) e encontrados pela própria chave. Guardar os `settlement_id`
  do grupo (array ou tabela filha) fixaria a composição do grupo no momento do resultado. Ficou de
  fora porque nenhuma regra exige isso hoje. Ver as perguntas em aberto.

### 2. Evento de auditoria (`audit_events`, RN-31)
- `AuditEvent` (domínio, Python puro, sem relógio e sem cálculo de hash) tem os campos:
  - `event_id`, `event_type`, `entity_type` e `entity_id`;
  - `previous_state` (anulável) e `new_state`, ambos `ReconciliationStatus`;
  - `reason`, `author`, `occurred_at` e `correlation_id` (UUID);
  - `previous_hash` e `hash`.
- Tipos (`AuditEventType`): `TRANSICAO_AUTOMATICA` (usado a partir do 7b), `AJUSTE`, `RESOLUCAO` e
  `ESTORNO` (manuais, usados no 7c). Entidade (`AuditEntityType`): `RESULTADO_CONCILIACAO`. Autor do
  motor: `sistema` (`SYSTEM_AUTHOR`).
- Validações no domínio (`InvalidAuditEventError`):
  - motivo obrigatório (texto não vazio) nos tipos manuais; no automático, `None` ou texto não
    vazio;
  - autor não vazio;
  - textos sem NUL e codificáveis em UTF-8, para garantir a ida e volta ao banco;
  - instante com fuso: o ingênuo é rejeitado (RN-40) e o de outro offset é convertido para o
    mesmo instante em UTC;
  - hashes com 64 caracteres hexadecimais minúsculos.

  O domínio não confere se o hash bate com o conteúdo, para que um evento adulterado ainda possa
  ser lido e apontado pela verificação.
- No banco:
  - `CHECK`s de tipos, entidade e estados;
  - motivo obrigatório nos tipos manuais;
  - motivo e autor com algum caractere que não seja espaço;
  - hashes no formato `^[0-9a-f]{64}$`;
  - `UNIQUE (event_id)`, `UNIQUE (hash)` e `UNIQUE (previous_hash)`. A última impede bifurcação
    mesmo se um chamador esquecer o lock.

### 3. Hash e JSON canônico (RN-33, emendada)
- Calculados na aplicação (`conciliacao.application.audit`):
  - `canonical_json(event)` devolve um objeto com as chaves ordenadas e sem espaços:
    `author`, `correlation_id`, `entity_id`, `entity_type`, `event_id`, `event_type`, `new_state`,
    `occurred_at`, `previous_hash`, `previous_state` e `reason`. São todos os campos, menos o
    `hash`.
  - `audit_event_hash(event)` = `SHA-256(UTF-8(previous_hash + JSON))`, em hexadecimal minúsculo.
- Formatos dos valores no JSON:
  - enums pelo valor;
  - UUIDs na forma canônica minúscula com hífens;
  - instante em ISO 8601 UTC com 6 casas de microssegundos e `Z`, sempre com 4 dígitos de ano;
  - ausentes como `null`;
  - texto em UTF-8, sem escapes `\uXXXX` para não ASCII. Aspas, barra invertida e controles
    (U+0000 a U+001F) são escapados como no `json.dumps` (RN-33).
- O `previous_hash` entra duas vezes: como prefixo, como manda a RN-33, e como campo do JSON, pois
  "todos os campos exceto o hash". A fórmula é a da regra.
- O banco guarda `TIMESTAMPTZ` em microssegundos, e o `datetime` do Python também tem essa
  precisão. O driver devolve o instante no fuso da sessão, e o domínio o converte para UTC. O
  teste de ida e volta com uma sessão em `America/Sao_Paulo` prova que o JSON e o hash não mudam.
- `AppendAuditEvent.apply(uow, NewAuditEvent)`, dentro da transação do chamador e sem commit:
  1. `audit_events.last_for_append()` executa `pg_advisory_xact_lock(AUDIT_CHAIN_LOCK_KEY)` e só
     depois, em outro comando, lê o último evento. Em `READ COMMITTED`, o comando vê o que a
     transação anterior confirmou.
  2. Toma o ID da porta `IdGenerator` e o instante da porta `Clock`.
  3. Usa como `previous_hash` o hash do último evento, ou 64 zeros no primeiro.
  4. Calcula o hash e grava.

  O lock vale até o fim da transação.
- **Chave do lock:** `AUDIT_CHAIN_LOCK_KEY = 0x415544495443484E` (os bytes ASCII de `AUDITCHN`,
  4707744067222718542), constante em `infrastructure/db/repositories.py`. Nenhum outro código pode
  usar essa chave.
- `VerifyAuditChain` lê todos os eventos em ordem de inserção (PK) e confere, para cada um:
  1. o `previous_hash`: 64 zeros no primeiro (`INVALID_GENESIS`) ou o hash guardado do anterior
     (`PREVIOUS_HASH_MISMATCH`);
  2. o hash recalculado (`HASH_MISMATCH`).

  Devolve `AuditChainVerification` (`intact`, `event_id`, `position` a partir de 1, `issue`) do
  primeiro evento inconsistente, ou `intact=True` para uma cadeia íntegra ou vazia.
  `ListAuditEvents` devolve a trilha. Nenhum dos dois tem endpoint no 7a.

### 4. Append-only no banco (RN-32, RN-34, emendada)
- Uma função `forbid_append_only_change()` lança erro
  `"<OP> on table <tabela> is not allowed: append-only (RN-32, RN-34)"`.
- Um trigger por tabela, `BEFORE UPDATE OR DELETE OR TRUNCATE ... FOR EACH STATEMENT`, em
  `audit_events` e em `reconciliation_results`. Por ser de comando, recusa até um `UPDATE` que não
  afetaria nenhuma linha.
- Os repositórios expõem só `add`/`last_for_append`/`list_all` (eventos) e
  `add`/`current`/`list_all` (resultados); um teste confere a superfície das portas e das
  implementações.
- Migração `0005` escrita à mão, com constraints nomeadas e `downgrade` recusado.

### 5. Limpeza nos testes com o `TRUNCATE` bloqueado
- `truncate_all_tables` (em `tests/postgres_fixtures.py`, usada pela fixture `engine`) roda, numa
  transação, `SET LOCAL session_replication_role = replica` e depois o `TRUNCATE` de todas as
  tabelas.
- Em modo `replica`, o PostgreSQL não dispara triggers comuns, inclusive o de `TRUNCATE`; isso
  está **verificado por teste** em `tests/integration/test_audit_schema.py`. O `SET LOCAL` vale
  só para aquela transação: o trigger nunca é desligado (não há DDL), e a transação seguinte volta
  a ser recusada, o que também é testado.
- Exige superusuário, que o usuário do contêiner de teste é. A aplicação em produção não deve
  rodar com superusuário: um superusuário contorna qualquer trigger.
- Os testes de adulteração desligam o trigger com `ALTER TABLE ... DISABLE TRIGGER` dentro da
  própria transação e o religam antes do commit.

### 6. Portas `Clock` e `IdGenerator`
- Ficam em `application/ports.py` e são injetadas em `AppendAuditEvent`.
- Implementações de produção em `infrastructure/system.py`: `SystemClock` (`datetime.now(UTC)`) e
  `Uuid4Generator` (`uuid4()`). Esse é o único lugar que lê o relógio e o gerador aleatório.
- Fakes determinísticos `FakeClock` e `SequentialIdGenerator` (UUIDs com bits de versão 4) ficam
  em `tests/fakes/`.

## Alternativas consideradas
- **Hash no banco (função SQL ou trigger)**: descartada; a RN-33 manda calcular na aplicação, e a
  serialização canônica em Python fica testável sem banco.
- **`SERIALIZABLE` em vez do advisory lock**: falharia a segunda transação em vez de fazê-la
  esperar, e o chamador teria de repetir a transação; o ADR-0004 já escolheu o lock.
- **Limpar o banco nos testes recriando o banco ou o esquema por teste**: funciona, mas custa
  `alembic upgrade head` a cada teste ou módulo. O modo `replica` comprovadamente ignora o trigger
  de `TRUNCATE`, então essa alternativa não foi necessária.
- **`ALTER TABLE ... DISABLE TRIGGER` na fixture**: também funcionaria, mas é DDL (lock
  `ACCESS EXCLUSIVE`) e, se o religamento falhasse, a proteção ficaria desligada no banco de teste.
- **Trigger por linha (`FOR EACH ROW`)** para `UPDATE`/`DELETE`: só dispararia se alguma linha
  fosse afetada. O de comando é mais simples, e o `TRUNCATE` exige trigger de comando de qualquer
  forma.

## Consequências
- Positivas:
  - Alterar qualquer campo de um evento, ou remover um evento que tenha sucessores, é detectado e
    localizado no primeiro evento inconsistente, desde que o atacante não reescreva também toda a
    cauda da cadeia (testes de adulteração em `tests/integration/test_audit_trail.py`).
  - A bifurcação da cadeia é impedida no banco mesmo sem o lock, pela constraint
    `uq_audit_events_previous_hash` (`test_rn33_chain_cannot_fork_nor_repeat_in_the_database`).
  - O histórico de cada chave é linear por construção, também no banco.
  - O motor de conciliação não foi tocado.
- Negativas / custos:
  - **Limite da cadeia sem âncora externa.** A cadeia não detecta a remoção do último evento (ou
    dos últimos N) nem a reescrita consistente de um evento e de todos os seguintes, com os hashes
    recalculados: o resultado continua `intact=True`. Um teste de caracterização documenta o
    limite (`test_rn33_removing_the_last_event_is_not_detectable_by_the_chain`). A defesa contra
    isso é o trigger append-only mais uma aplicação que não rode com superusuário (§5); ancorar o
    último hash fora do banco (assinatura ou ledger externo) está fora do escopo (ADR-0004).
  - Os anexos à trilha são serializados globalmente (aceitável no volume do MVP, ADR-0004).
  - Uma coluna nova em tabelas append-only não pode ser preenchida com `UPDATE` nas linhas já
    existentes; esse preenchimento exigiria migração com o trigger desligado de forma explícita e
    documentada.
- **Perguntas em aberto para o 7b/7c** (não decididas aqui, pois nenhuma regra as cobre):
  1. Uma liquidação nova para uma chave com resultado finalizado (ex.: segunda liquidação depois
     de um `CONCILIADO`) não gera transição automática (RN-30). O resultado guardado não registra
     quais liquidações compunham o grupo. Se for preciso preservar essa composição, será uma
     migração para a frente, e as linhas anteriores ficarão sem ela. *(7b1: a chave finalizada
     não muda e é sinalizada como `FINALIZED_DIFFERS_FROM_ENGINE`; a composição continua sem
     registro — ver [ADR-0015](0015-execucao-da-conciliacao-persistida.md).)*
  2. A resolução de `DUPLICADO` (7c) talvez precise indicar qual liquidação é aceita.
  3. A validação das transições permitidas (`InvalidTransitionError`, RN-30) não está no
     `AuditEvent`: fica com os casos de uso do 7b e do 7c. *(Resolvida para o 7b1 no
     ADR-0015: o caso de uso só produz a transição automática permitida; as manuais ficam
     para o 7c.)*
  4. O `entity_id` de um evento de transição: proposta, o `result_id` do resultado novo.
     *(Resolvida no ADR-0015: decisão da usuária, o `result_id` do resultado novo.)*
- **Pendências aceitas pela usuária para o 7b:**
  1. `VerifyAuditChain` lê os eventos pelo mapeador, que revalida no domínio. Uma linha adulterada
     que passe nos `CHECK`s do banco mas não na validação do domínio (ex.: autor só com
     `U+00A0`, que o PostgreSQL não trata como espaço e o `str.strip()` trata; ou `occurred_at`
     `'infinity'` ou com ano acima de 9999) faz a verificação lançar `InvalidAuditEventError`
     em vez de apontar o evento. Nunca resulta em falso "íntegro". Correção prevista: tratar a
     linha que não pode ser lida como inconsistência localizada, ou alinhar os `CHECK`s ao
     domínio. *(Resolvida no ADR-0015: `AuditChainIssue.INVALID_CONTENT`, via
     `list_for_verification`.)*
  2. Sob concorrência, `reconciliation_results.add` pode falhar por erro de integridade do banco
     em vez de `StaleReconciliationResultError` (§1); a tradução fica para o 7b. *(Resolvida
     no ADR-0015: só as duas constraints do histórico linear são traduzidas; as execuções são
     serializadas por um lock próprio.)*
- O que precisa ser verdade para revisitarmos esta decisão: volume que torne a serialização global
  um gargalo (cadeia por entidade, ADR-0004), ou uma regra que exija consultar resultados por
  divergência ou fixar a composição do grupo.

## Nota (incremento 7b1, acréscimo — a decisão acima não muda)
O [ADR-0015](0015-execucao-da-conciliacao-persistida.md) (caso de uso `RunReconciliation`)
resolve as perguntas em aberto 3 e 4 e as duas pendências aceitas para o 7b, e responde em
parte à pergunta 1. A pergunta 2 continua para o 7c. Também trata a corrida citada no §1
("repetir ou serializar execuções"): as execuções são serializadas por um advisory lock próprio
(`RECONCILIATION_RUN_LOCK_KEY`, `RECONRUN`), sempre tomado antes do lock da cadeia.

## Nota (incremento 7b2, acréscimo — a decisão acima não muda)
`ListAuditEvents` e `VerifyAuditChain` ganharam as rotas `GET /audit-events` e
`GET /audit-events/verification` no 7b2
([ADR-0016](0016-borda-http-da-conciliacao-e-da-auditoria.md)).

## Nota (incremento 7c1, acréscimo — a decisão acima não muda)
A pergunta em aberto 2 foi resolvida no
[ADR-0017](0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md) (D11): a resolução de
`DUPLICADO` não indica qual liquidação é aceita; o motivo documenta a escolha. A porta de
resultados ganhou um método de leitura, `find_by_id(result_id)`, usado pelas ações manuais; ela
continua só com inserção e leitura (RN-32).
