# ADR-0007 — Portas consumidas pelo motor puro ficam no domínio

- **Status:** Aceito
- **Data:** 2026-11-28
- **Regras relacionadas:** RN-16, RN-17

## Contexto
O motor de conciliação é uma função pura do domínio, que recebe o calendário como parâmetro:
`reconcile(settlements, ledger_entries, contracts, calendar, reference_date)`. A RN-17 exige que
todo cálculo de data passe pela porta `SettlementCalendar`, para que uma futura
`BusinessDaysCalendar` possa substituir a `CalendarDaysCalendar` sem mudar o motor.

O [ADR-0001](0001-arquitetura-hexagonal.md) e o import-linter proíbem o domínio de importar
`application`. Antes desta decisão, o `docs/arquitetura.md` listava `SettlementCalendar` como
porta da `application`. Com isso, o motor não poderia nem anotar o tipo do parâmetro que recebe.

## Decisão
- Portas **consumidas pelo motor puro do domínio**, como `SettlementCalendar`, são definidas no
  domínio como `typing.Protocol`.
- Implementações **puras, sem I/O e sem relógio**, como `CalendarDaysCalendar`, também podem
  ficar no domínio.
- Portas de **I/O e de tempo real** (`Repository`, `UnitOfWork`, `Clock`) continuam na camada
  de aplicação.
- Implementações que dependam de I/O, como uma `BusinessDaysCalendar` que carregue feriados,
  ficam fora do domínio e apenas satisfazem o Protocol, por tipagem estrutural.

## Alternativas consideradas
- **Porta na `application`, com o motor recebendo `Callable`** (ex.: `add_days: Callable[[date, int], date]`):
  descartada. O domínio fica sem nome para o conceito do glossário, o motor precisa de várias
  funções soltas (`add_days`, `days_between`) e a garantia de que todo cálculo de data passa pelo
  calendário (RN-17) fica menos explícita.
- **Protocol duplicado** (um no domínio e outro na `application`): descartada. Gera duas
  definições do mesmo contrato, que podem divergir sem que nenhum verificador perceba, e
  contraria o glossário, que tem um único `SettlementCalendar`.

## Consequências
- Positivas: o motor tipa o calendário sem violar a direção das camadas. O import-linter
  continua passando sem exceções. O motor e a `CalendarDaysCalendar` são testáveis sem fakes de
  infraestrutura. A troca de calendário não muda o motor (RN-17).
- Negativas / custos: a regra "portas ficam na `application`" deixa de ser absoluta. Cada nova
  porta exige decidir quem a consome: se for o motor puro e a porta não envolver I/O nem tempo
  real, ela fica no domínio.
- O que precisa ser verdade para revisitarmos esta decisão: o motor deixar de ser uma função
  pura do domínio, ou uma porta consumida por ele passar a exigir I/O ou tempo real.
