---
name: dominio-financeiro
description: Padrões obrigatórios para código de domínio financeiro deste projeto (Money, Decimal, ROUND_HALF_EVEN, status de conciliação, imutabilidade, relógio e calendário injetados). Use ao criar ou alterar qualquer código em src/conciliacao/domain ou qualquer cálculo monetário, de datas de liquidação ou de status.
---

# Skill: Domínio Financeiro

Fonte da verdade: `docs/regras-de-negocio.md`. Esta skill traduz as regras em padrões de código.
Em caso de conflito, **o documento de regras vence** — pare e sinalize a inconsistência.

## 1. Antes de escrever código
1. Identifique quais `RN-xx` a tarefa toca e liste-as.
2. Confira o glossário (`docs/glossario.md`) para os nomes em inglês.
3. Se a tarefa exigir comportamento que nenhuma regra cobre, **não invente**: pare e pergunte.

## 2. Dinheiro (RN-01 a RN-05)

```python
from decimal import Decimal, ROUND_HALF_EVEN

CENT = Decimal("0.01")

# CERTO
amount = Decimal("10.25")
fee = (gross * rate).quantize(CENT, rounding=ROUND_HALF_EVEN)   # ponto de arredondamento da RN-04

# ERRADO — todos proibidos
Decimal(10.25)          # construído a partir de float
float(amount)           # conversão para float
round(amount, 2)        # arredondamento implícito / sem modo explícito
f"{amount:.2f}"         # usado como valor (formatar só para exibição)
amount.quantize(CENT)   # sem rounding explícito
```

- Valores monetários são sempre `Money(amount, currency)`; operações aritméticas ficam **dentro** de `Money`.
- `Money` rejeita: `float`, mais de 2 casas decimais na construção a partir de entrada, moeda fora do formato ISO 4217.
- Somar/subtrair/comparar moedas diferentes → `CurrencyMismatchError`.
- Arredonde **apenas** onde a RN-04 manda; intermediários mantêm precisão total.
- Taxas (`fee_rate`) são `Decimal` com até 6 casas, `0 <= rate < 1`.

## 3. Entidades e imutabilidade (RN-30)

```python
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class Settlement:
    source: str
    settlement_id: str
    transaction_id: str
    net_amount: Money
    settlement_date: date
```

- Entidades e value objects do domínio são `frozen=True`. "Alterar" = criar nova instância.
- Coleções expostas são `tuple`/`frozenset`, nunca `list` mutável compartilhada.
- Transições de status só pela função/método da máquina de estados (RN-30); transição inválida → `InvalidTransitionError`.

## 4. Status e divergências (RN-11 a RN-15)

- Enums: `ReconciliationStatus` (`CONCILIADO`, `DIVERGENTE`, `PENDENTE`, `DUPLICADO`) e
  `DiscrepancyType` (`VALOR`, `PRAZO`, `MOEDA`, `ORFAO_INTERNO`, `ORFAO_EXTERNO`, `DUPLICIDADE`).
  Os **valores** dos enums ficam em português, como no glossário.
- Avalie na precedência fixa `DUPLICADO > DIVERGENTE > PENDENTE > CONCILIADO` (RN-15).
- Registre **todas** as divergências encontradas, não só a primeira (RN-12).
- Duplicidade: o **grupo inteiro** vira `DUPLICADO`, nada é conciliado automaticamente (RN-14).

## 5. Tempo e datas (RN-16, RN-17, RN-40)

- Proibido no domínio: `datetime.now()`, `date.today()`, `time.time()`. Receba `reference_date` por parâmetro ou use a porta `Clock`.
- Todo cálculo de prazo passa por `SettlementCalendar` (`add_days`, ...). Nunca `date + timedelta` direto no motor.
- `datetime` sempre timezone-aware (UTC). Datas de negócio são `date`.

## 6. Erros (RN-42)

- Toda exceção de domínio herda de `DomainError` e tem nome específico (`ContractNotFoundError`, `NonPositiveNetAmountError`...).
- Nunca retorne `None` para sinalizar erro de regra; lance a exceção.
- Nunca capture exceção genérica no domínio.

## 7. Pureza do domínio (ADR-0001)

- `src/conciliacao/domain` importa **apenas** a biblioteca padrão.
- Proibido importar `fastapi`, `pydantic`, `sqlalchemy` ou qualquer módulo de `application`/`infrastructure`/`api`.

## 8. Checklist de saída
- [ ] Toda regra tocada tem pelo menos um teste `test_rnXX_...` (ver skill `padrao-testes`).
- [ ] Nenhum `float`, `round()` ou `quantize` sem `rounding=`.
- [ ] Nenhum acesso ao relógio do sistema no domínio.
- [ ] Entidades novas são `frozen`.
- [ ] `mypy --strict` e `ruff` sem erros.
