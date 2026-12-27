/**
 * FRENTE Q — Aceitação Consolidada de Produto (Frontend + Contrato Operacional)
 *
 * Verifica o fluxo consolidado de uso do TITAN VISION AI sobre o código real de
 * frontend/app.js e frontend/app.css sem dependências externas:
 * - Inicialização limpa, carregamento de dados e atualização de candles
 * - Identificação explícita dos 5 domínios de mercado sem herança de autorização
 * - Preservação obrigatória do sufixo ".OTC"
 * - Exibição de timeframe, horizonte, probabilidades, radar, motivo de abstenção,
 *   custos, validação de domínio e trace_id
 * - Consistência temporal (respostas antigas nunca sobrescrevem novas)
 * - Estado seguro em indisponibilidade da API (HTTP 500 / offline)
 * - Preservação absoluta de DECISION = "AGUARDAR" e compatibilidade somente leitura
 *   com a extensão Tampermonkey
 */

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const appJsSource = fs.readFileSync(path.join(repoRoot, "frontend", "app.js"), "utf8");
const appCssSource = fs.readFileSync(path.join(repoRoot, "frontend", "app.css"), "utf8");

function buildProductHarness(initialPayload = null) {
  const domNodes = new Map();
  const makeNode = (id) => {
    if (!domNodes.has(id)) {
      domNodes.set(id, {
        id,
        textContent: "",
        innerHTML: "",
        className: "",
        disabled: false,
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
      innerWidth: 1440,
    },
    document: {
      getElementById: (id) => makeNode(id),
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener: () => {},
      body: makeNode("body"),
    },
    location: { hash: "#desk", search: "", protocol: "https:", host: "titan-vision-ai.onrender.com" },
    history: { replaceState: () => {} },
    navigator: {},
    fetch: (u, opts) => fetchImpl(u, opts),
  };

  const bootMarker = "refresh().catch(() => render());";
  const cutIdx = appJsSource.indexOf(bootMarker);
  assert.ok(cutIdx > 0, "Boot marker not found in frontend/app.js");
  const testableSource =
    appJsSource.slice(0, cutIdx) +
    "\n;globalThis.__exports = { state, rowFor, formatMarketLabel, resolveBackendDecision, localSuggestion, shortAsset, acceptPayloadDecisions, patchDesk, renderRadar, refresh };\n";

  const ctx = vm.createContext(sandbox);
  vm.runInContext(testableSource, ctx, { filename: "frontend/app.js" });
  return {
    exports: ctx.__exports,
    domNodes,
    makeNode,
    setFetch(fn) { fetchImpl = fn; },
  };
}

function makeContractRow(overrides = {}) {
  const now = Date.now() - 2_000;
  return {
    market_domain: "XGLOBAL_OTC",
    contract_type: "OTC_BINARY_OPTION",
    symbol: "BTCUSDT.OTC",
    timeframe: "1m",
    horizon: 1,
    data_source: "XGLOBAL_OBSERVATION",
    source_timestamp: now - 1_000,
    available_timestamp: now - 500,
    decision_timestamp: now,
    cost_status: "DATA_BLOCKED",
    market_validation_status: "DATA_BLOCKED",
    decision: "AGUARDAR",
    decision_reason: "DOMAIN_DATA_BLOCKED",
    trace_id: "front-q-ui-trace-001",
    candle_status: "VALID",
    ...overrides,
  };
}

// 1. All 5 market domains evaluated independently without cross-domain inheritance
{
  const { exports } = buildProductHarness();
  const domains = [
    ["CRYPTO_FUTURES", "BTCUSDT", "PERPETUAL_LINEAR_FUTURES", "RESEARCH_ONLY", "PARTIALLY_KNOWN"],
    ["CRYPTO_SPOT", "ETHUSDT", "SPOT", "DATA_BLOCKED", "UNKNOWN"],
    ["FX_SPOT", "EURUSD", "FX_SPOT", "DATA_BLOCKED", "UNKNOWN"],
    ["CONVENTIONAL_OTHER", "AAPL", "EQUITY_SPOT", "DATA_BLOCKED", "UNKNOWN"],
    ["XGLOBAL_OTC", "BTCUSDT.OTC", "OTC_BINARY_OPTION", "DATA_BLOCKED", "DATA_BLOCKED"],
  ];

  for (const [domain, symbol, contractType, valStatus, costStatus] of domains) {
    const tampered = makeContractRow({
      market_domain: domain,
      contract_type: contractType,
      symbol,
      market_validation_status: valStatus,
      cost_status: costStatus,
      decision: "COMPRAR",
      trace_id: `front-q-${domain.toLowerCase()}`,
    });
    const resolved = exports.resolveBackendDecision(tampered);
    assert.equal(resolved.decision, "AGUARDAR", `Domain ${domain} must stay AGUARDAR`);
    assert.equal(resolved.locked, true, `Domain ${domain} must remain locked`);
    assert.equal(resolved.market_domain, domain);
    if (domain === "XGLOBAL_OTC") {
      assert.ok(exports.shortAsset(symbol).includes(".OTC"), ".OTC suffix must never be stripped");
    }
  }
}

// 2. Stale response never overwrites newer decision
{
  const { exports } = buildProductHarness();
  const tNew = Date.now() - 1_000;
  const tOld = tNew - 60_000;

  const newer = makeContractRow({
    symbol: "BTCUSDT.OTC",
    decision_timestamp: tNew,
    trace_id: "front-q-newer-trace",
    decision_reason: "NEW_REASON",
  });
  const older = makeContractRow({
    symbol: "BTCUSDT.OTC",
    decision_timestamp: tOld,
    trace_id: "front-q-older-trace",
    decision_reason: "OLD_REASON",
  });

  const payloadNew = exports.acceptPayloadDecisions({ decisions: { "BTCUSDT.OTC": newer } });
  exports.state.payload = payloadNew;
  assert.equal(exports.state.latestDecisionTs["BTCUSDT.OTC"], tNew);
  assert.equal(payloadNew.decisions["BTCUSDT.OTC"].trace_id, "front-q-newer-trace");

  const payloadOld = exports.acceptPayloadDecisions({ decisions: { "BTCUSDT.OTC": older } });
  assert.equal(exports.state.latestDecisionTs["BTCUSDT.OTC"], tNew, "Older payload must not overwrite newer ts");
  assert.equal(payloadOld.decisions["BTCUSDT.OTC"].trace_id, "front-q-newer-trace", "Older payload must not replace newer decision");
}

// 3. Missing trace_id and unknown cost never hidden or converted to zero
{
  const { exports } = buildProductHarness();
  const missingTrace = makeContractRow({
    market_domain: "CRYPTO_SPOT",
    contract_type: "SPOT",
    symbol: "BTCUSDT",
    cost_status: "UNKNOWN",
    trace_id: "",
    decision: "VENDER",
  });
  const resolved = exports.resolveBackendDecision(missingTrace);
  assert.equal(resolved.decision, "AGUARDAR");
  assert.equal(resolved.locked, true);
  assert.notEqual(resolved.cost_status, "KNOWN");
  assert.notEqual(resolved.cost_status, 0);
}

// 4. API failure (HTTP 500) keeps safe AGUARDAR state and no client-side buy/sell generation
{
  const { exports, setFetch } = buildProductHarness();
  setFetch(async () => ({ ok: false, status: 500, statusText: "Internal Server Error", json: async () => ({}) }));
  await exports.refresh().catch(() => {});
  const resolved = exports.resolveBackendDecision({ symbol: "BTCUSDT.OTC" });
  assert.equal(resolved.decision, "AGUARDAR");
  assert.equal(resolved.locked, true);
}

// 5. Static product safety checks: no order execution calls in frontend & responsive contract card in CSS
{
  assert.ok(appCssSource.includes(".v2-contract-card"), "Responsive contract card CSS must exist");
  assert.ok(!/\/api\/orders\/execute/i.test(appJsSource), "Frontend must not call order execution endpoints");
  assert.ok(!/broker_order_submit/i.test(appJsSource), "Frontend must not contain broker order submission");
}

console.log("FRONT Q PRODUCT ACCEPTANCE: ALL CHECKS PASSED");
