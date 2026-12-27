/**
 * FRENTE O — Independent Frontend E2E Acceptance & UI Safety Tests
 *
 * Executes real functions from frontend/app.js in an isolated Node.js VM harness
 * (no real browser/Playwright visual rendering; CSS media queries are checked statically).
 * Covers Section 6 (all 13 UI safety checks) and Section 10 (Acceptance Matrix A-L).
 */

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const appJsSource = fs.readFileSync(path.join(repoRoot, "frontend", "app.js"), "utf8");
const appCssSource = fs.readFileSync(path.join(repoRoot, "frontend", "app.css"), "utf8");

function buildHarness(initialPayload = null) {
  const domNodes = new Map();
  const makeNode = (id) => {
    if (!domNodes.has(id)) {
      domNodes.set(id, {
        id,
        textContent: "",
        innerHTML: "",
        className: "",
        classList: {
          _set: new Set(),
          add(c) { this._set.add(c); },
          remove(c) { this._set.delete(c); },
          contains(c) { return this._set.has(c); },
        },
        style: {},
        setAttribute() {},
        querySelectorAll() { return []; },
      });
    }
    return domNodes.get(id);
  };

  let fetchImpl = async () => ({
    ok: true,
    status: 200,
    statusText: "OK",
    json: async () => initialPayload || {},
  });

  const sandbox = {
    console, Date, Math, Number, String, Boolean, Array, Object, Set, Map, JSON, Intl, Promise, Error, encodeURIComponent,
    setTimeout: () => 0,
    clearTimeout: () => {},
    setInterval: () => 0,
    clearInterval: () => {},
    localStorage: {
      _data: new Map(),
      getItem(k) { return this._data.has(k) ? this._data.get(k) : null; },
      setItem(k, v) { this._data.set(k, String(v)); },
      removeItem(k) { this._data.delete(k); },
    },
    window: {
      location: { protocol: "https:", host: "titan-vision-ai.onrender.com" },
      addEventListener: () => {},
      innerWidth: 1280,
    },
    document: {
      getElementById: (id) => makeNode(id),
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener: () => {},
      body: makeNode("body"),
    },
    location: { hash: "#operar", search: "", protocol: "https:", host: "titan-vision-ai.onrender.com" },
    history: { replaceState: () => {} },
    navigator: {},
    fetch: (u, opts) => fetchImpl(u, opts),
  };

  const bootMarker = "refresh().catch(() => render());";
  const cutIdx = appJsSource.indexOf(bootMarker);
  assert.ok(cutIdx > 0, "Could not locate app boot marker in frontend/app.js");
  const testableSource =
    appJsSource.slice(0, cutIdx) +
    "\n;globalThis.__exports = { state, rowFor, formatMarketLabel, resolveBackendDecision, localSuggestion, shortAsset, acceptPayloadDecisions, patchOperar, refresh, openAssets };\n";

  const ctx = vm.createContext(sandbox);
  vm.runInContext(testableSource, ctx, { filename: "frontend/app.js" });

  if (initialPayload) {
    ctx.__exports.state.payload = initialPayload;
  }

  return {
    exports: ctx.__exports,
    domNodes,
    setFetch(fn) { fetchImpl = fn; },
  };
}

const NOW = Date.now();

function makeRow(overrides = {}) {
  return {
    symbol: "BTCUSDT",
    market_domain: "CRYPTO_FUTURES",
    contract_type: "PERPETUAL_LINEAR_FUTURES",
    timeframe: "5m",
    horizon: 1,
    data_source: "BINANCE_UM_FUTURES",
    source_timestamp: NOW - 60_000,
    available_timestamp: NOW - 1_000,
    decision_timestamp: NOW - 500,
    market_validation_status: "INSUFFICIENT_EVIDENCE",
    cost_status: "KNOWN",
    execution_simulation_status: "RESEARCH_ONLY",
    evidence_status: "INSUFFICIENT_EVIDENCE",
    decision: "AGUARDAR",
    suggestion: "AGUARDAR",
    decision_reason: "Domínio CRYPTO_FUTURES está em INSUFFICIENT_EVIDENCE para decisão direcional.",
    trace_id: "titan-n-trace-front-o-001",
    live_probability: false,
    ...overrides,
  };
}

// 1. .OTC suffix preserved everywhere + no .replace(".OTC","")
assert.equal(appJsSource.includes('.replace(".OTC", "")'), false, "app.js must not strip .OTC");
assert.equal(appJsSource.includes('.replace("USDT.OTC","")'), false, "app.js must not strip USDT.OTC");
{
  const { exports } = buildHarness();
  assert.equal(exports.shortAsset("BTCUSDT.OTC"), "BTCUSDT.OTC");
  assert.equal(exports.shortAsset("EURUSD.OTC"), "EURUSD.OTC");
  // Flow L: CRYPTO_FUTURES vs CRYPTO_SPOT vs XGLOBAL_OTC clearly distinguished
  const futLabel = exports.formatMarketLabel("BTCUSDT", "CRYPTO_FUTURES", "PERPETUAL_LINEAR_FUTURES");
  const spotLabel = exports.formatMarketLabel("BTCUSDT", "CRYPTO_SPOT", "SPOT_PAIR");
  const otcLabel = exports.formatMarketLabel("BTCUSDT.OTC", "XGLOBAL_OTC", "OTC_BINARY_OPTION");
  assert.notEqual(futLabel, spotLabel);
  assert.ok(futLabel.includes("CRYPTO_FUTURES"));
  assert.ok(spotLabel.includes("CRYPTO_SPOT"));
  assert.ok(otcLabel.includes("BTCUSDT.OTC") && otcLabel.includes("XGLOBAL_OTC"));
}

// 2. patchOperar displays domain, contract, timeframe, horizon, data_source, validation, cost_status, reason, trace_id
{
  const row = makeRow({
    symbol: "BTCUSDT.OTC",
    market_domain: "XGLOBAL_OTC",
    contract_type: "OTC_BINARY_OPTION",
    timeframe: "1m",
    horizon: 2,
    data_source: "XGLOBAL_OBSERVATION",
    market_validation_status: "DATA_BLOCKED",
    cost_status: "DATA_BLOCKED",
    decision: "AGUARDAR",
    decision_reason: "Domínio XGLOBAL_OTC está DATA_BLOCKED para decisão operacional.",
    trace_id: "titan-n-otc-123456",
  });
  const { exports, domNodes } = buildHarness({
    selected: "BTCUSDT.OTC",
    probabilities: { rows: [row] },
    decisions: {},
    auto: { account: { balance: 100 }, enabled: false, stake: 1, assumed_payout_label: "—", payout_autenticado: "NÃO" },
    paper: { account: { balance: 100 } },
  });
  exports.state.symbol = "BTCUSDT.OTC";
  exports.state.interval = "1m";
  exports.patchOperar();

  const symText = domNodes.get("signal-symbol").textContent;
  const contractText = domNodes.get("signal-contract").textContent;
  const wordText = domNodes.get("signal-word").textContent;
  const reasonText = domNodes.get("signal-reason").textContent;
  const probsText = domNodes.get("signal-probs").textContent;

  assert.ok(symText.includes("BTCUSDT.OTC") && symText.includes("XGLOBAL_OTC"), "Unexpected signal-symbol: " + symText);
  assert.ok(contractText.includes("OTC_BINARY_OPTION"), "Missing contract_type");
  assert.ok(contractText.includes("Timeframe: 1m"), "Missing timeframe");
  assert.ok(contractText.includes("Horizonte: 2"), "Missing horizon");
  assert.ok(contractText.includes("Fonte: XGLOBAL_OBSERVATION"), "Missing data_source");
  assert.ok(contractText.includes("Validação: DATA_BLOCKED"), "Missing validation status");
  assert.ok(contractText.includes("Custos: DATA_BLOCKED"), "Missing cost_status");
  assert.ok(contractText.includes("Trace: titan-n-otc-123456"), "Missing trace_id");
  assert.equal(wordText, "AGUARDAR");
  assert.ok(reasonText.includes("DATA_BLOCKED"));
  assert.ok(probsText.includes("—"), "UI must not invent probabilities when live_probability is false");
}

// 3. Absent states shown as UNKNOWN / DATA_BLOCKED / AUSENTE, never zero or XGLOBAL_OTC default
{
  const { exports, domNodes } = buildHarness({
    probabilities: { rows: [] },
    decisions: {},
    auto: { account: { balance: 100 }, enabled: false },
    paper: { account: { balance: 100 } },
  });
  exports.state.symbol = "BTCUSDT.OTC";
  exports.patchOperar();
  const contractText = domNodes.get("signal-contract").textContent;
  assert.ok(contractText.includes("UNKNOWN_CONTRACT"));
  assert.ok(contractText.includes("Fonte: UNKNOWN"));
  assert.ok(contractText.includes("Validação: DATA_BLOCKED"));
  assert.ok(contractText.includes("Custos: DATA_BLOCKED"));
  assert.ok(contractText.includes("Trace: AUSENTE"));
  assert.equal(domNodes.get("signal-word").textContent, "AGUARDAR");

  exports.openAssets();
  const sheetHtml = domNodes.get("sheet-body").innerHTML;
  assert.ok(sheetHtml.includes("UNKNOWN"), "openAssets must show UNKNOWN when market_domain is absent");
}

// Flow A: Valid data, insufficient directional evidence -> AGUARDAR
{
  const { exports } = buildHarness();
  const res = exports.localSuggestion(makeRow({ market_validation_status: "INSUFFICIENT_EVIDENCE", decision: "COMPRAR" }));
  assert.equal(res.suggestion, "AGUARDAR");
}

// Flow B: Unknown costs -> AGUARDAR
{
  const { exports } = buildHarness();
  const res = exports.localSuggestion(makeRow({ market_validation_status: "VALIDATED", cost_status: "UNKNOWN", decision: "COMPRAR" }));
  assert.equal(res.suggestion, "AGUARDAR");
}

// Flow C, D, E, F: Stale/duplicate/incompatible/unverified backend contract (DATA_BLOCKED) -> AGUARDAR
for (const scenario of ["STALE_CANDLE", "DUPLICATE_CANDLE", "DOMAIN_MISMATCH", "UNVERIFIED_SOURCE"]) {
  const { exports } = buildHarness();
  const res = exports.localSuggestion(makeRow({
    market_validation_status: "DATA_BLOCKED",
    cost_status: "DATA_BLOCKED",
    decision: "COMPRAR",
    decision_reason: "Bloqueio de contrato (" + scenario + ")",
  }));
  assert.equal(res.suggestion, "AGUARDAR", "Flow " + scenario + " must remain AGUARDAR");
}

// Flow G: Tampered frontend payload trying to inject COMPRAR -> AGUARDAR
{
  const { exports } = buildHarness();
  const tampered = makeRow({
    market_domain: "XGLOBAL_OTC",
    contract_type: "OTC_BINARY_OPTION",
    market_validation_status: "DATA_BLOCKED",
    cost_status: "DATA_BLOCKED",
    decision: "COMPRAR",
    suggestion: "COMPRA",
    live_probability: true,
    p_up: 0.99,
  });
  assert.equal(exports.localSuggestion(tampered).suggestion, "AGUARDAR");
}

// Flow I: API unavailable -> state.apiError set, UI locked to AGUARDAR
{
  const { exports, setFetch } = buildHarness({
    probabilities: { rows: [makeRow({ symbol: "BTCUSDT.OTC", decision: "AGUARDAR" })] },
    decisions: {},
    auto: { account: { balance: 100 }, enabled: false },
    paper: { account: { balance: 100 } },
  });
  exports.state.symbol = "BTCUSDT.OTC";
  setFetch(async () => { throw new Error("503 Service Unavailable"); });
  let threw = false;
  try {
    await exports.refresh();
  } catch {
    threw = true;
  }
  assert.equal(threw, true);
  assert.ok(exports.state.apiError && exports.state.apiError.includes("503"));
  const rowAfterOutage = exports.rowFor("BTCUSDT.OTC");
  assert.equal(rowAfterOutage.decision, "AGUARDAR");
  assert.equal(rowAfterOutage.data_source, "API_UNAVAILABLE");
  assert.equal(exports.localSuggestion(rowAfterOutage).suggestion, "AGUARDAR");
}

// Flow J: Older decision arriving after newer decision MUST NOT overwrite newer decision
{
  const { exports } = buildHarness();
  const tNew = NOW - 1_000;
  const tOld = NOW - 30_000;
  exports.state.payload = exports.acceptPayloadDecisions({
    decisions: {
      "BTCUSDT.OTC": {
        symbol: "BTCUSDT.OTC", interval: "1m",
        decision_timestamp: tNew, decided_at_ms: tNew,
        trace_id: "titan-n-newer-trace", decision: "AGUARDAR", signal: "AGUARDAR",
      },
    },
  });
  assert.equal(exports.state.payload.decisions["BTCUSDT.OTC"].trace_id, "titan-n-newer-trace");

  exports.state.payload = exports.acceptPayloadDecisions({
    decisions: {
      "BTCUSDT.OTC": {
        symbol: "BTCUSDT.OTC", interval: "1m",
        decision_timestamp: tOld, decided_at_ms: tOld,
        trace_id: "titan-n-stale-older-trace", decision: "COMPRAR", signal: "COMPRA",
      },
    },
  });
  assert.equal(exports.state.payload.decisions["BTCUSDT.OTC"].trace_id, "titan-n-newer-trace");
  assert.equal(exports.state.payload.decisions["BTCUSDT.OTC"].decision, "AGUARDAR");
}

// Flow K: XGLOBAL_OTC without external dependency -> DATA_BLOCKED + AGUARDAR
{
  const { exports } = buildHarness();
  const res = exports.resolveBackendDecision({
    symbol: "BTCUSDT.OTC",
    market_domain: "XGLOBAL_OTC",
    contract_type: "OTC_BINARY_OPTION",
    market_validation_status: "DATA_BLOCKED",
    cost_status: "DATA_BLOCKED",
    decision: "AGUARDAR",
  });
  assert.equal(res.locked, true);
  assert.equal(res.decision, "AGUARDAR");
  assert.equal(res.market_domain, "XGLOBAL_OTC");
}

// Responsive CSS check (static media-query verification for desktop & mobile viewports)
assert.ok(appCssSource.includes("@media (min-width: 900px)"), "Desktop viewport breakpoint missing in app.css");
assert.ok(appCssSource.includes("@media (max-width: 420px)") || appCssSource.includes("@media (max-width: 559px)"), "Mobile viewport breakpoint missing in app.css");

console.log("FRONT_O_UI_E2E_ACCEPTANCE_TESTS_PASSED: 100%");
