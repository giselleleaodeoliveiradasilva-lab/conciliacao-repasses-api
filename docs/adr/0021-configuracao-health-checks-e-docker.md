# ADR-0021 — Configuração por `Settings`, health checks e Docker

- **Status:** Aceito
- **Data:** 2026-12-09
- **Regras relacionadas:** RN-41, RN-42

## Contexto
Até o incremento 8b, a API lia `DATABASE_URL` com `os.environ` em `api/main.py`, e o tamanho
máximo dos arquivos de importação era a constante `DEFAULT_MAX_BYTES` (10 MiB) do leitor CSV,
embora a RN-41 diga que esse tamanho é **configurável**. `pydantic-settings` estava declarado no
`pyproject.toml` sem uso. Também não havia como um orquestrador saber se a API está de pé e se
alcança o banco, nem como subir o sistema inteiro (banco, migrações e API) com um comando.

A usuária decidiu (vinculante):

- **D6:** classe `Settings` (pydantic-settings) **na camada `api`**, importada **só por
  `api/main.py`**, com `DATABASE_URL` (obrigatória; erro claro sem ecoar URL nem senha) e
  `CONCILIACAO_MAX_UPLOAD_BYTES` (padrão 10 MiB = 10.485.760, inteiro positivo), que chega ao
  leitor e à rota por injeção (`create_app`/`Wiring`). O limite do corpo JSON continua fixo em
  64 KiB.
- **D7:** `GET /health/live` (200 sem tocar no banco) e `GET /health/ready` (`SELECT 1`; 200 ou
  503 RFC 9457 com texto fixo, sem ecoar a exceção, log só do tipo do erro), fora da
  `Idempotency-Key`, sem corpo, query → 422; a verificação do banco entra por porta/injeção.
- **D6a (decidida depois da primeira revisão):** teto de `CONCILIACAO_MAX_UPLOAD_BYTES` em
  **100 MiB (104.857.600 bytes), inclusivo**, em `Settings` e, como defesa, em `create_app`.
- **D7a (decidida depois da primeira revisão):** `connect_timeout` de **5 s** em toda conexão com
  o banco, passado ao psycopg na criação da engine: da API (todas as rotas, readiness incluída) e
  da migração (Alembic).
- **Docker** (item 8 do roadmap): `Dockerfile` multi-stage com `uv`, imagem slim, usuário não-root,
  sem dependências de dev, com `HEALTHCHECK`; `docker-compose.yml` com PostgreSQL 17.6, serviço de
  migração antes da API; `.env.example` sem segredos; `.dockerignore`.

## Decisão

### Configuração (`api/settings.py`)
- `Settings(BaseSettings)`, imutável, lê só variáveis de ambiente (sem arquivo `.env`, sem
  diretório de segredos):
  - `DATABASE_URL` → `database_url: SecretStr`. Espaços nas bordas são removidos; vazia ou só com
    espaços é ausente. `SecretStr` impede que `repr`/`str` das configurações mostrem a URL.
  - `CONCILIACAO_MAX_UPLOAD_BYTES` → `max_upload_bytes: int`, padrão `10_485_760`. Aceita **só
    dígitos ASCII** com valor de 1 a 104.857.600 (100 MiB, inclusivo; D6a): o corpo é guardado
    inteiro em memória e depois decodificado e lido, então o teto limita o pico de memória por
    requisição. Acima dele, a mesma mensagem fixa, sem eco do valor. O modo lax do Pydantic aceitaria `"10.0"`, `"1_000"`, `"+10"` e
    `" 10 "`; um tamanho em bytes escrito assim é provavelmente engano, então é recusado.
- `load_settings()` converte o `ValidationError` do Pydantic num `InvalidSettingsError`
  (`RuntimeError`) com **um texto fixo por variável** (`DATABASE_URL is not set: ...`,
  `CONCILIACAO_MAX_UPLOAD_BYTES must be a positive integer ...`), lançado `from None`: nem a
  mensagem nem a exceção encadeada trazem o valor recebido (o `ValidationError` do Pydantic cita o
  `input_value`, que poderia ser a URL com a senha).
- `main.py` é o único consumidor: lê as configurações, cria a engine com
  `database_url.get_secret_value()` e chama `create_app(session_factory,
  max_upload_bytes=settings.max_upload_bytes)`.
- `create_app` recebe `max_upload_bytes` (padrão `DEFAULT_MAX_BYTES`) e o usa nos **dois**
  pontos: o limite da leitura em streaming (`Wiring.max_body_bytes`, `413`) e o `max_bytes` do
  leitor CSV (`partial(parse_batch_csv, max_bytes=...)`). Sem isso, um limite acima de 10 MiB
  passaria pela leitura e seria recusado pelo leitor com o padrão dele.
- `create_app` também recusa (`ValueError`) um limite fora de 1 a `MAX_ALLOWED_BYTES` (100 MiB,
  constante do leitor CSV), como defesa para outros chamadores; `Settings` usa o literal
  `104_857_600` (`MAX_UPLOAD_BYTES_CEILING`), e um teste fixa que os dois são iguais.
- `DEFAULT_MAX_BYTES` continua no leitor CSV (padrão do próprio leitor e de `create_app`); o
  padrão de `Settings` é o literal `10_485_760`, porque `api/settings.py` não pode importar a
  infraestrutura. Um teste fixa que os dois são iguais.
- Contratos do import-linter: `API: só main.py importa as configurações (settings.py)` e
  `pydantic-settings só em api/settings.py` (fora dele, `pydantic_settings` é proibido em toda a
  `api`, na `application` e na `infrastructure`; o domínio já o proibia).

### Health checks (`api/routes/health.py`)
- `GET /health/live` → `200 {"status": "ok"}`; não usa a UoW nem a porta do banco.
- `GET /health/ready` → chama a porta `DatabaseProbe.ping()` e responde `200 {"status": "ok"}`.
  Se a porta lançar `DatabaseUnavailableError`, o handler central responde **`503`** RFC 9457 com
  o texto fixo `the database is not available` e registra `database_unavailable` (nível
  `warning`) com o `correlation_id`, o tipo do erro e o tipo do erro do banco (`cause_type`, ex.:
  `sqlalchemy.exc.OperationalError`), nunca a mensagem (que pode citar host, usuário ou o SQL).
- **`connect_timeout` (D7a):** `create_database_engine` passa
  `connect_args={"connect_timeout": 5}` (`CONNECT_TIMEOUT_SECONDS`) ao psycopg. Sem ele, um
  banco inalcançável que descarta pacotes (ou um servidor que aceita a conexão TCP e não
  responde) prende a requisição até o sistema operacional desistir; com ele, a readiness
  responde `503` em cerca de 5 s. Vale para toda engine criada por essa fábrica (API e testes).
  O Alembic (`migrations/env.py`) cria a própria engine (com `NullPool`) e passa o mesmo
  `connect_args`, reutilizando a constante `CONNECT_TIMEOUT_SECONDS` (os `migrations/` ficam fora
  do pacote verificado pelo import-linter e já importam a infraestrutura, os modelos). Assim, toda
  conexão com o banco, da API e da migração, tem o timeout de 5 s.
  - O valor é fixo: `connect_args` prevalece sobre a query da URL no SQLAlchemy, então um
    `connect_timeout` escrito no `DATABASE_URL` é **ignorado** (fixado por teste na engine da API e
    na do Alembic).
- Porta `DatabaseProbe` e erro `DatabaseUnavailableError` em `application/ports.py` (contrato
  entre a infraestrutura, que lança, e a `api`, que mapeia; a `api` não importa a infraestrutura,
  como no `UnreadableStoredRecordError` do ADR-0019). Implementação
  `SqlAlchemyDatabaseProbe(session_factory)` em `infrastructure/db/health.py`: abre uma sessão,
  executa `SELECT 1` e converte só `SQLAlchemyError` em `DatabaseUnavailableError` (`from None`).
  Outro erro inesperado segue para o `500` genérico do middleware.
- A porta é ligada no `Wiring` (`database_probe`) e lida por `get_database_probe`; os testes a
  trocam por `app.dependency_overrides`.
- As duas rotas recusam query (`reject_query_parameters`, `422`, como as demais leituras),
  ignoram `Idempotency-Key` e não leem corpo. Recebem `X-Correlation-ID` e geram
  `request_finished`, como toda rota.
- Não há caso de uso de aplicação: a rota não tem regra de negócio, só consulta a porta.

### Docker
- **`Dockerfile`** multi-stage: estágio `builder` com o binário do `uv` (imagem
  `ghcr.io/astral-sh/uv` com tag fixa) e `uv sync --locked --no-dev --no-editable` (primeiro só as
  dependências, para cache, depois o projeto); estágio final `python:3.13-slim` com só o `.venv`,
  `alembic.ini` e `migrations/`, usuário `app` (UID/GID 10001) sem shell de login, `PYTHONUNBUFFERED`
  e porta 8000. Uvicorn com `--no-access-log`: o log de acesso registraria a query (inclusive a
  `source`, ver README) e uma linha por health check; o `request_finished` da própria API continua.
- **`HEALTHCHECK` da imagem em `/health/live`**: a imagem só pode garantir o próprio processo; o
  banco é externo a ela. Com `/health/ready`, uma queda do banco marcaria a API `unhealthy`
  (e um orquestrador que reinicia contêineres `unhealthy` a reiniciaria em laço sem resolver
  nada). A sonda usa o Python da imagem (`urllib.request`), sem instalar `curl`.
- **`docker-compose.yml`**: `db` (`postgres:17.6`, a mesma tag fixa dos testes, com `pg_isready`
  como healthcheck e volume nomeado), `migrate` (mesma imagem da API, `alembic upgrade head`,
  depende do `db` *healthy*) e `api` (depende do `db` *healthy* e do `migrate`
  `service_completed_successfully`). **No compose, o healthcheck da `api` é `/health/ready`**,
  sobrepondo o da imagem: dentro da pilha, "saudável" significa pronta para atender, com o banco
  alcançável. A porta é publicada só em `127.0.0.1` (a API não tem autenticação).
- Credenciais vêm de `.env` (copiado de `.env.example`, que só tem valores fictícios); o compose
  recusa subir sem `POSTGRES_USER`, `POSTGRES_PASSWORD` e `POSTGRES_DB` (`${VAR:?...}`) e monta o
  `DATABASE_URL` a partir delas. Por isso a senha não pode ter caracteres especiais de URL
  (`@ : / ? # %`): o contêiner `db` a usa literal e a URL seria decodificada (percent-encoding
  também não resolve, porque os dois lados veriam senhas diferentes); `$` passa pela interpolação
  do compose. O serviço `migrate` usa a imagem construída pelo serviço `api` (só um `build:`) e
  desliga o `HEALTHCHECK` herdado da imagem, que sondaria um uvicorn que ele não roda.
  Política de pull: a `api` tem `pull_policy: build` (a imagem é sempre construída localmente,
  nunca baixada, porque não é publicada) e o `migrate`, `pull_policy: never` (usa a imagem
  local construída pela `api`).
- `.dockerignore` exclui `.git`, `.venv`, caches, `.env*`, testes, documentação e configuração do
  Claude Code; só entram no contexto o que o build usa.

## Alternativas consideradas
- **`os.environ` mantido, com validação à mão** — descartada: o projeto já declara
  `pydantic-settings` e a skill de API pede configuração por ele.
- **`Settings` na infraestrutura** — descartada pela usuária (D6): configuração do processo é da
  borda; a infraestrutura continua recebendo valores por parâmetro.
- **Limite configurável só na rota** (sem repassar ao leitor) — descartada: com limite acima de
  10 MiB, o leitor recusaria pelo padrão próprio.
- **`PositiveInt` do Pydantic** — descartada: o modo lax aceita `10.0`, `1_000`, `+10`.
- **Readiness sem porta** (rota chamando a sessão direto) — impossível pelo import-linter, e
  acoplaria a rota ao SQLAlchemy.
- **`HEALTHCHECK` da imagem em `/health/ready`** — descartada pelo motivo acima; o compose usa a
  readiness porque lá o banco faz parte da pilha.
- **`curl` na imagem para o healthcheck** — descartada: mais um pacote e superfície; o Python já
  está na imagem.
- **Migração no comando de inicialização da API** — descartada: várias réplicas migrariam ao mesmo
  tempo; o serviço próprio roda uma vez e a API só sobe depois dele.

## Consequências
- Positivas: RN-41 "tamanho máximo configurável" fechada; erros de configuração sem vazamento de
  segredo; orquestradores distinguem processo vivo de pronto; `docker compose up --build` sobe a
  pilha inteira com o esquema migrado.
- Negativas / custos:
  - Mesmo com o teto de 100 MiB, um upload grande ocupa várias vezes o seu tamanho em memória
    durante a leitura; o operador deve dimensionar o contêiner para o limite configurado.
  - Uma conexão nova que demore mais de 5 s para abrir (rede muito lenta) falha, em vez de esperar.
  - O compose publica a porta só em `127.0.0.1`; para expor, é preciso mudar o arquivo e pôr
    autenticação à frente.
  - As imagens base usam tag (`python:3.13-slim`, `uv:<versão>`), não *digest*; atualizações de
    segurança da tag entram no próximo build.
- O que precisa ser verdade para revisitarmos esta decisão: configuração com mais variáveis ou
  segredos fora do ambiente (arquivo/cofre); um orquestrador que use liveness e readiness
  separados (aí cada um aponta para a sua rota); necessidade de outras verificações na readiness
  (por exemplo, migração aplicada).
