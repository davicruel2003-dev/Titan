// Frente P — Testes de Resiliência do Frontend (Cenários A–P), Consistência Temporal, Segurança e 5 Domínios
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const appJsPath = path.resolve(process.cwd(), "frontend/app.js");
const appCode = fs.readFileSync(appJsPath, "utf8");

function makeNode(id) {
  const classes = new Set();
  return {
    id,
    textContent: "",
    innerHTML: "",
    className: "",
    style: { setProperty() {} },
    dataset: {},
    scrollLeft: 0,
    onclick: null,
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, force) => (force ? classes.add(c) : classes.delete(c)),
      contains: (c) => classes.has(c),
    },
    querySelectorAll: () => [],
    addEventListener: () => {},
    setAttribute: () => {},
  };
}

function createHarness(fetchImpl) {
  const nodes = new Map();
  const getEl = (id) => {
    if (!nodes.has(id)) nodes.set(id, makeNode(id));
    return nodes.get(id);
  };
  const sandbox = {
    console,
    Date,
    Math,
    Number,
    String,
    Boolean,
    Array,
    Object,
    Set,
    Map,
    JSON,
    Intl,
    Promise,
    Error,
    encodeURIComponent,
    setTimeout,
    clearTimeout,
    setInterval: () => 0,
    clearInterval: () => {},
    requestAnimationFrame: (fn) => fn(),
    fetch: fetchImpl || (async () => ({ ok: true, status: 200, json: async () => ({}) })),
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    history: { replaceState: () => {} },
    location: { protocol: "http:", host: "127.0.0.1:8000", hash: "#operar", pathname: "/" },
    navigator: { serviceWorker: null },
    EventSource: class { close() {} addEventListener() {} },
    WebSocket: class { close() {} },
    document: {
      getElementById: getEl,
      querySelectorAll: () => [],
      querySelector: () => null,
      createElement: () => makeNode("dyn"),
      addEventListener: () => {},
      hidden: false,
    },
    window: {
      innerWidth: 1440,
      innerHeight: 900,
      addEventListener: () => {},
      matchMedia: () => ({ matches: true }),
      LightweightCharts: null,
    },
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  // Prevent auto-boot side effects at bottom of app.js
  const trimmed = appCode.replace(/bootRoute\(\);[\s\S]*$/, "");
  vm.runInContext(trimmed + "\nglobalThis.state = state;\n", sandbox);
  return { sandbox, nodes, getEl };
}

function makeDecision(overrides = {}) {
  const now = Date.now();
  return {
    symbol: "BTCUSDT.OTC",
    market_domain: "XGLOBAL_OTC",
    contract_type: "OTC_BINARY_OPTION",
    timeframe: "1m",
    interval: "1m",
    horizon: 1,
    data_source: "XGLOBAL_OBSERVATION",
    source_timestamp: now - 2000,
    available_timestamp: now - 1500,
    decision_timestamp: now - 1000,
    decided_at_ms: now - 1000,
    market_validation_status: "DATA_BLOCKED",
    cost_status: "DATA_BLOCKED",
    execution_simulation_status: "DATA_BLOCKED",
    evidence_status: "DATA_BLOCKED",
    candle_status: "VALID",
    decision: "AGUARDAR",
    signal: "AGUARDAR",
    suggestion: "AGUARDAR",
    decision_reason: "AGUARDAR — XGLOBAL_OTC bloqueado por ausência de custos conhecidos.",
    p_up: 0.51,
    p_down: 0.49,
    trace_id: "titan-p-trace-001",
    ...overrides,
  };
}

function makeStatePayload(decOverrides = {}) {
  const dec = makeDecision(decOverrides);
  return {
    selected: dec.symbol,
    decisions: { [dec.symbol]: dec },
    probabilities: { rows: [dec] },
    paper: { account: { balance: 20, wins: 0, losses: 0 }, open_trades: [], closed_trades: [] },
    auto: { enabled: false, portfolio_mode: "10_ATIVOS", account: { balance: 20, wins: 0, losses: 0 }, open_trades: [], closed_trades: [] },
    scanner: { ranked: [{ symbol: dec.symbol, verdict: dec.decision, consensus: 0.5 }] },
    log: [],
    safety: { REAL_ORDERS: 0, LIVE_EXECUTION: "DISABLED" },
  };
}

async function run() {
  const results = {};

  // Scenario A: API responde normalmente
  {
    const payload = makeStatePayload();
    const { sandbox, getEl } = createHarness(async (url) => ({
      ok: true,
      status: 200,
      json: async () => (url.includes("/api/candles") ? { candles: [] } : payload),
    }));
    await sandbox.refresh();
    sandbox.patchOperar();
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    assert.equal(getEl("signal-word").textContent, "AGUARDAR");
    assert.ok(getEl("desk-market-info").textContent.includes("BTCUSDT.OTC"));
    assert.ok(getEl("desk-trace-id").textContent.includes("titan-p-trace-001"));
    results.A = "PASS";
  }

  // Scenario B: API retorna HTTP 500
  {
    const { sandbox, getEl } = createHarness(async () => ({
      ok: false,
      status: 500,
      json: async () => ({ detail: "Internal Server Error" }),
    }));
    await assert.rejects(() => sandbox.refresh());
    sandbox.patchOperar();
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    assert.equal(getEl("signal-word").textContent, "AGUARDAR");
    assert.equal(getEl("desk-data-source").textContent, "API_UNAVAILABLE");
    assert.equal(getEl("desk-trace-id").textContent, "AUSENTE");
    results.B = "PASS";
  }

  // Scenario C: API não responde (network failure)
  {
    const { sandbox, getEl } = createHarness(async () => {
      throw new Error("ECONNREFUSED");
    });
    await assert.rejects(() => sandbox.refresh());
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    assert.ok(getEl("desk-abstention-reason").textContent.includes("API indisponível"));
    results.C = "PASS";
  }

  // Scenario D: API responde com atraso
  {
    const payload = makeStatePayload({ trace_id: "titan-p-delayed-001" });
    const { sandbox, getEl } = createHarness(async (url) => {
      await new Promise((r) => setTimeout(r, 80));
      return { ok: true, status: 200, json: async () => (url.includes("/api/candles") ? { candles: [] } : payload) };
    });
    const p = sandbox.refresh();
    await p;
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    assert.equal(getEl("desk-trace-id").textContent, "titan-p-delayed-001");
    results.D = "PASS";
  }

  // Scenario E: Resposta antiga chega depois da nova (simultaneous out-of-order + acceptPayloadDecisions)
  {
    const now = Date.now();
    const older = makeStatePayload({ decision_timestamp: now - 20_000, decided_at_ms: now - 20_000, trace_id: "trace-older" });
    const newer = makeStatePayload({ decision_timestamp: now - 1_000, decided_at_ms: now - 1_000, trace_id: "trace-newer" });
    let call = 0;
    const { sandbox, getEl } = createHarness(async (url) => {
      if (url.includes("/api/candles")) return { ok: true, status: 200, json: async () => ({ candles: [] }) };
      call += 1;
      if (call === 1) {
        await new Promise((r) => setTimeout(r, 120));
        return { ok: true, status: 200, json: async () => older };
      }
      await new Promise((r) => setTimeout(r, 20));
      return { ok: true, status: 200, json: async () => newer };
    });
    const r1 = sandbox.refresh();
    const r2 = sandbox.refresh();
    await Promise.all([r1, r2]);
    assert.equal(getEl("desk-trace-id").textContent, "trace-newer");
    // Also test direct acceptPayloadDecisions with older timestamp
    const merged = sandbox.acceptPayloadDecisions(older);
    assert.equal(merged.decisions["BTCUSDT.OTC"].trace_id, "trace-newer");
    results.E = "PASS";
  }

  // Scenario F: Payload sem trace_id
  {
    const { sandbox, getEl } = createHarness();
    sandbox.state.payload = sandbox.acceptPayloadDecisions(makeStatePayload({ trace_id: "", decision: "COMPRAR", market_validation_status: "VALIDATED", cost_status: "KNOWN" }));
    sandbox.renderDesk();
    sandbox.patchOperar();
    assert.equal(getEl("desk-trace-id").textContent, "AUSENTE");
    assert.ok(getEl("signal-contract").textContent.includes("Trace: AUSENTE"));
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    results.F = "PASS";
  }

  // Scenario G: Payload sem market_domain
  {
    const { sandbox, getEl } = createHarness();
    sandbox.state.payload = sandbox.acceptPayloadDecisions(makeStatePayload({ market_domain: "" }));
    sandbox.renderDesk();
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    assert.equal(getEl("desk-domain-validation").textContent, "DATA_BLOCKED");
    results.G = "PASS";
  }

  // Scenario H: Payload sem cost_status
  {
    const { sandbox, getEl } = createHarness();
    sandbox.state.payload = sandbox.acceptPayloadDecisions(makeStatePayload({ cost_status: "" }));
    sandbox.renderDesk();
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    assert.equal(getEl("desk-cost-status").textContent, "DATA_BLOCKED");
    assert.ok(!getEl("desk-cost-status").textContent.includes("0"));
    results.H = "PASS";
  }

  // Scenario I: Payload com símbolo .OTC
  {
    const { sandbox, getEl } = createHarness();
    sandbox.state.payload = sandbox.acceptPayloadDecisions(makeStatePayload({ symbol: "EURUSD.OTC" }));
    sandbox.state.symbol = "EURUSD.OTC";
    sandbox.renderDesk();
    assert.ok(getEl("desk-market-info").textContent.includes("EURUSD.OTC"));
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    results.I = "PASS";
  }

  // Scenario J: Payload com domínio incompatível (.OTC em CRYPTO_SPOT)
  {
    const { sandbox } = createHarness();
    const guard = sandbox.resolveBackendDecision(makeDecision({
      symbol: "BTCUSDT.OTC",
      market_domain: "CRYPTO_SPOT",
      contract_type: "SPOT",
      market_validation_status: "VALIDATED",
      cost_status: "KNOWN",
      decision: "COMPRAR",
    }));
    assert.equal(guard.locked, true);
    assert.equal(guard.decision, "AGUARDAR");
    assert.equal(guard.market_validation_status, "DATA_BLOCKED");
    results.J = "PASS";
  }

  // Scenario K: Payload com custos desconhecidos
  {
    const { sandbox } = createHarness();
    const guard = sandbox.resolveBackendDecision(makeDecision({
      symbol: "BTCUSDT",
      market_domain: "CRYPTO_FUTURES",
      contract_type: "PERPETUAL_FUTURES",
      market_validation_status: "VALIDATED",
      cost_status: "UNKNOWN",
      decision: "COMPRAR",
    }));
    assert.equal(guard.locked, true);
    assert.equal(guard.decision, "AGUARDAR");
    assert.equal(guard.cost_status, "UNKNOWN");
    results.K = "PASS";
  }

  // Scenario L: Payload com decision adulterada para COMPRAR
  {
    const { sandbox, getEl } = createHarness();
    sandbox.state.payload = sandbox.acceptPayloadDecisions(makeStatePayload({ decision: "COMPRAR", signal: "COMPRA" }));
    sandbox.state.radar = [makeDecision({ decision: "COMPRAR", signal: "COMPRA" })];
    sandbox.renderDesk();
    sandbox.renderRadar();
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    assert.ok(!getEl("view-radar").innerHTML.includes("<em>COMPRAR</em>"));
    results.L = "PASS";
  }

  // Scenario M: Payload com decision adulterada para VENDER
  {
    const { sandbox, getEl } = createHarness();
    sandbox.state.payload = sandbox.acceptPayloadDecisions(makeStatePayload({ decision: "VENDER", signal: "VENDA" }));
    sandbox.state.radar = [makeDecision({ decision: "VENDER", signal: "VENDA" })];
    sandbox.renderDesk();
    sandbox.renderRadar();
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    assert.ok(!getEl("view-radar").innerHTML.includes("<em>VENDER</em>"));
    results.M = "PASS";
  }

  // Scenario N: Candle atrasado (STALE)
  {
    const { sandbox } = createHarness();
    const guard = sandbox.resolveBackendDecision(makeDecision({
      candle_status: "STALE",
      decision_reason: "",
      market_validation_status: "VALIDATED",
      cost_status: "KNOWN",
      decision: "COMPRAR",
    }));
    assert.equal(guard.locked, true);
    assert.equal(guard.decision, "AGUARDAR");
    assert.ok(guard.reason.includes("STALE"));
    results.N = "PASS";
  }

  // Scenario O: Candle duplicado (DUPLICATE)
  {
    const { sandbox } = createHarness();
    const guard = sandbox.resolveBackendDecision(makeDecision({
      candle_status: "DUPLICATE",
      decision_reason: "",
      market_validation_status: "VALIDATED",
      cost_status: "KNOWN",
      decision: "VENDER",
    }));
    assert.equal(guard.locked, true);
    assert.equal(guard.decision, "AGUARDAR");
    assert.ok(guard.reason.includes("DUPLICATE"));
    results.O = "PASS";
  }

  // Scenario P: Atualização repetida do mesmo ativo
  {
    const { sandbox, getEl } = createHarness();
    const now = Date.now();
    for (let i = 0; i < 5; i++) {
      const p = makeStatePayload({ decision_timestamp: now - 5000 + i * 500, decided_at_ms: now - 5000 + i * 500, trace_id: `trace-rep-${i}` });
      sandbox.state.payload = sandbox.acceptPayloadDecisions(p);
      sandbox.renderDesk();
    }
    assert.equal(getEl("desk-trace-id").textContent, "trace-rep-4");
    assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
    results.P = "PASS";
  }

  // Section 6: Temporal Consistency Audit of acceptPayloadDecisions()
  {
    const { sandbox } = createHarness();
    const now = Date.now();

    // 1. Valid initial decision
    const p1 = makeStatePayload({ decision_timestamp: now - 5000, decided_at_ms: now - 5000, trace_id: "t-valid-1" });
    sandbox.state.payload = sandbox.acceptPayloadDecisions(p1);
    assert.equal(sandbox.state.payload.decisions["BTCUSDT.OTC"].trace_id, "t-valid-1");

    // 2. Missing timestamp must NOT overwrite valid previous decision
    const pMissing = makeStatePayload({ decision_timestamp: null, decided_at_ms: null, trace_id: "t-missing" });
    const mMissing = sandbox.acceptPayloadDecisions(pMissing);
    assert.equal(mMissing.decisions["BTCUSDT.OTC"].trace_id, "t-valid-1");

    // 3. Invalid timestamp must NOT overwrite valid previous decision
    const pInvalid = makeStatePayload({ decision_timestamp: "not-a-timestamp", decided_at_ms: "bad", trace_id: "t-invalid" });
    const mInvalid = sandbox.acceptPayloadDecisions(pInvalid);
    assert.equal(mInvalid.decisions["BTCUSDT.OTC"].trace_id, "t-valid-1");

    // 4. Future timestamp must NOT overwrite valid previous decision AND must NOT poison latestDecisionTs
    const pFuture = makeStatePayload({ decision_timestamp: now + 600_000, decided_at_ms: now + 600_000, trace_id: "t-future" });
    const mFuture = sandbox.acceptPayloadDecisions(pFuture);
    assert.equal(mFuture.decisions["BTCUSDT.OTC"].trace_id, "t-valid-1");
    assert.equal(sandbox.state.latestDecisionTs["BTCUSDT.OTC"], now - 5000);

    // 5. Subsequent valid newer decision still accepted (proves no clock poisoning)
    const pNewer = makeStatePayload({ decision_timestamp: now - 1000, decided_at_ms: now - 1000, trace_id: "t-valid-2" });
    sandbox.state.payload = sandbox.acceptPayloadDecisions(pNewer);
    assert.equal(sandbox.state.payload.decisions["BTCUSDT.OTC"].trace_id, "t-valid-2");

    // 6. Missing timestamp on brand new symbol produces safe AGUARDAR + DATA_BLOCKED with explicit reason
    const pNewMissing = {
      decisions: {
        "ETHUSDT.OTC": makeDecision({ symbol: "ETHUSDT.OTC", decision_timestamp: null, decided_at_ms: null, decision: "COMPRAR" }),
      },
    };
    const mNewMissing = sandbox.acceptPayloadDecisions(pNewMissing);
    assert.equal(mNewMissing.decisions["ETHUSDT.OTC"].decision, "AGUARDAR");
    assert.equal(mNewMissing.decisions["ETHUSDT.OTC"].market_validation_status, "DATA_BLOCKED");
    assert.ok(mNewMissing.decisions["ETHUSDT.OTC"].decision_reason.includes("ausente"));

    // 7. Timeframe change accepted cleanly
    const pTf5m = makeStatePayload({ timeframe: "5m", interval: "5m", decision_timestamp: now - 2000, decided_at_ms: now - 2000, trace_id: "t-tf-5m" });
    sandbox.state.payload = sandbox.acceptPayloadDecisions(pTf5m);
    assert.equal(sandbox.state.payload.decisions["BTCUSDT.OTC"].trace_id, "t-tf-5m");

    // 8. Domain change accepted cleanly (no stale contamination)
    const pDom = makeStatePayload({ symbol: "BTCUSDT", market_domain: "CRYPTO_SPOT", contract_type: "SPOT", decision_timestamp: now - 1500, decided_at_ms: now - 1500, trace_id: "t-dom-spot" });
    sandbox.state.payload = sandbox.acceptPayloadDecisions(pDom);
    assert.equal(sandbox.state.payload.decisions["BTCUSDT"].market_domain, "CRYPTO_SPOT");
  }

  // Section 9: All 5 market domains individually tested
  {
    const { sandbox, getEl } = createHarness();
    const domains = [
      { symbol: "BTCUSDT", market_domain: "CRYPTO_FUTURES", contract_type: "PERPETUAL_FUTURES", cost_status: "UNKNOWN", market_validation_status: "INSUFFICIENT_EVIDENCE" },
      { symbol: "BTCUSDT", market_domain: "CRYPTO_SPOT", contract_type: "SPOT", cost_status: "UNKNOWN", market_validation_status: "INSUFFICIENT_EVIDENCE" },
      { symbol: "EURUSD", market_domain: "FX_SPOT", contract_type: "FX_SPOT", cost_status: "DATA_BLOCKED", market_validation_status: "DATA_BLOCKED" },
      { symbol: "XAUUSD", market_domain: "CONVENTIONAL_OTHER", contract_type: "CONVENTIONAL_SPOT", cost_status: "DATA_BLOCKED", market_validation_status: "DATA_BLOCKED" },
      { symbol: "BTCUSDT.OTC", market_domain: "XGLOBAL_OTC", contract_type: "OTC_BINARY_OPTION", cost_status: "DATA_BLOCKED", market_validation_status: "DATA_BLOCKED" },
    ];
    for (const d of domains) {
      sandbox.state.symbol = d.symbol;
      sandbox.state.payload = sandbox.acceptPayloadDecisions(makeStatePayload({ ...d, trace_id: `trace-${d.market_domain}`, decision: "COMPRAR" }));
      sandbox.renderDesk();
      assert.equal(getEl("desk-decision-badge").textContent, "AGUARDAR");
      assert.ok(getEl("desk-market-info").textContent.includes(d.market_domain));
      assert.ok(getEl("desk-market-info").textContent.includes(d.contract_type));
      assert.equal(getEl("desk-trace-id").textContent, `trace-${d.market_domain}`);
      if (d.market_domain === "CRYPTO_SPOT") {
        assert.ok(!getEl("desk-market-info").textContent.includes("CRYPTO_FUTURES"));
      }
      if (d.market_domain === "CRYPTO_FUTURES") {
        assert.ok(!getEl("desk-market-info").textContent.includes("CRYPTO_SPOT"));
      }
    }
  }

  console.log("FRONT_P_RESILIENCE_SCENARIOS:", JSON.stringify(results));
  console.log("FRONT_P_FRONTEND_RESILIENCE_TESTS_PASSED: 100%");
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
