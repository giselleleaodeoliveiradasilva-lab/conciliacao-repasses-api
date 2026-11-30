# ADR-0012 — Borda HTTP: corpo em streaming, Problem Details e correlation_id

- **Status:** Aceito
- **Data:** 2026-11-29
- **Regras relacionadas:** RN-20, RN-21, RN-31, RN-41, RN-42

## Contexto
O incremento 6a expõe a importação de lotes em `POST /batches`, com o CSV cru no corpo. Três pontos
da borda têm consequências duradouras para clientes e operação:

1. **Tamanho (RN-41):** arquivos acima de 10 MiB precisam ser rejeitados antes do processamento e sem
   ocupar memória. O `Content-Length` pode faltar (transferência *chunked*) ou mentir. Os endpoints
   são síncronos (`def`, [ADR-0006](0006-execucao-sincrona.md)), e a leitura do corpo no Starlette é
   assíncrona (`request.stream()`).
2. **Formato dos erros (RN-42):** RFC 9457 com `type`, `title`, `status`, `detail` e `instance`. É
   preciso decidir os valores de `type` e `instance`, e nenhuma resposta pode ecoar conteúdo do lote.
3. **Rastreio:** cada requisição precisa de um `correlation_id` em logs e respostas, inclusive no 500.

## Decisão
- **Corpo em streaming numa dependência assíncrona** (`read_csv_body`): o endpoint continua `def`
  (roda no threadpool), e só a dependência é `async`, para ler o stream. Ela verifica o media type
  (`text/csv`, sem distinção de maiúsculas e ignorando parâmetros como `charset`, pois o arquivo é
  sempre lido como UTF-8) → 415. Responde 413 de imediato se o `Content-Length` declarado já passa do
  limite. Depois, lê pedaço a pedaço e para no pedaço que ultrapassaria o limite → 413, com ou sem
  `Content-Length`. O limite é o `DEFAULT_MAX_BYTES` do leitor CSV, injetado pela composição (uma
  única constante).
- **Problem Details** com `type` = `about:blank` e `title` = frase padrão do status HTTP (o que a
  RFC 9457 recomenda quando não há tipo próprio) e `instance` = `urn:uuid:<correlation_id>`, que
  identifica a ocorrência e liga a resposta ao log, sem repetir caminho nem query. O `detail` é
  sempre um texto fixo ou montado só com dados que não vêm do arquivo. A exceção é o
  `BatchValidationError`, que ganha a extensão `errors: [{line, field, message}]` com as issues do
  leitor, que já não ecoam conteúdo.
- **`correlation_id` sempre gerado pelo servidor** (UUID4 novo por requisição; o valor enviado pelo
  cliente é ignorado, por decisão da usuária), num **middleware ASGI puro**. Ele cobre as respostas
  dos handlers de exceção e é a única captura ampla da API (RN-42): exceção não mapeada → log
  `unhandled_error` com o `correlation_id`, o tipo da exceção e os locais do traceback (sem a
  mensagem, que pode conter dados do lote, como os parâmetros SQL de um erro do banco) e 500
  genérico. Logs estruturados com structlog, em JSON.

## Alternativas consideradas
- **Endpoint `async def` lendo o corpo** — contraria o ADR-0006 e levaria a chamada síncrona do caso
  de uso para dentro do event loop.
- **Middleware ASGI de limite de corpo** — funciona, mas espalha a regra da rota (media type e limite
  do leitor) para uma camada global; a dependência deixa o limite junto da rota que o usa.
- **Confiar no `Content-Length`** (ou só nele) — um corpo maior que o declarado, ou *chunked*, passaria.
- **`await request.body()` e checar depois** — carrega o corpo inteiro na memória antes de rejeitar.
- **URIs próprias em `type`** (ex.: `/problems/batch-validation`) — exigiriam publicar e manter
  documentos de tipo; não há requisito para isso no MVP. Podem ser introduzidas depois sem quebrar
  clientes que leem `status`.
- **`instance` = caminho da requisição** — não identifica a ocorrência; o `urn:uuid` liga resposta e log.
- **Aceitar o `X-Correlation-ID` do cliente** — permitiria injetar ou colidir identificadores nos
  logs; descartado por decisão da usuária.
- **`BaseHTTPMiddleware` / `@app.middleware("http")`** — mais simples de escrever, mas o middleware
  ASGI puro não envolve a resposta num stream intermediário e controla diretamente o
  `http.response.start`, onde o cabeçalho é sobrescrito.

## Consequências
- Positivas: durante a leitura do corpo, a memória fica limitada a cerca de 10 MiB por requisição
  (o `bytearray` lido, entregue ao leitor sem cópia; medido: pico de 11,0 MiB para um corpo de
  10 MiB, contra 20,9 MiB quando ele era copiado para `bytes`), mesmo com `Content-Length` ausente ou
  falso, o que importa com clientes lentos; erros uniformes e sem eco do lote; toda resposta e todo log de requisição têm o
  `correlation_id`.
- Negativas / custos: o log de um 500 não traz a mensagem da exceção (diagnóstico pelo tipo e pelo
  traceback, reproduzindo com o `correlation_id`); `type` genérico obriga o cliente a distinguir os
  422 pela presença de `errors`; a leitura do lote **não** fica em cerca de 10 MiB: o leitor
  atual mantém o corpo, o texto decodificado (1 a 4 bytes por caractere) e os campos e entidades de
  todas as linhas. Medido em `POST /batches` completo (tracemalloc, UoW em memória): 41,8 MiB para um
  arquivo de 10 MiB quase todo de linhas vazias finais e **228 MiB** para 10 MiB de linhas válidas
  (cerca de 317 mil lançamentos). Leitura incremental do CSV fica como evolução possível.
- `parse_batch_csv` aceita `bytes | bytearray` para receber o corpo sem cópia; a decodificação e o
  hash são os mesmos (teste `test_rn20_bytearray_input_gives_the_same_batch_as_bytes`).
- O que precisa ser verdade para revisitarmos esta decisão: necessidade de propagar um id de
  rastreio vindo de um gateway confiável (aí o cabeçalho do cliente poderia ser aceito atrás dele),
  tipos de problema documentados para clientes, ou leitura incremental do CSV.
- `Content-Length` declarado é comparado pela quantidade de dígitos significativos antes de qualquer
  conversão (zeros à esquerda não mudam o valor; `int` recusa mais de 4.300 dígitos e geraria 500):
  acima do limite → 413 imediato; malformado ou ausente → só o corte por streaming vale.

### Nota: ordem dos status (sem mudança na decisão)
415 e 413 vêm antes de **qualquer** 422 da query. A validação do modelo da query roda depois das
dependências, e a checagem de parâmetro repetido (`reject_repeated_query_parameters`) depende de
`read_csv_body`, que o FastAPI guarda em cache por requisição: o corpo continua sendo lido uma única
vez. Por exemplo, `?source=a&source=a` com `Content-Type: application/json` responde 415, e com corpo
acima de 10 MiB, 413; com corpo válido, 422.

### Nota: corpo JSON de `POST /contracts` (incremento 6b, sem mudança na decisão)
A mesma decisão vale para o corpo JSON. Ele **não** é declarado como parâmetro de corpo do FastAPI,
que o leria inteiro antes de qualquer dependência (sem limite de tamanho; um corpo `+json` malformado
respondia 422 antes do 415) e ficaria em silêncio com o último valor de uma chave repetida. Em vez
disso:

- `read_json_body` (dependência assíncrona) verifica o media type com `require_json_media_type`
  (só `application/json`, como o CSV: sem distinção de maiúsculas, parâmetros ignorados, outros
  `+json` recusados) → 415, e lê o corpo com o **mesmo** código de streaming de `read_csv_body`
  (`_read_limited_body`: 413 imediato pelo `Content-Length` declarado, corte no pedaço que
  ultrapassaria o limite, com ou sem `Content-Length`). O limite é `MAX_JSON_BODY_BYTES` = 64 KiB
  (65.536 bytes, RN-41), uma constante da API: não depende do leitor CSV.
- `parse_json_body` decodifica com `json.loads` e um `object_pairs_hook` que recusa chave repetida
  em qualquer nível (422 com o nome, nunca o valor, mesmo com valores iguais, como colunas CSV e
  parâmetros de query repetidos) e valida com `model_validate` do schema estrito; os erros mantêm
  o formato do FastAPI (`body.<campo>`). JSON que o decodificador recusa sem `JSONDecodeError`
  (bytes que não são UTF-8/16/32, inteiro com mais de 4.300 dígitos, aninhamento profundo, que
  cabem em 64 KiB) também vira 422, nunca 500.
- Ordem: 415 → 413 → 422 da query → 422 do corpo. O corpo continua documentado no OpenAPI por
  `openapi_extra`, com o schema de `ContractIn`.
- Nomes de chaves e de parâmetros ecoados no `detail` de um 422 são cortados em 64 caracteres
  (com `…`), têm a barra invertida literal duplicada e os caracteres não imprimíveis escapados como `\uXXXX`; valores continuam fora.
