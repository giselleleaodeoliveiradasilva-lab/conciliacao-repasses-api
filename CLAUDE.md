# CLAUDE.md — Instruções do projeto

Sistema de **Conciliação e Auditoria de Repasses Financeiros** em Python (projeto de portfólio).

## Regras invioláveis
1. `docs/regras-de-negocio.md` é **normativo**. Todo código respeita as regras `RN-xx`; em conflito, a regra vence — pare e sinalize.
2. Dinheiro é sempre `Decimal` via `Money`; arredondamento `ROUND_HALF_EVEN` apenas nos pontos da RN-04. Nunca `float`.
3. O domínio (`src/conciliacao/domain`) é Python puro: sem FastAPI, Pydantic, SQLAlchemy ou relógio do sistema.
4. Resultados finalizados e eventos de auditoria são imutáveis; correção só por evento registrado (RN-30 a RN-34).
5. **Não invente requisitos.** O que não estiver nas regras ou na tarefa aprovada deve ser perguntado ao usuário.

## Forma de trabalho
- Incrementos pequenos, aprovados pelo usuário antes de começar.
- Ciclo: agente `implementador` → agente `revisor` → aprovação do usuário → commit (ver `docs/skills-e-agentes.md`).
- TDD: testes `test_rnXX_...` antes do código (skill `padrao-testes`).
- Commits só com autorização do usuário; Conventional Commits em PT-BR.

## Idioma
Código e identificadores em inglês; documentação em PT-BR; valores de status em português (`CONCILIADO`, `DIVERGENTE`, `PENDENTE`, `DUPLICADO`). Tradução oficial em `docs/glossario.md`.

## Comandos
```bash
uv sync                       # instala dependências
uv run ruff format . && uv run ruff check .
uv run mypy
uv run lint-imports           # verifica direção das camadas
uv run pytest                 # testes + cobertura
uv run pytest <caminho> --no-cov   # execução parcial local (sem fail_under)
```

## Mapa
- `docs/regras-de-negocio.md` · `docs/glossario.md` · `docs/arquitetura.md` · `docs/adr/`
- `.claude/skills/` — padrões: `dominio-financeiro`, `padrao-testes`, `padrao-api-persistencia`, `padrao-documentacao-adr`
- `.claude/agents/` — `implementador`, `revisor`
