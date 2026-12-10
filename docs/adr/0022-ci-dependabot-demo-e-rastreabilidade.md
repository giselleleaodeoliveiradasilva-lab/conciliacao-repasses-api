# ADR-0022 — CI no GitHub Actions, Dependabot, demo ponta a ponta e matriz de rastreabilidade

- **Status:** Aceito
- **Data:** 2026-12-09
- **Regras relacionadas:** RN-03, RN-05, RN-12, RN-13, RN-14, RN-20, RN-22, RN-30, RN-31, RN-33, RN-41, RN-43

## Contexto
O item 8 do roadmap (Docker, CI e exemplos de uso) tinha ficado sem a CI e sem um exemplo de uso
executável: as verificações (`ruff`, `mypy`, `lint-imports`, `pytest` com Docker) só rodavam na
máquina de quem desenvolve, a pilha do compose era validada à mão e a rastreabilidade entre
regras e testes dependia de `grep`. É também o fechamento da versão 1.0.0.

A usuária decidiu (vinculante):

- **D8:** CI no GitHub Actions com um job de qualidade (`uv sync --locked`, `ruff format --check`,
  `ruff check`, `mypy`, `lint-imports`, `pytest` com `REQUIRE_DOCKER=1` e o `fail_under` do
  `pyproject.toml`) e um job de smoke (build da imagem, `docker compose` com `.env.example`,
  espera pela pilha *healthy*, `examples/demo.py` contra a API e `docker compose down -v` mesmo em
  falha); actions fixadas por SHA completo de commit com a versão em comentário;
  `permissions: contents: read`; `concurrency` que cancela execuções antigas do mesmo ref;
  gatilhos `push` na `main` e `pull_request`; timeouts; Dependabot para actions, Docker e Python,
  agrupado; nada publicado em registro.
- **D9:** `examples/demo.py` só com a biblioteca padrão, URL base por argumento ou variável
  (padrão `http://127.0.0.1:8000`), origens fictícias `adquirente-alfa` e `gateway-beta`, fluxo
  completo com conferência dos resultados esperados e código de saída ≠ 0 em divergência.
- **D10:** versão `1.0.0` (sem tag) e `docs/rastreabilidade.md` gerada por script determinístico,
  com modo `--check` na CI.

## Decisão

### CI (`.github/workflows/ci.yml`)
- Actions usadas, cada uma fixada pelo SHA do commit da tag (tags leves; conferido com
  `git ls-remote --tags`):
  - `actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1` — `v7.0.1`;
  - `astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951` — `v10.4.2`.
- `checkout` com `persist-credentials: false`: nenhum passo precisa do token depois do checkout.
- `setup-uv` instala o uv `0.13.10` (a mesma versão da imagem do `Dockerfile`) e o Python 3.13.
- **Job `quality`** (`ubuntu-24.04`, 30 min): os comandos de D8 e, por último,
  `uv run python scripts/gerar_rastreabilidade.py --check`. O runner tem Docker; os testes de
  integração e e2e sobem o PostgreSQL com testcontainers.
- **Job `smoke`** (`ubuntu-24.04`, 20 min), em paralelo com o `quality`:
  1. `docker compose --env-file .env.example build`;
  2. `up -d` e um laço que consulta `docker inspect` até o contêiner `api` ficar `healthy` (o
     healthcheck do compose é o `/health/ready`), com teto de 180 s; o `up -d` só cria a `api`
     depois que o banco está *healthy* e a migração terminou com sucesso;
  3. `uv run --no-project examples/demo.py --base-url http://127.0.0.1:8000`;
  4. em falha, `docker compose logs`; sempre (`if: always()`), `docker compose down -v`.
  - Toda chamada ao compose recebe `--env-file .env.example`: a interpolação `${VAR:?...}` do
    `docker-compose.yml` exige as variáveis também no `logs` e no `down`.
- **O build da imagem fica no job `smoke`**, num passo próprio. A imagem só serve à pilha do
  compose e não é publicada; um job separado precisaria exportá-la e importá-la por artefato
  (mais uma action e mais tempo) sem ganho. O passo separado do `up` faz uma falha de build
  aparecer como tal no log.

### Dependabot (`.github/dependabot.yml`)
- Ecossistemas `github-actions`, `docker` (linhas `FROM` do `Dockerfile`) e `uv`
  (`pyproject.toml` + `uv.lock`), semanais, cada um com um grupo; no `uv`, minor e patch
  agrupados e majors em PRs próprios. O ecossistema `uv` é o suporte nativo do Dependabot a
  projetos com `uv.lock`.

### Fins de linha (`.gitattributes`)
- `* text=auto` garante que o repositório guarde texto com LF, qualquer que seja o
  `core.autocrlf` de quem faz o commit (o índice já estava todo em LF; nada foi renormalizado), e
  `*.sh text eol=lf` protege scripts de shell futuros, que rodam em Linux.
- O `Dockerfile` e o `.env.example` **não** ganharam `eol=lf`: um `Dockerfile` com CRLF passou
  no `docker build --check` (BuildKit) e o compose descarta o CR dos valores do arquivo de
  ambiente (conferido com `docker compose config`). Na CI o checkout é Linux, com LF.

### Demo (`examples/demo.py`)
- Só biblioteca padrão. O envio passa por uma porta `Transport`; `UrllibTransport` usa `urllib`
  e aceita só `http`/`https` sem credenciais, query nem fragmento (a mensagem de erro não repete
  a URL). URL: `--base-url`, senão `CONCILIACAO_API_URL`, senão `http://127.0.0.1:8000`.
- Dados em `examples/`: um contrato JSON e dois lotes CSV por origem. Cenários conferidos na
  referência 2026-03-20: `CONCILIADO` (inclusive o empate `2,985 → 2,98` da RN-03 e a
  tolerância de valor da RN-05), `DIVERGENTE` com `VALOR`, com `PRAZO` e com os dois (RN-12),
  `DUPLICADO` (RN-14) e `PENDENTE` de lançamento e de liquidação órfãos (RN-13).
- Fluxo: health → contratos com `Idempotency-Key` (e a repetição com a mesma chave devolve o
  mesmo corpo, RN-22) → lotes (e a reimportação responde `200` sem gravar, RN-20) → conciliação →
  listagem → ajuste de `ALFA-002` com `Idempotency-Key` (repetido sem efeito) → original
  preservado e consultável por id (RN-30) → eventos (6 transições automáticas e 1 `AJUSTE`, RN-31)
  e cadeia íntegra (RN-33) → as duas exportações CSV iguais às listagens JSON (RN-43). A primeira
  divergência termina com código 1 e o motivo; tudo certo, código 0 e um resumo por chave.
- **Exige banco sem dados das duas origens** e para antes de gravar se encontrar contrato ou
  resultado delas: uma segunda execução encontraria a chave já ajustada e contratos repetidos
  (sem a mesma chave, um contrato novo da mesma vigência tornaria o contrato ambíguo, RN-06).
- Testes: unitários da lógica de verificação, da URL, da leitura do CSV, do transporte (contra
  um servidor HTTP local, no loopback) e do código de saída; e2e do fluxo inteiro contra
  `create_app` no PostgreSQL do testcontainers, com um transporte que entrega as requisições a um
  `TestClient` (não duplica a suíte: os comportamentos já são fixados pelos outros e2e; este
  prova que demo e dados concordam com a API).
- `examples/` e `scripts/` ficam fora do pacote: fora do wheel, da imagem (`.dockerignore`) e da
  medição de cobertura (`[tool.coverage.run] source = ["conciliacao"]`), então não mudam o
  `fail_under`. Entram no `ruff` e no `mypy` (`files`); o isort os trata como primeira parte.

### Matriz de rastreabilidade (`scripts/gerar_rastreabilidade.py`)
- Só biblioteca padrão. Regras: cabeçalhos `### RN-xx — título` de `docs/regras-de-negocio.md`.
- Testes: funções e métodos de `tests/**/*.py` cujo nome começa com `test_` seguido de um ou mais
  `rnXX_`, lidos com `ast` (comentários, strings e funções auxiliares não contam), listados como
  `arquivo::teste` ou `arquivo::Classe::teste`.
- ADRs (`docs/adr/*.md`, exceto o template) e código (`src/**/*.py`, `migrations/**/*.py`):
  menção textual à regra; os intervalos `RN-xx a RN-yy` e `RN-xx to RN-yy` contam para todas as
  regras existentes dentro deles. É referência, não prova de implementação.
- Saída determinística (caminhos e nomes ordenados, sem data), com resumo, regras sem teste em
  destaque (`**SEM TESTE**`) e identificadores citados que não existem nas regras.
- `--check` não grava e falha (código 1) se o arquivo estiver ausente ou diferente; a comparação
  usa quebras de linha universais, para que um checkout Windows com CRLF passe.

### Versão 1.0.0
- `pyproject.toml`, o registro do projeto no `uv.lock` (`uv lock`, sem atualizar dependências) e
  a versão do documento OpenAPI (`create_app`) passam a `1.0.0`; um teste fixa que os três são
  iguais. Sem tag: a publicação é da usuária.

### Pontos decididos pela usuária no fechamento da 1.0.0
- As imagens base continuam por tag, sem *digest* (risco aceito no ADR-0021).
- O Dependabot não cobre o ecossistema `docker-compose`: o `postgres:17.6` do compose é
  atualizado à mão, junto com o do testcontainers (um teste exige que os dois sejam iguais).
- A versão do uv do workflow (`version: "0.13.10"`) é sincronizada à mão com a do `Dockerfile`.
- A variável da URL base do demo é `CONCILIACAO_API_URL`.
- A pilha do compose conecta a API e a migração com o superusuário padrão da imagem do
  PostgreSQL (`POSTGRES_USER`), que contorna o trigger append-only (ADR-0014): ela serve só ao
  ambiente local, registrado como limitação conhecida no README.

## Alternativas consideradas
- **Actions por tag (`@v7`):** a tag é mutável; o SHA fixa o código executado, e o Dependabot
  propõe a troca.
- **Job de build separado, com artefato:** ver Decisão; sem publicação, não há ganho.
- **`docker/build-push-action` com cache do GitHub:** mais duas actions de terceiros só para
  acelerar um build pequeno.
- **`docker compose up --wait`:** o serviço `migrate` termina de propósito; o laço sobre a saúde
  da `api` é explícito e não depende de como cada versão do compose trata um serviço encerrado.
- **Demo com `httpx`/`requests`:** exigiria instalar dependências para rodá-lo; D9 pede só a
  biblioteca padrão.
- **Demo repetível com identificadores únicos por execução:** os lotes deixariam de ser arquivos
  fixos usáveis com `curl`, e o contrato repetido na mesma vigência ficaria ambíguo (RN-06).
- **Listar os testes pelo `pytest --collect-only`:** importaria toda a suíte e os plugins; o
  `ast` é estático e não depende de Docker.
- **ADRs só pela linha "Regras relacionadas":** perderia as notas por acréscimo; a menção textual
  é mais completa e o critério está escrito na própria matriz.

## Consequências
- Positivas:
  - Todo push na `main` e todo PR passam pelas mesmas verificações da máquina local, com Docker
    obrigatório, e pela pilha real do compose.
  - O demo documenta o uso da API e serve de smoke; a matriz mostra, por regra, os testes que a
    citam e onde ela aparece, e não envelhece sem a CI perceber.
- Negativas / custos:
  - Todo teste novo `test_rnXX_` (ou menção nova a uma regra num ADR ou no código) exige
    regenerar `docs/rastreabilidade.md` (cerca de 2.000 linhas), senão a CI falha.
  - O demo exige um banco sem dados das duas origens; para repetir localmente,
    `docker compose down -v`.
  - Lacunas do Dependabot: a imagem do Python vem de um `ARG` no `Dockerfile` (não há garantia de
    que seja acompanhada), o `postgres:17.6` do `docker-compose.yml` e do testcontainers não é
    acompanhado, e a versão do uv do workflow (`version: "0.13.10"`) é mantida à mão.
  - Imagens base continuam por tag, sem *digest* (risco aceito no ADR-0021).
  - Sem remote, não há badge de CI no README (a URL dependeria do repositório publicado).
- O que precisa ser verdade para revisitarmos esta decisão: publicação de imagens em registro,
  uma suíte lenta a ponto de pedir paralelismo entre jobs, a adoção de *digests* nas imagens base
  ou uma regra que peça outro critério de rastreabilidade (por exemplo, marcadores do pytest).
