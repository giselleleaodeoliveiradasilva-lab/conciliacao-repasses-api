# Arquitetura

Arquitetura **hexagonal (Ports & Adapters)**, síncrona, com PostgreSQL. Decisões detalhadas em [`adr/`](adr/).

## Camadas

```
┌──────────────────────────────────────────────────────────┐
│ api/            FastAPI: rotas, schemas Pydantic, erros  │──┐
├──────────────────────────────────────────────────────────┤  │
│ infrastructure/ SQLAlchemy, Alembic, parsers CSV, config │──┤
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
  - A porta `SettlementCalendar` (Protocol) e sua implementação pura `CalendarDaysCalendar` ficam no domínio (`domain/settlement_calendar.py`), e não na `application`: o motor recebe o calendário como parâmetro e o domínio não pode importar `application` (RN-17, [ADR-0007](adr/0007-portas-do-motor-puro-no-dominio.md)). Uma futura `BusinessDaysCalendar` que dependa de I/O (feriados) poderá ser implementada fora do domínio, apenas satisfazendo o Protocol.
- **application** — casos de uso (`ImportBatch`, `RunReconciliation`, `RegisterAdjustment`, `VerifyAuditChain`), portas (`Repository`, `UnitOfWork`, `Clock`), montagem dos eventos de auditoria e do hash encadeado.
- **infrastructure** — modelos e repositórios SQLAlchemy, migrações Alembic, trigger append-only, parser CSV estrito, `pydantic-settings`.
- **api** — rotas REST, validação de entrada (Pydantic strict), `Idempotency-Key`, conversão de erros para RFC 9457.

## Persistência

Decisões registradas no [ADR-0008](adr/0008-decisoes-de-persistencia-do-esquema-financeiro.md).

- `infrastructure/db/models.py` — modelos SQLAlchemy 2.x (`contracts`, `ledger_entries`, `settlements`) com chave substituta, `NUMERIC(18,2)` para valores e `NUMERIC(9,6)` para taxas (RN-41) e constraints nomeadas por convenção (`pk_`, `uq_`, `ck_`).
- `infrastructure/db/mappers.py` — mapeamento explícito domínio ↔ modelo nos dois sentidos; na volta, as entidades passam pelos construtores do domínio e são revalidadas. Modelos ORM nunca saem da infraestrutura.
- `alembic.ini` e `migrations/` (na raiz do repositório) — migrações escritas/revisadas à mão; `env.py` lê a URL de `DATABASE_URL`. As expressões de `CHECK` existem no modelo e na migração e são comparadas por teste (o autogenerate não compara `CHECK`).
- Integridade no banco: unicidade (RN-21), valores de entrada `> 0` (RN-41), termos do contrato (RN-04, RN-05, RN-17), formato da moeda (RN-02) e ausência de `ON DELETE CASCADE` (RN-34).
- Limite numérico (RN-41): magnitude acima de `NUMERIC(18,2)` / `NUMERIC(9,6)` é rejeitada pelo banco (`numeric field overflow`), nunca truncada. **Casas decimais extras, porém, são arredondadas em silêncio pelo PostgreSQL** (meio para longe do zero) na coerção ao tipo da coluna, antes de qualquer `CHECK`: um `INSERT` direto de `100.005` vira `100.01`, e `0.0199995` em `fee_rate` vira `0.020000`. A proteção da RN-01 é gravar **exclusivamente via domínio e mapeadores**: `Money` rejeita mais de 2 casas e `Contract` rejeita taxa com mais de 6.
  - **Requisito para os repositórios (incremento 4b):** toda escrita passa pelas entidades de domínio e por `infrastructure/db/mappers.py`; nunca `INSERT`/`UPDATE` com valores crus vindos da borda. O teste de caracterização `test_rn01_rn41_database_silently_rounds_extra_decimal_places_on_direct_insert` documenta esse comportamento do banco.
- Repositórios e Unit of Work ([ADR-0009](adr/0009-repositorios-idempotentes-e-unit-of-work.md)):
  - Portas em `application/ports.py` (`typing.Protocol`, sem SQLAlchemy): `LedgerEntryRepository`, `SettlementRepository` e `ContractRepository` (`add`, `list_all`), `BatchRepository` (`add`, `find_by_hash`) e `UnitOfWork` (gerenciador de contexto com os quatro repositórios e `commit()` explícito; sair sem commit ou por exceção desfaz o que não foi confirmado).
  - Implementações em `infrastructure/db/`: `repositories.py` (`SqlAlchemy*Repository`), `unit_of_work.py` (`SqlAlchemyUnitOfWork`, que recebe um `sessionmaker`) e `session.py` (`create_database_engine(url)` com `READ COMMITTED` e `create_session_factory(engine)`). Escrita e leitura sempre via `mappers.py`; só entidades de domínio cruzam as portas.
  - RN-21: lançamentos e liquidações são gravados com `INSERT ... ON CONFLICT (chave de negócio) DO NOTHING RETURNING`; se nada for inserido, o registro existente é lido e comparado com a entidade inteira (idêntico → no-op; diferente → `ConflictingRecordError`, sem sobrescrever). Na corrida pela **mesma chave**, o PostgreSQL faz a segunda transação esperar a primeira, então a violação de `UNIQUE` não vaza. O alvo do conflito é só a chave de negócio, então violações de `CHECK` continuam aparecendo como erro do banco. A atomicidade do lote vem do rollback da UoW.
  - Lotes (RN-20): tabela `batches` (migração `0002`) com `UNIQUE (content_hash)`, `CHECK` do formato do hash (`^[0-9a-f]{64}$`) e do `batch_type` (valores de `BatchType`). `SqlAlchemyBatchRepository.add` usa `INSERT ... ON CONFLICT (content_hash) DO NOTHING RETURNING` e devolve se gravou; `find_by_hash` lê pelo hash.
  - Usar a UoW ou uma referência a repositório depois do `with`, ou aninhar `with` na mesma UoW, lança `RuntimeError`; a fábrica usa `close_resets_only=False`, então uma sessão fechada não reabre transação (que poderia ficar *idle in transaction* segurando o lock de uma chave).
  - Leitura (`list_all`): sem filtros, em ordem da PK substituta (ordem de inserção), determinística e independente de collation; o motor reordena pela chave (RN-16).
  - Fakes com a mesma semântica em `tests/fakes/` (`InMemory*Repository`, `FakeUnitOfWork`), verificados pela mesma bateria de contrato (`tests/contracts/unit_of_work_contract.py`) que roda contra o SQLAlchemy em `tests/integration/`.
- Fora do banco, por decisão: não há `CHECK (valid_from <= valid_until)` nem exclusion constraint contra sobreposição de contratos; a unicidade do contrato vigente é garantida pelo domínio (`AmbiguousContractError`, RN-06).
- Ordenação: a ordem determinística vem do domínio (`match_by_key`, RN-16), e não de `ORDER BY` no banco; por isso o esquema não depende de collation e não usa `COLLATE "C"`.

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
- **Decisão para o item 6 (API):** limite de campos por registro no tokenizador. Hoje um registro com milhões de `,` (dentro dos 10 MiB) custa cerca de 7 s e 350 MiB, porque os campos são materializados antes da checagem de quantidade; limitar só as colunas do cabeçalho não resolve.
- **Requisitos para o leitor CSV (incremento 5b) — atendidos** por `parse_batch_csv`:
  - [x] decodificar o arquivo com `utf-8-sig`, descartando o BOM UTF-8 inicial (RN-20);
  - [x] rejeitar origem com espaços nas bordas, em vez de corrigi-la: a origem entra no hash sem normalização (RN-20);
  - [x] os registros do `ParsedBatch` são montados a partir da saída de `normalize_rows`, a mesma usada no hash, e não das linhas cruas. Assim, hash igual implica registros iguais. Do contrário, um campo `a\rb` e outro `a\nb` (ou `" x"` e `"x"`) teriam o mesmo hash: o segundo lote seria tratado como reimportação do primeiro e seus registros, diferentes, seriam descartados em silêncio.
  - **Decisão tomada (RN-41):** manter a rejeição. A validação de campo obrigatório usa `str.strip()` e trata espaços Unicode (ex.: NBSP) como vazio, enquanto a normalização do hash remove só espaço e TAB. Um campo obrigatório só com NBSP vira um item do `BatchValidationError` (linha e campo) e o lote inteiro é rejeitado, sem gravar nada.
- **Leitor CSV estrito** (`infrastructure/csv/batch_reader.py`, `parse_batch_csv(raw, source, batch_type, max_bytes=10 MiB)`), conforme o layout da RN-41:
  1. Origem (vazia ou com espaço/TAB nas bordas) e tamanho (`len(raw) > max_bytes`) são verificados **antes** de decodificar; origem com NUL (U+0000) também é rejeitada; os problemas são reportados juntos.
  2. Decodificação `utf-8-sig`; bytes inválidos → um item com o deslocamento do byte no arquivo.
  3. Tokenizador RFC 4180 próprio ([ADR-0011](adr/0011-tokenizador-rfc-4180-proprio-para-lotes-csv.md), Aceito; congelado junto com o ADR-0010, pois a divisão em campos alimenta o hash): o módulo `csv` da biblioteca padrão aceita aspas soltas num campo sem aspas, mesmo com `strict=True`, e não informa a linha de início do registro. Separador `,`, registros terminados por CRLF, CR ou LF, aspas internas duplicadas. Aspas dentro de campo sem aspas, caractere (inclusive espaço/TAB) depois da aspa de fechamento e aspas não fechadas (inclusive `"ab""` no fim do arquivo) são erros. Ele guarda a **linha física onde cada registro começa** (cabeçalho = linha 1), então quebras de linha dentro de campos entre aspas não deslocam a numeração dos registros seguintes. Linha vazia é registro sem campos, como no módulo `csv`. O tokenizador é preguiçoso (gerador): a leitura pode parar no teto de erros, e uma sequência de linhas vazias vira um único evento com a contagem.
  4. `normalize_rows` sobre os campos; cabeçalho comparado depois da normalização, sensível a maiúsculas, com o conjunto exato do tipo (`gross_amount` opcional só em liquidações). Linhas em branco (sem campos, ou um campo vazio depois da normalização) ficam pendentes só como contagem de campos (um byte por linha): seguidas de um registro, estão no meio e viram erro de número de campos; no fim do arquivo, são descartadas sem materializar registros, como a normalização do hash faz. O hash é calculado sobre as linhas não vazias, o que dá o mesmo valor da função de domínio sobre todas as linhas.
  5. Cada linha é convertida em `Settlement` ou `LedgerEntry` com validação por campo: valores `^[0-9]+(\.[0-9]{1,2})?$` (classes ASCII, pois `\d` aceitaria outros dígitos Unicode), `> 0` e no máximo 16 dígitos inteiros (`NUMERIC(18,2)`); datas `^[0-9]{4}-[0-9]{2}-[0-9]{2}$` antes de `date.fromisoformat` (que, sozinho, aceita `20260310` e `2026-W11-2`); moeda `^[A-Z]{3}$`; NUL em qualquer campo vira item (no cabeçalho, pela posição da coluna).
  6. Todos os problemas viram `BatchValidationIssue` (linha, campo, motivo, sem ecoar conteúdo) e são lançados juntos num `BatchValidationError`, até o teto `MAX_ISSUES` = 1.000 (RN-41): o 1.001º erro **para a leitura** (o tokenizador não segue adiante) e, no lugar dele, entra um item final (`too many errors; further errors were not listed`), então a tupla tem no máximo 1.001 itens. Com exatamente 1.000 erros não há item final, porque não há erro não listado. A mensagem da exceção continua exibindo no máximo 20 itens. Origem/tamanho, decodificação, arquivo vazio e cabeçalho interrompem a leitura, porque o resto não pode ser lido de forma confiável. Arquivo sem registros (só cabeçalho) → item `file has no records`, antes de montar o `ParsedBatch` (RN-41); o `ParsedBatch` construído diretamente continua lançando `InvalidBatchError` (RN-20).
  - Chave repetida dentro do arquivo não é tratada no leitor: fica com a RN-21 na importação.
- **Sem deadlock entre lotes com chaves sobrepostas:** como todo lote grava seus registros na mesma ordem total de chave (comparação de `str` por code point), duas transações nunca esperam uma pela outra em ciclo; no pior caso, a segunda espera a primeira terminar.

## Fluxo principal (conciliação)

```
POST /reconciliations {reference_date}
  → api valida entrada
  → RunReconciliation (application)
      → carrega dados via repositórios (UnitOfWork)
      → domain.reconcile(...)            # puro, determinístico
      → compara com resultados existentes (RN-23, RN-30)
      → gera AuditEvents + hash encadeado (RN-31..33)
      → persiste tudo em uma transação
  → api responde resumo por status
```

## Stack

Python 3.13 · uv · FastAPI · Pydantic v2 · SQLAlchemy 2.x · Alembic · PostgreSQL 17 · psycopg 3 ·
pytest · hypothesis · testcontainers · ruff · mypy (strict) · import-linter · structlog · Docker · GitHub Actions.
