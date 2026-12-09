# ADR-0019 — Datas fora da faixa no motor, tetos de datas e prazos na borda e registros gravados ilegíveis

- **Status:** Aceito
- **Data:** 2026-12-09
- **Regras relacionadas:** RN-13, RN-14, RN-15, RN-16, RN-17, RN-33, RN-34, RN-40, RN-41, RN-42

## Contexto
O [ADR-0016](0016-borda-http-da-conciliacao-e-da-auditoria.md) deixou duas pendências, cada
uma fixada num teste que esperava um `500` genérico:

- **P1 — `DateOutOfRangeError` na execução.** O motor calcula
  `data_prevista = transaction_date + settlement_days` pela porta `SettlementCalendar`
  (RN-17). Se a soma passa de 9999-12-31, `add_days` lança `DateOutOfRangeError` e o erro
  interrompia a execução **inteira**: `POST /reconciliations` respondia `500` para todas as
  chaves. Bastava um contrato com prazo enorme (a API aceitava até 2.147.483.647 dias) ou uma
  única linha importada com data perto de 9999-12-31 (o CSV aceitava de 0001-01-01 a
  9999-12-31). Como nada é excluído (RN-34), o `500` ficava permanente.
- **P2 — linha gravada ilegível.** `GET /audit-events` lê a trilha por
  `AuditEventRepository.list_all`, que reconstrói cada linha como `AuditEvent`. Uma linha
  adulterada direto no banco que passa pelas restrições do PostgreSQL, mas não pela validação
  do domínio (por exemplo, `occurred_at = 'infinity'`, que nem o driver converte, ou um autor
  só com NBSP), fazia a rota responder `500` não tratado. A verificação da cadeia já aponta
  essa linha como `INVALID_CONTENT` (`list_for_verification`, ADR-0015). O mesmo vale para
  `GET /reconciliation-results` e `reconciliation_results` (por exemplo,
  `reference_date = 'infinity'` ou `source` só com NBSP).

A usuária decidiu D1 (P1 por duas medidas juntas) e D2 (P2), descritas abaixo.

## Decisão

### D1 (a) — O motor isola a data fora da faixa por chave (RN-13, RN-15, RN-17)
- Em `reconcile` (`domain/reconciliation.py`), a classificação de cada grupo que não é
  `DUPLICADO` captura `DateOutOfRangeError` (só esse erro, nunca um genérico, RN-42) e
  classifica a chave como **`PENDENTE` sem divergências**. As demais chaves da execução seguem
  normalmente; nada é interrompido.
- "Sem divergências" vale para o grupo inteiro: num par cuja `data_prevista` não pode ser
  calculada, `MOEDA` e `VALOR` também não são registrados, mesmo quando valeriam. É uma
  exceção explícita à precedência da RN-15, escrita na própria RN-15 e na RN-13. `DUPLICADO`
  continua acima de tudo: o grupo com mais de uma liquidação não calcula datas (RN-14).
- A liquidação órfã não é afetada: a janela dela usa `days_between`, que não estoura (a
  diferença entre duas datas válidas sempre cabe num `timedelta`). Hoje só `expected_date`
  (par e lançamento órfão) pode lançar o erro; a captura cobre os três formatos para que um
  calendário futuro (RN-17) não reabra a pendência.
- O domínio continua puro: nenhuma dependência nova, nenhum relógio. A propriedade "o motor
  nunca deixa escapar `DateOutOfRangeError`" é testada com hypothesis sobre toda a faixa de
  `date` e prazos de 0 a 10¹² dias.
- No caso de uso nada muda: a chave `PENDENTE` é gravada como qualquer `PENDENTE` (sem evento,
  RN-31/ADR-0015) e reclassificada nas execuções seguintes (RN-23).

### D1 (b) — Tetos de negócio na borda (RN-41)
- **Datas de negócio de entrada: de 1900-01-01 a 2999-12-31, inclusive.** A faixa fica em
  `parse_iso_date` (`domain/input_formats.py`), o leitor único de datas da API e do CSV. Assim
  ela vale, de uma vez e do mesmo jeito, para todos os campos `date` de entrada que existem
  hoje: `transaction_date` e `settlement_date` do CSV, `valid_from` e `valid_until` do contrato
  e `reference_date` de `POST /reconciliations`. Mensagem fixa, sem o valor:
  `date must be between 1900-01-01 and 2999-12-31`. Na API, `422`; no CSV, um item de
  `BatchValidationError` com linha e campo, como os demais erros de formato.
- **`settlement_days` e `date_tolerance_days`: de 0 a 3.650, inclusive** (`MAX_DAY_COUNT`, em
  `api/schemas.py`). Acima disso, `422` com a mensagem do Pydantic
  (`Input should be less than or equal to 3650`), que nomeia o limite e não o valor. Os dois
  campos só existem na API de contratos; o CSV não tem prazos.
- Com os dois tetos, a maior `data_prevista` possível de dado novo é 2999-12-31 + 3.650 dias,
  muito abaixo de 9999-12-31: a borda impede que dado novo chegue ao caso (a).
- O domínio (`Contract`, `LedgerEntry`, `Settlement`) **não** ganhou os tetos: eles são da
  borda (RN-41), como o `> 0` dos valores. Dados já gravados fora das faixas continuam
  legíveis e são tratados por (a).
- **Sem migração.** Nenhum `CHECK` novo no banco: a RN-41 pede o teto na borda, e um `CHECK`
  sobre tabelas com dados já gravados fora da faixa exigiria decidir o que fazer com eles
  (RN-34 impede excluí-los). Fica registrado como possibilidade futura.

### D2 — `UnreadableStoredRecordError` (RN-42)
- **Camada: aplicação** (`application/ports.py`), ao lado de `UnreadableAuditEvent`. O erro faz
  parte do contrato das portas de leitura: quem lança é a infraestrutura (o repositório que lê
  a linha), quem trata é a API (o handler central). Pelos contratos do import-linter, a API só
  importa a infraestrutura em `app.py`/`main.py`, então um erro definido na infraestrutura não
  poderia ser mapeado em `api/errors.py`; a aplicação é a camada que as duas enxergam. Não é um
  `DomainError`: não é violação de regra de negócio, e sim um registro gravado que deixou de
  ser válido.
- Atributos: `record_type` (`"audit_event"` ou `"reconciliation_result"`) e `record_id` (o
  `event_id` ou o `result_id` da linha, colunas `uuid NOT NULL`, sempre legíveis). A mensagem
  traz só esses dois; o erro de domínio que motivou a recusa fica encadeado (`__cause__`), mas
  não é registrado nem devolvido.
- **Leitura segura no repositório.** `SqlAlchemyAuditEventRepository.list_all` passou a ler as
  linhas como `list_for_verification` já lia (instante em UTC e só quando o Python o
  representa; senão `NULL`, que o domínio recusa) e lança `UnreadableStoredRecordError` na
  primeira linha ilegível, em vez de deixar escapar o erro do driver ou do domínio.
  `SqlAlchemyReconciliationResultRepository.list_all` e `find_by_id` fazem o mesmo com
  `reference_date` (só entre 0001-01-01 e 9999-12-31; senão `NULL`) e com a recusa do domínio
  (`InvalidReconciliationResultError`).
- **`GET /reconciliation-results/{result_id}` (avaliado):** usa `find_by_id`, que reconstrói a
  linha pelo **mesmo** mecanismo da listagem (`stored_result_from_model` sobre a mesma
  tabela); por isso recebeu o mesmo tratamento. Efeito colateral: as ações manuais também
  leem o resultado referenciado por `find_by_id`, então uma linha ilegível ali também
  responde com este `500` próprio (a transação é desfeita inteira e, pela RN-22, o `500` não é
  guardado para a `Idempotency-Key`).
- **Resposta:** `500` em RFC 9457, `title` `Internal Server Error` e `detail` fixo
  `a stored record could not be read as a valid record; nothing was changed`, com o
  `instance` do `correlation_id`. Nada da linha (nem o id) vai na resposta.
- **Log:** um evento `unreadable_stored_record`, em nível `error`, com `correlation_id`,
  `status_code`, `error_type`, `record_type` e `record_id`. O identificador é seguro: é um UUID
  gerado pelo sistema numa coluna `uuid`, que não carrega texto livre. O conteúdo da linha, a
  mensagem do erro encadeado e o stack trace não são registrados.
- A verificação da cadeia (`GET /audit-events/verification`, `INVALID_CONTENT`) não muda.
- `current()` (usado pela execução e pelas ações manuais) e `last_for_append` (usado ao
  anexar eventos) **não** mudaram: uma linha ilegível lida por eles continua saindo como
  `500` genérico. Ficou fora do pedido (só as rotas de leitura).

## Alternativas consideradas
- **P1 como `DIVERGENTE` (com `PRAZO`):** descartada pela usuária; a data prevista não existe,
  então não há como afirmar que o prazo divergiu.
- **P1 com status HTTP próprio (opção c do ADR-0016):** manteria a execução inteira bloqueada
  por uma única chave.
- **Só os tetos da borda (b), sem (a):** não resolve dados já gravados, que não podem ser
  apagados (RN-34).
- **Teto só de `transaction_date + settlement_days ≤ 9999-12-31`:** regra dependente de dois
  campos de entidades diferentes (lançamento e contrato); os tetos independentes são mais
  simples de validar e explicar.
- **Faixa de datas só em `transaction_date`:** deixaria os campos de data com regras
  diferentes entre si; a usuária pediu consistência entre todos os campos `date` de entrada.
- **Tetos também no domínio:** tornaria ilegíveis os dados já gravados fora da faixa.
- **`UnreadableStoredRecordError` na infraestrutura:** a API não pode importá-la (contratos do
  import-linter); exigiria um handler genérico por tipo de base ou nome, frágil.
- **`UnreadableStoredRecordError` como `DomainError`:** não é regra de negócio violada; e o
  domínio não sabe de linhas nem de repositórios.
- **Pular a linha ilegível na listagem:** esconderia a adulteração do cliente da listagem; a
  verificação da cadeia já é o lugar de apontar a linha.
- **Capturar o erro do driver (`DataError`) em vez de ler a data de forma segura:** dependeria
  de como o SQLAlchemy embrulha erros durante o *fetch*; a leitura segura já existia em
  `list_for_verification` e é determinística.

## Consequências
- Positivas:
  - Uma chave com data absurda não derruba mais a execução: ela fica `PENDENTE` e as demais
    são conciliadas (P1 resolvida).
  - Dado novo fora das faixas é recusado na borda com mensagem clara.
  - Uma linha adulterada responde um `500` identificável e sem eco, e o log aponta tipo e id
    para investigação (P2 resolvida).
- Negativas / custos:
  - Uma chave `PENDENTE` por data fora da faixa não diz o motivo no resultado (não há campo
    de motivo); fica `PENDENTE` indefinidamente, até correção manual dos dados de origem (que
    não podem ser apagados, RN-34).
  - Num par assim, `MOEDA`/`VALOR` deixam de aparecer, por decisão.
  - Contratos com `valid_until` em 9999-12-31 (convenção comum de "sem fim") passam a ser
    recusados: o "sem fim" é `valid_until: null` (RN-06).
  - `list_all` de eventos e resultados lê colunas explícitas com `CASE`, em vez da entidade ORM.
- O que precisa ser verdade para revisitarmos esta decisão: um calendário de dias úteis
  (RN-17) com outra faixa; necessidade de datas antes de 1900 ou depois de 2999, ou de prazos
  acima de 10 anos; uma regra que peça o motivo do `PENDENTE` no resultado; ou a decisão de
  levar os tetos ao banco por `CHECK`.
