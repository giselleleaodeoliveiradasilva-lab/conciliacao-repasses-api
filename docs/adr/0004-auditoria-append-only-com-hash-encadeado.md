# ADR-0004 — Trilha de auditoria append-only com hash encadeado

- **Status:** Aceito
- **Data:** 2026-11-27
- **Regras relacionadas:** RN-30, RN-31, RN-32, RN-33, RN-34

## Contexto
Um sistema de auditoria precisa provar que o histórico não foi alterado. Apenas "não ter endpoint de update"
não impede alteração direta no banco.

## Decisão
- Eventos de auditoria são **somente inseridos**: o repositório não expõe update/delete e um trigger no PostgreSQL os bloqueia.
- Cada evento guarda `previous_hash` e `hash = SHA-256(previous_hash + JSON canônico do evento)`; o primeiro usa 64 zeros.
- Cadeia **única e global**; inserções serializadas com bloqueio (`pg_advisory_xact_lock`) na mesma transação da persistência.
- Caso de uso `VerifyAuditChain` recalcula a cadeia e aponta o primeiro evento inconsistente.
- **Escopo mínimo (MVP):** o hash é calculado na camada de aplicação; o motor de conciliação não conhece auditoria nem hash, para não atrasar o fluxo principal.

## Alternativas consideradas
- **Sem hash** — mais simples, mas sem evidência de adulteração.
- **Cadeia por entidade** — permite paralelismo, mas a verificação fica mais complexa; desnecessário no volume do MVP.
- **Assinatura digital / ledger externo** — fora do escopo.

## Consequências
- Positivas: adulteração de qualquer evento é detectável; diferencial de auditoria.
- Negativas: inserções de auditoria são serializadas (aceitável no volume esperado); serialização canônica precisa de testes rigorosos.

## Nota (incremento 7a, acréscimo — a decisão acima não muda)
Implementada no incremento 7a; detalhes no [ADR-0014](0014-resultados-persistidos-e-trilha-de-auditoria-append-only.md):
- o lock usa a chave constante `AUDIT_CHAIN_LOCK_KEY = 0x415544495443484E` (`AUDITCHN`), tomada por `last_for_append` antes de ler o último evento;
- o trigger, de comando, também recusa `TRUNCATE` e vale também para `reconciliation_results` (RN-32 emendada);
- `UNIQUE (previous_hash)` impede bifurcação no banco mesmo sem o lock;
- o formato do JSON canônico foi fixado na RN-33 emendada (instante em ISO 8601 UTC com microssegundos e `Z`, `null` explícito, todos os campos exceto o `hash`, não ASCII sem escape `\uXXXX`);
- limite conhecido: sem âncora externa, a cadeia não detecta a remoção do último evento nem a reescrita de toda a cauda (ADR-0014, Consequências).
