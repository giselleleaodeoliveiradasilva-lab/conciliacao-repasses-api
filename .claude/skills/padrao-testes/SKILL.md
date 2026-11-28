---
name: padrao-testes
description: Padrão de testes automatizados do projeto (pytest, hypothesis, testcontainers) — estrutura AAA, nomes rastreáveis por regra de negócio (test_rnXX_), pirâmide por camada, casos de borda financeiros obrigatórios e cobertura mínima. Use ao escrever, alterar ou revisar qualquer teste.
---

# Skill: Padrão de Testes

## 1. Princípios
- **Testes primeiro (TDD):** escreva o teste que falha, depois o código mínimo que o faz passar.
- Um teste verifica **um comportamento**. O nome descreve o comportamento, não a implementação.
- Um teste só tem valor se **falharia** com o código errado. Pergunte-se: "que bug este teste pegaria?"

## 2. Nomes e rastreabilidade
- Testes de regra de negócio: `test_rnXX_<comportamento_esperado>`.
  - `test_rn03_rounds_half_to_even_on_tie`
  - `test_rn14_marks_whole_group_as_duplicado_when_two_settlements_share_transaction_id`
- Um teste pode citar mais de uma regra: `test_rn11_rn17_...`.
- Toda regra implementada precisa de ao menos um teste com seu ID. O revisor verifica isso com `grep`.

## 3. Estrutura AAA

```python
def test_rn04_net_amount_subtracts_rounded_fee_and_fixed_fee() -> None:
    # Arrange
    contract = make_contract(fee_rate=Decimal("0.0199"), fixed_fee=brl("0.50"))
    # Act
    net = expected_net_amount(gross=brl("100.00"), contract=contract)
    # Assert
    assert net == brl("97.51")   # 100.00 - 1.99 - 0.50
```

- Valores esperados são **literais calculados à mão** e comentados — nunca recalculados com a mesma fórmula do código.
- Sem lógica (`if`/`for`) no corpo do teste; use `pytest.mark.parametrize`.
- Exceções: `with pytest.raises(SpecificError, match="..."):` — nunca `Exception`.

## 4. Pirâmide por camada

| Pasta | Escopo | Dependências | Velocidade |
|---|---|---|---|
| `tests/unit/` | domínio e casos de uso (com fakes das portas) | nenhuma externa | ms |
| `tests/integration/` | repositórios, migrações, triggers | PostgreSQL via testcontainers | s |
| `tests/e2e/` | API completa | app + PostgreSQL | s |

- Fakes das portas (`FakeClock`, `InMemoryRepository`, `FixedCalendar`) ficam em `tests/fakes/`.
- Builders de dados de teste (`make_settlement`, `make_contract`, `brl`) ficam em `tests/builders.py`. Padrões válidos; o teste sobrescreve só o que importa.
- Mocks (`unittest.mock`) só quando um fake não for viável; nunca mocke o próprio domínio.

## 5. Casos de borda obrigatórios (domínio financeiro)
Ao tocar a regra correspondente, cubra:
- **Arredondamento (RN-03):** empate exato par/ímpar (`0.125`, `0.135`), valor logo acima do empate (`0.1251`), sem necessidade de arredondamento.
- **Valores (RN-01/41):** `float` rejeitado, 3 casas decimais rejeitado, zero, negativo, valor muito grande.
- **Tolerâncias (RN-05/11/13):** exatamente no limite (incluído), um centavo/um dia além (excluído).
- **Datas (RN-13/17):** `reference_date` no último dia da janela vs. dia seguinte.
- **Duplicidade (RN-14):** 2 e 3 liquidações; grupo com e sem lançamento interno.
- **Idempotência (RN-20/21/23):** reimportação idêntica; mesma chave com conteúdo diferente; reprocessamento sem novos dados.
- **Coleções:** lote vazio, um único item.
- **Auditoria (RN-33):** cadeia íntegra; evento adulterado no meio é detectado.

## 6. Testes de propriedade (hypothesis)
Use para invariantes, por exemplo:
- `Money`: `a + b - b == a`; soma comutativa; resultado sempre com 2 casas.
- Motor: mesmas entradas em ordens diferentes → mesmo resultado (RN-16).
- Importação: importar duas vezes == importar uma vez (RN-20).

Exceção aceita à regra "sem `if`/`for`" (§3): um teste de propriedade pode iterar sobre a coleção de resultados e escolher a invariante pelo formato do grupo, desde que o oráculo seja independente da implementação (não recalcule com a mesma fórmula do código).

Gere `Decimal` com `st.decimals(places=2, allow_nan=False, allow_infinity=False, min_value=..., max_value=...)`.

## 7. Comandos e metas
```bash
uv run pytest                      # tudo, com cobertura (padrão via addopts)
uv run pytest tests/unit -q --no-cov   # rápido/parcial: sem --no-cov o fail_under reprova
```
- Cobertura mínima: **domínio ≥ 95%**, projeto ≥ 85%. Cobertura não substitui qualidade de asserção.
- Testes são determinísticos: sem relógio real, sem rede externa, sem dependência de ordem.
