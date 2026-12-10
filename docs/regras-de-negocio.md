# Regras de Negócio

> **Documento normativo.** Todo código, teste e revisão deste projeto deve respeitar estas regras.
> Cada regra tem um identificador estável (`RN-xx`) que é citado em testes (`test_rnXX_...`),
> em comentários de código quando necessário e nos achados do Agente Revisor.
>
> Alterar uma regra exige: (1) atualizar este documento, (2) registrar ou atualizar um ADR quando
> a mudança for de decisão, (3) ajustar os testes que citam a regra.

Termos em negrito estão definidos no [Glossário](glossario.md).

---

## Visão geral do fluxo

1. Uma **origem** (adquirente, gateway ou parceiro) envia um **lote de liquidações** — o que foi efetivamente pago.
2. O sistema interno possui **lançamentos internos** — o que se esperava receber de cada transação.
3. Cada origem tem um **contrato** que define comissão, tarifa, prazo de liquidação e tolerâncias.
4. A **conciliação** é executada para uma **data de referência** e classifica cada item.
5. Toda mudança de estado gera um **evento de auditoria** encadeado por hash.

---

## A. Dinheiro e cálculo

### RN-01 — Somente `Decimal`, nunca `float`
- Todo valor monetário, taxa ou percentual é `decimal.Decimal`.
- `Decimal` é sempre construído a partir de `str` ou `int` — nunca de `float` (`Decimal("0.10")`, nunca `Decimal(0.1)`).
- Na borda: a API rejeita números JSON com tipo float para campos monetários (Pydantic em modo strict; valores trafegam como string), o CSV é lido como texto e o banco usa `NUMERIC`.
- Valores monetários de entrada com **mais de 2 casas decimais são rejeitados** — nunca arredondados silenciosamente.
  - Contam-se as casas **representadas**, não apenas as significativas: `10.250` é rejeitado mesmo valendo `10,25`.
  - Notação exponencial é aceita se o expoente resultar em no máximo 2 casas (`1.0E+2` → `100,00`; `1E-3` é rejeitado).
  - Escopo: as duas regras acima valem para a construção de `Money` no domínio, a partir de um `Decimal`. Os formatos de texto aceitos na borda (CSV e API) são mais estritos e estão na RN-41, que rejeita notação científica na entrada.
  - `Money` não tem teto de magnitude; o limite de armazenamento é definido na persistência (ver RN-41).

### RN-02 — Value Object `Money`
- Valores monetários são representados por `Money(amount: Decimal, currency: str)`, imutável.
- `currency` segue ISO 4217 (ex.: `BRL`). No MVP valida-se **apenas o formato**: exatamente 3 letras maiúsculas ASCII (`^[A-Z]{3}$`, correspondência integral); não há lista fechada de códigos nem conversão de minúsculas.
- Operações aritméticas (`+`, `−`) e de ordenação (`<`, `≤`, `>`, `≥`) entre moedas diferentes lançam `CurrencyMismatchError`. Não há conversão de moedas no MVP.
- Igualdade (`==`) entre moedas diferentes **retorna `False`** em vez de lançar, preservando o contrato de `__eq__`/`__hash__` do Python (uso em conjuntos, dicionários e entidades). Divergência de moeda é tratada explicitamente pela RN-12.

### RN-03 — Arredondamento bancário em pontos definidos
- Modo de arredondamento: **`ROUND_HALF_EVEN`** (arredondamento bancário: em caso de empate exato, arredonda para o dígito par mais próximo).
  - Exemplos: `0,125 → 0,12`; `0,135 → 0,14`; `0,1251 → 0,13`.
  - Motivo: elimina o viés sistemático para cima do `ROUND_HALF_UP` em grandes volumes de transações (ver [ADR-0002](adr/0002-decimal-e-arredondamento.md)).
- Precisão monetária final: **2 casas decimais**.
- Arredondamento ocorre **somente** nos pontos definidos pela RN-04. Cálculos intermediários mantêm precisão total.
- É proibido arredondar implicitamente (ex.: via `round()` built-in, formatação de string ou conversão de tipo).

### RN-04 — Valor líquido esperado
Para cada lançamento interno, com o contrato vigente na **data da transação**:

```
comissao        = arredondar(valor_bruto × taxa_percentual)      # RN-03
valor_liquido   = valor_bruto − comissao − tarifa_fixa
```

- `taxa_percentual` é uma fração decimal (ex.: `0.0199` = 1,99%), com até 6 casas decimais e `0 ≤ taxa < 1`.
  - Contam-se as casas **representadas**, não apenas as significativas: `0.0199000` (7 casas) é rejeitada mesmo valendo `0,0199`; taxas com mais de 6 casas são rejeitadas, nunca arredondadas.
- `tarifa_fixa ≥ 0`, em `Money` da mesma moeda do contrato.
- Se `valor_liquido ≤ 0`, o cálculo falha com erro de domínio explícito (`NonPositiveNetAmountError`).

### RN-05 — Comparação de valores
- A comparação entre valor líquido recebido e esperado é **exata** por padrão.
- O contrato pode definir `tolerancia_valor` (`Money`, padrão `0,00`). Valores são considerados iguais se `|recebido − esperado| ≤ tolerancia_valor`.
- Compara-se o **valor líquido**. O valor bruto informado pela origem, se houver, é armazenado apenas como informação.

### RN-06 — Contrato vigente
- Cada contrato pertence a uma origem e tem vigência `[valido_de, valido_ate]` (`valido_ate` opcional = vigente indefinidamente).
- Para uma data de transação deve existir **exatamente um** contrato vigente da origem. Nenhum ou mais de um gera erro de domínio (`ContractNotFoundError` / `AmbiguousContractError`); o item não é conciliado automaticamente.
- Na classificação (RN-11 a RN-15), um item cujo contrato não é encontrado ou é ambíguo é classificado como **`PENDENTE`** — nunca conciliado automaticamente — até que o contrato seja corrigido.

---

## B. Correspondência e status

### RN-10 — Chave de correspondência
- Liquidação e lançamento interno se correspondem pela chave **`(origem, id_transacao)`**.
- Não há correspondência aproximada (fuzzy) no MVP.
- Cada liquidação também possui um **`id_liquidacao`** (identificador da linha no extrato da origem), distinto de `id_transacao`. É ele que permite detectar cobrança em duplicidade (RN-14) sem violar a unicidade de registros (RN-21).

### RN-11 — `CONCILIADO`
Um par é `CONCILIADO` quando **todas** as condições valem:
1. Existe exatamente **uma** liquidação e **um** lançamento interno para a chave (relação 1:1);
2. A moeda é igual;
3. O valor líquido recebido é igual ao esperado (RN-04 e RN-05);
4. A data de liquidação está dentro da janela `[data_prevista − tolerancia_dias, data_prevista + tolerancia_dias]` (RN-17).

- Se o valor líquido esperado do par não puder ser calculado por resultar `≤ 0` (`NonPositiveNetAmountError`, RN-04), o par é classificado como **`PENDENTE`** — nunca conciliado automaticamente — e a execução não é interrompida.
  - Se, além disso, a data de liquidação estiver fora da janela, prevalece a precedência da RN-15: o par é **`DIVERGENTE`** com `PRAZO` (a condição de `DIVERGENTE` é satisfeita antes da de `PENDENTE`), exceto RN-13 (data prevista fora da faixa).

### RN-12 — `DIVERGENTE`
Um item é `DIVERGENTE` quando:
- existe par 1:1, mas a moeda difere (`MOEDA`), o valor difere (`VALOR`) e/ou a data está fora da janela (`PRAZO`); **ou**
- é órfão e a janela de espera expirou (RN-13): `ORFAO_INTERNO` (lançamento sem liquidação) ou `ORFAO_EXTERNO` (liquidação sem lançamento).

**Todos** os tipos de divergência encontrados são registrados, não apenas o primeiro, exceto RN-13 (data prevista fora da faixa).

- `MOEDA` é registrada quando a moeda da liquidação ou a do valor bruto do lançamento interno difere da moeda do contrato. Nesse caso o valor **não** é comparado (não se registra `VALOR`), mas o prazo continua sendo verificado (`PRAZO`).

### RN-13 — `PENDENTE`
Um item sem contraparte permanece `PENDENTE` enquanto sua janela de espera não expirou:
- Lançamento interno órfão: `data_referencia ≤ data_prevista + tolerancia_dias`.
- Liquidação órfã: `data_referencia ≤ data_liquidacao + tolerancia_dias`.
  - Como a liquidação órfã não tem data de transação, `tolerancia_dias` vem do contrato vigente da origem na **data de liquidação** (RN-06).

Expirada a janela, o item passa a `DIVERGENTE` (RN-12).

- **Data prevista fora da faixa suportada:** se o cálculo da `data_prevista` de uma chave (RN-17) sair da faixa de datas que o sistema representa (`DateOutOfRangeError`; por exemplo, uma data de transação perto de 9999-12-31 ou um prazo enorme gravados antes dos tetos da RN-41), a chave é classificada como **`PENDENTE` sem nenhuma divergência registrada**, sejam quais forem as demais condições do par (moeda, valor, prazo). O problema fica isolado na chave: a execução não é interrompida e as demais chaves são classificadas normalmente. O grupo `DUPLICADO` (RN-14) não calcula datas e não é afetado. Ver [ADR-0019](adr/0019-datas-fora-da-faixa-e-registros-gravados-ilegiveis.md).

### RN-14 — `DUPLICADO` (política conservadora)
- Se existe **mais de uma liquidação** (diferentes `id_liquidacao`) com a mesma chave `(origem, id_transacao)`, **todo o grupo** — todas essas liquidações e o lançamento interno correspondente, se existir — é marcado `DUPLICADO`, com divergência `DUPLICIDADE`.
- **Nenhum** item do grupo é conciliado automaticamente. A saída de `DUPLICADO` exige resolução manual registrada (RN-30), com motivo e autor.
- Motivo: em auditoria, conciliar automaticamente "a primeira" de duas cobranças mascararia a cobrança indevida.

### RN-15 — Precedência de status
A classificação de cada chave é avaliada na ordem fixa:

```
DUPLICADO  >  DIVERGENTE  >  PENDENTE  >  CONCILIADO
```

O primeiro status cujas condições forem satisfeitas é o resultado.

- Exceção: a chave cuja `data_prevista` não pode ser calculada (RN-13) é `PENDENTE` sem divergências, mesmo que outra condição de `DIVERGENTE` (por exemplo, `MOEDA`) valesse; `DUPLICADO` continua acima de tudo.

### RN-16 — Determinismo
- As mesmas entradas, com o mesmo contrato e a mesma `data_referencia`, produzem **sempre** o mesmo resultado.
- O domínio nunca consulta o relógio do sistema (`datetime.now()`, `date.today()`); o tempo é injetado por uma porta `Clock` ou recebido como parâmetro.
- A ordem dos resultados é estável (ordenada pela chave).

### RN-17 — Prazos em dias corridos, com calendário abstraído
- `data_prevista = data_transacao + prazo_liquidacao_dias` (D+N), definido no contrato. Se a soma sair da faixa de datas suportada, a chave é `PENDENTE` sem divergências (RN-13).
- No MVP, prazos e tolerâncias são contados em **dias corridos**.
- Todo cálculo de data passa por uma porta `SettlementCalendar` (ex.: `add_days`, `days_between`). A implementação do MVP é `CalendarDaysCalendar`. Uma futura `BusinessDaysCalendar` (dias úteis com feriados) poderá ser adicionada sem alterar o motor de conciliação.

---

## C. Idempotência

### RN-20 — Lote idempotente
- Cada lote importado é identificado por `SHA-256(origem + conteúdo normalizado)`.
  - Normalização: codificação UTF-8, quebras de linha `\n`, remoção de espaços nas bordas de cada campo e de linhas vazias finais.
    - "Espaços" são apenas o espaço (U+0020) e o TAB (U+0009); outros caracteres, inclusive espaços Unicode, fazem parte do conteúdo. Não há normalização Unicode.
    - Quebras de linha `\r\n` e `\r` isolado viram `\n`. O BOM UTF-8 no início do arquivo é descartado na leitura.
    - Linha vazia final é a linha sem campos ou com um único campo vazio após a normalização; uma linha só com separadores (ex.: `,,`) é conteúdo.
    - A origem não é normalizada; origem com espaços nas bordas é rejeitada na borda. O tipo do lote não entra no hash.
- Reimportar um lote com o mesmo hash **não cria nenhum registro** e retorna a referência ao lote já existente.
- O conteúdo normalizado inclui a linha de cabeçalho.
- Um lote é de um único tipo (liquidações ou lançamentos internos) e de uma única origem; registros de outro tipo ou de outra origem tornam o lote inválido (`InvalidBatchError`).
- Lote sem nenhum registro (apenas cabeçalho) é rejeitado (`InvalidBatchError`).
- Os registros de um lote novo são gravados em ordem determinística de chave, evitando deadlock entre lotes concorrentes com chaves sobrepostas.

### RN-21 — Unicidade de registros
- Liquidação: única por `(origem, id_liquidacao)`. Lançamento interno: único por `(origem, id_transacao)`.
- A unicidade é garantida por constraint no banco, além da validação na aplicação.
  - O motor de conciliação (domínio puro) não verifica a unicidade global por `(origem, id_liquidacao)`, que é responsabilidade da aplicação, da idempotência (RN-20) e da constraint. Defensivamente, ele rejeita `id_liquidacao` repetido dentro da mesma chave `(origem, id_transacao)` (`DuplicateSettlementError`) e lançamento interno repetido por chave (`DuplicateLedgerEntryError`).
- Registro já existente **com conteúdo idêntico** → ignorado (no-op idempotente).
- Registro já existente **com conteúdo diferente** → `ConflictingRecordError`; nada é sobrescrito. Se o erro ocorrer em um lote, o lote inteiro é rejeitado (atômico).

### RN-22 — `Idempotency-Key` na API
- Endpoints que alteram estado aceitam o cabeçalho `Idempotency-Key`: `POST /batches`, `POST /contracts` e as ações manuais sobre um resultado (RN-30): `POST /reconciliation-results/{result_id}/adjustments`, `POST /reconciliation-results/{result_id}/resolutions` e `POST /reconciliation-results/{result_id}/reversals`.
- O cabeçalho é **opcional**: sem ele, a rota se comporta como sem idempotência de requisição (em lotes, a RN-20 continua valendo).
- Formato da chave: de 1 a 128 caracteres ASCII imprimíveis, de `0x21` (`!`) a `0x7E` (`~`). O espaço (`0x20`) **não** é aceito. Chave fora do formato, ou o cabeçalho enviado mais de uma vez, → `422`, sem ecoar o valor.
- Escopo: a chave vale **por rota** (método + caminho). A mesma chave em outra rota é outra entrada.
  - "Caminho" é o caminho **concreto** da requisição, com cada parâmetro de caminho no valor validado e em forma canônica (identificador UUID em minúsculas com hífens), sem prefixo de proxy e sem query: `POST /reconciliation-results/<uuid>/adjustments`. A mesma chave com outro `result_id` é outra entrada e executa a ação; o mesmo id escrito de outra forma (maiúsculas, sem hífens, percent-encoding) é a mesma entrada.
- "Mesmo corpo" = mesma requisição, identificada pelo `SHA-256` de uma serialização canônica que inclui:
  - os bytes exatos do corpo (um JSON com outra ordem de chaves ou outros espaços é outra requisição);
  - os parâmetros de query, como pares decodificados e ordenados (`?source=a` e `?source=%61` são a mesma requisição);
  - o media type do `Content-Type`, em minúsculas e sem parâmetros (`text/csv; charset=utf-8` e `TEXT/CSV` são o mesmo).
- Mesma chave + mesma requisição → a mesma resposta guardada (mesmo status e mesmo corpo), sem novo efeito. O `X-Correlation-ID` é o da nova requisição.
- Mesma chave + requisição diferente → `409 Conflict` (RFC 9457, texto fixo, sem ecoar nada). Esse `409` não é guardado.
- Só são guardadas as respostas com efeito ou resultado de negócio: `201`, `200` (por exemplo, a reimportação de um lote, RN-20) e o `409` de `ConflictingRecordError` (RN-21). `413`, `415`, `422` e erros inesperados (`500`) nunca são guardados.
  - A validação de media type, tamanho, query, formato da chave e corpo ocorre **antes** da consulta da chave; o cliente pode corrigir a requisição e reenviá-la com a mesma chave.
  - No `409` de `ConflictingRecordError`, o efeito é desfeito por inteiro (RN-21), mas a resposta fica guardada para a chave.
- Concorrência: a chave é reivindicada na mesma transação do efeito e garantida por restrição de unicidade `(rota, chave)` no banco. Uma segunda requisição simultânea com a mesma chave **espera** a primeira terminar:
  - se a primeira confirmar, a segunda repete a resposta dela (ou recebe o `409` acima, se a requisição for diferente);
  - se a primeira for desfeita, a segunda assume a chave e executa o efeito.
  - Não há `409` por concorrência.
- Validade: no MVP, as chaves não expiram e não são excluídas.

### RN-23 — Reprocessamento da conciliação
- Executar a conciliação novamente para a mesma `data_referencia` sem novos dados não altera resultados finalizados nem gera eventos de auditoria de transição.
- Itens ainda `PENDENTE` podem transitar normalmente quando houver novos dados ou a janela expirar.
- Um `PENDENTE` aberto por estorno (RN-30) é reclassificado pela execução seguinte com os dados atuais, como qualquer `PENDENTE`; sem dados novos, volta ao mesmo status, com novo resultado e evento `TRANSICAO_AUTOMATICA` (o primeiro item não se aplica: o estorno abriu um novo ciclo).

---

## D. Imutabilidade e auditoria

### RN-30 — Imutabilidade de resultados finalizados
- São **finalizados** os resultados `CONCILIADO`, `DIVERGENTE` e `DUPLICADO`.
- Um resultado finalizado nunca é alterado nem removido. Correções ocorrem exclusivamente por um **evento de ajuste, resolução ou estorno**, que:
  - referencia o resultado original;
  - exige `motivo` (texto não vazio) e `autor`;
  - cria um novo resultado; o original permanece preservado e consultável.
- Transições permitidas:

```
PENDENTE   ──► CONCILIADO | DIVERGENTE | DUPLICADO        (automática, pelo motor)
DIVERGENTE ──► CONCILIADO                                  (ajuste manual registrado)
DUPLICADO  ──► CONCILIADO | DIVERGENTE                     (resolução manual registrada)
CONCILIADO ──► novo ciclo, a partir de PENDENTE            (estorno manual registrado)
```

Qualquer outra transição lança `InvalidTransitionError`.

### RN-31 — Evento de auditoria para toda transição
Toda transição de estado gera um `EventoAuditoria` contendo: identificador, tipo do evento, entidade afetada, estado anterior, estado novo, motivo (obrigatório em ações manuais), autor (`sistema` para o motor), instante em UTC e `correlation_id`.

### RN-32 — Trilha append-only
- O repositório de auditoria e o de resultados de conciliação expõem apenas inserção e leitura.
- No banco, um trigger impede `UPDATE`, `DELETE` e `TRUNCATE` na tabela de eventos (`audit_events`) e na de resultados de conciliação (`reconciliation_results`).

### RN-33 — Hash encadeado (evidência de adulteração)
- Cada evento armazena `hash_anterior` e `hash` = `SHA-256(hash_anterior + JSON canônico do evento)`.
  - JSON canônico: chaves ordenadas, sem espaços, UTF-8, `Decimal` serializado como string, datas em ISO 8601 UTC.
    - O instante do evento é escrito em ISO 8601 UTC com microssegundos e sufixo `Z` (ex.: `2026-11-30T12:34:56.123456Z`).
    - Valores ausentes aparecem como `null` explícito.
    - O JSON contém todos os campos do evento, exceto o próprio `hash`.
    - Caracteres não ASCII aparecem como estão, sem escape `\uXXXX`; aspas, barra invertida e caracteres de controle (U+0000 a U+001F) são escapados como no `json.dumps` do Python.
- O primeiro evento usa `hash_anterior` = 64 caracteres `0`.
- A cadeia é única e a inserção é serializada (bloqueio no banco) para garantir a ordem.
- Existe um caso de uso de **verificação da cadeia** que recalcula os hashes e aponta o primeiro evento inconsistente.
- O encadeamento não pode bloquear nem atrasar a lógica do motor de conciliação: o motor é puro; o hash é calculado na camada de aplicação, na mesma transação da persistência.

### RN-34 — Sem exclusão física
Nenhum registro financeiro (lote, liquidação, lançamento, resultado, evento) é excluído fisicamente.

---

## E. Validação e erros

### RN-40 — Datas e horas
- Instantes (`datetime`) são sempre timezone-aware e armazenados em UTC. `datetime` sem fuso (naive) é rejeitado.
- Datas de negócio (data da transação, data de liquidação, data de referência) são `date`.

### RN-41 — Validação de entrada
- No MVP, valores brutos e líquidos de entrada devem ser `> 0` (chargebacks e valores negativos estão fora do escopo). Essa validação é da borda (API/importação), não das entidades de domínio nem de `Money`, que aceita zero e negativos (necessários para diferenças da RN-05).
- Limite de armazenamento: valores monetários são persistidos como `NUMERIC(18,2)` e taxas como `NUMERIC(9,6)` ([ADR-0002](adr/0002-decimal-e-arredondamento.md)), ou seja, até 16 dígitos inteiros; valores acima disso são rejeitados na borda/persistência com erro explícito, nunca truncados. Prazos em dias do contrato (`settlement_days`, `date_tolerance_days`) aceitam de **0 a 3.650 dias** (inclusive); fora disso, a API responde `422` na borda, antes do banco, sem ecoar o valor. São persistidos em `INTEGER`.
- Datas de negócio de entrada ficam entre **1900-01-01 e 2999-12-31** (inclusive): `transaction_date` e `settlement_date` do CSV, `valid_from` e `valid_until` do contrato e `reference_date` da conciliação. Fora da faixa, `422` na API e item de `BatchValidationError` no CSV, com mensagem fixa que não ecoa o valor. Registros já gravados fora dessas faixas não são alterados (RN-34) e continuam sendo conciliados; se a `data_prevista` de uma chave não puder ser calculada, vale a RN-13.
- Campos desconhecidos são rejeitados (`extra="forbid"`).
- Campos obrigatórios ausentes ou vazios geram erro com indicação do campo e, no CSV, da linha.
- Arquivos de importação têm tamanho máximo configurável pela variável de ambiente `CONCILIACAO_MAX_UPLOAD_BYTES` (inteiro em bytes, só dígitos, de 1 a 104.857.600; padrão 10 MiB = 10.485.760, máximo 100 MiB, inclusivo); arquivos maiores são rejeitados antes do processamento. Ver [ADR-0021](adr/0021-configuracao-health-checks-e-docker.md).
- Importação CSV (MVP): UTF-8 (BOM descartado), cabeçalho obrigatório, separador `,`, aspas no padrão RFC 4180, datas `AAAA-MM-DD`; a origem é parâmetro da importação. As colunas podem vir em qualquer ordem, mas o conjunto deve ser exatamente o do tipo de lote (colunas desconhecidas ou repetidas são rejeitadas); `gross_amount` da liquidação é opcional (coluna ausente ou vazia). Tamanho máximo padrão: 10 MiB.
- Valores monetários de entrada aceitam apenas dígitos com ponto decimal opcional e até 2 casas (zeros à esquerda são aceitos); sinal, notação científica, separador de milhar, vírgula decimal e espaços internos são rejeitados.
- Taxas percentuais de entrada (`fee_rate`) aceitam apenas dígitos com ponto decimal opcional e até 6 casas, com `0 ≤ taxa < 1` (RN-04; zeros à esquerda são aceitos, como em `00.5`); sinal, notação científica, separador de milhar, vírgula decimal e espaços internos são rejeitados. Tarifa fixa e tolerância de valor seguem o formato monetário e aceitam zero (RN-04, RN-05).
- Na API, valores monetários e a taxa trafegam como string JSON nesses formatos; número JSON (inteiro ou com casas, como `0.0199` sem aspas) é rejeitado com `422`.
- Corpo JSON das requisições de escrita da API: tamanho máximo de 64 KiB (65.536 bytes), verificado durante a leitura, sem confiar no `Content-Length` declarado; corpo maior é rejeitado com `413` antes de qualquer validação do JSON. Chave repetida em qualquer nível do objeto JSON é rejeitada com `422`, que nomeia só a chave (nunca o valor), mesmo quando os valores são iguais.
- Os erros de um arquivo são reportados juntos (`BatchValidationError`, com linha, campo e mensagem), até o teto de 1.000 erros: ao atingi-lo, a leitura para e um item final indica que há erros não listados. Nada é gravado. A linha é a linha física do arquivo onde o registro começa (cabeçalho = linha 1). Campo obrigatório inválido (inclusive só com espaços Unicode, como NBSP) rejeita o lote.
- Na importação CSV, arquivo sem registros (apenas cabeçalho) é reportado como item de `BatchValidationError`.
- O caractere NUL (U+0000) é rejeitado em qualquer campo e na origem, como item de `BatchValidationError`.
- A origem também rejeita code points surrogate (U+D800 a U+DFFF), que não podem ser gravados nem devolvidos em UTF-8 e só chegam por escape JSON (o CSV é UTF-8 estrito); na API, `422`, sem eco do valor.
- Um registro (cabeçalho ou linha de dados) tem no máximo 32 campos; acima disso, um item de `BatchValidationError` é reportado e o restante do registro é ignorado.
- Os identificadores `source` (origem), `transaction_id` e `settlement_id` têm no máximo 128 caracteres. O limite é validado na borda (leitor CSV, como item de `BatchValidationError`; parâmetros da API, com `422`) e também no banco, como defesa.

### RN-42 — Erros tipados
- O domínio lança exceções próprias, derivadas de uma base `DomainError`.
- A API converte erros para o formato **RFC 9457 (Problem Details)**, sem expor stack trace nem detalhes internos.
- É proibido `except Exception` genérico que engula o erro; capturas amplas só são permitidas na borda da API para logar e responder `500`.

### RN-43 — Exportação segura de CSV
- Células **de texto** exportadas que comecem com `=`, `+`, `-`, `@`, tabulação ou retorno de carro são prefixadas com `'` (proteção contra CSV injection).
- Valores numéricos de `Money`/`Decimal` são exportados **sem prefixo**, com 2 casas: `-10.00` sai como `-10.00`.
- Toda célula vai entre aspas (QUOTE_ALL, aspas internas duplicadas, RFC 4180) e cada registro termina com CRLF. Ver [ADR-0020](adr/0020-exportacao-csv-segura.md).

---

## Fora do escopo do MVP

Correspondência aproximada (fuzzy), conversão de moedas, chargebacks e valores negativos, calendário de dias úteis (apenas a abstração existe — RN-17), frontend com regra ou estado próprios (a tela estática de demonstração em `/ui`, cliente das rotas existentes e sem regra de negócio, é permitida; [ADR-0023](adr/0023-interface-web-estatica-servida-pela-api.md)) e autenticação complexa.
