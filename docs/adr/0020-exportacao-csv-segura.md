# ADR-0020 — Exportação CSV segura dos resultados vigentes e da trilha de auditoria

- **Status:** Aceito
- **Data:** 2026-12-09
- **Regras relacionadas:** RN-01, RN-16, RN-30, RN-31, RN-33, RN-40, RN-41, RN-42, RN-43

## Contexto
A RN-43 ("Exportação segura de CSV") era a única regra sem código nem teste: não havia rota de
exportação. Uma planilha que abre um CSV interpreta como fórmula a célula que começa com `=`,
`+`, `-` ou `@` (e, em alguns programas, tabulação ou retorno de carro): um motivo de ação manual
`=HYPERLINK(...)`, um autor ou uma origem `@SUM(...)` gravados pela API virariam fórmula na
máquina de quem abre o arquivo. Por outro lado, um valor monetário negativo (`-10.00`) começa com
`-`, e prefixá-lo com `'` o transformaria em texto e estragaria a soma na planilha.

A usuária decidiu (vinculante):

- **D3:** dois CSVs, os **resultados vigentes** de conciliação e a **trilha de auditoria**, sem
  migração nova (só o que já existe no esquema, nos repositórios e nas portas).
- **D4:** proteção **por tipo de coluna**: texto protegido pela RN-43; valores numéricos de
  `Money`/`Decimal` sem prefixo; QUOTE_ALL e CRLF. A RN-43 foi emendada com isso.
- **D5:** rotas `GET /exports/reconciliation-results.csv` e `GET /exports/audit-events.csv`, em
  UTF-8 com BOM, `Content-Type: text/csv; charset=utf-8` e `Content-Disposition: attachment`
  com nome fixo; erros em RFC 9457; registro gravado ilegível como no ADR-0019; colunas, ordem
  das colunas e ordem das linhas iguais às dos `GET` JSON correspondentes, sem dado novo.

## Decisão

### Escritor (`api/csv_export.py`)
- `write_csv(header, rows) -> bytes`: BOM UTF-8 (`EF BB BF`) seguido do texto em UTF-8, escrito
  pelo `csv.writer` da biblioteca padrão com `quoting=csv.QUOTE_ALL` e `lineterminator="\r\n"`
  (aspas internas duplicadas, quebras de linha dentro da célula preservadas entre aspas, RFC
  4180). Export vazio = só o cabeçalho.
- Uma célula é `str` (texto) ou `Money` (numérico):
  - **texto** passa por `protect_text`: se começa com `=`, `+`, `-`, `@`, `\t` ou `\r`
    (`DANGEROUS_PREFIXES`), recebe `'` na frente; o caractere perigoso no meio da célula não é
    tratado (RN-43);
  - **`Money`** sai como `format(amount, "f")`, sempre com 2 casas (o `Money` é normalizado em 2
    casas, RN-01/RN-02), **sem prefixo**, como no JSON (RN-43 emendada). Nunca `float`.
- Um texto livre que já comece com `'` não recebe tratamento especial (a RN-43 não pede): `'=x`
  sai como `'=x`. Quem desfaz a proteção ao ler (tira o `'` quando o caractere seguinte é
  perigoso) não distingue `'=x` gravado assim de `=x` protegido; ver "Consequências".

### Tratamento das colunas não textuais (D4)
**Toda coluna que não é `Money` é escrita como texto e passa pela proteção**, inclusive UUID,
datas, instantes, valores de enum (status, tipo de evento, entidade, divergências) e hashes.

- Hoje a proteção é inócua nessas colunas: UUID e hash começam com dígito hexadecimal minúsculo;
  datas e instantes (`date.isoformat`, ISO 8601 com 4 dígitos de ano) com dígito; enums com letra
  maiúscula. Um teste fixa isso para os valores dos enums e para os formatos.
- Ainda assim a proteção é aplicada, e não dispensada por argumento de formato: é mais simples
  (uma regra só, "não é `Money` → é texto") e não depende de um invariante de formato que poderia
  mudar sem que ninguém lembrasse da RN-43. Não há custo: um valor que não começa com caractere
  perigoso sai igual.
- Valor ausente (`previous_result_id` do primeiro resultado, `previous_state` e `reason` do evento
  automático) → célula vazia `""`. Não há ambiguidade: esses campos, quando presentes, nunca são
  texto vazio (UUID, enum, motivo não vazio pela RN-30).
- `discrepancies` (lista no JSON) → os valores unidos por `|`, na ordem fixa de `DiscrepancyType`;
  lista vazia → célula vazia. `|` não colide com o separador `,` do arquivo nem com o `;` que
  planilhas em pt-BR usam como separador de lista.

### Colunas e linhas (D5)
- **Resultados vigentes:** `result_id, source, transaction_id, status, discrepancies,
  reference_date, previous_result_id`, os campos de `ReconciliationResultResponse`, na mesma
  ordem. Linhas de `ListReconciliationResults` (o vigente de cada chave, em ordem de chave, RN-16).
- **Trilha de auditoria:** `event_id, event_type, entity_type, entity_id, previous_state,
  new_state, reason, author, occurred_at, correlation_id, previous_hash, hash`, os campos de
  `AuditEventResponse`, na mesma ordem. Linhas de `ListAuditEvents` (ordem de inserção = ordem da
  cadeia, RN-33). `occurred_at` no formato do JSON (ISO 8601 UTC com microssegundos e `Z`).
- Cada linha é montada a partir do **mesmo mapeador** da resposta JSON
  (`to_reconciliation_result_response`, `to_audit_event_response`), então os valores têm a mesma
  formatação do JSON. Testes comparam o cabeçalho com os campos dos schemas e cada célula com o
  valor do `GET` JSON para os mesmos dados.
- **Nenhuma das duas listagens expõe valor monetário** (o resultado persistido guarda status e
  divergências, não valores; o evento guarda estados). Portanto, nenhuma coluna `Money` aparece
  nos dois CSVs hoje; o tipo `Money` do escritor existe para a RN-43 emendada e é testado na
  unidade. Uma futura coluna monetária deve ser passada como `Money`, nunca como texto.
- Os dois `GET` JSON **não têm filtros nem paginação**; as exportações também não. Como neles,
  qualquer parâmetro de query → `422` (`reject_query_parameters`). A `Idempotency-Key` é ignorada.

### Rotas (`api/routes/exports.py`)
- `GET /exports/reconciliation-results.csv` e `GET /exports/audit-events.csv`, finas: um caso de
  uso de leitura existente, o escritor e a resposta.
- `200` com `Content-Type: text/csv; charset=utf-8` e
  `Content-Disposition: attachment; filename="reconciliation-results.csv"` (ou
  `"audit-events.csv"`). Nome fixo, ASCII, sem data (não há relógio na rota e o nome não depende
  de entrada).
- **Sem streaming:** o corpo é montado inteiro e enviado com `Content-Length`. Os casos de uso já
  materializam a lista inteira (`list_all` devolve uma tupla), como nas rotas JSON, então
  streaming não reduziria o pico de memória; e, com o corpo pronto antes do status, qualquer erro
  (inclusive `UnreadableStoredRecordError`) vira uma resposta de erro completa, nunca um `200`
  cortado no meio.
- **Registro gravado ilegível:** a leitura é a mesma das rotas JSON (`list_all` dos repositórios
  SQLAlchemy), então uma linha ilegível lança `UnreadableStoredRecordError` antes de qualquer byte
  do CSV e o handler central responde o mesmo `500` próprio do ADR-0019 (RFC 9457, texto fixo,
  log `unreadable_stored_record` com tipo e id). Confirmado por teste de rota (com fake) e e2e
  (linha adulterada no PostgreSQL).

### Camada
O escritor e o mapeamento de colunas ficam na **API** (`api/csv_export.py`), não na
infraestrutura. O CSV exportado é a representação HTTP de uma leitura, como o JSON que o
Pydantic serializa na própria API; o escritor só usa a biblioteca padrão e o `Money` do domínio,
sem I/O. Pelos contratos do import-linter, um módulo da `api` (fora de `app.py`/`main.py`) não pode
importar a infraestrutura: pôr o escritor lá exigiria uma porta nova e injeção pelo `Wiring` para
uma função pura, sem ganho. O domínio não muda (continua puro; a RN-43 é regra de apresentação na
borda). Nenhuma migração.

## Alternativas consideradas
- **Proteger também o `Money` negativo:** recusada pela usuária (D4); `-10.00` viraria texto.
- **Dispensar a proteção nas colunas geradas pelo sistema (UUID, datas, enums, hash) por
  argumento de formato:** funcionaria hoje, mas dependeria de um invariante sem teste de regra;
  aplicar a proteção a tudo que não é `Money` é igualmente barato e não depende dele.
- **Derivar as colunas do `model_dump` do JSON:** garantiria o espelhamento, mas perderia o tipo
  da célula (um valor monetário chega ao JSON como texto e seria prefixado se negativo). As linhas
  são montadas campo a campo, com o tipo explícito, a partir do mapeador JSON; o espelhamento é
  garantido por teste.
- **Streaming (`StreamingResponse`):** sem ganho de memória (os dados já estão materializados) e
  com o risco de um `200` truncado se algo falhasse depois do início do envio.
- **Escritor na infraestrutura:** ver "Camada".
- **`discrepancies` unidas por `,`** (como na coluna do banco) ou por `;`: legível, mas colide com
  os separadores usuais de CSV/planilha; `|` não colide.
- **Filtros (por status, data, origem) ou paginação:** os `GET` JSON não têm; criá-los seria
  requisito novo.

## Consequências
- Positivas:
  - A RN-43 tem código e testes, inclusive com propriedade (hypothesis): nenhuma célula de texto
    exportada começa com caractere perigoso, e a ida e volta devolve o valor tirando o prefixo.
  - Um texto malicioso gravado pela API (motivo, autor, origem, `transaction_id`) sai inofensivo.
  - Mesmas colunas, ordem e formatação dos `GET` JSON; o cliente pode cruzar os dois.
- Negativas / custos:
  - O prefixo `'` altera o texto exportado: quem reimportar o CSV precisa tirar o `'` quando o
    caractere seguinte é perigoso. Um texto gravado que já comece com `'` seguido de caractere
    perigoso (`'=x`) é indistinguível de um texto protegido; a RN-43 não pede tratamento.
  - A RN-43 lista só `=`, `+`, `-`, `@`, tabulação e retorno de carro: espaço inicial seguido de
    `=`, quebra de linha `\n` inicial ou variantes Unicode (`＝`, `－`) não são prefixados.
  - Export inteiro em memória: para trilhas muito grandes, o pico de memória cresce com o
    tamanho, como já acontece nas rotas JSON.
  - Separador `,`: planilhas configuradas em pt-BR podem esperar `;` ao abrir com duplo clique.
- O que precisa ser verdade para revisitarmos esta decisão: uma listagem com valores monetários,
  filtros ou paginação; volume que exija streaming com leitura em lotes no banco; uma regra que
  amplie a lista de prefixos perigosos ou peça outro separador.
