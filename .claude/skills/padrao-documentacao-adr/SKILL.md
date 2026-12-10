---
name: padrao-documentacao-adr
description: Padrão de documentação do projeto — quando e como escrever ADRs, manter docs/regras-de-negocio.md e o glossário sincronizados com o código, docstrings, README e CHANGELOG. Use ao tomar uma decisão de arquitetura, alterar ou criar regra de negócio, adicionar funcionalidade visível ou finalizar um incremento.
---

# Skill: Documentação e ADRs

## 1. Idioma
- Documentação, ADRs, glossário e mensagens de commit: **PT-BR**.
- Código, identificadores, docstrings e comentários: **inglês**.
- Valores de status do domínio em português (`CONCILIADO`, ...), conforme glossário.

## 2. Quando atualizar cada documento

| Evento | Documento obrigatório |
|---|---|
| Nova regra ou mudança de regra | `docs/regras-de-negocio.md` (+ ADR se for decisão) |
| Novo termo de domínio | `docs/glossario.md` |
| Decisão de arquitetura, biblioteca ou trade-off | novo ADR em `docs/adr/` |
| Mudança de camadas ou fluxo | `docs/arquitetura.md` |
| Funcionalidade visível (endpoint, comando) | `README.md` (exemplo de uso) |
| Fim de incremento | `CHANGELOG.md` |
| Skill ou agente novo/alterado | `docs/skills-e-agentes.md` |
| Teste `test_rnXX_` novo ou alterado, regra nova ou mudada, ou menção nova a uma regra num ADR ou no código | `docs/rastreabilidade.md` (regenerar com `uv run python scripts/gerar_rastreabilidade.py`; a CI roda `--check`) |

Documentação desatualizada é tratada como defeito pelo Agente Revisor.

## 3. ADRs
- Arquivo: `docs/adr/NNNN-titulo-em-kebab-case.md`, numeração sequencial, a partir de `0000-template.md`.
- Escreva um ADR quando houver **escolha entre alternativas** com consequências duradouras.
  Não escreva ADR para detalhe de implementação reversível.
- ADR aceito **não é editado** no conteúdo da decisão: para mudar, crie um novo ADR e marque o antigo como
  `Substituído por ADR-XXXX`.
- Sempre liste as regras relacionadas (`RN-xx`) e as alternativas descartadas com o motivo.

## 4. Regras de negócio
- IDs `RN-xx` são **estáveis**: nunca renumere; regra removida fica marcada como `(revogada — ver ADR-XXXX)`.
- Grupos de numeração: A (01–09) dinheiro, B (10–19) correspondência/status, C (20–29) idempotência,
  D (30–39) auditoria, E (40–49) validação/erros.
- Cada regra deve ser **objetiva e testável**: se não dá para escrever um teste que falha, a regra está vaga.

## 5. Docstrings (código)
- Obrigatórias em módulos, classes e funções públicas do domínio e da aplicação. Formato Google style, em inglês.
- Cite a regra quando a função a implementa:

```python
def expected_net_amount(gross: Money, contract: Contract) -> Money:
    """Compute the expected net amount for a ledger entry.

    Implements RN-03 and RN-04: fee is rounded with ROUND_HALF_EVEN to 2 places
    before subtracting it and the fixed fee from the gross amount.

    Raises:
        NonPositiveNetAmountError: If the resulting net amount is <= 0.
    """
```
- Comentários explicam o **porquê**, não o quê.

## 6. CHANGELOG e commits
- `CHANGELOG.md` no formato *Keep a Changelog*, seção `[Não lançado]` atualizada a cada incremento.
- Commits no padrão *Conventional Commits*, descrição em PT-BR: `feat(domain): adiciona value object Money (RN-01, RN-02)`.
