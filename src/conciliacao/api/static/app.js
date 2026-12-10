// Interface web da API de conciliação (ADR-0023).
//
// Regras deste arquivo:
// - Todo texto vindo da API entra na página como texto (textContent ou nós de texto), nunca
//   como HTML: origem, transaction_id, motivo e autor podem conter qualquer coisa.
// - Só chama rotas que já existem na API (tabela ROUTES), por URL relativa ao documento, então
//   funciona também atrás de um prefixo de proxy.
// - Idempotency-Key (RN-22): uma chave nova (crypto.randomUUID) por submissão nova. Se a
//   requisição falhar por erro de rede (sem resposta) ou com 502, 503 ou 504 (falha de
//   passagem, sem resultado de negócio), o reenvio do mesmo formulário, sem alteração, usa a
//   mesma chave; qualquer alteração no formulário, ou qualquer outra resposta da API, descarta
//   a chave e a próxima submissão gera outra.
"use strict";

(() => {
  const ROUTES = Object.freeze({
    health: "health/ready",
    contracts: "contracts",
    batches: "batches",
    reconciliations: "reconciliations",
    results: "reconciliation-results",
    adjustments: "reconciliation-results/{result_id}/adjustments",
    resolutions: "reconciliation-results/{result_id}/resolutions",
    reversals: "reconciliation-results/{result_id}/reversals",
    auditEvents: "audit-events",
    verification: "audit-events/verification",
    exportResults: "exports/reconciliation-results.csv",
    exportEvents: "exports/audit-events.csv",
  });

  const STATUS_CLASS = Object.freeze({
    CONCILIADO: "badge--conciliado",
    DIVERGENTE: "badge--divergente",
    PENDENTE: "badge--pendente",
    DUPLICADO: "badge--duplicado",
  });

  const OUTCOME_TEXT = Object.freeze({
    CREATED: "primeiro resultado gravado",
    TRANSITIONED: "PENDENTE finalizado",
    UNCHANGED: "nada gravado",
    FINALIZED_DIFFERS_FROM_ENGINE: "finalizado mantido; o motor hoje classificaria diferente",
  });

  const CHAIN_ISSUE_TEXT = Object.freeze({
    INVALID_GENESIS: "o primeiro evento não começa com o hash inicial (64 zeros)",
    PREVIOUS_HASH_MISMATCH: "o hash anterior não é o hash do evento anterior",
    HASH_MISMATCH: "o hash gravado não confere com o conteúdo do evento",
    INVALID_CONTENT: "o registro gravado não pode ser lido como evento válido",
  });

  const BATCH_TYPE_TEXT = Object.freeze({
    ledger_entries: "lançamentos internos",
    settlements: "liquidações",
  });

  const ACTION_TEXT = Object.freeze({
    adjustments: "Ajuste",
    resolutions: "Resolução",
    reversals: "Estorno",
  });

  const ACTION_FOR_STATUS = Object.freeze({
    DIVERGENTE: "adjustments",
    DUPLICADO: "resolutions",
    CONCILIADO: "reversals",
  });

  // ------------------------------------------------------------ DOM (só texto)

  function el(tag, options = {}, children = []) {
    const node = document.createElement(tag);
    if (options.className) {
      node.className = options.className;
    }
    if (options.text !== undefined && options.text !== null) {
      node.textContent = String(options.text);
    }
    if (options.title) {
      node.title = String(options.title);
    }
    for (const child of children) {
      // append(string) cria um nó de texto: nunca interpreta HTML.
      node.append(child === null || child === undefined ? "" : child);
    }
    return node;
  }

  function byId(id) {
    return document.getElementById(id);
  }

  function show(container, ...nodes) {
    container.replaceChildren(...nodes);
  }

  function dash(value) {
    return value === null || value === undefined || value === "" ? "—" : String(value);
  }

  function shortId(value) {
    return value ? String(value).slice(0, 8) : "—";
  }

  function idCell(value) {
    return el("td", { className: "mono", text: shortId(value), title: value || "" });
  }

  function badge(status) {
    const known = Object.prototype.hasOwnProperty.call(STATUS_CLASS, status);
    return el("span", {
      className: known ? `badge ${STATUS_CLASS[status]}` : "badge",
      text: dash(status),
    });
  }

  function chips(values) {
    if (!Array.isArray(values) || values.length === 0) {
      return el("span", { className: "muted", text: "—" });
    }
    return el(
      "span",
      { className: "chips" },
      values.map((value) => el("span", { className: "chip", text: value })),
    );
  }

  function table(headers, rows, emptyText) {
    if (rows.length === 0) {
      return el("p", { className: "empty", text: emptyText });
    }
    const head = el("thead", {}, [el("tr", {}, headers.map((h) => el("th", { text: h })))]);
    const body = el("tbody", {}, rows);
    return el("table", { className: "table" }, [head, body]);
  }

  function row(cells) {
    return el(
      "tr",
      {},
      cells.map((cell) => (cell instanceof Node && cell.nodeName === "TD" ? cell : el("td", {}, [cell]))),
    );
  }

  function message(kind, title, lines = []) {
    return el("div", { className: `message message--${kind}` }, [
      el("p", { className: "message__title", text: title }),
      ...lines.map((line) => (line instanceof Node ? line : el("p", { text: line }))),
    ]);
  }

  function definition(pairs) {
    return el(
      "dl",
      { className: "details" },
      pairs.flatMap(([term, value]) => [
        el("dt", { text: term }),
        el("dd", {}, [value instanceof Node ? value : dash(value)]),
      ]),
    );
  }

  // ------------------------------------------------------------ HTTP

  function routeFor(name, resultId) {
    const template = ROUTES[name];
    return resultId === undefined
      ? template
      : template.replace("{result_id}", encodeURIComponent(resultId));
  }

  async function call(path, options = {}) {
    let response;
    try {
      response = await fetch(path, {
        method: options.method || "GET",
        headers: options.headers || {},
        body: options.body,
        cache: "no-store",
        credentials: "same-origin",
        redirect: "error",
      });
    } catch (error) {
      return { network: true, ok: false, status: 0, data: null };
    }
    const type = response.headers.get("content-type") || "";
    let data = null;
    if (options.blob && response.ok) {
      data = await response.blob();
    } else if (type.includes("json")) {
      try {
        data = await response.json();
      } catch (error) {
        data = null;
      }
    }
    return {
      network: false,
      ok: response.ok,
      status: response.status,
      data,
      correlationId: response.headers.get("x-correlation-id"),
    };
  }

  const JSON_HEADERS = Object.freeze({ "Content-Type": "application/json" });

  // Erro RFC 9457: title e detail legíveis, os itens de um lote CSV em tabela, sem stack.
  // Respostas sem resultado de negócio em que a nova tentativa mantém a chave.
  const RETRYABLE_STATUS = Object.freeze([502, 503, 504]);

  function retryable(result) {
    return result.network || RETRYABLE_STATUS.includes(result.status);
  }

  const RETRY_NOTE = "Reenviar o mesmo formulário, sem alterá-lo, usa a mesma Idempotency-Key.";

  function problem(result) {
    if (result.network) {
      return message("error", "Sem resposta da API (erro de rede).", [RETRY_NOTE]);
    }
    const data = result.data && typeof result.data === "object" ? result.data : {};
    const title = data.title ? `Erro ${result.status}: ${data.title}` : `Erro ${result.status}`;
    const lines = [];
    if (data.detail) {
      lines.push(el("p", { className: "message__detail", text: data.detail }));
    }
    if (Array.isArray(data.errors)) {
      lines.push(
        table(
          ["Linha", "Campo", "Mensagem"],
          data.errors.map((issue) => row([dash(issue.line), dash(issue.field), dash(issue.message)])),
          "",
        ),
      );
    }
    if (RETRYABLE_STATUS.includes(result.status)) {
      lines.push(el("p", { text: RETRY_NOTE }));
    }
    const occurrence = data.instance || result.correlationId;
    if (occurrence) {
      lines.push(el("p", { className: "muted small", text: `Ocorrência: ${occurrence}` }));
    }
    return message("error", title, lines);
  }

  // ------------------------------------------------------------ Idempotency-Key (RN-22)

  function newKey() {
    return window.crypto.randomUUID();
  }

  function idempotencyFor(form) {
    let pending = null;
    const discard = () => {
      pending = null;
    };
    form.addEventListener("input", discard);
    form.addEventListener("change", discard);
    return {
      key() {
        if (pending === null) {
          pending = newKey();
        }
        return pending;
      },
      settle(result) {
        if (!retryable(result)) {
          pending = null;
        }
      },
      discard,
    };
  }

  async function busy(button, work) {
    button.disabled = true;
    try {
      await work();
    } finally {
      button.disabled = false;
    }
  }

  function submitter(form) {
    return form.querySelector("button[type=submit]");
  }

  function keyNote(key) {
    return el("p", { className: "muted small", text: `Idempotency-Key: ${key}` });
  }

  // ------------------------------------------------------------ 1. Estado da API

  async function checkHealth() {
    const target = byId("health-badge");
    const result = await call(routeFor("health"));
    if (result.ok) {
      target.className = "health health--ok";
      target.textContent = "API pronta";
    } else {
      target.className = "health health--down";
      target.textContent = result.network ? "API inacessível" : `API indisponível (${result.status})`;
    }
  }

  // ------------------------------------------------------------ 2. Contratos

  const contractForm = byId("contract-form");
  const contractKey = idempotencyFor(contractForm);

  function dayCount(text) {
    // Inteiro só de dígitos vira número JSON; qualquer outra coisa vai como está e a API
    // responde 422 com o campo.
    return /^[0-9]+$/.test(text) ? Number(text) : text;
  }

  function contractPayload(form) {
    const value = (name) => form.elements[name].value;
    const body = {
      source: value("source"),
      currency: value("currency"),
      fee_rate: value("fee_rate"),
      fixed_fee: value("fixed_fee"),
      settlement_days: dayCount(value("settlement_days")),
      date_tolerance_days: dayCount(value("date_tolerance_days")),
      valid_from: value("valid_from"),
      valid_until: value("valid_until") === "" ? null : value("valid_until"),
    };
    if (value("amount_tolerance") !== "") {
      body.amount_tolerance = value("amount_tolerance");
    }
    return body;
  }

  async function submitContract(event) {
    event.preventDefault();
    const output = byId("contract-output");
    await busy(submitter(contractForm), async () => {
      const key = contractKey.key();
      const result = await call(routeFor("contracts"), {
        method: "POST",
        headers: { ...JSON_HEADERS, "Idempotency-Key": key },
        body: JSON.stringify(contractPayload(contractForm)),
      });
      contractKey.settle(result);
      if (!result.ok) {
        show(output, problem(result));
        return;
      }
      show(
        output,
        message("ok", `Contrato cadastrado para a origem ${result.data.source}.`, [keyNote(key)]),
      );
      await loadContracts();
    });
  }

  async function loadContracts() {
    const target = byId("contracts-table");
    const result = await call(routeFor("contracts"));
    if (!result.ok) {
      show(target, problem(result));
      return;
    }
    show(
      target,
      table(
        ["Origem", "Moeda", "Taxa", "Tarifa fixa", "Tolerância de valor", "Prazo", "Tolerância de dias", "Vigência"],
        result.data.map((c) =>
          row([
            c.source,
            c.currency,
            el("td", { className: "num", text: c.fee_rate }),
            el("td", { className: "num", text: c.fixed_fee }),
            el("td", { className: "num", text: c.amount_tolerance }),
            `D+${c.settlement_days}`,
            `${c.date_tolerance_days} dia(s)`,
            `${c.valid_from} a ${c.valid_until === null ? "indeterminada" : c.valid_until}`,
          ]),
        ),
        "Nenhum contrato cadastrado.",
      ),
    );
  }

  // ------------------------------------------------------------ 3. Lotes

  const batchForm = byId("batch-form");
  const batchKey = idempotencyFor(batchForm);

  async function submitBatch(event) {
    event.preventDefault();
    const output = byId("batch-output");
    const file = batchForm.elements.file.files[0];
    if (!file) {
      show(output, message("error", "Escolha um arquivo CSV."));
      return;
    }
    await busy(submitter(batchForm), async () => {
      const key = batchKey.key();
      const query = new URLSearchParams({
        source: batchForm.elements.source.value,
        batch_type: batchForm.elements.batch_type.value,
      });
      const result = await call(`${routeFor("batches")}?${query}`, {
        method: "POST",
        headers: { "Content-Type": "text/csv", "Idempotency-Key": key },
        body: file,
      });
      batchKey.settle(result);
      if (!result.ok) {
        show(output, problem(result));
        return;
      }
      const batch = result.data;
      const title =
        result.status === 201
          ? "Lote importado (201)."
          : "Lote já importado antes: nada foi gravado (200, RN-20).";
      show(
        output,
        message(result.status === 201 ? "ok" : "info", title, [
          definition([
            ["Arquivo", file.name],
            ["Origem", batch.source],
            ["Tipo", BATCH_TYPE_TEXT[batch.batch_type] || batch.batch_type],
            ["Hash do conteúdo", el("span", { className: "mono", text: batch.content_hash })],
          ]),
          keyNote(key),
        ]),
      );
    });
  }

  // ------------------------------------------------------------ 4. Conciliação

  const runForm = byId("run-form");

  async function submitRun(event) {
    event.preventDefault();
    const output = byId("run-output");
    await busy(submitter(runForm), async () => {
      const result = await call(routeFor("reconciliations"), {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ reference_date: runForm.elements.reference_date.value }),
      });
      if (!result.ok) {
        show(output, problem(result));
        return;
      }
      show(
        output,
        message("ok", `Conciliação executada: ${result.data.length} chave(s).`),
        table(
          ["Origem", "Transação", "Status vigente", "Desfecho"],
          result.data.map((item) =>
            row([
              item.source,
              item.transaction_id,
              badge(item.status),
              `${item.outcome} (${OUTCOME_TEXT[item.outcome] || "—"})`,
            ]),
          ),
          "Nenhuma chave para conciliar.",
        ),
      );
      await loadResults();
      await loadAudit();
    });
  }

  // ------------------------------------------------------------ 5. Resultados

  async function loadResults() {
    const target = byId("results-table");
    const result = await call(routeFor("results"));
    if (!result.ok) {
      show(target, problem(result));
      return;
    }
    show(
      target,
      table(
        ["Origem", "Transação", "Status", "Divergências", "Data de referência", "Resultado", "Anterior", "Ação"],
        result.data.map((r) => {
          const select = el("button", { className: "button button--small", text: "Selecionar" });
          select.type = "button";
          // Propriedade, não atributo: nome acessível próprio de cada botão.
          select.ariaLabel = `Selecionar o resultado ${r.result_id} (${r.source} / ${r.transaction_id})`;
          select.addEventListener("click", () => selectResult(r));
          return row([
            r.source,
            r.transaction_id,
            badge(r.status),
            chips(r.discrepancies),
            r.reference_date,
            idCell(r.result_id),
            idCell(r.previous_result_id),
            select,
          ]);
        }),
        "Nenhum resultado ainda. Execute a conciliação.",
      ),
    );
  }

  // ------------------------------------------------------------ 6. Ações manuais

  const actionForm = byId("action-form");
  const actionKey = idempotencyFor(actionForm);

  function syncResolutionFields() {
    byId("resolution-fields").hidden = actionForm.elements.action.value !== "resolutions";
  }

  function selectResult(r) {
    actionForm.elements.result_id.value = r.result_id;
    const action = ACTION_FOR_STATUS[r.status];
    if (action) {
      actionForm.elements.action.value = action;
    }
    syncResolutionFields();
    actionKey.discard(); // alteração feita pelo script: é uma submissão nova
    show(
      byId("action-selected"),
      el("span", { text: `Selecionado: ${r.source} / ${r.transaction_id} ` }),
      badge(r.status),
      action ? "" : el("span", { className: "muted", text: " (nenhuma ação manual parte de PENDENTE)" }),
    );
    byId("action-output").replaceChildren();
    actionForm.scrollIntoView({ block: "start" });
  }

  function actionPayload(action) {
    const body = {
      reason: actionForm.elements.reason.value,
      author: actionForm.elements.author.value,
    };
    if (action === "resolutions") {
      body.new_status = actionForm.elements.new_status.value;
      body.discrepancies = Array.from(actionForm.elements.discrepancies)
        .filter((box) => box.checked)
        .map((box) => box.value);
    }
    return body;
  }

  async function eventOf(resultId) {
    const result = await call(routeFor("auditEvents"));
    if (!result.ok) {
      return null;
    }
    const events = result.data.filter((e) => e.entity_id === resultId);
    return events.length ? events[events.length - 1] : null;
  }

  async function submitAction(event) {
    event.preventDefault();
    const output = byId("action-output");
    const action = actionForm.elements.action.value;
    const resultId = actionForm.elements.result_id.value.trim();
    // "." e ".." mudariam o caminho da URL (outra rota); o formato do id fica com a API (422).
    if (resultId === "" || resultId === "." || resultId === "..") {
      show(output, message("error", "Informe o result_id ou selecione um resultado na tabela."));
      return;
    }
    await busy(submitter(actionForm), async () => {
      const key = actionKey.key();
      const result = await call(routeFor(action, resultId), {
        method: "POST",
        headers: { ...JSON_HEADERS, "Idempotency-Key": key },
        body: JSON.stringify(actionPayload(action)),
      });
      actionKey.settle(result);
      if (!result.ok) {
        show(output, problem(result));
        return;
      }
      const created = result.data;
      const audit = await eventOf(created.result_id);
      show(
        output,
        message("ok", `${ACTION_TEXT[action]} registrado. O resultado original continua consultável.`, [
          el("h3", { className: "subtitle", text: "Novo resultado" }),
          definition([
            ["Chave", `${created.source} / ${created.transaction_id}`],
            ["Status", badge(created.status)],
            ["Divergências", chips(created.discrepancies)],
            ["Resultado", el("span", { className: "mono", text: created.result_id })],
            ["Anterior", el("span", { className: "mono", text: dash(created.previous_result_id) })],
          ]),
          el("h3", { className: "subtitle", text: "Evento gerado" }),
          audit
            ? definition([
                ["Tipo", audit.event_type],
                ["Transição", `${dash(audit.previous_state)} → ${audit.new_state}`],
                ["Autor", audit.author],
                ["Motivo", audit.reason],
                ["Instante (UTC)", audit.occurred_at],
                ["Correlation ID", el("span", { className: "mono", text: audit.correlation_id })],
                ["Hash", el("span", { className: "mono", text: audit.hash })],
              ])
            : el("p", { className: "muted", text: "Evento não encontrado na trilha." }),
          keyNote(key),
        ]),
      );
      await loadResults();
      await loadAudit();
    });
  }

  // ------------------------------------------------------------ 7. Auditoria

  async function loadAudit() {
    const target = byId("audit-table");
    const result = await call(routeFor("auditEvents"));
    if (!result.ok) {
      show(target, problem(result));
      return;
    }
    show(
      target,
      table(
        ["#", "Instante (UTC)", "Tipo", "Transição", "Autor", "Motivo", "Correlation ID", "Hash"],
        result.data.map((e, index) =>
          row([
            el("td", { className: "num", text: index + 1 }),
            e.occurred_at,
            e.event_type,
            el("span", {}, [
              e.previous_state === null ? el("span", { className: "muted", text: "início" }) : badge(e.previous_state),
              " → ",
              badge(e.new_state),
            ]),
            el("td", { className: "text", text: e.author }),
            el("td", { className: "text", text: dash(e.reason) }),
            idCell(e.correlation_id),
            idCell(e.hash),
          ]),
        ),
        "Nenhum evento registrado.",
      ),
    );
  }

  async function verifyChain() {
    const output = byId("audit-output");
    const result = await call(routeFor("verification"));
    if (!result.ok) {
      show(output, problem(result));
      return;
    }
    const report = result.data;
    if (report.intact) {
      show(output, message("ok", "Cadeia íntegra: todos os hashes conferem (RN-33)."));
      return;
    }
    show(
      output,
      message("error", "Cadeia com problema (RN-33).", [
        definition([
          ["Posição", report.position],
          ["Evento", el("span", { className: "mono", text: dash(report.event_id) })],
          ["Motivo", `${report.issue}: ${CHAIN_ISSUE_TEXT[report.issue] || "—"}`],
        ]),
      ]),
    );
  }

  // ------------------------------------------------------------ 8. Exportações

  async function download(route, filename) {
    const output = byId("export-output");
    const result = await call(routeFor(route), { blob: true });
    if (!result.ok) {
      show(output, problem(result));
      return;
    }
    const url = URL.createObjectURL(result.data);
    const link = el("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    // Adiado: alguns navegadores ainda leem o blob logo depois do clique.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    show(output, message("ok", `Arquivo ${filename} baixado.`));
  }

  // ------------------------------------------------------------ início

  function on(id, handler) {
    const target = byId(id);
    target.addEventListener("click", () => busy(target, handler));
  }

  contractForm.addEventListener("submit", submitContract);
  batchForm.addEventListener("submit", submitBatch);
  runForm.addEventListener("submit", submitRun);
  actionForm.addEventListener("submit", submitAction);
  actionForm.elements.action.addEventListener("change", syncResolutionFields);
  on("health-check", checkHealth);
  on("contracts-refresh", loadContracts);
  on("results-refresh", loadResults);
  on("audit-refresh", loadAudit);
  on("audit-verify", verifyChain);
  on("export-results", () => download("exportResults", "reconciliation-results.csv"));
  on("export-events", () => download("exportEvents", "audit-events.csv"));
  syncResolutionFields();

  // Uma requisição de cada vez: a página não disputa conexões do banco consigo mesma.
  (async () => {
    await checkHealth();
    await loadContracts();
    await loadResults();
    await loadAudit();
  })();
})();
