# Arquitetura

Arquitetura **hexagonal (Ports & Adapters)**, síncrona, com PostgreSQL. Decisões detalhadas em [`adr/`](adr/).

## Camadas

```
┌──────────────────────────────────────────────────────────┐
│ api/            FastAPI: rotas, schemas, erros, config   │──┐
├──────────────────────────────────────────────────────────┤  │
│ infrastructure/ SQLAlchemy, Alembic, parsers CSV         │──┤
├──────────────────────────────────────────────────────────┤  │ dependem de
│ application/    casos de uso + portas (Protocols)        │◄─┘
├──────────────────────────────────────────────────────────┤
│ domain/         entidades, Money, regras, motor (PURO)   │◄── application depende
└──────────────────────────────────────────────────────────┘
```

| Camada | Pode importar | Não pode importar |
|---|---|---|
| `domain` | biblioteca padrão | `application`, `infrastructure`, `api`, FastAPI, SQLAlchemy, Pydantic |
| `application` | `domain` | `infrastructure`, `api`, FastAPI, SQLAlchemy |
| `infrastructure` | `domain`, `application` | `api` |
| `api` | `application`, `domain`, `infrastructure` (apenas na composição/injeção) | — |

As regras são verificadas automaticamente pelo **import-linter** (contratos em `pyproject.toml`).

## Responsabilidades

- **domain** — `Money`, entidades imutáveis (`@dataclass(frozen=True)`), enums de status/divergência, cálculo do líquido esperado, correspondência por chave, motor de conciliação como função pura:
  `reconcile(settlements, ledger_entries, contracts, calendar, reference_date) -> tuple[ReconciliationResult, ...]` (`conciliacao.domain.reconciliation`).
  - Uma chave (fora de `DUPLICADO`) cuja data prevista sai da faixa de `date` (`DateOutOfRangeError`) é classificada `PENDENTE` sem divergências, isolada; as demais chaves seguem (RN-13, [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)).
  - A porta `SettlementCalendar` (Protocol) e sua implementação pura `CalendarDaysCalendar` ficam no domínio (`domain/settlement_calendar.py`), e não na `application`: o motor recebe o calendário como parâmetro e o domínio não pode importar `application` (RN-17, [ADR-0007](adr/0007-portas-do-motor-puro-no-dominio.md)). Uma futura `BusinessDaysCalendar` que dependa de I/O (feriados) poderá ser implementada fora do domínio, apenas satisfazendo o Protocol.
- **application** — casos de uso (`ImportBatch`, `RunReconciliation`, `ListReconciliationResults`, `GetReconciliationResult`, `AdjustResult`, `ResolveDuplicate`, `ReverseResult`, `ListAuditEvents`, `VerifyAuditChain`), portas (`Repository`, `UnitOfWork`, `Clock`, `IdGenerator`) e o erro de leitura `UnreadableStoredRecordError` (linha gravada que não é registro válido, lançado pela infraestrutura e mapeado pela API, [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)), montagem dos eventos de auditoria e do hash encadeado (`AppendAuditEvent`, `canonical_json`, `audit_event_hash`).
- **infrastructure** — modelos e repositórios SQLAlchemy, migrações Alembic, trigger append-only, parser CSV estrito, relógio do sistema e gerador de UUID4 (`infrastructure/system.py`, únicos leitores do relógio e do gerador aleatório). A configuração do processo (`pydantic-settings`) fica na `api` (`api/settings.py`, 8c, ADR-0021).
- **api** — rotas REST, validação de entrada (Pydantic strict), `Idempotency-Key` (RN-22, [ADR-0013](adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md)), conversão de erros para RFC 9457.

## Persistência

Decisões registradas no [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md).

- `infrastructure/db/models.py` — modelos SQLAlchemy 2.x (`contracts`, `ledger_entries`, `settlements`) com chave substituta, `NUMERIC(18,2)` para valores e `NUMERIC(9,6)` para taxas (RN-41) e constraints nomeadas por convenção (`pk_`, `uq_`, `ck_`).
- `infrastructure/db/mappers.py` — mapeamento explícito domínio ↔ modelo nos dois sentidos; na volta, as entidades passam pelos construtores do domínio e são revalidadas. Modelos ORM nunca saem da infraestrutura.
- `alembic.ini` e `migrations/` (na raiz do repositório) — migrações escritas/revisadas à mão; `env.py` lê a URL de `DATABASE_URL` e abre a conexão com o mesmo `connect_timeout` de 5 s da API (`CONNECT_TIMEOUT_SECONDS`, 8c, ADR-0021). As expressões de `CHECK` existem no modelo e na migração e são comparadas por teste (o autogenerate não compara `CHECK`).
- Integridade no banco: identificadores (`source`, `transaction_id`, `settlement_id`) com até 128 caracteres em todas as tabelas, por `CHECK (char_length(col) <= 128)` (migração `0003`; não `VARCHAR(128)`, que cortaria espaços finais em silêncio) (RN-41), unicidade (RN-21), valores de entrada `> 0` (RN-41), termos do contrato (RN-04, RN-05, RN-17), formato da moeda (RN-02) e ausência de `ON DELETE CASCADE` (RN-34).
- Limite numérico (RN-41): magnitude acima de `NUMERIC(18,2)` / `NUMERIC(9,6)` é rejeitada pelo banco (`numeric field overflow`), nunca truncada. **Casas decimais extras, porém, são arredondadas em silêncio pelo PostgreSQL** (meio para longe do zero) na coerção ao tipo da coluna, antes de qualquer `CHECK`: um `INSERT` direto de `100.005` vira `100.01`, e `0.0199995` em `fee_rate` vira `0.020000`. A proteção da RN-01 é gravar **exclusivamente via domínio e mapeadores**: `Money` rejeita mais de 2 casas e `Contract` rejeita taxa com mais de 6.
  - **Requisito para os repositórios (incremento 4b):** toda escrita passa pelas entidades de domínio e por `infrastructure/db/mappers.py`; nunca `INSERT`/`UPDATE` com valores crus vindos da borda. O teste de caracterização `test_rn01_rn41_database_silently_rounds_extra_decimal_places_on_direct_insert` documenta esse comportamento do banco.
- Repositórios e Unit of Work ([ADR-0009](adr/0009-repositorios-idempotentes-e-unit-of-work.md)):
  - Portas em `application/ports.py` (`typing.Protocol`, sem SQLAlchemy): `LedgerEntryRepository`, `SettlementRepository` e `ContractRepository` (`add`, `list_all`), `BatchRepository` (`add`, `find_by_hash`), `IdempotencyKeyRepository` (`claim`, `find`, `complete`, RN-22), `ReconciliationResultRepository` (`add`, `current`, `find_by_id`, `list_all`, RN-30) e `AuditEventRepository` (`last_for_append`, `add`, `list_all`, `list_for_verification`, RN-31 a RN-33), só inserção e leitura nos dois últimos (RN-32), `ReconciliationRunLock` (`acquire`, RN-23, [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md)) e `UnitOfWork` (gerenciador de contexto com os sete repositórios e o lock de execução, `savepoint()` e `commit()` explícito; sair sem commit ou por exceção desfaz o que não foi confirmado; exceção saindo de um `savepoint()` desfaz só o que foi escrito dentro dele). Também as portas `Clock` (`now()`) e `IdGenerator` (`new_id()`), injetadas (RN-16).
  - Implementações em `infrastructure/db/`: `repositories.py` (`SqlAlchemy*Repository`), `unit_of_work.py` (`SqlAlchemyUnitOfWork`, que recebe um `sessionmaker`) e `session.py` (`create_database_engine(url)` com `READ COMMITTED` e `connect_timeout` de 5 s no psycopg, 8c/ADR-0021, e `create_session_factory(engine)`). Escrita e leitura sempre via `mappers.py`; só entidades de domínio cruzam as portas.
  - RN-21: lançamentos e liquidações são gravados com `INSERT ... ON CONFLICT (chave de negócio) DO NOTHING RETURNING`; se nada for inserido, o registro existente é lido e comparado com a entidade inteira (idêntico → no-op; diferente → `ConflictingRecordError`, sem sobrescrever). Na corrida pela **mesma chave**, o PostgreSQL faz a segunda transação esperar a primeira, então a violação de `UNIQUE` não vaza. O alvo do conflito é só a chave de negócio, então violações de `CHECK` continuam aparecendo como erro do banco. A atomicidade do lote vem do rollback da UoW.
  - Lotes (RN-20): tabela `batches` (migração `0002`) com `UNIQUE (content_hash)`, `CHECK` do formato do hash (`^[0-9a-f]{64}$`) e do `batch_type` (valores de `BatchType`). `SqlAlchemyBatchRepository.add` usa `INSERT ... ON CONFLICT (content_hash) DO NOTHING RETURNING` e devolve se gravou; `find_by_hash` lê pelo hash.
  - Chaves de idempotência (RN-22): tabela `idempotency_keys` (migração `0004`) com `UNIQUE (route, idempotency_key)` e `CHECK`s da chave (1 a 128 caracteres de `!` a `~`), da rota, do hash, dos status guardados (`200`, `201`, `409`) e da resposta completa; `created_at` com `DEFAULT now()` (instante do banco, sem relógio na aplicação). `claim` usa `INSERT ... ON CONFLICT (route, idempotency_key) DO NOTHING RETURNING`; `complete`, `UPDATE` restrito à linha pendente; `savepoint()` usa `Session.begin_nested()`.
  - Usar a UoW ou uma referência a repositório depois do `with`, ou aninhar `with` na mesma UoW, lança `RuntimeError`; a fábrica usa `close_resets_only=False`, então uma sessão fechada não reabre transação (que poderia ficar *idle in transaction* segurando o lock de uma chave).
  - Leitura (`list_all`): sem filtros, em ordem da PK substituta (ordem de inserção), determinística e independente de collation; o motor reordena pela chave (RN-16).
  - Fakes com a mesma semântica em `tests/fakes/` (`InMemory*Repository`, `FakeUnitOfWork`), verificados pela mesma bateria de contrato (`tests/contracts/unit_of_work_contract.py`) que roda contra o SQLAlchemy em `tests/integration/`.
- Fora do banco, por decisão: não há `CHECK (valid_from <= valid_until)` nem exclusion constraint contra sobreposição de contratos; a unicidade do contrato vigente é garantida pelo domínio (`AmbiguousContractError`, RN-06).
- Ordenação: a ordem determinística vem do domínio (`match_by_key`, RN-16), e não de `ORDER BY` no banco; por isso o esquema não depende de collation e não usa `COLLATE "C"`.

## Resultados persistidos e trilha de auditoria (incremento 7a)

Decisões no [ADR-0014](adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), que complementa o [ADR-0004](adr/0004-auditoria-append-only-com-hash-encadeado.md). No 7a não havia endpoints; `VerifyAuditChain` e `ListAuditEvents` ganharam as rotas `GET /audit-events/verification` e `GET /audit-events` no 7b2 (seção API HTTP, [ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md)). O motor de conciliação não foi tocado. Os casos de uso que usam essa persistência são o `RunReconciliation` (7b1) e as ações manuais `AdjustResult`, `ResolveDuplicate` e `ReverseResult` (7c1), nas seções seguintes.

```
caso de uso do 7b/7c (uma UnitOfWork)
  → reconciliation_results.add(resultado)     # aponta o vigente da chave, senão StaleReconciliationResultError
  → AppendAuditEvent.apply(uow, NewAuditEvent)  # application/audit.py, sem commit
      → audit_events.last_for_append()          # pg_advisory_xact_lock(AUDIT_CHAIN_LOCK_KEY), depois
                                                #   lê o último evento (outro comando: vê o confirmado)
      → IdGenerator.new_id(), Clock.now()       # portas injetadas (UUID4, instante em UTC)
      → previous_hash = hash do último | 64 zeros
      → hash = SHA-256(previous_hash + canonical_json(evento))
      → audit_events.add(evento)
  → commit                                      # libera o lock

VerifyAuditChain.execute()  → list_for_verification() em ordem de inserção → verify_audit_chain
  → íntegra | primeiro evento inconsistente (event_id, posição, INVALID_CONTENT |
                                             INVALID_GENESIS | PREVIOUS_HASH_MISMATCH |
                                             HASH_MISMATCH)
```

- **Domínio** (Python puro, sem relógio nem hash):
  - `domain/stored_result.py`: `StoredReconciliationResult`;
  - `domain/audit.py`: `AuditEvent`, `AuditEventType`, `AuditEntityType`, `SYSTEM_AUTHOR` e `GENESIS_HASH`;
  - erros `InvalidReconciliationResultError`, `StaleReconciliationResultError` e `InvalidAuditEventError`.
  - O instante sem fuso é rejeitado, e o de outro offset vira o mesmo instante em UTC (RN-40).
- **Aplicação** (`application/audit.py`):
  - `canonical_json` e `audit_event_hash`, no formato da RN-33 emendada;
  - `AppendAuditEvent`, `verify_audit_chain`, `VerifyAuditChain` e `ListAuditEvents`.
- **Banco** (migração `0005`):
  - `reconciliation_results`:
    - histórico linear por chave: `UNIQUE (result_id)`, índice único parcial de um primeiro resultado por chave, FK composta para o anterior da mesma chave (sem cascata), `UNIQUE (previous_result_id)` e `previous_result_id <> result_id`;
    - status e divergências por `CHECK`; as divergências ficam num texto na ordem fixa, unidas por `,`;
    - identificadores com até 128 caracteres.
  - `audit_events`:
    - `CHECK`s de tipos, entidade e estados;
    - motivo obrigatório nos tipos manuais; motivo e autor não vazios;
    - hashes em hexadecimal minúsculo de 64 caracteres;
    - `UNIQUE (event_id)`, `UNIQUE (hash)` e `UNIQUE (previous_hash)` (sem bifurcação).
  - As duas tabelas têm o trigger de comando `<tabela>_append_only` (`forbid_append_only_change()`), que recusa `UPDATE`, `DELETE` e `TRUNCATE` (RN-32, RN-34).
- **Infraestrutura:**
  - `SqlAlchemyReconciliationResultRepository` e `SqlAlchemyAuditEventRepository`;
  - mapeadores `stored_result_*` e `audit_event_*`, que revalidam no domínio na leitura;
  - `SystemClock` e `Uuid4Generator` em `infrastructure/system.py`.
- **Testes:**
  - Os fakes `InMemoryReconciliationResultRepository` e `InMemoryAuditEventRepository` e os mesmos repositórios SQLAlchemy passam pelas baterias `ReconciliationResultContract` e `AuditEventContract` (`tests/contracts/unit_of_work_contract.py`).
  - Os testes de concorrência real ficam em `tests/integration/test_audit_trail.py`.
  - Os testes de adulteração desligam o trigger só dentro da transação do teste.
  - A limpeza do banco (`truncate_all_tables`, em `tests/postgres_fixtures.py`) usa `SET LOCAL session_replication_role = replica`, que ignora o trigger, inclusive o de `TRUNCATE`, só naquela transação (verificado por teste).

## Importação de lote (RN-20, RN-21)

```
bytes do arquivo + origem + tipo
  → parse_batch_csv (infrastructure/csv)    # BatchValidationError com todos os problemas, ou:
ParsedBatch (domínio: tipo e origem únicos, ao menos um registro, hash no formato)
  → ImportBatch.execute (application), numa única UnitOfWork
      → batches.find_by_hash(hash)          # existe → devolve o lote guardado, created=False, nada é gravado
      → batches.add(lote)                   # ON CONFLICT (content_hash) DO NOTHING
            False → outro import do mesmo lote confirmou antes: devolve o guardado, created=False
      → registros em ordem de chave          # (source, transaction_id) | (source, settlement_id)
      → commit                               # ConflictingRecordError → rollback de tudo, lote incluído
```

- **Hash do lote** (`domain/batch.py`, [ADR-0010](adr/0010-serializacao-canonica-do-hash-de-lote.md)): normalização da RN-20 sobre linhas já separadas em campos (cabeçalho incluído; CR e CRLF viram LF; só espaço e TAB removidos nas bordas; sem normalização Unicode), serialização com todo campo entre aspas e `SHA-256(origem entre aspas + "\n" + conteúdo)` em UTF-8.
- **Corrida do mesmo lote:** gravar a linha do lote antes dos registros faz o segundo import esperar, no `INSERT` do lote, a transação do primeiro; quando ela confirma, o `DO NOTHING` pula e o segundo termina como "já existente", sem erro do banco e sem tocar nos registros. Se a primeira desfizer, a segunda grava normalmente.
- **Decisão para o item 6 (API) — atendida** no incremento 6a: o tokenizador limita cada registro (cabeçalho ou linha de dados) a 32 campos (`MAX_FIELDS`, RN-41) e pula o excedente sem materializá-lo. Um registro com cerca de 10 milhões de `,` (dentro dos 10 MiB) passou de cerca de 7,6 s e 271 MiB para 0,23 s e 10 MiB (nota no [ADR-0011](adr/0011-tokenizador-rfc-4180-proprio-para-lotes-csv.md)).
- **Requisitos para o leitor CSV (incremento 5b) — atendidos** por `parse_batch_csv`:
  - [x] decodificar o arquivo com `utf-8-sig`, descartando o BOM UTF-8 inicial (RN-20);
  - [x] rejeitar origem com espaços nas bordas, em vez de corrigi-la: a origem entra no hash sem normalização (RN-20);
  - [x] os registros do `ParsedBatch` são montados a partir da saída de `normalize_rows`, a mesma usada no hash, e não das linhas cruas. Assim, hash igual implica registros iguais. Do contrário, um campo `a\rb` e outro `a\nb` (ou `" x"` e `"x"`) teriam o mesmo hash: o segundo lote seria tratado como reimportação do primeiro e seus registros, diferentes, seriam descartados em silêncio.
  - **Decisão tomada (RN-41):** manter a rejeição. A validação de campo obrigatório usa `str.strip()` e trata espaços Unicode (ex.: NBSP) como vazio, enquanto a normalização do hash remove só espaço e TAB. Um campo obrigatório só com NBSP vira um item do `BatchValidationError` (linha e campo) e o lote inteiro é rejeitado, sem gravar nada.
- **Leitor CSV estrito** (`infrastructure/csv/batch_reader.py`, `parse_batch_csv(raw, source, batch_type, max_bytes=10 MiB)`), conforme o layout da RN-41:
  1. Origem (vazia ou com espaço/TAB nas bordas) e tamanho (`len(raw) > max_bytes`) são verificados **antes** de decodificar; origem com NUL (U+0000) também é rejeitada; os problemas são reportados juntos.
  2. Decodificação `utf-8-sig`; bytes inválidos → um item com o deslocamento do byte no arquivo.
  3. Tokenizador RFC 4180 próprio ([ADR-0011](adr/0011-tokenizador-rfc-4180-proprio-para-lotes-csv.md), Aceito; congelado junto com o ADR-0010, pois a divisão em campos alimenta o hash): o módulo `csv` da biblioteca padrão aceita aspas soltas num campo sem aspas, mesmo com `strict=True`, e não informa a linha de início do registro. Separador `,`, registros terminados por CRLF, CR ou LF, aspas internas duplicadas. Aspas dentro de campo sem aspas, caractere (inclusive espaço/TAB) depois da aspa de fechamento e aspas não fechadas (inclusive `"ab""` no fim do arquivo) são erros. Ele guarda a **linha física onde cada registro começa** (cabeçalho = linha 1), então quebras de linha dentro de campos entre aspas não deslocam a numeração dos registros seguintes. Linha vazia é registro sem campos, como no módulo `csv`. O tokenizador é preguiçoso (gerador): a leitura pode parar no teto de erros, e uma sequência de linhas vazias vira um único evento com a contagem. Limite de **32 campos por registro** (`MAX_FIELDS`, RN-41): no 33º campo, o registro ganha o problema `record has more than 32 fields` (um problema de aspas anterior continua valendo como o único) e o resto dele é pulado num único passo de regex possessiva com a mesma gramática, sem materializar os campos excedentes, preservando fronteiras e linhas físicas dos registros seguintes. No cabeçalho, esse problema interrompe a leitura, como os demais erros de cabeçalho; numa linha de dados, vira um item e a leitura continua. `transaction_id` e `settlement_id` com mais de 128 caracteres (`MAX_IDENTIFIER_LENGTH`, em `domain/entities.py`) viram item `(linha, campo, identifier must not exceed 128 characters)`; a contagem é em caracteres (code points) **depois** da normalização da RN-20, ou seja, sobre o valor que vai para a entidade e para o banco; a origem, que não é normalizada, é contada como informada e vira item de origem. Arquivos aceitos têm no máximo 6 colunas, então a divisão em campos e os hashes não mudam.
  4. `normalize_rows` sobre os campos; cabeçalho comparado depois da normalização, sensível a maiúsculas, com o conjunto exato do tipo (`gross_amount` opcional só em liquidações). Linhas em branco (sem campos, ou um campo vazio depois da normalização) ficam pendentes só como contagem de campos (um byte por linha): seguidas de um registro, estão no meio e viram erro de número de campos; no fim do arquivo, são descartadas sem materializar registros, como a normalização do hash faz. O hash é calculado sobre as linhas não vazias, o que dá o mesmo valor da função de domínio sobre todas as linhas.
  5. Cada linha é convertida em `Settlement` ou `LedgerEntry` com validação por campo: valores `^[0-9]+(\.[0-9]{1,2})?$` (classes ASCII, pois `\d` aceitaria outros dígitos Unicode), `> 0` e no máximo 16 dígitos inteiros (`NUMERIC(18,2)`); datas `^[0-9]{4}-[0-9]{2}-[0-9]{2}$` antes de `date.fromisoformat` (que, sozinho, aceita `20260310` e `2026-W11-2`); moeda `^[A-Z]{3}$`; NUL em qualquer campo vira item (no cabeçalho, pela posição da coluna).
  6. Todos os problemas viram `BatchValidationIssue` (linha, campo, motivo, sem ecoar conteúdo) e são lançados juntos num `BatchValidationError`, até o teto `MAX_ISSUES` = 1.000 (RN-41): o 1.001º erro **para a leitura** (o tokenizador não segue adiante) e, no lugar dele, entra um item final (`too many errors; further errors were not listed`), então a tupla tem no máximo 1.001 itens. Com exatamente 1.000 erros não há item final, porque não há erro não listado. A mensagem da exceção continua exibindo no máximo 20 itens. Origem/tamanho, decodificação, arquivo vazio e cabeçalho interrompem a leitura, porque o resto não pode ser lido de forma confiável. Arquivo sem registros (só cabeçalho) → item `file has no records`, antes de montar o `ParsedBatch` (RN-41); o `ParsedBatch` construído diretamente continua lançando `InvalidBatchError` (RN-20).
  - Chave repetida dentro do arquivo não é tratada no leitor: fica com a RN-21 na importação.
- **Sem deadlock entre lotes com chaves sobrepostas:** como todo lote grava seus registros na mesma ordem total de chave (comparação de `str` por code point), duas transações nunca esperam uma pela outra em ciclo; no pior caso, a segunda espera a primeira terminar.

## API HTTP (incrementos 6a, 6b, 6c, 7b2 e 7c2)

Decisões no [ADR-0012](adr/0012-borda-http-corpo-em-streaming-problem-details-e-correlation-id.md)
(com a nota do corpo JSON do 6b), para as rotas de conciliação e auditoria no
[ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md) e, para as ações manuais e a
consulta por id, no [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md).

| Rota | Incremento | Caso de uso | Sucesso |
|---|---|---|---|
| `POST /batches` | 6a | `ImportBatch` | `201` (novo) / `200` (já existia) |
| `POST /contracts` | 6b | `RegisterContract` | `201` |
| `GET /contracts` | 6b | `ListContracts` | `200` |
| `POST /reconciliations` | 7b2 | `RunReconciliation` | `200` |
| `GET /reconciliation-results` | 7b2 | `ListReconciliationResults` | `200` |
| `GET /reconciliation-results/{result_id}` | 7c2 | `GetReconciliationResult` | `200` |
| `POST /reconciliation-results/{result_id}/adjustments` | 7c2 | `AdjustResult` | `201` |
| `POST /reconciliation-results/{result_id}/resolutions` | 7c2 | `ResolveDuplicate` | `201` |
| `POST /reconciliation-results/{result_id}/reversals` | 7c2 | `ReverseResult` | `201` |
| `GET /audit-events` | 7b2 | `ListAuditEvents` | `200` |
| `GET /audit-events/verification` | 7b2 | `VerifyAuditChain` | `200` (íntegra ou não) |
| `GET /exports/reconciliation-results.csv` | 8b | `ListReconciliationResults` | `200` (CSV) |
| `GET /exports/audit-events.csv` | 8b | `ListAuditEvents` | `200` (CSV) |
| `GET /health/live` | 8c | — (não consulta nada) | `200` |
| `GET /health/ready` | 8c | — (porta `DatabaseProbe`) | `200` / `503` |

```
POST /batches?source=...&batch_type=settlements|ledger_entries   (corpo: CSV cru, Content-Type: text/csv)
  → CorrelationIdMiddleware        # UUID4 novo por requisição; X-Correlation-ID em toda resposta
  → read_csv_body (dependência)    # 415 se não for text/csv; 413 pelo Content-Length declarado
                                   #   ou ao passar do limite (padrão 10 MiB) lendo em streaming
  → ImportBatchQuery               # source (até 128 caracteres) e batch_type obrigatórios;
                                   #   parâmetro desconhecido ou repetido → 422
                                   #   (todo 422 da query vem depois de 415/413)
  → idempotency_key (RN-22)        # no endpoint: cabeçalho repetido ou fora do formato → 422
  → parse_batch_csv                # BatchValidationError → 422 com errors
  → ImportBatch.execute            # numa UoW nova por requisição; ConflictingRecordError → 409
                                   #   (com Idempotency-Key: run_idempotently, ver abaixo)
  → 201 (novo) | 200 (já existia)  {source, batch_type, content_hash, created}

POST /contracts   (corpo: JSON, Content-Type: application/json; sem query)
  → CorrelationIdMiddleware
  → read_json_body (dependência)    # require_json_media_type: 415 se não for application/json
                                   #   (inclusive outros +json, com qualquer corpo); 413 pelo
                                   #   Content-Length declarado ou ao passar de 64 KiB em streaming
  → reject_query_parameters        # qualquer parâmetro de query → 422 (só o nome)
  → idempotency_key (RN-22)        # no endpoint: cabeçalho repetido ou fora do formato → 422
  → parse_json_body(ContractIn)    # JSON inválido ou chave repetida em qualquer nível → 422;
                                   #   schema estrito (formatos de domain/input_formats.py) → 422
  → to_contract (mappers)          # Contract do domínio; InvalidCurrencyError etc. → 422
  → RegisterContract.execute       # numa UoW nova; duplicados/sobrepostos aceitos (RN-06)
                                   #   (com Idempotency-Key: run_idempotently, ver abaixo)
  → 201  {source, currency, fee_rate (6 casas), fixed_fee, amount_tolerance (2 casas), ...}

GET /contracts    (sem query)
  → reject_query_parameters → ListContracts.execute → 200 [contratos em ordem de inserção]

POST /reconciliations   (corpo: JSON {"reference_date": "AAAA-MM-DD"}; sem query; ADR-0016)
  → CorrelationIdMiddleware
  → read_json_body                 # 415 / 413, como em POST /contracts
  → reject_query_parameters        # qualquer parâmetro de query → 422
  → parse_json_body(ReconciliationIn)   # JSON inválido, chave repetida, campo desconhecido,
                                   #   reference_date ausente ou fora de AAAA-MM-DD → 422
  → to_reference_date (mappers)    # date puro (parse_iso_date)
  → RunReconciliation(uow, clock, ids).execute(reference_date, correlation_id da requisição)
                                   #   StaleReconciliationResultError → 409 com o texto neutro
  → 200 [{source, transaction_id, status, outcome}]   # uma por chave, em ordem de chave
  # Idempotency-Key: ignorado (não validado nem guardado); o reprocessamento é seguro pela RN-23

GET /reconciliation-results   (sem query)
  → reject_query_parameters → ListReconciliationResults.execute   # list_all; o último de cada
                                                                  #   chave é o vigente
  → 200 [{result_id, source, transaction_id, status, discrepancies, reference_date,
          previous_result_id}]   # só os vigentes, em ordem de chave

GET /reconciliation-results/{result_id}   (sem query; ADR-0018)
  → reject_query_parameters        # 422 da query antes do 422 do result_id
  → result_id: UUID                # validado pelo FastAPI depois das dependências; não UUID → 422
                                   #   com texto fixo (sem o caractere que o Pydantic citaria)
  → GetReconciliationResult.execute   # find_by_id; inexistente → 404
  → 200 {result_id, ...}           # qualquer resultado, vigente ou não; mesmo schema, sem is_current
  # Idempotency-Key: ignorado

POST /reconciliation-results/{result_id}/adjustments | resolutions | reversals   (corpo JSON; ADR-0018)
  → CorrelationIdMiddleware
  → read_json_body                 # 415 / 413, como em POST /contracts
  → reject_query_parameters        # qualquer parâmetro de query → 422
  → result_id: UUID                # não UUID → 422 (texto fixo)
  → idempotency_key (RN-22)        # no endpoint: cabeçalho repetido ou fora do formato → 422
  → parse_json_body(ManualActionIn | ResolutionIn)   # tipos e valores fechados; JSON inválido,
                                   #   chave repetida, campo desconhecido ou ausente, new_status
                                   #   fora de CONCILIADO/DIVERGENTE → 422
  → sem chave: AdjustResult | ResolveDuplicate | ReverseResult .execute(...)
                                   #   ManualCorrection antes de abrir a UoW → 422 (texto fixo)
    com chave: X.correction(...)   # ManualCorrection antes de reivindicar a chave → 422
               → run_idempotently(path_params={"result_id": result_id})
                   → RunIdempotently: claim da chave → X.apply(transação, ...) → só o 201 é
                     guardado; 404/409/422 desfazem a reivindicação
  # dentro da ação: RECONRUN → find_by_id (404) → vigente? (409 neutro) → transição (409)
  #   → resultado novo + evento manual (AUDITCHN), correlation_id = X-Correlation-ID
  → 201 {result_id, ...}           # o resultado NOVO, sem Location; o evento não vai na resposta

GET /audit-events   (sem query)
  → reject_query_parameters → ListAuditEvents.execute
  → 200 [{event_id, event_type, entity_type, entity_id, previous_state, new_state, reason,
          author, occurred_at (ISO 8601 UTC, microssegundos e Z), correlation_id,
          previous_hash, hash}]   # em ordem de inserção (ordem da cadeia)

GET /audit-events/verification   (sem query)
  → reject_query_parameters → VerifyAuditChain.execute
  → 200 {intact, event_id, position, issue}   # também com a cadeia quebrada: é um relatório

GET /exports/reconciliation-results.csv | /exports/audit-events.csv   (sem query; 8b, ADR-0020)
  → reject_query_parameters        # qualquer parâmetro de query → 422
  → ListReconciliationResults | ListAuditEvents .execute   # as mesmas leituras das listagens JSON;
                                   #   linha ilegível → UnreadableStoredRecordError → 500 próprio
  → reconciliation_results_csv | audit_events_csv (api/csv_export.py)
                                   # linhas pelos mapeadores JSON; write_csv: BOM + UTF-8,
                                   #   QUOTE_ALL, CRLF, texto protegido (RN-43), Money sem prefixo
  → 200 text/csv; charset=utf-8, Content-Disposition: attachment; filename="<nome fixo>.csv"
                                   # corpo inteiro, sem streaming
```

- **Módulos** (`src/conciliacao/api/`):
  - `app.py`: raiz de composição (`create_app(session_factory)`) e, junto com `main.py` (que usa as fábricas de engine e de sessão), um dos **únicos** módulos da `api` que importam a `infrastructure` (`SqlAlchemyUnitOfWork`, `parse_batch_csv`, `DEFAULT_MAX_BYTES`, `SystemClock`, `Uuid4Generator` e, no 8c, `SqlAlchemyDatabaseProbe`). Guarda as implementações num `Wiring` em `app.state`. `create_app(session_factory, *, max_upload_bytes=DEFAULT_MAX_BYTES)` (8c): o limite dos arquivos de importação vai tanto para a leitura em streaming (`Wiring.max_body_bytes`, `413`) quanto para o leitor CSV (`partial(parse_batch_csv, max_bytes=...)`); valor fora de 1 a `MAX_ALLOWED_BYTES` (100 MiB) → `ValueError`.
  - `main.py`: `conciliacao.api.main:app`; lê a configuração por `load_settings()` na inicialização, configura os logs JSON (`logs.py`), cria a engine com a URL e chama `create_app` com o limite de upload. Único módulo que importa `settings.py`.
  - `settings.py` (8c, [ADR-0021](adr/0021-configuracao-health-checks-e-docker.md)): `Settings` (pydantic-settings, só variáveis de ambiente, imutável) com `DATABASE_URL` (obrigatória, `SecretStr`, bordas removidas; vazia = ausente) e `CONCILIACAO_MAX_UPLOAD_BYTES` (só dígitos ASCII, de 1 a 104.857.600 = 100 MiB inclusivo, padrão 10.485.760, igual ao `DEFAULT_MAX_BYTES` do leitor; o teto igual ao `MAX_ALLOWED_BYTES` que `create_app` também verifica, ambos fixados por teste). `load_settings()` troca o `ValidationError` por `InvalidSettingsError` (`RuntimeError`) com um texto fixo por variável, `from None`: nem a mensagem nem a exceção encadeada trazem o valor (a URL e a senha). O limite do corpo JSON (64 KiB) não é configurável.
  - `routes/health.py` (8c, ADR-0021): `GET /health/live` (`200 {"status": "ok"}`, sem banco nem UoW) e `GET /health/ready` (`DatabaseProbe.ping()`, `SELECT 1`; `200` ou `503`). Sem corpo, sem `Idempotency-Key`, query → `422`. A porta `DatabaseProbe` e o erro `DatabaseUnavailableError` ficam em `application/ports.py`; a implementação `SqlAlchemyDatabaseProbe` (`infrastructure/db/health.py`) converte só `SQLAlchemyError` em `DatabaseUnavailableError(cause_type)`, sem encadear o erro original. Sem caso de uso: não há regra de negócio.
  - `dependencies.py`: `get_unit_of_work` (UoW nova por requisição; o caso de uso abre e fecha a transação), `get_batch_parser`, `get_clock` e `get_id_generator` (o `Wiring` guarda `SystemClock` e `Uuid4Generator`; os testes os trocam por `FakeClock` e `SequentialIdGenerator`), `read_csv_body` e `read_json_body` (que compartilham a leitura em streaming com limite, `_read_limited_body`), `require_json_media_type`, `parse_json_body` (decodifica o JSON recusando chaves repetidas e valida com o schema), `reject_query_parameters` (rotas sem query) e `reject_repeated_query_parameters` (`POST /batches`). Os testes trocam a UoW, o parser, o relógio ou o gerador de IDs por `app.dependency_overrides`.
  - `routes/manual_actions.py` (7c2): as três ações manuais, finas, com `Idempotency-Key` opcional; sem chave chamam `execute` (transação própria), com chave constroem o `ManualCorrection` pelo `correction` do caso de uso e rodam `apply` dentro do `RunIdempotently`. O corpo é documentado no OpenAPI por `openapi_extra`, com as referências aos enums apontando para `#/components/schemas`.
  - `routes/reconciliations.py` (`POST /reconciliations`, `GET /reconciliation-results` e, no 7c2, `GET /reconciliation-results/{result_id}`) e `routes/audit.py` (`GET /audit-events` e `GET /audit-events/verification`), no 7b2: rotas finas e síncronas, cada uma com um caso de uso; o corpo do `POST` é lido e validado como o de `POST /contracts`, e o `correlation_id` da requisição vai para o caso de uso. Os schemas de resposta usam os enums do domínio e da aplicação (valores em português para status, tipo de evento e entidade).
  - `routes/exports.py` e `csv_export.py` (8b, [ADR-0020](adr/0020-exportacao-csv-segura.md)): as duas exportações CSV, finas, com os mesmos casos de uso das listagens JSON. O escritor (`write_csv`, `protect_text`) e as colunas ficam na `api`, não na infraestrutura: o CSV é a representação HTTP de uma leitura, como o JSON, só usa a biblioteca padrão e o `Money` do domínio, sem I/O; na infraestrutura, a `api` só o alcançaria por uma porta nova e injeção pelo `Wiring`. Texto que comece com `=`, `+`, `-`, `@`, TAB ou CR recebe `'` (RN-43); `Money` sai com 2 casas, sem prefixo; toda outra coluna (UUID, datas, enums, hashes) é texto e passa pela proteção, inócua nesses formatos.
  - `routes/batches.py` e `routes/contracts.py`: rotas finas e síncronas (`def`, [ADR-0006](adr/0006-execucao-sincrona.md)). Validam, chamam **um** caso de uso (`ImportBatch`, `RegisterContract` ou `ListContracts`; com `Idempotency-Key`, o mesmo caso de uso dentro de `RunIdempotently`, por `run_idempotently`) e mapeiam a resposta. O corpo de `POST /contracts` não é parâmetro de corpo do FastAPI (que o decodificaria antes das dependências, sem limite e aceitando chave repetida): é lido por `read_json_body` e validado por `parse_json_body` no endpoint, depois da verificação da chave, e continua documentado no OpenAPI por `openapi_extra` com o schema de `ContractIn`.
  - `idempotency.py`: `run_idempotently` (monta o `IdempotentRequest` com o escopo da rota e o `request_fingerprint`, chama `RunIdempotently` e devolve os bytes guardados como `Response`), `stored_json` (resposta de sucesso serializada como o FastAPI faria) e `IDEMPOTENCY_KEY_OPENAPI` (o cabeçalho no OpenAPI). `application/idempotency.py`: `is_valid_idempotency_key`, `request_fingerprint`, `IdempotentRequest` e o caso de uso `RunIdempotently`.
  - `application/contracts.py`: casos de uso `RegisterContract` (grava o `Contract` já validado pelo domínio, numa transação) e `ListContracts` (todos, em ordem de inserção, RN-16). Não há regra de identidade de contrato: duplicados e sobrepostos são gravados, e a RN-06 escolhe o vigente na conciliação.
  - `schemas.py` (Pydantic `strict`, `extra="forbid"`, `frozen`) e `mappers.py` (`settlements`/`ledger_entries` ↔ `BatchType`, resultado → resposta, issues → `errors`, `ContractIn` → `Contract` e `Contract` → resposta com taxa em 6 casas e valores em 2, por `quantize` com `Inexact` capturado, que nunca arredonda).
  - `domain/input_formats.py`: formatos estritos de texto da entrada (`parse_amount`, `parse_fee_rate`, `parse_iso_date`, `source_problems`), usados pelo leitor CSV e pela API. Fica no **domínio** (biblioteca padrão pura) porque é a única camada que `api` e `infrastructure` podem importar: a `api` não importa a infraestrutura (ADR-0001), e as duas bordas precisam das mesmas regras da RN-41, escritas uma vez. Erros com motivo fixo, sem eco do valor.
  - `errors.py`: handler central RFC 9457 (`application/problem+json`, `type` `about:blank`, `title` = frase do status, `status`, `detail`, `instance` = `urn:uuid:<correlation_id>`): `BatchValidationError` → 422 com `errors: [{line, field, message}]` (até 1.001 itens); `InvalidBatchError`, validação da query e do corpo JSON → 422; `InvalidContractError`, `InvalidFeeRateError`, `CurrencyMismatchError` e `InvalidCurrencyError` (contratos) → 422 com texto fixo; `ConflictingRecordError` → 409 (`conflicting_record_response`, público para ser guardado pela RN-22); `IdempotencyKeyReusedError` → 409 com texto fixo, sem ecoar a chave; `StaleReconciliationResultError` → 409 com um texto neutro único para todas as rotas (7c2), sem a mensagem (que cita a chave ou o id); `InvalidTransitionError` → 409, `ReconciliationResultNotFoundError` → 404 e `InvalidManualActionError` → 422, todos com texto fixo (7c2); UUID inválido no caminho → 422 com mensagem fixa (a do Pydantic cita um caractere do valor); `UnreadableStoredRecordError` → 500 com texto fixo próprio e log `unreadable_stored_record` em nível `error` (tipo e id da linha, nunca o conteúdo; 8a, ADR-0019); `DatabaseUnavailableError` → 503 com o texto fixo `the database is not available` e log `database_unavailable` em nível `warning` só com os tipos (`error_type`, `cause_type`) (8c, ADR-0021); tamanho → 413; Content-Type → 415; demais erros HTTP do framework (rota inexistente 404, método 405) → o próprio status.
  - `correlation.py`: middleware ASGI que gera o `correlation_id` (ignora o valor enviado pelo cliente), o vincula às contextvars do structlog, devolve `X-Correlation-ID` em todas as respostas e registra `request_finished` (método, caminho e status). É o **único** `except Exception` (RN-42): registra `unhandled_error` com o `correlation_id`, o tipo da exceção e os locais do traceback, sem a mensagem, e responde 500 genérico.
- **Sem eco do lote nem do corpo** (RN-41, RN-42): respostas e logs nunca trazem conteúdo do arquivo nem valores do JSON enviado (as mensagens dos erros de contrato do domínio também viram textos fixos). As mensagens de `ConflictingRecordError` e `InvalidBatchError` podem citar chaves ou valores, então viram textos fixos; as mensagens das issues já não ecoam conteúdo; a mensagem de exceções inesperadas não é logada (erros do banco carregam os parâmetros do SQL).
- **Query estrita (RN-41):** parâmetro desconhecido → 422 (`extra="forbid"`); parâmetro repetido, como `?source=a&source=b`, → 422 pela dependência de rota `reject_repeated_query_parameters` (que depende de `read_csv_body`, em cache por requisição, para que 415/413 venham antes de qualquer 422 da query, como os demais erros de query) (o FastAPI ficaria com um dos valores em silêncio), mesmo com valores iguais; `source` com mais de 128 caracteres → 422.
- **Contrato do import-linter:** `API: só app.py e main.py importam infraestrutura e persistência` (`forbidden`, fonte `conciliacao.api`, proibidos `conciliacao.infrastructure`, `sqlalchemy`, `psycopg` e `alembic`). Só os imports de `app.py` e `main.py` são ignorados, então todo módulo novo da `api` já fica coberto sem precisar ser listado. Um segundo contrato, `API: só main.py importa a raiz de composição (app.py)`, proíbe `conciliacao.api.app` em todo o pacote (fonte `conciliacao.api.*`, que cobre cada módulo e subpacote, inclusive os novos; com a fonte `conciliacao.api`, que contém o próprio `app`, o import-linter pularia o par), com exceção de `main.py`, fechando o caminho indireto (um módulo da `api` que importasse `app` alcançaria a infraestrutura por ele). No 8c, mais dois contratos (ADR-0021): `API: só main.py importa as configurações (settings.py)` e `pydantic-settings só em api/settings.py` (proibido em todo módulo da `api`, na `application` e na `infrastructure`; o domínio já o proibia).
- **Corpo JSON (RN-41, 6b):** no máximo 64 KiB (`MAX_JSON_BODY_BYTES` = 65.536 bytes), lido em streaming sem confiar no `Content-Length` (413); chave repetida em qualquer nível do JSON → 422 com o nome da chave, mesmo com valores iguais (coerente com colunas CSV e parâmetros de query repetidos); JSON que o decodificador recusa (malformado, bytes que não são UTF-8/16/32, inteiro com mais de 4.300 dígitos, aninhamento profundo) → 422, nunca 500; corpo que não é objeto JSON → 422 com texto fixo, sem o nome interno do schema; origem com surrogate (U+D800 a U+DFFF, só alcançável por escape JSON) → 422, em vez de 500 no banco. Ordem: 415 → 413 → 422 da query → 422 do corpo. Prazos (`settlement_days`, `date_tolerance_days`) vão de 0 a 3.650 dias, teto de negócio da RN-41 (8a, ADR-0019), e acima disso são 422 na borda, antes do banco. Todas as datas de negócio de entrada (API e CSV) passam por `parse_iso_date`, que só aceita de 1900-01-01 a 2999-12-31.
- **Nomes no `detail` dos 422:** nomes de chaves do corpo e de parâmetros de query, que vêm do cliente, são cortados em 64 caracteres (com `…`), têm a barra invertida literal duplicada e os caracteres não imprimíveis (controles como NUL, quebras de linha, caracteres de formatação, surrogates) escapados como `\uXXXX`; valores nunca aparecem.
- **`Idempotency-Key` (RN-22, incremento 6c, [ADR-0013](adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md); ações manuais no 7c2, [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md)):** opcional em `POST /batches`, `POST /contracts` e nas três ações manuais; sem ele, as rotas seguem o caminho anterior (`ImportBatch.execute` / `RegisterContract.execute`) e não tocam em `idempotency_keys`. Com ele:

  ```
  415 → 413 → 422 query → idempotency_key (422) → 422 corpo        # nada disso é guardado
  → run_idempotently (api/idempotency.py)
      → IdempotentRequest(route="POST /batches", key, request_hash=request_fingerprint(
            media type normalizado, pares de query decodificados e ordenados, bytes do corpo))
      → RunIdempotently.execute (application/idempotency.py), numa única UoW
          → idempotency_keys.claim            # INSERT ... ON CONFLICT DO NOTHING; a 2ª espera aqui
              False → find: hash igual → resposta guardada (sem efeito)
                            hash diferente → IdempotencyKeyReusedError → 409 (não guardado)
              True  → savepoint: ImportBatch.apply | RegisterContract.apply (sem commit)
                          ConflictingRecordError → desfaz o savepoint; 409 de conflicting_record_response
                    → idempotency_keys.complete(resposta) → commit (efeito + chave juntos)
      → Response(bytes guardados, status, media type)   # X-Correlation-ID novo (middleware)
  ```

  - Escopo: `método + caminho concreto` (7c2): o modelo da rota casada (`route.path_format`) com cada parâmetro de caminho no valor validado, em forma canônica (UUID em minúsculas com hífens), ex.: `POST /reconciliation-results/<uuid>/adjustments`. Grafias diferentes do mesmo id, percent-encoding e prefixo de proxy (`root_path`) não mudam o escopo; para `/batches` e `/contracts`, sem parâmetros, o valor é o mesmo de antes (`POST /batches`, `POST /contracts`).
  - Ordem dos locks com chave: linha da chave (`idempotency_keys`) → `RECONRUN` → `AUDITCHN` (ações manuais); sem chave, `RECONRUN` → `AUDITCHN`.
  - Formato da chave: 1 a 128 caracteres de `0x21` a `0x7E` (sem espaço); cabeçalho repetido → 422; o `detail` nomeia `header.Idempotency-Key` e nunca o valor; a chave não é logada.
  - Respostas guardadas: `201`, `200` (reimportação, RN-20) e o `409` de `ConflictingRecordError`, como bytes (nas ações manuais, só o `201`: `404`, `409` e `422` de negócio desfazem a reivindicação); a resposta nova e a repetida são idênticas (inclusive o `instance` do 409, que é o da primeira requisição).
  - `stored_json` serializa o schema de resposta com o mesmo `JSONResponse` do FastAPI, então o corpo com chave é byte a byte igual ao sem chave.
  - O cabeçalho é documentado no OpenAPI por `openapi_extra` (`IDEMPOTENCY_KEY_OPENAPI`).
- **Rotas de conciliação e auditoria (7b2, ADR-0016):** `POST /reconciliations` sem `Idempotency-Key` (não está entre as rotas da RN-22; o cabeçalho é ignorado, como em `GET /contracts`, e o reprocessamento é seguro pela RN-23); `200` com a lista por chave, sem resumo agregado; `GET /reconciliation-results` só com os vigentes; as quatro rotas sem query e sem paginação; a verificação da cadeia responde `200` também quando a cadeia está quebrada. `InvalidReferenceDateError` é inalcançável pela API (o schema só produz `date` puro). Testes com fakes em `tests/unit/api/test_reconciliation_routes.py` e `tests/unit/api/test_audit_routes.py`; no PostgreSQL, `tests/e2e/test_reconciliation_api.py` (ponta a ponta, `POST` seguido dos três `GET`, adulteração apontada pela verificação).
- **Ações manuais e consulta por id (7c2, ADR-0018):** sub-rota por ação; `201` com o resultado novo, sem `Location`; `GET /reconciliation-results/{result_id}` devolve qualquer resultado (vigente ou não), sem `is_current`. Ordem: `415` → `413` → `422` query → `422` `result_id` → `422` chave → `422` corpo → `422` domínio → lock, leitura e efeito. Testes com fakes em `tests/unit/api/test_manual_action_routes.py`; no PostgreSQL, `tests/e2e/test_manual_actions_api.py` (importar → conciliar → cada ação → consulta por id do original e do novo → cadeia íntegra e `hash` recalculado; concorrência com a mesma chave e com chaves diferentes).
- **Sem autenticação** (decisão da usuária, MVP): a API não deve ser exposta publicamente sem uma camada de autenticação à frente. Nas ações manuais, o autor é o informado no corpo; a identidade fica sob responsabilidade do cliente (ADR-0018).

## Execução da conciliação (incremento 7b1)

Decisões no [ADR-0015](adr/0015-execucao-da-conciliacao-persistida.md). Exposto por `POST /reconciliations` no 7b2 ([ADR-0016](adr/0016-borda-http-da-conciliacao-e-da-auditoria.md)); o motor não foi alterado.

```
RunReconciliation.execute(reference_date, correlation_id)   # application/reconciliation.py
  → reference_date precisa ser date puro (datetime → InvalidReferenceDateError, RN-40)
  → uma UnitOfWork:
      → reconciliation_run_lock.acquire()        # pg_advisory_xact_lock(RECONCILIATION_RUN_LOCK_KEY),
                                                 #   antes de qualquer leitura
      → settlements / ledger_entries / contracts .list_all()
      → reconcile(..., CalendarDaysCalendar(), reference_date)   # puro (RN-16, RN-17)
      → para cada chave, em ordem de chave:
          vigente = reconciliation_results.current(chave)
          nenhum      + PENDENTE   → grava o 1º resultado, sem evento          CREATED
          nenhum      + finalizado → grava o 1º resultado + evento (de nada)   CREATED
          PENDENTE    + PENDENTE   → nada                                       UNCHANGED
          PENDENTE    + finalizado → grava resultado novo + evento (de PENDENTE) TRANSITIONED
          finalizado  + igual      → nada                                       UNCHANGED
          finalizado  + diferente  → nada (RN-30)            FINALIZED_DIFFERS_FROM_ENGINE
          evento: AppendAuditEvent (lock da cadeia depois do de execução), TRANSICAO_AUTOMATICA,
                  entity_id = result_id novo, autor "sistema", sem motivo, correlation_id
      → commit (único); qualquer erro desfaz tudo
  → tuple[ReconciledKey(key, status vigente, KeyOutcome)] em ordem de chave
```

- **Locks:** sempre execução (`RECONRUN`) → cadeia (`AUDITCHN`). Uma execução simultânea espera a primeira terminar e só então lê; com os mesmos dados, não grava nada (RN-23).
- **Corrida com outro escritor de resultados** (sem o lock de execução): `SqlAlchemyReconciliationResultRepository.add` traduz a violação de `uq_reconciliation_results_first_result_per_key` ou `uq_reconciliation_results_previous_result_id` em `StaleReconciliationResultError` (causa encadeada); outros erros de integridade saem como estão. A execução inteira é desfeita.
- **Verificação da cadeia tolerante a linhas ilegíveis:** `AuditEventRepository.list_for_verification` devolve `UnreadableAuditEvent(event_id)` para a linha que o domínio recusa (ex.: autor só com `U+00A0`). No PostgreSQL o instante é lido em UTC e só quando o Python o representa (senão `NULL`), então `'infinity'` ou ano 10000 não derrubam o driver; `VerifyAuditChain` aponta a linha como `INVALID_CONTENT`.
- **Listagens com linha ilegível (8a, ADR-0019):** `AuditEventRepository.list_all` lê como `list_for_verification` e lança `UnreadableStoredRecordError("audit_event", event_id)` na primeira linha ilegível; `ReconciliationResultRepository.list_all` e `find_by_id` leem `reference_date` só quando o Python a representa (senão `NULL`) e lançam `UnreadableStoredRecordError("reconciliation_result", result_id)` quando o domínio recusa a linha. `current` e `last_for_append` não mudaram (linha ilegível ali continua `500` genérico). Testes em `tests/integration/test_unreadable_stored_records.py`.
- **Testes:** unitários com fakes (`tests/unit/application/test_run_reconciliation.py`); no PostgreSQL (`tests/integration/test_run_reconciliation.py`), ponta a ponta, duas execuções simultâneas (a segunda espera a chave `RECONRUN` em `pg_locks`), corrida com escritor sem lock e tradução restrita do erro de integridade; adulteração com `INVALID_CONTENT` em `tests/integration/test_audit_trail.py`.

## Ações manuais de ajuste, resolução e estorno (incrementos 7c1 e 7c2)

Decisões no [ADR-0017](adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md) (`Aceito`, domínio e aplicação, 7c1) e no [ADR-0018](adr/0018-rotas-http-das-acoes-manuais.md) (`Aceito`, rotas HTTP, 7c2; ver [API HTTP](#api-http-incrementos-6a-6b-6c-7b2-e-7c2)). O motor não foi alterado.

Cada caso de uso roda de duas formas, com o mesmo comportamento: `execute` (abre a UoW, aplica e faz commit) ou `correction(...)` seguido de `apply(transação, result_id, correção, correlation_id)` (na UoW já aberta pelo chamador, sem commit; usado pelo `RunIdempotently` quando há `Idempotency-Key`). `apply` recusa, com `ValueError` e antes de qualquer lock, a correção de outra ação (erro de programação).

```
AdjustResult.execute(result_id, reason, author, correlation_id)             # DIVERGENTE → CONCILIADO
ResolveDuplicate.execute(result_id, new_status, discrepancies, reason, ...)  # DUPLICADO → CONCILIADO | DIVERGENTE
ReverseResult.execute(result_id, reason, author, correlation_id)            # CONCILIADO → PENDENTE
  → ManualCorrection(kind, new_status, discrepancies, reason, author)       # domínio, antes de abrir a UoW:
        # motivo ≤ 1.000 e autor ≤ 128 caracteres, não vazios, sem NUL, UTF-8;
        # autor ≠ "sistema" (sem diferenciar maiúsculas nem espaços nas bordas);
        # divergências: nenhuma p/ CONCILIADO e PENDENTE; ≥ 1, sem repetição, sem DUPLICIDADE
        # e sem VALOR junto de MOEDA p/ DIVERGENTE (par e órfão podem se misturar),
        # guardadas na ordem fixa → senão InvalidManualActionError
  → uma UnitOfWork (_ManualAction, application/manual_actions.py):
      → reconciliation_run_lock.acquire()                  # RECONRUN, antes de qualquer leitura
      → original = reconciliation_results.find_by_id(result_id)
                                                           # None → ReconciliationResultNotFoundError
      → current(original.key) é o original?                # não → StaleReconciliationResultError
      → corrected_result(original, correção, id novo)      # domínio: require_allowed_transition
                                                           #   (RN-30) → senão InvalidTransitionError;
                                                           #   mesma chave e reference_date,
                                                           #   previous_result_id = original
      → reconciliation_results.add(novo)
      → AppendAuditEvent: AJUSTE | RESOLUCAO | ESTORNO     # AUDITCHN depois de RECONRUN;
                                                           #   entity_id = result_id novo,
                                                           #   previous_state = status do original
      → commit (único); qualquer erro desfaz tudo
  → StoredReconciliationResult novo
```

- **Tabela de transições (RN-30):** `require_allowed_transition(kind, previous, new)` em `domain/transitions.py`, por tipo de evento; `RunReconciliation` também a consulta antes de gravar `PENDENTE` → finalizado (sem mudança de comportamento).
- **Só o vigente:** a ação sobre um resultado que já tem sucessor recebe `StaleReconciliationResultError`; duas ações simultâneas sobre o mesmo resultado são serializadas por `RECONRUN`, e a segunda recebe esse erro.
- **Estorno e a execução seguinte (RN-23):** o `PENDENTE` aberto por estorno é reclassificado com os dados atuais, como qualquer `PENDENTE`; sem dados novos, volta ao mesmo status, com novo resultado e evento `TRANSICAO_AUTOMATICA` (o primeiro item da RN-23 não se aplica: o estorno abriu um novo ciclo).
- **Resolução de `DUPLICADO`:** não registra qual liquidação é aceita; o motivo documenta a escolha.
- **Testes:** domínio (`tests/unit/domain/test_transitions.py`: as 64 combinações da tabela, entrada da correção, limites 128/1.000 e +1); aplicação com fakes (`tests/unit/application/test_manual_actions.py`: cada ação, vigente/não vigente/inexistente, divergências, `sistema`, lock antes de ler, commit único, desfazimento por erro de evento, de `add` e de commit, fluxo do estorno com a execução seguinte); PostgreSQL (`tests/integration/test_manual_actions.py`: ponta a ponta com `VerifyAuditChain`, ação que espera `RECONRUN` em `pg_locks` durante uma execução, duas ações concorrentes, fluxo do estorno). `find_by_id` passa pela bateria `ReconciliationResultContract`.

## Execução com Docker (incremento 8c)

Decisões no [ADR-0021](adr/0021-configuracao-health-checks-e-docker.md).

```
docker compose up --build            # credenciais em .env (copiado de .env.example)
  db       postgres:17.6 (mesma tag dos testes)   healthcheck: pg_isready
  migrate  imagem da API: alembic upgrade head    depende de db healthy; termina com 0
  api      imagem da API: uvicorn :8000           depende de db healthy e migrate concluído
                                                  healthcheck: GET /health/ready
           porta publicada só em 127.0.0.1:8000 (API sem autenticação)
```

- **Imagem** (`Dockerfile`, multi-stage): `builder` com `uv` (tag fixa) e `uv sync --locked --no-dev --no-editable` (dependências primeiro, para cache; depois o projeto); `runtime` `python:3.13-slim` só com o `.venv`, `alembic.ini` e `migrations/`, usuário `app` (UID 10001), uvicorn com `--no-access-log`. `HEALTHCHECK` da imagem em `/health/live` (a imagem garante o próprio processo; o banco é externo), sobreposto no compose por `/health/ready`. A sonda usa `urllib.request` do Python da imagem (sem `curl`).
- **Configuração**: o compose monta `DATABASE_URL` a partir de `POSTGRES_USER`, `POSTGRES_PASSWORD` e `POSTGRES_DB` (obrigatórias, `${VAR:?...}`) e repassa `CONCILIACAO_MAX_UPLOAD_BYTES` (padrão 10 MiB). `.env.example` só tem valores fictícios; `.env` está no `.gitignore` e no `.dockerignore`.
- **Testes**: `tests/unit/test_docker_files.py` fixa por texto que o compose usa a mesma imagem do PostgreSQL dos testes (`POSTGRES_IMAGE`), as dependências da `api`, a porta só em `127.0.0.1`, o usuário não-root e o `.dockerignore`. A pilha é validada manualmente com `docker compose up --build` e, desde o 8d, pelo job `smoke` da CI.

## Fora do pacote: CI, demo e rastreabilidade (incremento 8d)

Decisões no [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md). Nada disso entra nas
camadas: são clientes ou ferramentas na raiz do repositório, fora do wheel, da imagem
(`.dockerignore`) e da medição de cobertura, mas verificados por `ruff` e `mypy`.

- **`examples/demo.py`**: cliente HTTP só com a biblioteca padrão, que conversa com a API como
  qualquer cliente externo (nunca importa `conciliacao`). O envio passa pela porta `Transport`:
  `UrllibTransport` na linha de comando e, no teste e2e, um transporte sobre o `TestClient`.
- **`scripts/gerar_rastreabilidade.py`**: lê `docs/regras-de-negocio.md`, `tests/` (com `ast`),
  `docs/adr/`, `src/` e `migrations/` como texto, sem importar o projeto, e gera
  `docs/rastreabilidade.md`.
- **`.github/workflows/ci.yml`**: job `quality` (as mesmas verificações locais, com
  `REQUIRE_DOCKER=1`, mais a matriz com `--check`) e job `smoke` (build da imagem, pilha do
  compose acima com `.env.example`, `examples/demo.py`, `down -v`), que substitui a validação
  manual da pilha. `.github/dependabot.yml` propõe as atualizações.

## Interface web (incremento 8e)

Decisões no [ADR-0023](adr/0023-interface-web-estatica-servida-pela-api.md). A tela é um
**cliente** da API, como o `examples/demo.py`: não tem regra, estado nem rota de negócio
própria, e não entra nas camadas abaixo de `api/`.

```
GET /                       → 307 Location: /ui              (fora do OpenAPI)
GET/HEAD /ui                → static/index.html  text/html
GET/HEAD /ui/app.js         → static/app.js      text/javascript
GET/HEAD /ui/styles.css     → static/styles.css  text/css
GET /ui/<qualquer outro>    → 404 Problem Details (tabela fixa de nomes; sem path traversal)
  UiSecurityHeadersMiddleware  # só em /ui e abaixo (erros inclusive): CSP 'self',
                               #   frame-ancestors 'none', nosniff, no-referrer
navegador (app.js) ──fetch, URL relativa──► rotas existentes da API (tabela ROUTES)
```

- `api/routes/ui.py` (rotas e middleware) e `api/static/` (três arquivos, lidos por
  `importlib.resources` na importação; vão no wheel e, por ele, na imagem). A raiz de composição
  (`app.py`) inclui o router e o middleware, dentro do `CorrelationIdMiddleware`.
- `/docs`, `/redoc` e `/openapi.json` não recebem a CSP (o Swagger UI usa CDN).
- Testes: rotas e cabeçalhos (`tests/unit/api/test_ui_routes.py`), conteúdo estático
  (`tests/unit/api/test_ui_static_files.py`) e renderização num Edge/Chrome headless instalado
  (`tests/e2e/test_ui_browser.py`, pulado sem navegador); o job `smoke` da CI confere `/` e `/ui`.

## Fluxo principal (conciliação)

```
POST /reconciliations {reference_date}     # ADR-0016
  → api valida entrada (JSON estrito, AAAA-MM-DD) e passa o correlation_id da requisição
  → RunReconciliation (application)
      → lock de execução, antes de qualquer leitura (RN-23)
      → carrega dados via repositórios (UnitOfWork)
      → domain.reconcile(...)            # puro, determinístico
      → compara com resultados existentes (RN-23, RN-30)
      → gera AuditEvents + hash encadeado (RN-31..33)
      → persiste tudo em uma transação
  → api responde 200 com o desfecho por chave: [{source, transaction_id, status, outcome}]
```

## Stack

Python 3.13 · uv · FastAPI · Pydantic v2 · SQLAlchemy 2.x · Alembic · PostgreSQL 17 · psycopg 3 ·
pytest · hypothesis · testcontainers · ruff · mypy (strict) · import-linter · structlog · Docker · GitHub Actions.
