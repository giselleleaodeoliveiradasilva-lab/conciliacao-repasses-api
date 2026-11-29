# ADR-0011 — Tokenizador RFC 4180 próprio para lotes CSV

- **Status:** Aceito
- **Data:** 2026-11-28
- **Regras relacionadas:** RN-20, RN-21, RN-34, RN-41

## Contexto
O leitor CSV (`parse_batch_csv`, incremento 5b) divide o arquivo em registros e campos. Essa
divisão alimenta o hash do lote: `batch_content_hash(origem, linhas)` normaliza e serializa
exatamente os campos que o tokenizador produziu ([ADR-0010](0010-serializacao-canonica-do-hash-de-lote.md)).
Os hashes ficam gravados em `batches` com `UNIQUE (content_hash)` ([ADR-0005](0005-idempotencia-por-hash-de-lote.md)),
e lotes nunca são excluídos (RN-34). Portanto, **qualquer mudança no tokenizador que divida os
mesmos bytes de outra forma muda o hash** desses bytes: a reimportação de um arquivo já importado
deixaria de ser reconhecida (RN-20) e criaria um lote novo.

A RN-41 exige ainda:
- aspas no padrão RFC 4180, com aspas malformadas rejeitadas e indicadas com a linha;
- a **linha física onde o registro começa** (cabeçalho = linha 1), sem que campos entre aspas com
  quebra de linha desloquem a numeração dos registros seguintes;
- registros terminados por CRLF, CR ou LF (RN-20).

Fatos verificados no Python 3.13:
- `csv.reader(..., strict=True)` aceita `ab"c,d` e devolve `['ab"c', 'd']`; a gramática da RFC 4180
  proíbe aspas em campo sem aspas (`TEXTDATA` exclui `DQUOTE`).
- `csv.reader.line_num` informa quantas linhas já foram lidas da fonte, ou seja, a linha onde o
  registro **termina**, e não onde começa. A linha de início teria de ser deduzida do estado anterior.

## Decisão
Usar um **tokenizador RFC 4180 próprio** (`_iter_records` em `infrastructure/csv/batch_reader.py`),
baseado em expressões regulares, **congelado junto com o ADR-0010**:
- separador `,`; campo entre aspas com aspas internas duplicadas (`""`); a aspa de fechamento não
  pode ser seguida por outra aspa (então `"ab""` no fim do arquivo é campo não fechado);
- registros terminados por CRLF, CR ou LF, cada um contando uma linha física, também dentro de
  campos entre aspas;
- linha vazia é registro **sem campos** (como no `csv.reader`), distinto de `""` (um campo vazio);
  o tokenizador é preguiçoso (gerador) e entrega uma sequência de linhas vazias como um único
  evento com a contagem, o que não muda a divisão em campos, só evita materializar milhões de
  registros vazios;
- são erros, com a linha de início do registro: aspas dentro de campo sem aspas, caractere
  (inclusive espaço ou TAB) depois da aspa de fechamento e campo entre aspas não fechado. Depois de
  um erro, o registro é lido até o fim, para que os seguintes mantenham fronteiras e linhas.

Para todo arquivo **válido**, a divisão em campos deve ser idêntica à do `csv.reader` com
`newline=""`. Isso é verificado por comparação diferencial nos testes de propriedade
`test_rn20_reading_a_written_ledger_csv_gives_back_the_same_records_and_hash` e
`test_rn20_reading_a_written_settlement_csv_gives_back_the_same_records_and_hash`
(`tests/unit/infrastructure/csv/test_batch_reader.py`): os arquivos são escritos pelo `csv.writer`
a partir de registros válidos gerados pelo hypothesis (com vírgula, aspas, LF e outros caracteres
Unicode nos campos e colunas em ordem aleatória), e o hash lido deve ser igual a
`batch_content_hash(origem, normalize_rows(csv.reader(...)))`.

## Alternativas consideradas
- **`csv.reader` com `strict=True`** — aceita aspas soltas em campo sem aspas (`ab"c`), contrariando
  a RFC 4180 exigida pela RN-41, e não informa a linha física de início do registro (`line_num` é a
  linha de fim).
- **Pré-validação + `csv.reader`** — duas leituras com gramáticas que precisam concordar caractere a
  caractere; a pré-validação acabaria sendo um tokenizador completo (para saber o que está dentro ou
  fora de aspas) e a numeração de linha continuaria dependendo de deduções sobre o `csv`. Duas fontes
  de verdade para algo que alimenta um hash congelado.
- **Tokenizador próprio (escolhido)** — uma única gramática, explícita e testável, com controle da
  linha de início e dos erros de aspas; custo: código a manter e risco de divergir do `csv` em
  arquivos válidos, mitigado pela comparação diferencial.

### Nota de implementação (sem mudança na divisão em campos)
O campo entre aspas é reconhecido por `"((?>[^"]*+(?:""[^"]*+)*+))"`: grupo atômico com
quantificadores possessivos. Como o conteúdo consome todo par `""`, a aspa de fechamento nunca é
seguida por outra aspa, e o lookahead `(?!")` da versão anterior ficou redundante (o teste exaustivo citado
abaixo comprova que removê-lo é equivalente) e foi retirado. A versão anterior, `"([^"]*(?:""[^"]*)*)"(?!")`, guardava um ponto de
retrocesso a cada `""` (pico de cerca de 1,15 GB para um campo válido com 5 milhões de `""`). Como o
conteúdo é sempre a sequência mais longa de não-aspas e pares `""`, retroceder nunca produz outra
divisão: **a divisão em campos e, portanto, os hashes não mudaram, só o desempenho** (o mesmo campo
agora leva cerca de 0,2 s e 24 MiB no parse completo). Evidência: o teste
`test_rn20_quoted_field_regex_splits_exactly_like_the_backtracking_reference` compara as duas
expressões (casamento, `span` e conteúdo) em todas as 21.845 cadeias de até 7 caracteres sobre
`a`, `,`, `"` e LF, além dos testes de ida e volta com o `csv.reader` citados acima.

### Nota: limite de 32 campos por registro (RN-41, incremento 6a; sem mudança na divisão de arquivos aceitos)
A RN-41 passou a limitar um registro (cabeçalho ou linha de dados) a 32 campos (`MAX_FIELDS`).
O tokenizador conta os campos enquanto lê: ao encontrar o 33º, marca o problema
`record has more than 32 fields` (a menos que o registro já tenha um problema de aspas, que
continua sendo o primeiro a valer), guarda só os 32 primeiros campos e pula o resto do registro
num único passo de expressão regular possessiva, `_REST_OF_RECORD`, sem materializar os campos
excedentes. Esse salto usa **a mesma gramática** do tokenizador depois de um problema de aspas
(campo entre aspas, opcionalmente seguido de caracteres até o próximo separador ou quebra de
linha; ou campo sem aspas lido até o próximo separador ou quebra de linha; `,"` sem fechamento
engole o resto do arquivo). Por isso, as fronteiras e as linhas físicas dos registros seguintes não
mudam. Evidência: o teste de propriedade
`test_rn20_rn41_field_limit_keeps_record_boundaries_and_lines` compara, em textos aleatórios
sobre `a`, `,`, `"`, CR, LF e CRLF, o tokenizador com limite 3 e sem limite: mesmos eventos e
linhas; um registro acima do limite fica com os 3 primeiros campos e com problema; todos os demais
são idênticos. O teste tem exemplos fixos (`@example`) de campo entre aspas seguido de caracteres no
trecho excedente (`"x"y`, `""a`, `"b\nc"d`), inclusive com quebra de linha dentro das aspas,
porque a geração aleatória não exercitava esse caso: sem o `[^,\r\n]*+` depois da aspa de
fechamento em
`_REST_OF_RECORD`, o salto pararia no `y` e criaria um registro fantasma. O teste determinístico
`test_rn41_quoted_field_followed_by_characters_after_the_limit_stays_in_the_record` cobre o mesmo
caso na leitura completa (linha 3 com 33 campos e `,"x"y,z`; linha 4 com erro: os itens são da
linha 3 e da linha 4, sem item a mais).

**Os hashes não mudam:** um arquivo aceito tem no máximo 6 colunas (o cabeçalho precisa ter
exatamente o conjunto do tipo, e cada linha de dados, o mesmo número de campos do cabeçalho). Logo,
todo registro de um arquivo aceito tem até 6 campos, nunca chega ao ramo do limite e é dividido
exatamente como antes. Só registros com mais de 32 campos passam pelo salto, e eles já seriam
rejeitados antes (cabeçalho com colunas a mais ou linha com número de campos diferente do
cabeçalho); agora são rejeitados com um único item. Os testes de ida e volta com o
`csv.reader` continuam valendo sem alteração.

Desempenho medido (cabeçalho + uma linha com 10.485.705 `,`, dentro dos 10 MiB): **0,23 s e pico de
10 MiB** (tracemalloc; o pico é o próprio texto decodificado), contra 7,6 s e 271 MiB antes. Variantes
no trecho excedente, todas por volta de 0,1 a 0,3 s e 10 MiB: 3,5 milhões de `,""`, 3,5 milhões de
`,a"` (aspas malformadas) e 2,6 milhões de campos entre aspas com quebra de linha, este com a
numeração da linha seguinte correta.

## Consequências
- Positivas: rejeição estrita de aspas malformadas (RN-41); linha física de início exata; o
  comportamento não depende de mudanças futuras do módulo `csv` da biblioteca padrão, que poderiam
  alterar a divisão e, com ela, os hashes guardados.
- Negativas / custos: o tokenizador fica congelado como o ADR-0010; mudar a divisão de bytes
  aceitos exige migração dos hashes ou convivência de versões. Desempenho em Python puro com
  expressões regulares (medido: cerca de 4,6 a 6,6 s para 9,4 MB e 290 mil linhas, incluindo validação e
  construção das entidades).
- O que precisa ser verdade para revisitarmos esta decisão: mudança do layout da RN-41 (outro
  separador, aspas opcionais) ou da normalização da RN-20; ou uma divergência encontrada entre o
  tokenizador e o `csv.reader` em arquivo válido, que precisaria ser tratada como defeito antes de
  qualquer lote afetado ser importado.
