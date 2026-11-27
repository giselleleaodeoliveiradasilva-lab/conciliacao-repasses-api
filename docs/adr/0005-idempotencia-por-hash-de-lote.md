# ADR-0005 — Idempotência por hash de lote e chaves naturais

- **Status:** Aceito
- **Data:** 2026-11-27
- **Regras relacionadas:** RN-20, RN-21, RN-22, RN-23

## Contexto
Lotes são reenviados com frequência (retry, reprocesso manual, falha de rede). Reimportar não pode duplicar registros
nem criar falsos `DUPLICADO`.

## Decisão
- Lote identificado por `SHA-256(origem + conteúdo normalizado)`, com `UNIQUE` no banco. Reimportação = no-op que devolve o lote existente.
- Registros com chave natural única: liquidação por `(origem, settlement_id)`, lançamento por `(origem, transaction_id)`.
  Mesmo conteúdo → ignorado; conteúdo diferente → conflito e rejeição atômica do lote.
- A duplicidade de cobrança (RN-14) é detectada por `transaction_id` repetido com `settlement_id` diferentes — não por linhas reimportadas.
- Endpoints de escrita aceitam `Idempotency-Key`.

## Alternativas consideradas
- **Idempotência só por nome de arquivo** — frágil (mesmo arquivo renomeado, ou nome reutilizado).
- **Upsert (sobrescrever)** — viola a imutabilidade (RN-30) e esconde mudanças da origem.

## Consequências
- Positivas: reprocessar é sempre seguro; conflitos da origem ficam visíveis.
- Negativas: a normalização do conteúdo precisa ser estável e bem testada.
