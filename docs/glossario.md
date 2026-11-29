# Glossário de Domínio

Documentação em PT-BR; código em inglês. Esta tabela é a referência oficial de tradução.
Os **valores dos status** permanecem em português também no código.

| Termo (PT-BR) | Identificador no código | Definição |
|---|---|---|
| Valor monetário | `Money` | Value object imutável `(amount: Decimal, currency: str)`, sempre com 2 casas decimais (RN-01, RN-02). |
| Moeda | `currency` | Código alfabético ISO 4217 de 3 letras maiúsculas (ex.: `BRL`) (RN-02). |
| Erro de domínio | `DomainError` | Base das exceções do domínio (ex.: `CurrencyMismatchError`, `InvalidAmountError`, `InvalidContractError`, `InvalidFeeRateError`, `NonPositiveNetAmountError`, `ContractNotFoundError`, `AmbiguousContractError`, `InvalidLedgerEntryError`, `InvalidSettlementError`, `DuplicateLedgerEntryError`, `DuplicateSettlementError`, `DateOutOfRangeError`, `ConflictingRecordError`, `InvalidBatchError`, `BatchValidationError`) (RN-42). |
| Origem | `source` | Adquirente, gateway ou parceiro que liquida as transações. |
| Contrato | `Contract` | Condições comerciais de uma origem: taxa, tarifa fixa, prazo, tolerâncias e vigência (RN-04, RN-06). |
| Taxa percentual / comissão | `fee_rate` / `fee` | Fração cobrada sobre o valor bruto (ex.: `0.0199`). |
| Tarifa fixa | `fixed_fee` | Valor fixo descontado por transação. |
| Prazo de liquidação (D+N) | `settlement_days` | Dias entre a transação e a liquidação prevista (RN-17). |
| Tolerância de valor | `amount_tolerance` | Diferença máxima aceita entre líquido recebido e esperado (RN-05). |
| Vigência (início / fim) | `valid_from` / `valid_until` | Período `[valid_from, valid_until]` do contrato, inclusivo nos dois extremos; `valid_until` ausente = vigente indefinidamente (RN-06). |
| Tolerância de dias | `date_tolerance_days` | Janela em dias corridos em torno da data prevista (RN-11, RN-13). |
| Lançamento interno | `LedgerEntry` | Registro interno do que se espera receber por uma transação. |
| Liquidação | `Settlement` | Pagamento efetivamente informado pela origem. |
| Identificador da transação | `transaction_id` | Chave de correspondência, junto com a origem (RN-10). |
| Identificador da liquidação | `settlement_id` | Identificador da linha no extrato da origem (RN-10, RN-21). |
| Chave de correspondência | `MatchKey` | Par `(source, transaction_id)`, ordenado campo a campo por comparação simples de `str` (RN-10, RN-16). |
| Grupo de correspondência | `MatchGroup` | Lançamento interno (ou nenhum) e liquidações que compartilham uma `MatchKey`; ainda sem status (RN-10). |
| Formato do grupo | `MatchShape` | `PAIR` (1:1), `LEDGER_ONLY` (lançamento sem liquidação), `SETTLEMENT_ONLY` (liquidação sem lançamento), `MULTIPLE_SETTLEMENTS` (mais de um `settlement_id`, com ou sem lançamento). Não é status (RN-10, RN-14). |
| Lote | `Batch` | Referência imutável a um lote importado: `source`, `batch_type` e `content_hash` (e nada além disso). Identificado pelo hash; um lote por hash (RN-20). |
| Tipo de lote | `BatchType` | `SETTLEMENTS` (liquidações) ou `LEDGER_ENTRIES` (lançamentos internos); um lote tem um único tipo (RN-20). |
| Hash do lote | `content_hash` / `batch_content_hash` | `SHA-256` em hexadecimal minúsculo (64 caracteres) da origem entre aspas, `\n` e o conteúdo normalizado (cabeçalho incluído) em forma canônica, em UTF-8 (RN-20, [ADR-0010](adr/0010-serializacao-canonica-do-hash-de-lote.md)). |
| Conteúdo normalizado | `normalize_rows` / `normalized_content` | Linhas já separadas em campos, com CRLF e CR isolado convertidos em `\n` dentro dos campos, apenas espaço (U+0020) e TAB (U+0009) removidos nas bordas (todo outro caractere é conteúdo; sem normalização Unicode) e linhas vazias finais (sem campos ou com um único campo vazio) removidas; serializadas com todo campo entre aspas (aspas internas duplicadas), campos unidos por `,` e linhas por `\n` (RN-20). |
| Lote lido | `ParsedBatch` | Lote imutável pronto para importar: `source`, `batch_type`, `content_hash` e `records` (tupla não vazia de registros do tipo e da origem do lote) (RN-20). |
| Lote inválido | `InvalidBatchError` | Erro de domínio para lote com registro de outro tipo ou de outra origem, sem registros, com hash fora do formato ou com conteúdo que não é texto separado em campos (RN-20, RN-42). |
| Leitor CSV de lote | `parse_batch_csv` | Leitor estrito da infraestrutura (`conciliacao.infrastructure.csv`): recebe os bytes do arquivo, a origem e o tipo de lote e devolve um `ParsedBatch`. Verifica o tamanho máximo (padrão 10 MiB) antes de decodificar, decodifica com `utf-8-sig`, lê com separador `,` e aspas RFC 4180, exige o conjunto exato de colunas do tipo e monta os registros a partir de `normalize_rows`, a mesma saída usada no hash; rejeita NUL (U+0000) nos campos e na origem e arquivo sem registros; para a leitura no teto de 1.000 erros (RN-20, RN-41, [ADR-0011](adr/0011-tokenizador-rfc-4180-proprio-para-lotes-csv.md)). |
| Erro de validação do lote | `BatchValidationError` | Erro de domínio com **todos** os problemas de um arquivo de lote, numa tupla imutável `issues` (nunca vazia), até o teto de 1.000: o erro seguinte para a leitura e um item final indica que há erros não listados (no máximo 1.001 itens). A mensagem da exceção exibe no máximo 20 itens; `copy` e `pickle` preservam `issues`. Nada é gravado (RN-41, RN-42). |
| Problema de validação | `BatchValidationIssue` | Item imutável de `BatchValidationError`: `line` (linha física onde o registro começa, cabeçalho = 1; `None` para problemas do arquivo inteiro), `field` (nome da coluna; `None` para problemas do arquivo, do cabeçalho ou da linha inteira) e `message` (motivo, sem ecoar o conteúdo do arquivo) (RN-41). |
| Importar lote | `ImportBatch` | Caso de uso da aplicação: recebe um `ParsedBatch` e devolve `ImportBatchResult` (`batch` e `created`). Hash já existente → devolve o lote guardado com `created=False` e não grava nada; senão grava o lote e depois os registros em ordem de chave, numa única UoW. `ConflictingRecordError` se propaga e nada é gravado (RN-20, RN-21). |
| Valor bruto | `gross_amount` | Valor da transação antes de descontos. |
| Valor líquido | `net_amount` | Valor após comissão e tarifa (RN-04). |
| Data prevista | `expected_date` | `data_transacao + D+N` (RN-17). |
| Data de referência | `reference_date` | Data "de corte" para a qual a conciliação é avaliada (RN-13, RN-16). |
| Conciliação (resultado) | `ReconciliationResult` | Classificação imutável de uma chave: `key`, `status`, `discrepancies` (todas as encontradas, na ordem de declaração de `DiscrepancyType`) e os registros do grupo (`ledger_entry` opcional e `settlements`). Produzida por `reconcile`, uma por chave, ordenada pela chave (RN-11 a RN-16). |
| Status | `ReconciliationStatus` | `CONCILIADO`, `DIVERGENTE`, `PENDENTE`, `DUPLICADO`; precedência `DUPLICADO > DIVERGENTE > PENDENTE > CONCILIADO` (RN-15). |
| Tipo de divergência | `DiscrepancyType` | `VALOR`, `PRAZO`, `MOEDA`, `ORFAO_INTERNO`, `ORFAO_EXTERNO`, `DUPLICIDADE`. |
| Órfão | `orphan` | Item sem contraparte do outro lado. |
| Ajuste / Resolução / Estorno | `Adjustment` / `Resolution` / `Reversal` | Ações manuais registradas que geram novo resultado (RN-30). |
| Evento de auditoria | `AuditEvent` | Registro imutável de uma transição (RN-31 a RN-33). |
| Hash encadeado | `previous_hash` / `hash` | Encadeamento SHA-256 entre eventos (RN-33). |
| Calendário de liquidação | `SettlementCalendar` | Porta para cálculo de datas (`add_days`, `days_between`; `days_between(início, fim)` = `fim − início`, negativo se `fim` for anterior) (RN-17). |
| Calendário em dias corridos | `CalendarDaysCalendar` | Implementação do MVP de `SettlementCalendar`: fins de semana e feriados contam como dias comuns (RN-17). |
| Data fora do intervalo | `DateOutOfRangeError` | Erro de domínio quando um cálculo de data sai do intervalo suportado por `date` (anos 1 a 9999), por exemplo com prazo absurdo (RN-17, RN-42). |
| Registro conflitante | `ConflictingRecordError` | Erro de domínio quando já existe registro com a mesma chave de negócio — `(source, transaction_id)` para lançamentos, `(source, settlement_id)` para liquidações — e conteúdo diferente (igualdade completa da entidade, incluindo o `gross_amount` opcional). Nada é sobrescrito e o lote inteiro é rejeitado; na API, `409` (RN-21, RN-42). |
| Repositório de lançamentos / de liquidações | `LedgerEntryRepository` / `SettlementRepository` | Portas da aplicação (`typing.Protocol`) com `add` e `list_all`. `add` grava o registro inexistente, ignora o idêntico (no-op) e lança `ConflictingRecordError` para o diferente (RN-21). `list_all` devolve entidades de domínio em ordem de inserção (RN-16). |
| Repositório de contratos | `ContractRepository` | Porta da aplicação com `add` e `list_all`; não há regra de identidade de contrato, então todo `add` grava. |
| Repositório de lotes | `BatchRepository` | Porta da aplicação com `add` (grava o lote se o hash não existir e devolve `True`; se existir, devolve `False` e não sobrescreve; na corrida, espera a outra transação) e `find_by_hash` (devolve o lote ou `None`) (RN-20). |
| Unidade de trabalho | `UnitOfWork` | Porta da aplicação: gerenciador de contexto que expõe os repositórios (lançamentos, liquidações, contratos e lotes) e `commit()` explícito; sair do `with` sem commit, ou por exceção, desfaz tudo o que não foi confirmado (RN-21). Usá-la (ou a um repositório obtido dela) fora do `with`, ou aninhar `with` na mesma instância, lança `RuntimeError`. |
| Relógio | `Clock` | Porta que fornece o instante atual, injetada (RN-16). |
