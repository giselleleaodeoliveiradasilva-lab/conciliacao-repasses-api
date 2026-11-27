# ADR-0006 — Execução síncrona no MVP

- **Status:** Aceito
- **Data:** 2026-11-27
- **Regras relacionadas:** —

## Contexto
FastAPI suporta endpoints síncronos e assíncronos. A carga do sistema é processamento de lotes e consultas,
sem grande volume de conexões simultâneas de longa duração.

## Decisão
Usar SQLAlchemy **síncrono** e endpoints `def` no FastAPI (executados em threadpool).

## Alternativas consideradas
- **Async (`asyncpg`, `AsyncSession`)** — ganho real só com alta concorrência de I/O; adiciona complexidade em testes, sessões e transações.

## Consequências
- Positivas: código e testes mais simples; transações explícitas e fáceis de revisar.
- Negativas: menor throughput sob altíssima concorrência. Revisitar se houver métricas que justifiquem.
