# ADR-0010 — Serialização canônica do hash de lote

- **Status:** Aceito
- **Data:** 2026-11-28
- **Regras relacionadas:** RN-20, RN-21, RN-34

## Contexto
A RN-20 identifica cada lote por `SHA-256(origem + conteúdo normalizado)` e define a normalização
(UTF-8, quebras de linha `\n`, espaços nas bordas de cada campo removidos, linhas vazias finais
removidas, cabeçalho incluído). Ela não fixa **quais bytes exatos** entram no hash. Essa escolha
tem consequência duradoura: os hashes ficam gravados em `batches` (`UNIQUE (content_hash)`,
[ADR-0005](0005-idempotencia-por-hash-de-lote.md)), e lotes nunca são excluídos (RN-34). Mudar
os bytes depois mudaria o hash de todo lote já importado: a reimportação de um arquivo antigo
deixaria de ser reconhecida e criaria um lote novo.

Dois riscos precisam ser eliminados por construção:
1. **Colisão por divisão de campos:** o conteúdo chega já separado em campos. Juntar os campos com
   `,` e as linhas com `\n` sem escapar faria `["a,b"]` colidir com `["a", "b"]`, e `["a\nb"]` com
   `["a"], ["b"]`.
2. **Colisão na fronteira origem/conteúdo:** concatenar sem separador inequívoco faria a origem
   `"A"` com o conteúdo `"BC"` colidir com `"AB"` + `"C"`.

## Decisão
1. **Normalização** (`normalize_rows`), conforme as escolhas da usuária registradas na RN-20:
   - **Quebras de linha:** dentro de cada campo, CRLF e CR isolado viram LF.
   - **Espaços nas bordas:** só espaço (U+0020) e TAB (U+0009) são removidos das bordas de cada
     campo (`strip(" \t")`, conjunto explícito). Todo outro caractere é conteúdo, inclusive espaços
     Unicode (NBSP U+00A0, U+2000 a U+200A, U+3000), separadores U+001C a U+001F, NEL U+0085,
     U+2028/U+2029, VT, FF e o LF que sobrar nas bordas depois da conversão das quebras. O resultado
     não depende da tabela de espaços Unicode da versão do Python (`str.isspace()`). Testes de
     varredura de todo o Unicode provam que só espaço e TAB são removidos e que todo o resto é
     preservado (CR vira LF).
   - **Sem normalização Unicode** (NFC/NFD): `é` composto (U+00E9) e `e` + acento combinante
     (U+0065 U+0301) são bytes UTF-8 diferentes e dão hashes diferentes
     (`test_rn20_hash_does_not_apply_unicode_normalization`).
   - **Linha vazia final:** linha sem campos ou com um único campo vazio após a normalização; essas
     linhas são removidas do fim. Uma linha só com separadores (`,,`, três campos vazios) é conteúdo,
     assim como linhas vazias no meio. Uma linha final com NBSP ou LF não é vazia.
   - **Origem não normalizada:** entra no hash exatamente como recebida. Origem com espaços nas
     bordas é rejeitada na borda (requisito do leitor CSV, incremento 5b), não corrigida.
   - **Tipo do lote fora do hash** (decisão 2a, fiel à RN-20, "origem + conteúdo"): veja
     Consequências.
   - **BOM UTF-8** no início do arquivo é descartado na leitura (`utf-8-sig`, requisito do 5b); a
     normalização em si não remove U+FEFF, que, fora do início do arquivo, é conteúdo.
2. **Serialização canônica** (`normalized_content`): todo campo vai entre aspas duplas, com as
   aspas internas duplicadas (estilo RFC 4180, sempre com aspas); campos são unidos por `,` e linhas
   por `\n`. Como todo campo está entre aspas, separador, aspas ou quebra de linha dentro de um campo
   ficam sempre dentro das aspas, e o texto pode ser decodificado de volta exatamente nas mesmas
   linhas. Uma codificação decodificável é injetiva: duas divisões de campos diferentes nunca
   produzem o mesmo texto. O resultado é um CSV válido, legível e recalculável por terceiros.
3. **Fronteira origem/conteúdo** (`batch_content_hash`): o texto com hash é a origem entre aspas
   (mesma regra de escape), `\n` e o conteúdo canônico, codificados em UTF-8. Um campo entre aspas
   é autodelimitado (termina na primeira aspa não seguida de outra), então a fronteira é inequívoca
   para qualquer origem. A origem não é normalizada.
4. **Saída:** hexadecimal minúsculo de 64 caracteres, validado em `Batch`, `ParsedBatch` e por
   `CHECK (content_hash ~ '^[0-9a-f]{64}$')` no banco.
5. Texto que não pode ser codificado em UTF-8 (surrogates isolados) é rejeitado com
   `InvalidBatchError`, em vez de ser descartado em silêncio.

Valores de referência (calculados fora do Python com `sha256sum`) estão nos testes
`tests/unit/domain/test_batch.py` e travam o formato.

## Alternativas consideradas
- **JSON canônico das linhas (`json.dumps`, como na RN-33)** — também injetivo, mas o texto não tem
  linhas separadas por `\n` (a RN-20 fala em quebras de linha `\n`) e as regras de escape variam
  entre bibliotecas (o mesmo `é` pode sair como o escape ASCII `\u00e9` ou como os bytes UTF-8
  `C3 A9`; `/` pode ou não virar `\/`), o que dificulta recalcular fora do Python.
- **Prefixo de tamanho (netstrings) por campo e por origem** — injetivo e simples de provar, mas
  ilegível e sem relação com o formato do arquivo de origem.
- **Aspas só quando necessário (CSV "mínimo")** — injetivo apenas com regras extras (campo vazio,
  campo com aspas); cada regra a mais é uma chance de divergência. Sempre com aspas é mais simples.
- **Byte NUL ou outro caractere como separador origem/conteúdo** — nada impede que a origem contenha
  o caractere escolhido; o campo entre aspas não depende de caractere proibido.
- **Hash dos bytes brutos do arquivo** — contraria a RN-20: o mesmo conteúdo com CRLF ou espaços nas
  bordas daria hash diferente.
- **`str.strip()` sem argumento (todo espaço Unicode do Python)** — descartado pela usuária: removeria
  caracteres que podem ser conteúdo (NBSP, U+2028, separadores U+001C a U+001F, LF nas bordas) e
  tornaria o hash dependente da versão do Python.
- **Normalização Unicode (NFC)** — descartada: alteraria o conteúdo recebido e dependeria da versão
  da tabela Unicode.
- **Incluir o tipo do lote no hash** — descartado (decisão 2a): a RN-20 define o hash como origem +
  conteúdo, e o cabeçalho já diferencia os tipos na prática.

## Consequências
- Positivas: ausência de colisão garantida por construção (e verificada com
  hypothesis e exemplos dirigidos); formato legível e reproduzível; a reimportação continua
  reconhecida enquanto este formato valer.
- Negativas / custos: o formato fica congelado; qualquer mudança exige migração de dados (recalcular
  os hashes guardados) ou convivência de duas versões. O `batch_type` não entra no hash (a RN-20 diz
  "origem + conteúdo"): dois lotes de tipos diferentes com origem e conteúdo idênticos, inclusive o
  cabeçalho, teriam o mesmo hash, e o segundo seria tratado como reimportação (risco aceito pela
  usuária). Como só espaço e TAB são removidos, caracteres invisíveis nas bordas (NBSP, U+200B)
  mudam o hash e o conteúdo; a validação de campos do 5b decide o que fazer com eles.
- Requisitos para o leitor CSV (5b): decodificar com `utf-8-sig`; rejeitar origem com espaços nas
  bordas; montar os registros a partir da saída de `normalize_rows`, para que hash igual implique
  registros iguais.
- O que precisa ser verdade para revisitarmos esta decisão: mudança da RN-20 (por exemplo, incluir o
  tipo no hash ou mudar a normalização) ou necessidade de compatibilidade com hashes calculados por
  outro sistema.
