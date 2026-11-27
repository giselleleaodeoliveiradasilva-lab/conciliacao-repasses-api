# ADR-0002 — `Decimal` e arredondamento bancário (ROUND_HALF_EVEN)

- **Status:** Aceito
- **Data:** 2026-11-27
- **Regras relacionadas:** RN-01, RN-02, RN-03, RN-04, RN-05

## Contexto
`float` é binário e não representa valores como `0.1` com exatidão (`0.1 + 0.2 != 0.3`).
Em conciliação financeira, um centavo de erro gera divergência falsa ou esconde uma real.
Também é preciso escolher um modo de arredondamento explícito para comissões.

## Decisão
- Todo valor monetário é `Decimal`, construído a partir de `str`/`int`, encapsulado no value object `Money`.
- Entradas com mais de 2 casas decimais são rejeitadas (sem arredondamento silencioso).
- Arredondamento em pontos definidos (cálculo da comissão), para 2 casas, com **`ROUND_HALF_EVEN`**.
- Banco: `NUMERIC(18,2)` para valores, `NUMERIC(9,6)` para taxas. API: valores trafegam como string.

## Alternativas consideradas
- **`float`** — descartado por imprecisão.
- **Inteiros em centavos** — exato, mas dificulta taxas fracionárias e multimoeda futura; `Decimal` é mais expressivo.
- **`ROUND_HALF_UP`** — familiar ("escolar"), mas em empates sempre arredonda para cima, criando viés sistemático em grandes volumes.
  Ex.: em `0,125` e `0,135`, HALF_UP soma `0,27` (`0,13 + 0,14`), HALF_EVEN soma `0,26` (`0,12 + 0,14`), igual à soma exata arredondada.

## Consequências
- Positivas: cálculos exatos e reprodutíveis; ausência de viés de arredondamento.
- Negativas: exige disciplina (nunca `Decimal(float)`, nunca `round()` built-in) — reforçada pela skill `dominio-financeiro` e pelo Agente Revisor.
- Se uma origem documentar outro modo de arredondamento, ele passará a ser atributo do contrato (novo ADR).
