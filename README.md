# Conciliação e Auditoria de Repasses Financeiros

> 🚧 **Status: em construção.** Documentação, regras de negócio, skills e agentes definidos; implementação em andamento por incrementos.

Sistema que **concilia liquidações financeiras recebidas de adquirentes/parceiros com os registros internos**,
identifica divergências com critérios objetivos e mantém uma **trilha de auditoria imutável e verificável**.

## O problema de negócio

Empresas que recebem por adquirentes, gateways ou marketplaces precisam conferir se o que **foi pago** bate com o que **deveria ter sido pago**,
depois de descontadas comissões e tarifas e no prazo contratado. Feito em planilha, esse processo é lento, sujeito a erro e difícil de auditar.
Problemas comuns:

| Problema | Como o sistema trata |
|---|---|
| Valor pago diferente do esperado | `DIVERGENTE` — tipo `VALOR` |
| Pagamento fora do prazo contratado | `DIVERGENTE` — tipo `PRAZO` |
| Mesma transação cobrada/liquidada duas vezes | `DUPLICADO` — o grupo inteiro vai para análise manual |
| Venda sem pagamento / pagamento sem venda | `PENDENTE` dentro da janela; depois `DIVERGENTE` (`ORFAO_INTERNO` / `ORFAO_EXTERNO`) |
| Reenvio do mesmo arquivo | Importação idempotente — nada é duplicado |
| "Quem mudou esse status?" | Toda transição gera evento de auditoria encadeado por hash |

## Princípios

- **Exatidão financeira:** `Decimal` em todo cálculo, arredondamento bancário (`ROUND_HALF_EVEN`) explícito.
- **Determinismo:** mesmas entradas e mesma data de referência → mesmo resultado.
- **Imutabilidade:** resultados finalizados nunca são alterados; correções são novos eventos registrados.
- **Rastreabilidade:** cada regra tem ID (`RN-xx`) citado em testes e revisões.

## Arquitetura

Hexagonal (Ports & Adapters): o domínio é Python puro, isolado de framework e banco.

```
api/ (FastAPI) ─┐
infrastructure/ ├─► application/ (casos de uso, portas) ─► domain/ (regras, Money, motor)
(SQLAlchemy)   ─┘
```

**Stack:** Python 3.13 · FastAPI · Pydantic v2 · SQLAlchemy 2.x · Alembic · PostgreSQL 17 · pytest · hypothesis · ruff · mypy (strict) · import-linter · Docker.

## Documentação

| Documento | Conteúdo |
|---|---|
| [Regras de Negócio](docs/regras-de-negocio.md) | Regras normativas `RN-xx` |
| [Glossário](docs/glossario.md) | Termos de domínio PT-BR ↔ código |
| [Arquitetura](docs/arquitetura.md) | Camadas, dependências, fluxo |
| [ADRs](docs/adr/) | Decisões arquiteturais registradas |
| [Skills e Agentes](docs/skills-e-agentes.md) | Fluxo de desenvolvimento assistido com Claude Code |

## Desenvolvimento assistido por agentes

O projeto usa dois agentes do Claude Code com papéis separados: um **Implementador** (TDD, regras e skills) e um
**Revisor** somente leitura, que audita cada entrega e emite veredito antes do commit. Detalhes em
[docs/skills-e-agentes.md](docs/skills-e-agentes.md).

## Como rodar

> As instruções completas (Docker Compose, migrações, exemplos de API) serão adicionadas conforme os incrementos forem entregues.

Pré-requisitos: Python 3.13, [uv](https://docs.astral.sh/uv/) e Docker.

```bash
uv sync
uv run pytest                                  # testes + cobertura (falha abaixo de 85%)
uv run pytest tests/unit/domain --no-cov       # execução parcial local, sem checagem de cobertura
```

Os testes de `tests/integration/` sobem um PostgreSQL com testcontainers (imagem fixada `postgres:17.6`,
definida em `tests/integration/docker_support.py`) e exigem Docker em execução.
Sem Docker, eles são **pulados com o motivo exibido** no resumo do pytest (não passam em silêncio).
Para exigir que rodem (por exemplo, antes de um commit ou na CI), defina `REQUIRE_DOCKER=1`:
a falta de Docker passa a **falhar** a execução.

```bash
REQUIRE_DOCKER=1 uv run pytest
```

### Banco de dados e migrações

O esquema é criado apenas por migrações Alembic. A URL do banco vem da variável de ambiente `DATABASE_URL`,
com o driver psycopg 3:

```bash
export DATABASE_URL="postgresql+psycopg://usuario:senha@localhost:5432/conciliacao"
uv run alembic upgrade head          # aplica as migrações
uv run alembic upgrade head --sql    # apenas exibe o SQL, sem conectar
```

A migração inicial não tem `downgrade`: reverter destruiria registros financeiros (RN-34).

## Roadmap

- [x] 1. Regras de negócio, arquitetura, ADRs, skills e agentes
- [x] 2. Value object `Money` e tipos de domínio
- [x] 3. Motor de conciliação (domínio puro)
- [ ] 4. Persistência e migrações
- [ ] 5. Importação CSV idempotente
- [ ] 6. API REST
- [ ] 7. Auditoria com hash encadeado e estorno/ajuste
- [ ] 8. Docker, CI e exemplos de uso
