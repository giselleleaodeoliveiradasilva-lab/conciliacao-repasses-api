# Skills e Agentes

Este projeto usa o **Claude Code** com skills (padrões reutilizáveis) e subagentes especializados.
Todos ficam versionados em `.claude/`, junto com o código.

## Skills (`.claude/skills/<nome>/SKILL.md`)

Skills são instruções carregadas sob demanda quando a tarefa se encaixa na descrição delas.

| Skill | Quando é usada | Conteúdo principal |
|---|---|---|
| `dominio-financeiro` | Código de domínio, dinheiro, datas, status | `Money`, `Decimal`, `ROUND_HALF_EVEN`, imutabilidade, precedência de status, relógio/calendário injetados |
| `padrao-testes` | Qualquer teste | TDD, `test_rnXX_`, AAA, pirâmide, casos de borda obrigatórios, hypothesis (com exceção para testes de propriedade), cobertura |
| `padrao-api-persistencia` | `api/`, `infrastructure/`, migrações | Pydantic strict (enums e subconjuntos de enum no corpo), leitura do corpo JSON e ordem de validação, RFC 9457 com texto fixo, Idempotency-Key (escopo por caminho concreto, `201` sem `Location`), SQLAlchemy 2.x, UoW, Alembic, constraints e trigger |
| `padrao-documentacao-adr` | Decisões, regras, fim de incremento | Quando atualizar cada documento, ADRs, docstrings, CHANGELOG, commits |

## Agentes (`.claude/agents/<nome>.md`)

| Agente | Papel | Ferramentas | Edita código? |
|---|---|---|---|
| `implementador` | Constrói o incremento com TDD seguindo regras e skills | Read, Write, Edit, Glob, Grep, Bash | Sim |
| `revisor` | Audita o diff e emite veredito APROVADO/REPROVADO | Read, Glob, Grep, Bash (somente verificação) | **Não** |

## Ciclo de trabalho por incremento

```
1. Você define e aprova o incremento (escopo pequeno)
2. implementador → testes + código + docs + relatório
3. revisor       → achados classificados + veredito
      ├─ REPROVADO → volta ao passo 2 com os achados
      └─ APROVADO  → passo 4
4. Você revisa o resumo e autoriza o commit
```

### Matriz de rastreabilidade
Toda mudança que acrescente ou altere um teste `test_rnXX_`, uma regra ou uma menção a uma regra
num ADR ou no código exige regenerar `docs/rastreabilidade.md` antes do commit:

```bash
uv run python scripts/gerar_rastreabilidade.py           # regenera a matriz
uv run python scripts/gerar_rastreabilidade.py --check   # o que a CI roda (falha se desatualizada)
```

### Como acionar no Claude Code
Peça em linguagem natural, citando o agente:

```
Use o agente implementador para o incremento 2: value object Money (RN-01, RN-02, RN-03).
Use o agente revisor para revisar as mudanças atuais.
```

Também é possível chamar uma skill diretamente digitando `/dominio-financeiro`, `/padrao-testes` etc.
O comando nativo `/code-review` pode ser usado como segunda opinião antes do commit.

## Por que separar implementação e revisão
- O revisor não tem permissão de escrita: ele não "conserta por conta própria" e não mascara problemas.
- Cada achado aponta arquivo, linha, regra violada e cenário de falha — o que torna a revisão verificável.
- As regras têm IDs, então a rastreabilidade regra → código → teste → revisão é verificável com `grep`.
