# ADR-0023 — Interface web estática servida pela própria API

- **Status:** Aceito
- **Data:** 2026-12-10
- **Regras relacionadas:** RN-22, RN-30, RN-31, RN-33, RN-41, RN-42, RN-43

## Contexto
Até a 1.0.0, a API só podia ser exercitada por `curl`, pelo Swagger UI (`/docs`) ou pelo
`examples/demo.py`. A usuária quer uma tela leve e apresentável para testar o fluxo inteiro no
navegador e gravar prints e vídeo para o README e o LinkedIn (incremento 8e).

A usuária decidiu (vinculante):

- HTML, CSS e JavaScript puros, sem Node, React, bundler nem CDN, servidos pela própria API e
  empacotados no wheel, na imagem Docker e no compose.
- `GET /ui` serve a tela; `GET /` redireciona para `/ui`; `/docs` e `/openapi.json` continuam
  como estão.
- **Nenhuma rota de negócio nova:** a tela consome só os endpoints existentes.
- `Idempotency-Key` gerada no navegador (`crypto.randomUUID()`) em todo POST que a aceita.
- Cabeçalhos de segurança **só nas respostas da tela**: CSP restrita a `'self'` (sem
  `unsafe-inline` nem `unsafe-eval`), `frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`
  e `Referrer-Policy: no-referrer`. Texto da API entra na página só como texto, nunca como HTML.
- Interface em português, alinhada ao glossário, status com destaque acessível, sem dados
  pré-carregados, sem logotipos nem marcas reais.

`docs/regras-de-negocio.md` listava "frontend" em "Fora do escopo do MVP". A tela não cria regra
nem rota de negócio: é um cliente da API como o `examples/demo.py`, sem estado próprio, e a API
continua a única autoridade de validação. A usuária aprovou a emenda dessa seção, que passou a
excluir só o "frontend com regra ou estado próprios" e a permitir expressamente a tela estática
de demonstração em `/ui`, com remissão a este ADR.

## Decisão

### Rotas (`api/routes/ui.py`)
- `GET /` responde **`307 Temporary Redirect`** para `/ui` (com o prefixo de proxy, se houver).
  Temporário porque navegadores guardam o `308` por tempo indeterminado, o que prenderia `/` à
  tela para sempre no navegador de quem acessou; e `307`, não `302`, porque preserva o método.
- `GET /ui` devolve a página (`text/html; charset=utf-8`); `GET /ui/app.js`
  (`text/javascript; charset=utf-8`) e `GET /ui/styles.css` (`text/css; charset=utf-8`) os dois
  estáticos. Os nomes vêm de uma **tabela fixa**: não há busca no sistema de arquivos pelo nome
  pedido, então qualquer outro nome, inclusive *path traversal* (`..%2f`, `%2e%2e`, `..%5c`), é o
  `404` Problem Details de sempre. `StaticFiles` foi descartado: três arquivos não justificam a
  resolução de caminhos nem o `404` em texto puro dele.
- Os arquivos ficam em `src/conciliacao/api/static/` e são lidos uma vez, por
  `importlib.resources`, na importação do módulo: arquivo ausente impede a API de subir. O
  hatchling já inclui arquivos que não são `.py` do pacote no wheel (conferido com `uv build`), e a
  imagem instala o wheel (`COPY src ./src` + `uv sync --no-editable`); o `.dockerignore` não os
  exclui (fixado em teste).
- As três rotas e o redirect ficam **fora do OpenAPI** (`include_in_schema=False`): não são
  operações da API e poluiriam o schema que os clientes consomem.
- **Query string → `422`**, como em toda rota sem parâmetros (RN-41, `reject_query_parameters`).
  A tela não usa query (não há *cache busting*), e manter a mesma política evita uma exceção.
- `/ui` e os dois estáticos aceitam `GET` e `HEAD` (mesmo status e cabeçalhos, sem corpo); `/`
  só `GET`. Outros métodos → `405`.

### Cabeçalhos de segurança
- `UiSecurityHeadersMiddleware` (ASGI puro, dentro do `CorrelationIdMiddleware`) acrescenta, a
  **toda** resposta cujo caminho (sem o `root_path`) seja `/ui` ou comece com `/ui/`, inclusive
  `404`, `405` e `422`:
  - `Content-Security-Policy: default-src 'self'; base-uri 'none'; object-src 'none'; form-action 'none'; frame-ancestors 'none'`;
  - `X-Content-Type-Options: nosniff`;
  - `Referrer-Policy: no-referrer`.
- `form-action 'none'`: os formulários são enviados pelo script (`preventDefault`); se o script
  falhar, o navegador não faz uma submissão nativa. `/docs`, `/redoc`, `/openapi.json` e as rotas
  da API não recebem esses cabeçalhos (o Swagger UI carrega arquivos de CDN). `/` também não: é
  só um redirect, sem conteúdo.

### Página (`index.html`, `app.js`, `styles.css`)
- Sem `<script>` inline, sem atributo `style=`, sem `<style>`, sem *handlers* inline, sem `eval`
  nem `Function`, sem URL externa e sem fontes web (fontes do sistema). A página referencia os
  estáticos e chama a API por **URL relativa** (`ui/app.js`, `contracts`), então funciona também
  atrás de um prefixo de proxy.
- Todo texto vindo da API entra por `textContent` ou por nós de texto (`append` de string),
  nunca por `innerHTML`, `outerHTML`, `insertAdjacentHTML` ou `document.write`, inclusive
  `source`, `transaction_id`, `reason` e `author`, e também o `title`, o `detail`, os itens de
  `errors` e o `instance` de um Problem Details. Nenhum valor da API vira atributo: o script não
  usa `setAttribute`, `Reflect` nem nome de propriedade calculado, e a única atribuição de `href`
  é a URL `blob:` do download (revogada com `setTimeout`, depois do clique).
- O script declara as rotas que chama numa tabela única (`ROUTES`); um teste confere que todas
  existem no OpenAPI.
- Seções: estado da API (`/health/ready`), contratos (todos os campos do `POST /contracts`,
  valores e taxa como string; prazos só de dígitos viram número JSON, qualquer outro texto vai
  como está e a API responde `422`; tolerância vazia é omitida; fim de vigência vazio é `null`),
  lotes CSV (`<input type=file>`, origem e tipo na query, `Content-Type: text/csv`, `201` e o `200`
  da reimportação, `BatchValidationError` com linha, campo e mensagem), conciliação (data de
  referência), resultados vigentes (status com cor, símbolo e texto; divergências), ações
  manuais (ajuste, resolução com novo status e divergências, estorno; autor e motivo; mostra o
  resultado novo e o evento gerado, buscado em `GET /audit-events` pelo `entity_id`), trilha e
  verificação da cadeia (íntegra, ou posição, evento e motivo do problema) e download dos dois
  CSVs (`fetch` + `Blob`, para que um erro apareça como Problem Details na tela).
- Erros RFC 9457 aparecem com `title`, `detail` e a ocorrência (`instance`), sem stack; erro de
  rede aparece como tal.
- A validação continua só na API. Conveniências da tela, sem regra própria: ao selecionar um
  resultado, a ação sugerida segue a RN-30 (`DIVERGENTE` → ajuste, `DUPLICADO` → resolução,
  `CONCILIADO` → estorno); a resolução oferece as divergências `VALOR`, `PRAZO`, `MOEDA`,
  `ORFAO_INTERNO` e `ORFAO_EXTERNO` (sem `DUPLICIDADE`, que o domínio recusa, ADR-0017); envio de
  lote sem arquivo escolhido é avisado sem chamar a API; `result_id` vazio, `.` ou `..` é
  recusado antes da chamada (os dois últimos mudariam o caminho da URL para outra rota); o formato
  do id fica com a API (`422`).
- Acessibilidade: status com cor, símbolo e texto; cada botão "Selecionar" tem nome acessível
  próprio (propriedade `ariaLabel`, com o id e a chave) e a coluna tem cabeçalho "Ação"; contorno
  de foco `#d9480f`, com contraste ≥ 3:1 sobre o branco e sobre a barra escura (WCAG 1.4.11,
  fixado em teste).
- A carga inicial (health, contratos, resultados, trilha) é sequencial: a página não disputa
  conexões do banco consigo mesma.

### `Idempotency-Key` na tela (RN-22)
- `POST /contracts`, `POST /batches` e as três ações manuais enviam uma chave de
  `crypto.randomUUID()` (o `127.0.0.1` e o `localhost` são contextos seguros). `POST
  /reconciliations` não aceita chave (ADR-0016) e não recebe.
- **Nova tentativa:** a chave de um formulário é guardada se a requisição falhar por erro de
  rede (sem resposta) ou com `502`, `503` ou `504` (falha de passagem por proxy ou indisponibilidade,
  sem resultado de negócio guardado pela RN-22). Reenviar o mesmo formulário, sem alteração, usa
  a **mesma chave**, e a RN-22 devolve a resposta guardada caso a primeira tenha sido gravada.
  Qualquer outra resposta da API descarta a chave. Qualquer alteração no formulário (evento `input`/`change`, ou o preenchimento
  feito pelo botão "Selecionar") descarta a chave, e a próxima submissão gera outra: uma
  submissão nova nunca reaproveita a chave de outro corpo (o que daria `409`). Depois de um
  `422`, a correção do formulário gera chave nova. A chave usada aparece no resultado.
- O botão de envio fica desabilitado durante a requisição (sem duplo envio).

### Testes
- Rotas (`tests/unit/api/test_ui_routes.py`): `307` e `Location` (também com `root_path`), os
  três arquivos com o content-type exato, o conteúdo dos arquivos e os cabeçalhos; `404` Problem
  Details para nomes fora da tabela e *path traversal*; cabeçalhos também nos erros sob `/ui`;
  query → `422`; só `GET`; `/docs`, `/redoc`, `/openapi.json` e `/health/live` sem os cabeçalhos;
  `/uix` não coberto; nada da tela no OpenAPI; `HEAD` com os mesmos cabeçalhos e sem corpo
  (`HEAD /` → `405`); cabeçalhos também no `422` de query e com `root_path` (`/proxy/ui`).
- Estáticos (`tests/unit/api/test_ui_static_files.py`): diretório só com os arquivos servidos;
  nenhum `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval`, `Function`,
  `DOMParser`, `.style`, `javascript:` nem timer com string; só `<script src>` sem conteúdo;
  nenhum `setAttribute`, `Reflect.`, nome de propriedade por concatenação ou *template*, nem
  `.src`/`.action`, e só `link.href = url`;
  nenhum `style=`, `<style>`, *handler* inline, `<img>`, `<iframe>` ou `<base>`; nenhuma URL
  `http`/`https` nem `//`; fontes do sistema; rotas do script iguais às do OpenAPI;
  `crypto.randomUUID()` sem `Math.random`.
- Navegador (`tests/e2e/test_ui_browser.py`): grava pela API (com a UoW fake, sem PostgreSQL)
  uma origem `<img src=x onerror=alert(1)>`, um `transaction_id` `=HYPERLINK("evil","clique")`,
  um motivo `<script>alert(2)</script>` e um autor `<b>ana</b>`; sobe a API num loopback e abre
  `/` num Edge ou Chrome headless já instalado (`--dump-dom`, perfil temporário). O DOM mostra os
  textos escapados e nenhum elemento `<img>`, `<script>` ou `<b>` vindo deles. Um segundo
  carregamento responde `GET /contracts` com um Problem Details cujo `title`, `detail`, `errors`
  e `instance` trazem HTML (handler instalado só no teste: a API real usa textos fixos), e a caixa
  de erro também os mostra como texto. Sem navegador, os testes são pulados.
  - **Sandbox na CI:** com `CI=true` (definida pelo GitHub Actions), o navegador roda com
    `--no-sandbox`, porque o sandbox do Chrome pode não iniciar no runner. O risco é aceito:
    o navegador e o perfil são descartáveis (perfil em diretório temporário) e o único alvo é a
    API do próprio teste no loopback, com dados do teste. Fora da CI o sandbox fica ligado
    (fixado em teste). O teste continua rodando na CI. Nenhuma dependência nova (Playwright e Selenium foram descartados sem
  consulta).
- CI: o job `smoke` confere `GET /` (`307` para `/ui`) e os cabeçalhos de `/ui` com `curl`.

## Alternativas consideradas
- **SPA com framework e bundler (React, Vue, Vite)** — exigiria Node no build e na CI, contra a
  decisão da usuária, e muito mais superfície para uma tela de demonstração.
- **Servir a tela por outro contêiner (nginx)** — mais um serviço no compose e outra origem
  (CORS) para uma página estática de três arquivos.
- **CSP em todas as respostas** — quebraria o Swagger UI em `/docs`, que carrega JS e CSS de
  CDN; manter `'self'` ali exigiria hospedar os arquivos do Swagger.
- **`308` no redirect** — permanente: o navegador o guarda, e `/` não poderia mais servir outra
  coisa sem limpar o cache. **`302`** — não garante o método.
- **`StaticFiles` montado em `/ui/static`** — resolução de caminhos no sistema de arquivos e
  `404` em texto puro, fora do padrão RFC 9457, para servir dois arquivos.
- **Aceitar query em `/ui`** (por exemplo, para *cache busting*) — a tela não precisa, e seria a
  única rota sem parâmetros que aceita query.
- **Playwright/Selenium** para o teste de navegador — dependências pesadas; o `--dump-dom` de um
  navegador já instalado cobre a renderização sem nova dependência.

## Consequências
- Positivas: o fluxo inteiro (contratos, lotes, conciliação, ações manuais, auditoria e
  exportações) pode ser demonstrado no navegador sem ferramenta extra; a tela sai junto com a
  imagem e o compose; nada muda nos contratos da API nem no OpenAPI.
- Negativas / custos: a interação (cliques, envio de formulários) não tem teste automatizado:
  só a renderização inicial é testada no navegador, e os fluxos foram validados manualmente
  contra o compose. O teste de navegador depende de um Edge ou Chrome na máquina e é pulado sem
  ele; na CI (`ubuntu-24.04`, que traz o Chrome) ele roda com `--no-sandbox`, sem validação
  prévia nesse runner.
  A tela herda as limitações da API: sem autenticação (o autor das ações é o digitado), sem
  paginação (listas inteiras) e só para uso local.
- O que precisa ser verdade para revisitarmos esta decisão: a tela precisar de estado próprio,
  de autenticação ou de interações que justifiquem testes automatizados de interface com uma
  ferramenta dedicada; ou a API passar a ser exposta fora do `localhost`.
