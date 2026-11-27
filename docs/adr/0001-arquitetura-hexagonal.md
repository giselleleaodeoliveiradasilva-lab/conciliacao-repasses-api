# ADR-0001 — Arquitetura hexagonal com domínio puro

- **Status:** Aceito
- **Data:** 2026-11-27
- **Regras relacionadas:** RN-16, RN-17

## Contexto
O núcleo do sistema são regras financeiras que precisam ser corretas, determinísticas e auditáveis.
Misturar essas regras com framework web ou ORM dificulta testes, aumenta o acoplamento e esconde bugs de negócio.

## Decisão
Adotar arquitetura hexagonal em quatro camadas (`domain`, `application`, `infrastructure`, `api`).
O domínio é Python puro (biblioteca padrão apenas), e o motor de conciliação é uma função pura.
Dependências externas (banco, relógio, calendário) entram por portas (`typing.Protocol`).
A direção das dependências é verificada no CI com **import-linter**.

## Alternativas consideradas
- **MVC/camadas simples do FastAPI** — mais rápido no início, mas regras tendem a vazar para rotas e modelos ORM.
- **Domínio com modelos Pydantic** — conveniente, porém acopla o núcleo a uma biblioteca de validação de borda.

## Consequências
- Positivas: regras testáveis em milissegundos; troca de banco/framework sem tocar no domínio; determinismo comprovável.
- Negativas: mapeamento explícito entre entidades de domínio, modelos ORM e schemas da API (mais código).
