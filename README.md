# Conciliação e Auditoria de Repasses Financeiros

> **Versão 1.0.0** — MVP concluído (ver o [Roadmap](#roadmap)). Antes de usar, leia as
> [Limitações conhecidas](#limitações-conhecidas).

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
| [Matriz de rastreabilidade](docs/rastreabilidade.md) | Testes, ADRs e código que citam cada regra (gerada) |
| [Skills e Agentes](docs/skills-e-agentes.md) | Fluxo de desenvolvimento assistido com Claude Code |

## Desenvolvimento assistido por agentes

O projeto usa dois agentes do Claude Code com papéis separados: um **Implementador** (TDD, regras e skills) e um
**Revisor** somente leitura, que audita cada entrega e emite veredito antes do commit. Detalhes em
[docs/skills-e-agentes.md](docs/skills-e-agentes.md).

## Como rodar

### Com Docker Compose (banco, migrações e API)

Pré-requisito: Docker com Compose v2. As credenciais vêm de um `.env` na raiz, copiado do exemplo
(que só tem valores **fictícios**; troque-os, e nunca versione o `.env`). Use uma senha sem
caracteres especiais de URL (`@ : / ? # %`) e sem `$`: a mesma senha vai literal para o contêiner
do banco e dentro do `DATABASE_URL` montado pelo compose, e o `$` passa pela interpolação do
compose.

```bash
cp .env.example .env          # edite POSTGRES_PASSWORD e, se quiser, os demais valores
docker compose up --build     # db (postgres:17.6) → migrate (alembic upgrade head) → api
```

- `db`: PostgreSQL 17.6, com volume nomeado `db-data`; healthcheck por `pg_isready`.
- `migrate`: a mesma imagem da API roda `alembic upgrade head` e termina; a API só sobe depois
  que ele termina com sucesso e o banco está *healthy*.
- `api`: `http://127.0.0.1:8000` (a porta é publicada **só em localhost**, porque a API não tem
  autenticação); healthcheck em `GET /health/ready`.

```bash
curl -i http://127.0.0.1:8000/health/ready
docker compose down            # para a pilha (mantém os dados)
docker compose down -v         # para e apaga o volume do banco
```

A imagem (`Dockerfile`, multi-stage com `uv`, `python:3.13-slim`, usuário não-root `app`, sem
dependências de desenvolvimento) não é publicada em registro nenhum. Decisões no
[ADR-0021](docs/adr/0021-configuracao-health-checks-e-docker.md).

### Interface web

Com a pilha no ar (`docker compose up --build`), abra **http://127.0.0.1:8000/** no navegador:
a raiz redireciona (`307`) para a tela em `/ui`. É uma página em HTML, CSS e JavaScript puros,
servida pela própria API (sem Node, framework ou CDN), que usa só os endpoints descritos abaixo.
O Swagger UI continua em `/docs`. Decisões no
[ADR-0023](docs/adr/0023-interface-web-estatica-servida-pela-api.md).

<!-- Espaço para os prints da interface (inserir depois), por exemplo:
![Resultados vigentes](docs/img/interface-resultados.png)
-->

| Seção | O que faz |
|---|---|
| Estado da API | `GET /health/ready`: "API pronta" ou indisponível; botão "Verificar" |
| 1. Contratos | Cadastro com todos os campos de `POST /contracts` (valores e taxa como texto) e listagem |
| 2. Lotes CSV | Envio de lançamentos ou liquidações por arquivo, com a origem; mostra `201`, a reimportação `200` (nada gravado) e os erros do arquivo com linha, campo e mensagem |
| 3. Conciliação | Executa a conciliação numa data de referência e mostra o desfecho por chave |
| 4. Resultados vigentes | Status em destaque (cor, símbolo e texto) e divergências (`VALOR`, `PRAZO` etc.); "Selecionar" leva o resultado às ações manuais |
| 5. Ações manuais | Ajuste, resolução de `DUPLICADO` e estorno, com autor e motivo; mostra o resultado novo e o evento gerado |
| 6. Trilha de auditoria | Eventos em ordem de inserção e "Verificar cadeia" (íntegra, ou posição e motivo do problema) |
| 7. Exportações CSV | Download dos resultados vigentes e da trilha de auditoria |

Erros aparecem em formato legível (status, `title` e `detail` do RFC 9457), sem stack. A tela não
vem com dados: use os arquivos de `examples/`. Todo POST que aceita `Idempotency-Key` recebe uma
chave gerada no navegador (`crypto.randomUUID()`); se a requisição falhar por erro de rede ou
com `502`, `503` ou `504`, reenviar o mesmo formulário sem alterá-lo usa a mesma chave, e qualquer
alteração (ou qualquer outra resposta) gera chave nova.
Textos vindos da API (origem, transação, motivo, autor) são sempre exibidos como texto literal.

**Roteiro sugerido** (banco vazio, por exemplo depois de `docker compose down -v`):

1. **Contratos:** cadastre os dois contratos copiando os valores de
   `examples/contrato-adquirente-alfa.json` (origem `adquirente-alfa`, moeda `BRL`, taxa
   `0.0199`, tarifa `0.50`, tolerância `0.00`, prazo `2`, tolerância de dias `1`, início
   2026-01-01, fim vazio) e de `examples/contrato-gateway-beta.json` (`gateway-beta`, `BRL`,
   `0.025`, `0.00`, `0.01`, `1`, `0`, 2026-01-01, fim vazio).
2. **Lotes:** envie os quatro CSVs com a origem e o tipo certos:
   `adquirente-alfa-lancamentos.csv` e `gateway-beta-lancamentos.csv` como lançamentos internos,
   `adquirente-alfa-liquidacoes.csv` e `gateway-beta-liquidacoes.csv` como liquidações.
   Reenvie um deles para ver a reimportação idempotente (`200`, nada gravado).
3. **Conciliação:** execute com a data de referência **2026-03-20**. Os resultados esperados
   estão na docstring de `examples/demo.py`: `CONCILIADO`, `DIVERGENTE` com `VALOR`, com `PRAZO`
   e com os dois, `DUPLICADO` e `PENDENTE`.
4. **Ações manuais:** selecione `ALFA-002` (`DIVERGENTE`) e registre um ajuste; selecione
   `ALFA-004` (`DUPLICADO`) e resolva; selecione `ALFA-001` (`CONCILIADO`) e estorne. Tente um
   ajuste sobre um `PENDENTE` para ver o `409` da RN-30.
5. **Auditoria:** confira os eventos `AJUSTE`, `RESOLUCAO` e `ESTORNO` e clique em
   "Verificar cadeia".
6. **Exportações:** baixe os dois CSVs.

Para recomeçar do zero: `docker compose down -v` e `docker compose up --build`.

### Demonstração ponta a ponta (`examples/demo.py`)

Com a pilha no ar e o banco **vazio** (por exemplo, logo depois de `docker compose down -v` e
`docker compose up --build`), o demo percorre todo o fluxo da API e confere cada resposta. Usa
só a biblioteca padrão do Python (3.13), então não precisa de `uv sync`:

```bash
python examples/demo.py                                   # http://127.0.0.1:8000
python examples/demo.py --base-url http://127.0.0.1:8000  # ou CONCILIACAO_API_URL=...
```

Com as origens fictícias `adquirente-alfa` e `gateway-beta` e os arquivos de `examples/`
(dois contratos JSON e quatro lotes CSV), ele verifica health checks, contratos com
`Idempotency-Key`, importação e reimportação dos lotes, a conciliação em 2026-03-20, a listagem,
o ajuste manual de um `DIVERGENTE`, a trilha e a cadeia de auditoria e as duas exportações CSV.
Os resultados esperados cobrem `CONCILIADO` (inclusive o arredondamento bancário da RN-03 e a
tolerância de valor), `DIVERGENTE` com `VALOR`, com `PRAZO` e com os dois, `DUPLICADO` e
`PENDENTE`; a tabela está na docstring do `examples/demo.py`. Termina com código `0` e um resumo
por chave, ou com `1` e o motivo na primeira resposta inesperada. Se o banco já tiver contrato
ou resultado dessas origens, ele para antes de gravar qualquer coisa. É o smoke test da CI
([ADR-0022](docs/adr/0022-ci-dependabot-demo-e-rastreabilidade.md)).

### Variáveis de ambiente

| Variável | Obrigatória | Padrão | Uso |
|---|---|---|---|
| `DATABASE_URL` | sim | — | URL do PostgreSQL com o driver psycopg 3 (`postgresql+psycopg://usuario:senha@host:5432/banco`); lida pela API e pelo Alembic. No compose, é montada a partir das três abaixo. |
| `CONCILIACAO_MAX_UPLOAD_BYTES` | não | `10485760` (10 MiB) | Tamanho máximo dos arquivos de `POST /batches`, em bytes (RN-41): só dígitos, de 1 a `104857600` (100 MiB, inclusivo). Acima dele, `413`. |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | sim, no compose | — | Credenciais do contêiner `db`; o compose recusa subir sem elas. |

Configuração inválida (URL ausente ou vazia, limite `0`, negativo, acima de 100 MiB, com ponto, sinal,
espaços ou não numérico) impede a API de iniciar, com uma mensagem fixa por variável que **nunca** mostra a
URL nem a senha. O limite do corpo JSON (64 KiB) é fixo. A API espera no máximo 5 s para abrir uma
conexão com o banco (`connect_timeout`); depois disso, a requisição falha (na readiness, `503`).
A migração (`alembic upgrade head`) usa o mesmo limite. O valor é fixo: um `connect_timeout`
passado na query da `DATABASE_URL` (por exemplo, `...?connect_timeout=60`) é **ignorado**, porque o
timeout de 5 s prevalece.

### Health checks

| Rota | O que verifica | Respostas |
|---|---|---|
| `GET /health/live` | só o processo (não consulta o banco); healthcheck da imagem Docker | `200 {"status":"ok"}` |
| `GET /health/ready` | o banco responde a `SELECT 1`; healthcheck da API no compose | `200 {"status":"ok"}`; `503` RFC 9457 com `detail` fixo `the database is not available` |

Sem corpo nem `Idempotency-Key` (o cabeçalho é ignorado); parâmetro de query → `422`. O `503` não
traz nada do erro do banco; o log `database_unavailable` registra só os tipos do erro.

### Desenvolvimento local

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

#### Matriz de rastreabilidade

[`docs/rastreabilidade.md`](docs/rastreabilidade.md) lista, para cada regra `RN-xx`, os testes
`test_rnXX_` que a citam (`arquivo::teste`), os ADRs e os arquivos de código que a mencionam, e
destaca regra sem teste. É gerada por script (só biblioteca padrão); depois de mudar regras,
testes, ADRs ou código, regenere-a:

```bash
uv run python scripts/gerar_rastreabilidade.py           # reescreve docs/rastreabilidade.md
uv run python scripts/gerar_rastreabilidade.py --check   # só confere (código 1 se desatualizada)
```

### Integração contínua

O workflow [`.github/workflows/ci.yml`](.github/workflows/ci.yml) roda em todo push na `main` e
em todo pull request, com token só de leitura, e cancela a execução anterior do mesmo ref:

| Job | O que faz |
|---|---|
| `quality` | `uv sync --locked`, `ruff format --check`, `ruff check`, `mypy`, `lint-imports`, `pytest` com `REQUIRE_DOCKER=1` (e o `fail_under` de 85%) e a matriz de rastreabilidade com `--check` |
| `smoke` | build da imagem, `docker compose` com o `.env.example`, espera a API ficar *healthy*, roda o `examples/demo.py` e sempre termina com `docker compose down -v` |

As actions são fixadas pelo SHA completo do commit (com a versão no comentário) e nada é
publicado. O [Dependabot](.github/dependabot.yml) propõe, toda semana e agrupadas, atualizações
das actions, das imagens do `Dockerfile` e dos pacotes Python do `uv.lock`
([ADR-0022](docs/adr/0022-ci-dependabot-demo-e-rastreabilidade.md)).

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

UTF-8 (BOM opcional), cabeçalho obrigatório, separador `,`, aspas RFC 4180, datas `AAAA-MM-DD`
entre 1900-01-01 e 2999-12-31, valores com ponto decimal e até 2 casas (`1500`, `1500.5`, `1500.50`), sempre `> 0`. A origem não é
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

Os exemplos `curl` abaixo mostram cada rota isoladamente. Para ver todas em sequência, com dados
de exemplo e conferência das respostas, rode o
[demo ponta a ponta](#demonstração-ponta-a-ponta-examplesdemopy).

Com o banco migrado (seção anterior), suba a API informando `DATABASE_URL` (obrigatória: sem ela, a
inicialização falha com mensagem explicativa; ver [Variáveis de ambiente](#variáveis-de-ambiente)),
ou use o [Docker Compose](#com-docker-compose-banco-migrações-e-api):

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
| Corpo acima do limite (`CONCILIACAO_MAX_UPLOAD_BYTES`, padrão 10 MiB) | `413` |
| `Content-Type` diferente de `text/csv` | `415` |
| Arquivo inválido | `422` com `errors: [{line, field, message}]` (RN-41) |
| Query inválida (`source` ou `batch_type` ausente ou inválido, `source` com mais de 128 caracteres, parâmetro desconhecido ou repetido) | `422` |

Os status `415` e `413` vêm antes de qualquer `422` da query.

Erros seguem a RFC 9457 (`application/problem+json`, com `type`, `title`, `status`, `detail` e
`instance`) e nunca repetem o conteúdo do arquivo. Toda resposta traz `X-Correlation-ID`, um UUID novo
por requisição (um valor enviado pelo cliente é ignorado), que também aparece nos logs JSON. Um erro
inesperado responde `500` genérico, sem detalhes internos, e fica no log com esse identificador.
Uma linha gravada que não pode ser lida como registro válido (adulteração direta no banco) responde
`500` com texto próprio e fixo (`a stored record could not be read as a valid record; nothing was
changed`), sem nada da linha; o log registra só o tipo e o id dela (`unreadable_stored_record`,
[ADR-0019](docs/adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)).
A documentação interativa fica em `http://127.0.0.1:8000/docs`.

Cadastrar um contrato (`POST /contracts`): corpo JSON com `Content-Type: application/json`, sem
parâmetros de query. Valores e taxa vão como **string** (número JSON é rejeitado); a taxa tem até 6
casas e `0 ≤ taxa < 1`; `amount_tolerance` é opcional (omitida, vale `0.00`); `valid_until` é
obrigatório, com `null` para vigência indeterminada. Datas entre 1900-01-01 e 2999-12-31;
`settlement_days` e `date_tolerance_days` de 0 a 3650 (RN-41).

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
| JSON inválido, chave repetida, campo desconhecido, ausente ou fora do formato, data fora de 1900-01-01 a 2999-12-31, prazo ou tolerância acima de 3650 dias, moeda fora de `^[A-Z]{3}$`, qualquer parâmetro de query | `422` |

A ordem é `415` → `413` → `422`. Os `422` citam o campo (nomes longos cortados em 64 caracteres,
caracteres de controle escapados), nunca o valor enviado. `GET /contracts` com qualquer parâmetro de
query também responde `422`.

#### Reenvio seguro com `Idempotency-Key` (RN-22)

`POST /batches`, `POST /contracts` e as três ações manuais sobre um resultado (ver
[Ações manuais](#ações-manuais-ajuste-resolução-e-estorno)) aceitam o cabeçalho opcional `Idempotency-Key` (de 1 a 128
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
| Primeira requisição com a chave | a da rota (`201`, `200` ou `409` de registro conflitante), guardada para a chave; nas ações manuais, só o `201` |
| Mesma chave e mesma requisição (corpo byte a byte, query e media type) | a resposta guardada, sem novo efeito; só o `X-Correlation-ID` é novo |
| Mesma chave e outra requisição (inclusive o mesmo JSON com outra ordem de chaves ou outros espaços) | `409`, não guardado |
| Chave fora do formato ou cabeçalho repetido | `422` (o valor nunca é ecoado) |
| `413`, `415` e `422` da requisição | não são guardados: corrija e reenvie com a mesma chave |
| Nas ações manuais: `404`, `409` (transição proibida ou resultado não vigente) e `422` | não são guardados: a retentativa com a mesma chave é avaliada de novo (depois de um `422`, o corpo corrigido com a mesma chave executa a ação; `404` e `409` no mesmo `result_id` não mudam, porque um resultado novo tem outro caminho) |

- A chave vale por método e **caminho concreto**: a mesma chave em `POST /batches` e em
  `POST /contracts` são entradas diferentes, e também em `.../{id-1}/adjustments` e
  `.../{id-2}/adjustments` (a segunda executa a ação). O id do caminho entra na forma canônica
  (UUID em minúsculas com hífens): escrever o mesmo id em maiúsculas, sem hífens ou com
  percent-encoding não muda a entrada.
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
| Outra transação gravou um resultado durante a execução; nada foi gravado, pode repetir (o `detail` é o texto neutro único das rotas de resultado) | `409` |
| Corpo acima de 64 KiB | `413` |
| `Content-Type` diferente de `application/json` | `415` |
| JSON inválido, chave repetida, campo desconhecido, `reference_date` ausente, nula, fora de `AAAA-MM-DD`, inexistente ou fora de 1900-01-01 a 2999-12-31, qualquer parâmetro de query | `422` |

Uma chave cuja data prevista não pode ser calculada (por exemplo, dados gravados antes dos limites
de datas e prazos da RN-41) fica `PENDENTE` sem divergências, e as demais chaves seguem normalmente
(RN-13, [ADR-0019](docs/adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)).

A rota **não** usa `Idempotency-Key` (não está entre as rotas da RN-22): o cabeçalho é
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

As leituras não aceitam parâmetros de query (`422`) e não têm paginação
([ADR-0016](docs/adr/0016-borda-http-da-conciliacao-e-da-auditoria.md)).

Ler **um** resultado pelo id (`GET /reconciliation-results/{result_id}`), vigente ou não: um
resultado corrigido continua guardado e consultável (RN-30). O formato é o da listagem, sem campo
que diga se é o vigente (compare com `GET /reconciliation-results` ou siga `previous_result_id`).
Id inexistente → `404`; id que não é UUID → `422` (o valor não é ecoado). A rota ignora a
`Idempotency-Key`:

```bash
curl -i "http://127.0.0.1:8000/reconciliation-results/5d0e6f7a-8b9c-4d1e-a2f3-b4c5d6e7f809"
```

```http
HTTP/1.1 200 OK
content-type: application/json

{"result_id":"5d0e6f7a-8b9c-4d1e-a2f3-b4c5d6e7f809","source":"ACQUIRER_A","transaction_id":"TX-1001","status":"CONCILIADO","discrepancies":[],"reference_date":"2026-03-13","previous_result_id":null}
```

#### Ações manuais: ajuste, resolução e estorno

Um resultado finalizado nunca é alterado (RN-30): a correção cria um resultado **novo**, que aponta
o original (`previous_result_id`), e grava um evento de auditoria com motivo, autor e o
`X-Correlation-ID` da requisição. Só o resultado **vigente** da chave pode ser corrigido
([ADR-0017](docs/adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md),
[ADR-0018](docs/adr/0018-rotas-http-das-acoes-manuais.md)).

| Rota | De → para | Evento |
|---|---|---|
| `POST /reconciliation-results/{result_id}/adjustments` | `DIVERGENTE` → `CONCILIADO` | `AJUSTE` |
| `POST /reconciliation-results/{result_id}/resolutions` | `DUPLICADO` → `CONCILIADO` ou `DIVERGENTE` | `RESOLUCAO` |
| `POST /reconciliation-results/{result_id}/reversals` | `CONCILIADO` → `PENDENTE` (novo ciclo, reclassificado pela próxima execução, RN-23) | `ESTORNO` |

Ajuste de um resultado `DIVERGENTE`:

```bash
curl -i -X POST "http://127.0.0.1:8000/reconciliation-results/5d0e6f7a-8b9c-4d1e-a2f3-b4c5d6e7f809/adjustments" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: 3f9c1a7e-2b4d-4c6e-8a0f-1b2c3d4e5f60" \
  -d '{"reason": "diferença confirmada com a adquirente", "author": "ana.souza"}'
```

```http
HTTP/1.1 201 Created
content-type: application/json
x-correlation-id: 7e1f2a3b-4c5d-4e6f-8a9b-0c1d2e3f4a5b

{"result_id":"c4d5e6f7-a8b9-4c0d-9e1f-2a3b4c5d6e7f","source":"ACQUIRER_A","transaction_id":"TX-1001","status":"CONCILIADO","discrepancies":[],"reference_date":"2026-03-13","previous_result_id":"5d0e6f7a-8b9c-4d1e-a2f3-b4c5d6e7f809"}
```

Resolução de um resultado `DUPLICADO`: `new_status` é `CONCILIADO` ou `DIVERGENTE` (qualquer
outro valor, inclusive `PENDENTE` e `DUPLICADO`, → `422`);
`discrepancies` é opcional (`[]` por padrão) e, para `DIVERGENTE`, exige ao menos uma, sem
repetição, sem `DUPLICIDADE` e sem `VALOR` junto de `MOEDA` (guardadas na ordem fixa). A resolução
não indica qual liquidação foi aceita; o motivo documenta a escolha:

```bash
curl -i -X POST "http://127.0.0.1:8000/reconciliation-results/0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d/resolutions" \
  -H "Content-Type: application/json" \
  -d '{"new_status": "DIVERGENTE", "discrepancies": ["VALOR"], "reason": "ST-2 é cobrança indevida", "author": "ana.souza"}'
```

Estorno de um resultado `CONCILIADO`:

```bash
curl -i -X POST "http://127.0.0.1:8000/reconciliation-results/c4d5e6f7-a8b9-4c0d-9e1f-2a3b4c5d6e7f/reversals" \
  -H "Content-Type: application/json" \
  -d '{"reason": "estorno solicitado pela adquirente", "author": "ana.souza"}'
```

| Situação (ações manuais) | Status |
|---|---|
| Ação feita: corpo com o resultado novo, sem cabeçalho `Location` (o evento fica em `GET /audit-events`) | `201` |
| `result_id` inexistente | `404` |
| Transição proibida pela RN-30 (ex.: ajustar um `CONCILIADO`, resolver um `DIVERGENTE`) | `409` |
| O resultado não é mais o vigente da chave (já corrigido, ou outra transação gravou antes) | `409` |
| `Idempotency-Key` já usada neste método e caminho com outra requisição | `409` |
| Corpo acima de 64 KiB | `413` |
| `Content-Type` diferente de `application/json` | `415` |
| `result_id` que não é UUID, parâmetro de query, chave inválida ou repetida, JSON inválido, chave JSON repetida, campo desconhecido, ausente ou de tipo errado, `new_status` diferente de `CONCILIADO`/`DIVERGENTE`, divergência fora dos valores | `422` |
| Motivo vazio ou com mais de 1.000 caracteres, autor vazio, com mais de 128 caracteres ou `sistema`, divergências que não combinam com o novo status | `422` (texto fixo, sem ecoar valores) |

A ordem das verificações é `415` → `413` → `422` da query → `422` do `result_id` → `422` da
`Idempotency-Key` → `422` do corpo → `422` do domínio; só então o resultado é lido. **Não há
autenticação no MVP:** o autor é o informado no corpo, e a identidade fica sob responsabilidade de
quem chama a API.

#### Exportação CSV (RN-43)

Duas rotas devolvem as mesmas linhas das listagens JSON, com as mesmas colunas, na mesma ordem
([ADR-0020](docs/adr/0020-exportacao-csv-segura.md)):

| Rota | Linhas | Arquivo |
|---|---|---|
| `GET /exports/reconciliation-results.csv` | as de `GET /reconciliation-results`: o resultado vigente de cada chave, em ordem de chave | `reconciliation-results.csv` |
| `GET /exports/audit-events.csv` | as de `GET /audit-events`: todos os eventos, em ordem de inserção (ordem da cadeia) | `audit-events.csv` |

```bash
curl -OJ "http://127.0.0.1:8000/exports/reconciliation-results.csv"
curl -i "http://127.0.0.1:8000/exports/audit-events.csv"
```

```http
HTTP/1.1 200 OK
content-type: text/csv; charset=utf-8
content-disposition: attachment; filename="audit-events.csv"

"event_id","event_type","entity_type","entity_id","previous_state","new_state","reason","author","occurred_at","correlation_id","previous_hash","hash"
"3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b","AJUSTE","RESULTADO_CONCILIACAO","7e6d5c4b-3a29-4180-9f7e-6d5c4b3a2918","DIVERGENTE","CONCILIADO","'=HYPERLINK(""http://evil.example"",""clique"")","'@SUM(1+1)","2026-12-01T09:30:00.000000Z","9b2f6c1e-4d3a-4f8b-9c7d-1e2f3a4b5c6d","<hash anterior>","<hash>"
```

- UTF-8 **com BOM**, toda célula entre aspas (aspas internas duplicadas, RFC 4180) e cada linha
  terminada por CRLF; a primeira linha é o cabeçalho (export vazio = só o cabeçalho).
- **Proteção contra CSV injection (RN-43):** uma célula de texto que comece com `=`, `+`, `-`, `@`,
  tabulação ou retorno de carro recebe `'` na frente, como o motivo e o autor do exemplo. Para
  recuperar o texto original, tire o `'` quando o caractere seguinte for um desses. Valores
  monetários (`Money`) nunca são prefixados (`-10.00` sai `-10.00`); as duas listagens de hoje não
  têm colunas monetárias.
- **Limite da ida e volta:** um texto já gravado com `'` na frente de um desses caracteres (por
  exemplo, o motivo `'=x`) sai como `'=x`, sem tratamento especial, e fica indistinguível de um
  `=x` protegido: ao tirar o `'`, os dois viram `=x`. Ver as Consequências do
  [ADR-0020](docs/adr/0020-exportacao-csv-segura.md#consequências).
- Valor ausente (`null` no JSON) → célula vazia; `discrepancies` → os valores unidos por `|`
  (ex.: `VALOR|PRAZO`).
- Sem filtros nem paginação, como as listagens: parâmetro de query → `422`. Uma linha gravada
  ilegível responde o mesmo `500` das listagens
  ([ADR-0019](docs/adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)), sem CSV
  parcial.

## Limitações conhecidas

Registradas nos ADRs (decisões ou riscos aceitos do MVP, não defeitos):

- **Sem autenticação.** A API não autentica ninguém, e o autor das ações manuais é o informado no
  corpo, sob responsabilidade de quem chama a API ([ADR-0018](docs/adr/0018-rotas-http-das-acoes-manuais.md));
  o compose publica a porta só em `127.0.0.1` ([ADR-0021](docs/adr/0021-configuracao-health-checks-e-docker.md)).
- **Cadeia de auditoria sem âncora externa (RN-33).** A verificação não detecta a remoção do
  último evento (ou dos últimos N) nem a reescrita consistente de um evento e de todos os
  seguintes, com os hashes recalculados: o resultado continua `intact=true`. O teste de
  caracterização
  `tests/integration/test_audit_trail.py::test_rn33_removing_the_last_event_is_not_detectable_by_the_chain`
  documenta o limite. A defesa é o trigger append-only (RN-32) mais uma aplicação que não rode
  como superusuário (um superusuário contorna qualquer trigger); ancorar o último hash fora do
  banco está fora do escopo
  ([ADR-0014](docs/adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0004](docs/adr/0004-auditoria-append-only-com-hash-encadeado.md)).
- **Pilha do compose com o superusuário do PostgreSQL.** O `docker-compose.yml` conecta a API e
  a migração com o superusuário padrão da imagem do PostgreSQL (`POSTGRES_USER`). Um
  superusuário contorna o trigger append-only (RN-32), então essa pilha serve só para o ambiente
  local e não deve ser usada assim fora dele
  ([ADR-0014](docs/adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0021](docs/adr/0021-configuracao-health-checks-e-docker.md)).
- **Execução sem retrato único do banco.** A conciliação lê liquidações, lançamentos e contratos
  em comandos separados, em `READ COMMITTED`: uma importação confirmada entre eles pode ser vista
  pela metade (por exemplo, o lançamento sem a liquidação do mesmo lote). A chave pode ser
  finalizada com o dado parcial e, na execução seguinte, sair como
  `FINALIZED_DIFFERS_FROM_ENGINE`, com correção manual; o efeito equivale a uma chegada tardia
  ([ADR-0015](docs/adr/0015-execucao-da-conciliacao-persistida.md)).
- **Execuções e ações manuais serializadas globalmente.** Uma ação manual espera a execução em
  curso terminar (e vice-versa), e os anexos à trilha são serializados; aceitável no volume do
  MVP ([ADR-0014](docs/adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0015](docs/adr/0015-execucao-da-conciliacao-persistida.md), [ADR-0017](docs/adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md)).
- **Requisição repetida com a mesma `Idempotency-Key` espera sem limite de tempo** enquanto a
  primeira durar (sem `lock_timeout`), ocupando uma conexão do pool e uma thread
  ([ADR-0013](docs/adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md)).
- **Composição do grupo não registrada.** O resultado guardado não registra quais liquidações
  compunham a chave, e a resolução de `DUPLICADO` não indica qual liquidação foi aceita (o motivo
  documenta a escolha) ([ADR-0014](docs/adr/0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md), [ADR-0017](docs/adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md)).
- **Tamanho de autor e motivo só no domínio.** Os limites de 128 e 1.000 caracteres não têm
  `CHECK` no banco: quem gravar sem passar pela aplicação grava textos maiores
  ([ADR-0017](docs/adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md)).
- **RN-22: `POST /reconciliations` sem `Idempotency-Key`.** A retentativa depois de um timeout
  executa de novo: o efeito é seguro pela RN-23, mas a resposta descreve a nova execução
  ([ADR-0016](docs/adr/0016-borda-http-da-conciliacao-e-da-auditoria.md)). As chaves das demais
  rotas não expiram nem são excluídas, e a tabela cresce a cada requisição com chave
  ([ADR-0013](docs/adr/0013-idempotency-key-reivindicada-na-transacao-do-efeito.md),
  [ADR-0018](docs/adr/0018-rotas-http-das-acoes-manuais.md)).
- **RN-30: `DIVERGENTE` que o motor hoje daria como `DUPLICADO`** (por exemplo, uma segunda
  liquidação depois de um órfão finalizado) não tem caminho manual: o ajuste só leva a
  `CONCILIADO` e não há estorno de `DIVERGENTE`. A chave fica `FINALIZED_DIFFERS_FROM_ENGINE`,
  sinal que aparece só na resposta do `POST /reconciliations`
  ([ADR-0017](docs/adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md),
  [ADR-0016](docs/adr/0016-borda-http-da-conciliacao-e-da-auditoria.md)).
- **Estorno sem dados novos volta ao mesmo status** na execução seguinte, com novo resultado e
  novo evento automático ([ADR-0017](docs/adr/0017-acoes-manuais-de-ajuste-resolucao-e-estorno.md)).
- **Sem paginação nem filtros.** As listagens e as exportações devolvem tudo de uma vez, montado
  em memória ([ADR-0016](docs/adr/0016-borda-http-da-conciliacao-e-da-auditoria.md),
  [ADR-0020](docs/adr/0020-exportacao-csv-segura.md)).
- **Linha gravada ilegível fora das listagens.** As leituras `current()` (usada pela execução e
  pelas ações manuais) e `last_for_append` (ao anexar eventos) não ganharam o `500` próprio do
  ADR-0019: diante de uma linha adulterada, respondem o `500` genérico
  ([ADR-0019](docs/adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)).
- **Chave `PENDENTE` por data fora da faixa não diz o motivo** e fica assim até a correção dos
  dados de origem ([ADR-0019](docs/adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md)).
- **RN-43: ambiguidade do `'=x`.** Um texto gravado que já comece com `'` seguido de caractere
  perigoso sai igual e fica indistinguível de um texto protegido; a lista de prefixos é só a da
  RN-43 (espaço inicial antes de `=` ou variantes Unicode não são prefixados)
  ([ADR-0020](docs/adr/0020-exportacao-csv-segura.md)).
- **Imagens base por tag, sem *digest*** (`python:3.13-slim`, `uv`, `postgres:17.6`; mantido
  na 1.0.0 por decisão da usuária): uma atualização da tag entra no próximo build
  ([ADR-0021](docs/adr/0021-configuracao-health-checks-e-docker.md)). O Dependabot não acompanha
  o `postgres:17.6` do compose (fora do Dependabot por decisão) nem, com garantia, a imagem do
  Python, que vem de um `ARG`
  ([ADR-0022](docs/adr/0022-ci-dependabot-demo-e-rastreabilidade.md)).
- **Memória do upload.** Um lote grande ocupa várias vezes o seu tamanho em memória durante a
  leitura; dimensione o contêiner para `CONCILIACAO_MAX_UPLOAD_BYTES`
  ([ADR-0021](docs/adr/0021-configuracao-health-checks-e-docker.md)).

## Roadmap

- [x] 1. Regras de negócio, arquitetura, ADRs, skills e agentes
- [x] 2. Value object `Money` e tipos de domínio
- [x] 3. Motor de conciliação (domínio puro)
- [x] 4. Persistência e migrações
- [x] 5. Importação CSV idempotente
- [x] 6. API REST (6a — base da API e `POST /batches`; 6b — cadastro e listagem de contratos; 6c — `Idempotency-Key`)
- [x] 7. Auditoria com hash encadeado e estorno/ajuste (7a — resultados persistidos, trilha append-only com hash encadeado e verificação da cadeia; 7b1 — caso de uso `RunReconciliation`, que grava os resultados e as transições automáticas numa transação; 7b2 — rotas `POST /reconciliations`, `GET /reconciliation-results`, `GET /audit-events` e `GET /audit-events/verification`; 7c1 — casos de uso de ajuste, resolução e estorno manuais; 7c2 — entregue: rotas HTTP das ações manuais, com `Idempotency-Key`, e consulta de um resultado por id)
- [x] 8. Docker, CI e exemplos de uso (8a — entregue: datas fora da faixa isoladas por chave no motor, tetos de datas e prazos na borda e registros gravados ilegíveis, [ADR-0019](docs/adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md); 8b — entregue: exportação CSV segura dos resultados vigentes e da trilha de auditoria, `GET /exports/reconciliation-results.csv` e `GET /exports/audit-events.csv`, [ADR-0020](docs/adr/0020-exportacao-csv-segura.md); 8c — entregue: configuração por `Settings` com `DATABASE_URL` e `CONCILIACAO_MAX_UPLOAD_BYTES`, health checks `GET /health/live` e `GET /health/ready`, `Dockerfile` e `docker-compose.yml` com PostgreSQL 17.6 e migração, [ADR-0021](docs/adr/0021-configuracao-health-checks-e-docker.md); 8d — entregue: CI no GitHub Actions com actions fixadas por SHA, Dependabot, `examples/demo.py` como smoke test, matriz de rastreabilidade gerada por script e versão 1.0.0, [ADR-0022](docs/adr/0022-ci-dependabot-demo-e-rastreabilidade.md); 8e — entregue: interface web em HTML, CSS e JavaScript puros servida pela API em `/ui`, com `/` redirecionando para ela, [ADR-0023](docs/adr/0023-interface-web-estatica-servida-pela-api.md))
