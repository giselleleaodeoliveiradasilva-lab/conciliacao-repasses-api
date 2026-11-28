# ADR-0009 — Repositórios idempotentes com `ON CONFLICT DO NOTHING` e Unit of Work

- **Status:** Aceito
- **Data:** 2026-11-28
- **Regras relacionadas:** RN-16, RN-21, RN-34, RN-41, RN-42

## Contexto
A RN-21 exige unicidade de lançamentos por `(origem, id_transacao)` e de liquidações por
`(origem, id_liquidacao)`: registro idêntico é ignorado (no-op), registro com conteúdo diferente
gera `ConflictingRecordError`, nada é sobrescrito e um lote com erro é rejeitado inteiro. A
constraint `UNIQUE` já existe no banco (migração `0001`, [ADR-0008](0008-decisoes-de-persistencia-do-esquema-financeiro.md)).

O caso difícil é a corrida: duas transações gravando a mesma chave ao mesmo tempo. Uma checagem
"lê e depois insere" não as serializa, e a segunda acabaria com `IntegrityError` do banco em vez
do no-op ou do `ConflictingRecordError` da regra. Ao mesmo tempo, outras violações (`CHECK` da
RN-41, estouro de `NUMERIC`) não podem ser confundidas com conflito. Decisões da usuária: "conteúdo
idêntico" é a igualdade completa da entidade de domínio (incluindo o `gross_amount` opcional);
contratos não têm regra de identidade; a leitura é só `list_all`, sem filtros.

Os demais pontos deste ADR são **decisões técnicas do incremento 4b**, confirmadas pela
usuária na aprovação do incremento; os itens 3 (ordem pela PK), 4 (`flush` imediato em contratos) e 6 (guarda de uso fora do bloco e
`close_resets_only=False`) estão marcados como tal.

## Decisão
1. **Portas na aplicação** (`application/ports.py`, `typing.Protocol`): `LedgerEntryRepository`,
   `SettlementRepository` e `ContractRepository` com `add` e `list_all`, e `UnitOfWork` como
   gerenciador de contexto com `commit()` explícito. Sair do `with` sem commit, ou por exceção,
   desfaz o que não foi confirmado, e a exceção se propaga. A atomicidade do lote (RN-21) vem daí.
2. **Gravação com `INSERT ... ON CONFLICT (chave de negócio) DO NOTHING RETURNING`.** Se nenhuma
   linha voltar, o registro existente é lido pela chave, reconstruído pelo mapeador e comparado com a
   entidade: igual → no-op; diferente → `ConflictingRecordError` (derivado de `DomainError`, RN-42).
   Os valores do `INSERT` vêm do modelo produzido por `mappers.py` a partir da entidade de domínio
   (requisito do ADR-0008, item 8).
   - Na corrida, o PostgreSQL faz o `INSERT` da segunda transação esperar a primeira: se ela
     confirmar, o `DO NOTHING` pula e a leitura seguinte vê a linha; se desfizer, a segunda insere.
     A violação de `UNIQUE` nunca aparece e a transação não é abortada.
   - O alvo do conflito é restrito às colunas da chave de negócio; `CHECK` e estouro numérico
     continuam lançando o erro do banco, sem disfarce.
   - A engine fixa `READ COMMITTED` (padrão do PostgreSQL), premissa da leitura após o `DO NOTHING`.
3. **Leitura em ordem da PK substituta** (ordem de inserção; decisão técnica do incremento): determinística e sem depender de
   collation (ADR-0008, item 1). O motor reordena pela chave (RN-16).
4. **Contratos:** `add` sempre insere (decisão da usuária), com `flush` imediato
   (decisão técnica do incremento, para que erros do banco apareçam no próprio `add`); sem no-op nem conflito.
5. **Fakes em memória com a mesma semântica** e uma única bateria de contrato
   (`tests/contracts/unit_of_work_contract.py`) executada contra os fakes e contra o PostgreSQL. A paridade cobre RN-21, rollback,
   guarda fora do bloco e ordem de leitura; não cobre `CHECK`/`NUMERIC` (validação de borda, RN-41).
6. **Uso fora do bloco** (decisão técnica do incremento)**:** usar a UoW ou uma referência a repositório depois do `with`, ou aninhar
   `with` na mesma UoW, lança `RuntimeError`. A fábrica usa `close_resets_only=False`, para que uma
   sessão fechada não reabra transação e fique *idle in transaction* segurando o lock de uma chave.
7. **Limitação conhecida, sem tratamento neste incremento:** a garantia da corrida vale para a
   **mesma chave**. Dois lotes concorrentes com chaves sobrepostas em ordem inversa (A grava K1→K2,
   B grava K2→K1) entram em deadlock, e o PostgreSQL aborta um deles com `OperationalError`
   (`DeadlockDetected`), que vaza sem tradução. **Pendência do item 5 do roadmap do README (importação CSV idempotente, caso de uso `ImportBatch`)**, a decidir
   pela usuária: gravar o lote em ordem de chave (elimina o ciclo de espera) ou fazer retry traduzindo
   o deadlock.

## Alternativas consideradas
- **Savepoint + `INSERT` + captura de `IntegrityError`** — funciona, mas usa exceção para o caminho
  esperado, exige um savepoint por registro e inspecionar o nome da constraint violada para não
  mascarar `CHECK`; deixa erros no log do servidor a cada reimportação idêntica.
- **Ler antes e inserir só se não existir** — sujeito à corrida: as duas transações não veem a linha
  uma da outra e a segunda falha com `IntegrityError`.
- **`ON CONFLICT DO UPDATE`** — sobrescreveria o registro, proibido pela RN-21.
- **`ON CONFLICT DO NOTHING` sem alvo** — hoje equivalente (a única outra unicidade é a PK
  substituta), mas engoliria em silêncio uma futura constraint `UNIQUE` que não fosse a da RN-21.
- **`SERIALIZABLE`/`REPEATABLE READ`** — a corrida viraria erro de serialização, exigindo retry na
  aplicação; nada na RN-21 pede esse nível.
- **Ordenar `list_all` pela chave no banco** — dependeria da collation (descartado no ADR-0008).

## Consequências
- Positivas: RN-21 garantida na corrida pela mesma chave, sem savepoints nem exceções no caminho
  idempotente; erros de integridade que não são conflito continuam visíveis; os casos de uso podem
  ser testados com fakes cuja semântica é verificada pela mesma bateria do PostgreSQL.
- Negativas / custos: deadlock possível entre lotes com chaves sobrepostas em ordem inversa (item 7),
  ainda não tratado; a técnica depende do dialeto PostgreSQL (`ON CONFLICT`) e de `READ COMMITTED`;
  cada registro já existente custa uma leitura extra; a comparação é em Python, pela igualdade das
  entidades.
- **Nota (incremento 5a):** a pendência do item 7 foi resolvida pela usuária com a gravação em ordem
  determinística de chave (RN-20): o caso de uso `ImportBatch` grava o lote e depois os registros
  ordenados por `(source, transaction_id)` ou `(source, settlement_id)`, então lotes concorrentes
  adquirem os locks das chaves sobrepostas na mesma ordem e não formam ciclo de espera. O lote
  (`batches`) usa a mesma técnica deste ADR: `INSERT ... ON CONFLICT (content_hash) DO NOTHING`
  antes dos registros, de modo que um segundo import do mesmo lote espera o primeiro e termina como
  "já existente". A decisão acima permanece; o deadlock só continua possível para quem gravar
  chaves sobrepostas fora do `ImportBatch` e fora de ordem.
- O que precisa ser verdade para revisitarmos esta decisão: troca de banco; necessidade de nível de
  isolamento mais forte; volume de reimportação que torne a leitura por registro um gargalo (gravação
  em lote); regra de identidade para contratos.
