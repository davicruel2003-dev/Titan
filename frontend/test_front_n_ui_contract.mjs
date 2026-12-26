import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const appJsPath = path.resolve(path.dirname(new URL(import.meta.url).pathname), "app.js");
const src = fs.readFileSync(appJsPath, "utf8");

// 1. Source-level guarantee: no .OTC stripping anywhere in frontend/app.js
assert.equal(src.includes('.replace(".OTC", "")'), false, 'frontend/app.js must never strip ".OTC"');
assert.equal(src.includes('.replace("USDT.OTC","")'), false, 'frontend/app.js must never strip "USDT.OTC"');

// 2. Load the real pure functions from frontend/app.js in an isolated VM without running browser bootRoute()
const cutIdx = src.indexOf("function axisTime(");
assert.ok(cutIdx > 0, "Expected axisTime anchor in frontend/app.js");
const slice = src.slice(0, cutIdx);

const sandbox = {
  console,
  Date,
  Math,
  Number,
  String,
  Set,
  Map,
  Array,
  Object,
  localStorage: { getItem: () => null, setItem: () => {} },
  document: { getElementById: () => null },
  window: { location: { protocol: "http:", host: "127.0.0.1:8000" } },
};
vm.createContext(sandbox);
vm.runInContext(
  slice + "\nthis.__exports = { shortAsset, formatMarketLabel, resolveBackendDecision, localSuggestion, rowFor, state };",
  sandbox
);

const { shortAsset, formatMarketLabel, resolveBackendDecision, localSuggestion, rowFor, state } = sandbox.__exports;

// Scenario 6 & 21: .OTC preserved and market labels distinguish all contracts clearly
assert.equal(shortAsset("BTCUSDT.OTC"), "BTCUSDT.OTC");
assert.equal(shortAsset("EURUSD.OTC"), "EURUSD.OTC");
assert.equal(formatMarketLabel("BTCUSDT", "CRYPTO_FUTURES"), "BTCUSDT — CRYPTO_FUTURES");
assert.equal(formatMarketLabel("BTCUSDT", "CRYPTO_SPOT"), "BTCUSDT — CRYPTO_SPOT");
assert.equal(formatMarketLabel("BTCUSD.OTC", "XGLOBAL_OTC"), "BTCUSD.OTC — XGLOBAL_OTC");
assert.equal(
  formatMarketLabel("BTCUSDT.OTC", "XGLOBAL_OTC", "OTC_BINARY_OPTION"),
  "BTCUSDT.OTC — XGLOBAL_OTC (OTC_BINARY_OPTION)"
);

// UI must never reinterpret or override backend AGUARDAR / DATA_BLOCKED / RESEARCH_ONLY / UNKNOWN cost
for (const blockedCase of [
  { market_domain: "XGLOBAL_OTC", contract_type: "OTC_BINARY_OPTION", market_validation_status: "DATA_BLOCKED", cost_status: "DATA_BLOCKED", decision: "AGUARDAR", suggestion: "COMPRA", live_probability: true, p_up: 0.99 },
  { market_domain: "CRYPTO_FUTURES", contract_type: "PERPETUAL_LINEAR_FUTURES", market_validation_status: "RESEARCH_ONLY", cost_status: "KNOWN", decision: "COMPRAR", suggestion: "COMPRA", live_probability: true, p_up: 0.99 },
  { market_domain: "CRYPTO_FUTURES", contract_type: "PERPETUAL_LINEAR_FUTURES", market_validation_status: "INSUFFICIENT_EVIDENCE", cost_status: "KNOWN", decision: "COMPRAR", suggestion: "COMPRA", live_probability: true, p_up: 0.99 },
  { market_domain: "CRYPTO_SPOT", contract_type: "SPOT_EXCHANGE", market_validation_status: "VALIDATED", cost_status: "UNKNOWN", decision: "COMPRAR", suggestion: "COMPRA", live_probability: true, p_up: 0.99 },
  { market_domain: "CRYPTO_SPOT", contract_type: "SPOT_EXCHANGE", market_validation_status: "VALIDATED", cost_status: "PARTIALLY_KNOWN", decision: "VENDER", suggestion: "VENDA", live_probability: true, p_up: 0.01 },
  { market_domain: "", contract_type: "OTC_BINARY_OPTION", market_validation_status: "VALIDATED", cost_status: "KNOWN", decision: "COMPRAR", suggestion: "COMPRA", live_probability: true, p_up: 0.99 },
  { market_domain: "XGLOBAL_OTC", contract_type: "", market_validation_status: "VALIDATED", cost_status: "KNOWN", decision: "COMPRAR", suggestion: "COMPRA", live_probability: true, p_up: 0.99 },
]) {
  const res = resolveBackendDecision(blockedCase);
  assert.equal(res.decision, "AGUARDAR", "resolveBackendDecision must force AGUARDAR");
  assert.equal(res.locked, true, "resolveBackendDecision must lock blocked cases");
  const sug = localSuggestion(blockedCase);
  assert.equal(sug.suggestion, "AGUARDAR", "localSuggestion must never override backend block");
  assert.ok(sug.reason && sug.reason.length > 5, "decision_reason must be explainable");
}

// Scenario 20: Complete canonical contract arriving via state.payload -> rowFor()
const nowMs = Date.now();
state.interval = "1m";
state.payload = {
  probabilities: {
    rows: [
      {
        symbol: "BTCUSDT.OTC",
        interval: "1m",
        market_domain: "XGLOBAL_OTC",
        contract_type: "OTC_BINARY_OPTION",
        cost_status: "DATA_BLOCKED",
        market_validation_status: "DATA_BLOCKED",
        execution_simulation_status: "DATA_BLOCKED",
        evidence_status: "DATA_BLOCKED",
        decision: "AGUARDAR",
        decision_reason: "Domínio XGLOBAL_OTC está DATA_BLOCKED.",
        trace_id: "titan-n-ui-test-01",
      },
    ],
  },
  decisions: {
    "BTCUSDT.OTC": {
      symbol: "BTCUSDT.OTC",
      interval: "1m",
      decided_at_ms: nowMs - 1000,
      p_up: 0.72,
      p_down: 0.28,
      signal: "AGUARDAR",
      decision: "AGUARDAR",
      decision_reason: "Domínio XGLOBAL_OTC está DATA_BLOCKED para decisão operacional.",
      market_domain: "XGLOBAL_OTC",
      contract_type: "OTC_BINARY_OPTION",
      cost_status: "DATA_BLOCKED",
      market_validation_status: "DATA_BLOCKED",
      execution_simulation_status: "DATA_BLOCKED",
      evidence_status: "DATA_BLOCKED",
      data_source: "LIVE_WS",
      source_timestamp: nowMs - 60000,
      available_timestamp: nowMs - 1000,
      decision_timestamp: nowMs - 1000,
      horizon: 1,
      timeframe: "1m",
      trace_id: "titan-n-ui-test-01",
    },
  },
};

const hydrated = rowFor("BTCUSDT.OTC");
assert.equal(hydrated.symbol, "BTCUSDT.OTC");
assert.equal(hydrated.market_domain, "XGLOBAL_OTC");
assert.equal(hydrated.contract_type, "OTC_BINARY_OPTION");
assert.equal(hydrated.cost_status, "DATA_BLOCKED");
assert.equal(hydrated.market_validation_status, "DATA_BLOCKED");
assert.equal(hydrated.decision, "AGUARDAR");
assert.equal(hydrated.trace_id, "titan-n-ui-test-01");
assert.equal(localSuggestion(hydrated).suggestion, "AGUARDAR");

console.log("FRONT_N_UI_CONTRACT_TESTS_PASSED: 100%");
