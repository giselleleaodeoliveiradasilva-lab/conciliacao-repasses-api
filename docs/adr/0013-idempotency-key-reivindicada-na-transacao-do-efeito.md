# ADR-0013 — `Idempotency-Key` reivindicada na transação do efeito

- **Status:** Aceito
- **Data:** 2026-11-30
- **Regras relacionadas:** RN-21, RN-22, RN-40, RN-41, RN-42

## Contexto
A RN-22 (emendada no incremento 6c) exige que `POST /batches` e `POST /contracts` aceitem
`Idempotency-Key`: mesma chave e mesma requisição devolvem a resposta guardada, sem novo efeito;
outra requisição com a mesma chave recebe `409`. Duas requisições simultâneas com a mesma chave
não podem executar o efeito duas vezes nem receber `409` por concorrência. Em `POST /contracts`
não há chave de negócio que impeça a duplicação (contratos duplicados são aceitos, RN-06), então
só a chave de idempotência protege o reenvio.

## Decisão
1. **Armazenamento.** Tabela `idempotency_keys` (migração `0004`): `route` (método + caminho,
   ex.: `POST /batches`), `idempotency_key`, `request_hash` (SHA-256 hex), `response_status`,
   `response_media_type`, `response_body` (`BYTEA`, bytes exatos) e `created_at`
   (`TIMESTAMPTZ DEFAULT now()`). `UNIQUE (route, idempotency_key)` e `CHECK`s nomeados: chave de
   1 a 128 caracteres de `!` a `~`, formato da rota e do hash, status em `(200, 201, 409)` e
   colunas da resposta todas preenchidas ou todas vazias. O instante vem do banco: nem o domínio
   nem a aplicação consultam relógio.
2. **Identidade da requisição.** `request_fingerprint` (aplicação) faz o SHA-256 de uma linha de
   JSON ASCII (`media_type` normalizado e pares de query decodificados e ordenados, chaves
   ordenadas, sem espaços), um `\n` e os bytes do corpo. Como o JSON com `ensure_ascii` nunca
   contém `\n` literal, a serialização é inequívoca. Os pares vêm de `request.query_params`, isto
   é, como a aplicação os interpreta (`%61` = `a`, `+` = espaço).
3. **Reivindicação na transação do efeito.** O caso de uso `RunIdempotently`, numa única
   `UnitOfWork`:
   1. `claim`: `INSERT ... ON CONFLICT (route, idempotency_key) DO NOTHING RETURNING`, com as
      colunas da resposta vazias;
   2. reivindicada: executa o efeito (`ImportBatch.apply` ou `RegisterContract.apply`, que
      trabalham na transação aberta, sem commit), grava a resposta com `UPDATE` restrito à
      linha pendente (`complete`) e confirma tudo junto;
   3. não reivindicada: lê a linha; hash igual → devolve a resposta guardada; hash diferente →
      `IdempotencyKeyReusedError` (`409`, texto fixo, não guardado).
4. **Concorrência.** A segunda transação com a mesma chave espera, no `INSERT`, a linha não
   confirmada da primeira. Se a primeira confirmar, o `DO NOTHING` pula e a segunda lê a
   resposta (em `READ COMMITTED`, o comando seguinte já a vê); se a primeira for desfeita, o
   `INSERT` da segunda grava e ela assume a chave. A violação de `UNIQUE` nunca aparece.
   Cada transação reivindica uma única chave antes de qualquer outra escrita, então a espera
   não forma ciclo com os bloqueios do lote (RN-20).
5. **409 de negócio (`ConflictingRecordError`).** O efeito roda num *savepoint*
   (`UnitOfWork.savepoint()`, `Session.begin_nested()` no SQLAlchemy; cópia do estado no fake).
   O conflito desfaz só o savepoint (o lote inteiro, RN-21); a reivindicação, feita antes dele,
   sobrevive, recebe a resposta `409` (o mesmo Problem Details de sem chave) e é confirmada.
6. **Borda HTTP.** As rotas validam media type, tamanho, query, formato da chave e corpo antes da
   consulta (ordem `415 → 413 → 422 query → 422 chave → 422 corpo`), então essas respostas nunca
   são guardadas. A resposta nova e a repetida são os mesmos bytes; só o `X-Correlation-ID`
   (do middleware) é novo — o `instance` do 409 guardado continua o da primeira requisição.
   Sem o cabeçalho, as rotas seguem o caminho de antes, sem tocar na tabela.

## Alternativas consideradas
- **Desfazer a transação inteira no 409 de negócio e gravar a chave numa segunda transação** —
  entre as duas, a chave fica livre: outra requisição com a mesma chave executaria o efeito de
  novo e a primeira teria de lidar com a chave já gravada. O savepoint mantém tudo numa
  transação.
- **`pg_advisory_xact_lock` sobre um hash da chave e `INSERT` da linha completa no fim** — a
  garantia passaria a depender de bloqueio consultivo (com colisões entre chaves distintas) em
  vez da restrição de unicidade pedida; e o fake não teria equivalente.
- **Reivindicar a chave em transação própria, antes do efeito** — uma falha entre as duas
  transações deixaria uma chave "presa" sem resposta, exigindo expiração ou estado "em
  andamento" e `409` por concorrência, que a RN-22 proíbe.
- **Guardar o resultado de negócio e renderizar de novo na repetição** — o `409` repetido
  mudaria de `instance`, e o corpo não seria o mesmo; guardar os bytes cumpre a RN-22
  literalmente e serve qualquer rota futura.
- **`Idempotency-Key` com espaço (0x20)** — o HTTP remove espaços nas bordas do valor do
  cabeçalho; uma chave com espaço nas bordas seria indistinguível da aparada. Recusado.
- **Instante pela porta `Clock` na aplicação** — não há regra que use o instante; o
  `DEFAULT now()` evita injetar relógio só para auditoria técnica.

## Consequências
- Positivas: uma única transação dá atomicidade entre efeito e resposta guardada; concorrência
  resolvida pelo banco, testada com duas transações reais; o 409 de negócio é guardado sem
  deixar efeito.
- Negativas: a tabela cresce sem limite (sem expiração no MVP); corpo JSON com outra ordem de
  chaves ou outros espaços é outra requisição (`409`); um `UPDATE` por requisição com chave; a
  porta `UnitOfWork` ganha `savepoint()` e `idempotency_keys`, que todo fake ou decorador da
  porta precisa implementar.
- Negativa: a segunda requisição com a mesma chave espera no `INSERT` enquanto a primeira
  durar, sem `lock_timeout` (num lote de 10 MiB, alguns segundos), ocupando uma conexão do pool
  e uma thread; é o comportamento escolhido (esperar e repetir, sem `409` por concorrência).

## Nota (incremento 7c2, acréscimo — a decisão acima não muda)
O [ADR-0018](0018-rotas-http-das-acoes-manuais.md) estendeu a `Idempotency-Key` às três ações
manuais, rotas com parâmetro no caminho (`/reconciliation-results/{result_id}/...`). O escopo
passou a ser o método e o **caminho concreto**: o modelo da rota com cada parâmetro no valor
validado, em forma canônica (UUID em minúsculas com hífens), e não mais só o modelo; sem isso, a
mesma chave em dois resultados cairia na mesma entrada. Para `/batches` e `/contracts`, sem
parâmetros, o valor gravado não muda (`POST /batches`, `POST /contracts`). A transação única, o
savepoint e a concorrência descritos acima continuam iguais; nas ações, só o `201` é guardado.
