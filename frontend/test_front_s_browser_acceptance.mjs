// Frente S — Validação Real em Google Chrome (CDP nativo) de Integridade de Runtime,
// Atualização Contínua, Concorrência, Respostas Fora de Ordem, Erro HTTP 500 e 3 Viewports.
// Viewports obrigatórios: 1440x900, 390x844, 360x740. Zero dependências externas.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

const FRONTEND_DIR = path.resolve(process.cwd(), "frontend");
const SCREENSHOT_DIR = process.env.FRONT_S_SCREENSHOT_DIR || "";

function findChromeBinary() {
  const candidates = [
    process.env.CHROME_BIN,
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
  ].filter(Boolean);
  for (const bin of candidates) {
    try {
      const resolved = bin.startsWith("/") ? (fs.existsSync(bin) ? bin : "") : execFileSync("which", [bin], { encoding: "utf8" }).trim();
      if (resolved && fs.existsSync(resolved)) return resolved;
    } catch {}
  }
  return null;
}

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".webmanifest": "application/manifest+json",
};

function makeFixtureCandles(tf, count = 48, basePrice = 68200, endOffsetMs = 0) {
  const tfMs = tf === "M15" ? 900_000 : tf === "M5" ? 300_000 : 60_000;
  const start = Date.now() - count * tfMs - 10_000 + endOffsetMs;
  const out = [];
  for (let i = 0; i < count; i++) {
    const wave = Math.sin(i * 0.65) * 1.6;
    const base = basePrice + i * (tf === "M15" ? 18 : tf === "M5" ? 11 : 6) + wave * 12;
    const prev = basePrice + Math.max(0, i - 1) * (tf === "M15" ? 18 : tf === "M5" ? 11 : 6) + Math.sin(Math.max(0, i - 1) * 0.65) * 19.2;
    const high = Math.max(prev, base) + 14;
    const low = Math.min(prev, base) - 14;
    out.push({
      open_time_ms: start + i * tfMs,
      close_time_ms: start + (i + 1) * tfMs,
      open: Number(prev.toFixed(2)),
      high: Number(high.toFixed(2)),
      low: Number(low.toFixed(2)),
      close: Number(base.toFixed(2)),
      volume: 100 + i * 3,
      is_closed: true,
    });
  }
  return out;
}

function buildVisualFixture(symbol, tf, opts = {}) {
  const domain = opts.domain || (symbol.endsWith(".OTC") ? "XGLOBAL_OTC" : "CRYPTO_FUTURES");
  const traceId = opts.traceId || ("titan-s-" + symbol.replace(/[^A-Z0-9]/gi, "") + "-" + tf + "-" + (opts.seq || 1));
  if (opts.insufficient) {
    return {
      layer_version: "front-r-visual-v1",
      calculation_version: "front-r-visual-v1",
      analysis_id: "vis-" + traceId,
      symbol,
      timeframe: tf,
      market_domain: domain,
      contract_type: domain === "XGLOBAL_OTC" ? "OTC_BINARY_OPTION" : "PERPETUAL_FUTURES",
      trace_id: traceId,
      data_timestamp: null,
      candles_used: 0,
      data_quality_status: "INSUFFICIENT_DATA",
      update_status: "UNAVAILABLE",
      unavailable_reason: "INSUFFICIENT_DATA: menos de 12 candles fechados.",
      observability: {
        analysis_id: "vis-" + traceId,
        trace_id: traceId,
        symbol,
        timeframe: tf,
        market_domain: domain,
        data_timestamp: null,
        candles_used: 0,
        data_quality_status: "INSUFFICIENT_DATA",
        calculation_version: "front-r-visual-v1",
        update_status: "UNAVAILABLE",
        unavailable_reason: "INSUFFICIENT_DATA: menos de 12 candles fechados.",
      },
      decision: "AGUARDAR",
      render_target: "TITAN_INTERNAL_UI_ONLY",
      xglobal_injection: false,
      visualization: {
        render_target: "TITAN_INTERNAL_UI_ONLY",
        candles: [],
        overlays: {
          moving_averages: { ema_9: [], ema_21: [], sma_50: [] },
          trend_channel: { upper: [], middle: [], lower: [] },
          swings: { swing_highs: [], swing_lows: [], support_levels: [], resistance_levels: [] },
        },
      },
      causal_features: {
        data_quality: { status: "INSUFFICIENT_DATA", closed_count: 0, issues: ["INSUFFICIENT_DATA"] },
        r4_scanner: {
          status: "INSUFFICIENT_DATA",
          trend: "INSUFFICIENT_DATA",
          market_regime: "INSUFFICIENT_DATA",
          slope_bps_per_bar: null,
          volatility_bps: null,
          price_structure: "INSUFFICIENT_DATA",
          nearest_support_bps: null,
          nearest_resistance_bps: null,
          alignment_status: "INSUFFICIENT_DATA",
          wait_conditions: ["Qualidade de dados insuficiente (INSUFFICIENT_DATA: 0 candles fechados)."],
        },
        r5_explanation: {
          symbol,
          timeframe: tf,
          market_domain: domain,
          cost_status: "DATA_BLOCKED",
          trace_id: traceId,
          identified_elements: [],
          agreeing_elements: [],
          diverging_elements: ["Sem alinhamento direcional entre os elementos visuais disponíveis."],
          missing_data: ["Candles fechados insuficientes."],
          blocking_conditions: ["Camada visual é estritamente descritiva/explicativa."],
          why_aguardar: "AGUARDAR em " + symbol + " (" + tf + " · " + domain + "): dados insuficientes.",
        },
      },
      predictive_influence: { predictive_influence_authorized: false },
    };
  }

  const basePrice = symbol.startsWith("ETH") ? 3200 : 68200;
  const count = opts.count || 48;
  const candles = makeFixtureCandles(tf, count, basePrice, opts.endOffsetMs || 0);
  const lastTs = opts.overrideDataTs != null ? opts.overrideDataTs : candles[candles.length - 1].close_time_ms;
  const ema9 = candles.slice(8).map((c, idx) => ({ index: idx + 8, open_time_ms: c.open_time_ms, value: Number((c.close - 5).toFixed(2)) }));
  const ema21 = candles.slice(20).map((c, idx) => ({ index: idx + 20, open_time_ms: c.open_time_ms, value: Number((c.close - 18).toFixed(2)) }));
  const ch = candles.slice(-20);
  const upper = ch.map((c, idx) => ({ index: idx, open_time_ms: c.open_time_ms, value: Number((c.high + 8).toFixed(2)) }));
  const middle = ch.map((c, idx) => ({ index: idx, open_time_ms: c.open_time_ms, value: Number(c.close.toFixed(2)) }));
  const lower = ch.map((c, idx) => ({ index: idx, open_time_ms: c.open_time_ms, value: Number((c.low - 8).toFixed(2)) }));

  return {
    layer_version: "front-r-visual-v1",
    calculation_version: "front-r-visual-v1",
    analysis_id: "vis-" + traceId,
    symbol,
    timeframe: tf,
    market_domain: domain,
    contract_type: domain === "XGLOBAL_OTC" ? "OTC_BINARY_OPTION" : "PERPETUAL_FUTURES",
    trace_id: traceId,
    data_timestamp: lastTs,
    candles_used: candles.length,
    data_quality_status: "OK",
    update_status: "FRESH",
    unavailable_reason: null,
    observability: {
      analysis_id: "vis-" + traceId,
      trace_id: traceId,
      symbol,
      timeframe: tf,
      market_domain: domain,
      data_timestamp: lastTs,
      candles_used: candles.length,
      data_quality_status: "OK",
      calculation_version: "front-r-visual-v1",
      update_status: "FRESH",
      unavailable_reason: null,
    },
    decision: "AGUARDAR",
    render_target: "TITAN_INTERNAL_UI_ONLY",
    xglobal_injection: false,
    visualization: {
      render_target: "TITAN_INTERNAL_UI_ONLY",
      candles,
      overlays: {
        moving_averages: { ema_9: ema9, ema_21: ema21, sma_50: [] },
        trend_channel: { upper, middle, lower },
        swings: {
          swing_highs: [
            { kind: "SWING_HIGH", pivot_index: 14, confirmed_at_index: 16, open_time_ms: candles[14].open_time_ms, price: candles[14].high },
            { kind: "SWING_HIGH", pivot_index: 32, confirmed_at_index: 34, open_time_ms: candles[32].open_time_ms, price: candles[32].high },
          ],
          swing_lows: [
            { kind: "SWING_LOW", pivot_index: 10, confirmed_at_index: 12, open_time_ms: candles[10].open_time_ms, price: candles[10].low },
            { kind: "SWING_LOW", pivot_index: 28, confirmed_at_index: 30, open_time_ms: candles[28].open_time_ms, price: candles[28].low },
          ],
          support_levels: [{ price: candles[28].low, distance_bps: 11.2 }],
          resistance_levels: [{ price: candles[32].high, distance_bps: 9.4 }],
        },
      },
    },
    causal_features: {
      data_quality: { status: "OK", closed_count: candles.length, issues: [] },
      r4_scanner: {
        status: "OK",
        trend: "UPTREND",
        market_regime: "TRENDING",
        slope_bps_per_bar: 1.42,
        volatility_bps: 6.1,
        price_structure: "ASCENDING_HH_HL",
        nearest_support_bps: 11.2,
        nearest_resistance_bps: 9.4,
        alignment_status: "ALIGNED_BULLISH",
        wait_conditions: [
          "Custos de execução não comprovados (DATA_BLOCKED).",
          "Influência preditiva da camada visual desabilitada (predictive_influence_authorized=False).",
        ],
      },
      r5_explanation: {
        symbol,
        timeframe: tf,
        market_domain: domain,
        cost_status: "DATA_BLOCKED",
        trace_id: traceId,
        identified_elements: [
          "Médias móveis (ema_9, ema_21) — estado ALIGNED_UP",
          "Canal causal (UP_CHANNEL, rompimento NONE)",
          "Topos/Fundos causais (k=2): 2 SH, 2 SL — ASCENDING_HH_HL",
        ],
        agreeing_elements: ["Direção de alta concordante em R1_MA, R2_CHANNEL, R3_SWINGS."],
        diverging_elements: [],
        missing_data: [],
        blocking_conditions: [
          "Domínio " + domain + " sem autorização operacional (DATA_BLOCKED).",
          "Camada visual é estritamente descritiva/explicativa (influência preditiva bloqueada).",
        ],
        why_aguardar: "AGUARDAR em " + symbol + " (" + tf + " · " + domain + "): contrato backend-first mantém REAL_ORDERS=0.",
      },
    },
    predictive_influence: { predictive_influence_authorized: false },
  };
}

function startServer() {
  const mode = {
    scenario: "normal",
    selectedSymbol: "BTCUSDT.OTC",
    candleCount: 48,
    endOffsetMs: 0,
    seq: 0,
    heldResponses: [],
  };
  const now = () => Date.now();
  const buildDecision = (sym) => {
    const ts = now() - 1000;
    return {
      symbol: sym,
      market_domain: "XGLOBAL_OTC",
      contract_type: "OTC_BINARY_OPTION",
      timeframe: "1m",
      interval: "1m",
      horizon: 1,
      data_source: "XGLOBAL_OBSERVATION",
      source_timestamp: ts - 1000,
      available_timestamp: ts - 500,
      decision_timestamp: ts,
      decided_at_ms: ts,
      market_validation_status: "DATA_BLOCKED",
      cost_status: "DATA_BLOCKED",
      execution_simulation_status: "DATA_BLOCKED",
      evidence_status: "DATA_BLOCKED",
      candle_status: "VALID",
      decision: "AGUARDAR",
      signal: "AGUARDAR",
      suggestion: "AGUARDAR",
      decision_reason: "AGUARDAR — domínio XGLOBAL_OTC bloqueado (REAL_ORDERS=0).",
      p_up: 0.51,
      p_down: 0.49,
      confidence: 0.02,
      consensus: 0.5,
      trace_id: "titan-s-state-" + sym,
    };
  };

  const server = http.createServer((req, res) => {
    const urlObj = new URL(req.url, "http://127.0.0.1");
    const pathname = urlObj.pathname;

    if (pathname === "/api/state") {
      const decBtc = buildDecision("BTCUSDT.OTC");
      const decEth = buildDecision("ETHUSDT.OTC");
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({
        selected: mode.selectedSymbol,
        session: { started_at_ms: now() - 600_000 },
        decisions: { "BTCUSDT.OTC": decBtc, "ETHUSDT.OTC": decEth },
        probabilities: { rows: [decBtc, decEth] },
        paper: { account: { balance: 20.0, wins: 0, losses: 0, hypothetical_payout: 0.85 }, open_trades: [], closed_trades: [] },
        auto: { enabled: false, portfolio_mode: "10_ATIVOS", account: { balance: 20.0, wins: 0, losses: 0 }, open_trades: [], closed_trades: [], log: [] },
        scanner: { ranked: [decBtc, decEth] },
        traces: [],
      }));
      return;
    }
    if (pathname === "/api/candles") {
      const sym = urlObj.searchParams.get("symbol") || mode.selectedSymbol;
      const candles = makeFixtureCandles("M1", mode.candleCount, sym.startsWith("ETH") ? 3200 : 68200, mode.endOffsetMs);
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ symbol: sym, interval: "1m", candles, forming: null }));
      return;
    }
    if (pathname === "/api/visual-layer") {
      const sym = urlObj.searchParams.get("symbol") || "BTCUSDT.OTC";
      const tf = (urlObj.searchParams.get("tf") || "M1").toUpperCase();
      const dom = urlObj.searchParams.get("domain") || undefined;
      mode.seq += 1;
      const seq = mode.seq;

      if (mode.scenario === "http500") {
        res.writeHead(500, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ detail: "Erro simulado HTTP 500 na fonte visual" }));
        return;
      }
      if (mode.scenario === "empty") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end("{}");
        return;
      }
      if (mode.scenario === "hold_once") {
        mode.scenario = "normal";
        const stalePayload = buildVisualFixture(sym, tf, {
          domain: dom,
          seq,
          traceId: "titan-s-STALE-OLD-" + seq,
          count: 42,
          endOffsetMs: -300_000,
        });
        mode.heldResponses.push(() => {
          if (!res.writableEnded) {
            res.writeHead(200, { "Content-Type": "application/json" });
            res.end(JSON.stringify(stalePayload));
          }
        });
        return;
      }
      if (mode.scenario === "regress_ts") {
        const regressedPayload = buildVisualFixture(sym, tf, {
          domain: dom,
          seq,
          traceId: "titan-s-REGRESSED-TS-" + seq,
          count: 45,
          overrideDataTs: Date.now() - 3_600_000,
        });
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify(regressedPayload));
        return;
      }
      const payload = buildVisualFixture(sym, tf, {
        domain: dom,
        seq,
        insufficient: mode.scenario === "insufficient",
        count: mode.candleCount,
        endOffsetMs: mode.endOffsetMs,
      });
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(payload));
      return;
    }
    if (pathname === "/api/version") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ commit: "front-s-test" }));
      return;
    }
    if (pathname === "/api/heartbeat" || pathname === "/api/probabilities") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ ok: true, rows: [] }));
      return;
    }

    let filePath;
    if (pathname === "/" || pathname === "/index.html") {
      filePath = path.join(FRONTEND_DIR, "index.html");
    } else if (pathname.startsWith("/static/")) {
      filePath = path.join(FRONTEND_DIR, pathname.slice("/static/".length));
    } else {
      filePath = path.join(FRONTEND_DIR, pathname.slice(1));
    }
    if (fs.existsSync(filePath) && fs.statSync(filePath).isFile()) {
      const ext = path.extname(filePath);
      res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
      fs.createReadStream(filePath).pipe(res);
      return;
    }
    res.writeHead(404);
    res.end("Not found");
  });

  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => resolve({ server, port: server.address().port, mode }));
  });
}

class CDPClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener("open", () => resolve());
      this.ws.addEventListener("error", (err) => reject(err));
    });
    this.ws.addEventListener("message", (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message));
        else resolve(msg.result);
      }
    });
  }
  async send(method, params = {}) {
    await this.ready;
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression) {
    const res = await this.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (res.exceptionDetails) throw new Error(res.exceptionDetails.text || "JS exception");
    return res.result?.value;
  }
  close() {
    try { this.ws.close(); } catch {}
  }
}

async function waitFor(fn, timeoutMs = 10000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const v = await fn();
    if (v) return v;
    await new Promise((r) => setTimeout(r, 80));
  }
  throw new Error("Timeout aguardando condição no Chrome real (Frente S)");
}

async function launchChrome(chromeBin) {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "titan-front-s-chrome-"));
  const proc = spawn(
    chromeBin,
    [
      "--headless=new",
      "--disable-gpu",
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--remote-debugging-port=0",
      "--user-data-dir=" + userDataDir,
      "about:blank",
    ],
    { stdio: ["ignore", "pipe", "pipe"] }
  );
  let wsUrl = "";
  const ready = new Promise((resolve, reject) => {
    const onData = (chunk) => {
      const m = String(chunk).match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (m) { wsUrl = m[1]; resolve(); }
    };
    proc.stderr.on("data", onData);
    proc.stdout.on("data", onData);
    proc.on("exit", (code) => { if (!wsUrl) reject(new Error("Chrome exited: " + code)); });
  });
  await ready;
  const port = new URL(wsUrl).port;
  const listRes = await fetch("http://127.0.0.1:" + port + "/json/list");
  const targets = await listRes.json();
  const page = targets.find((t) => t.type === "page");
  assert.ok(page && page.webSocketDebuggerUrl, "Target de página CDP não encontrado");
  return { proc, userDataDir, wsUrl: page.webSocketDebuggerUrl };
}

async function main() {
  const chromeBin = findChromeBinary();
  assert.ok(chromeBin, "Google Chrome/Chromium não encontrado");

  const { server, port, mode } = await startServer();
  const { proc, userDataDir, wsUrl } = await launchChrome(chromeBin);
  const cdp = new CDPClient(wsUrl);

  try {
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");

    const viewports = [
      { name: "desktop-1440x900", width: 1440, height: 900 },
      { name: "mobile-390x844", width: 390, height: 844 },
      { name: "mobile-360x740", width: 360, height: 740 },
    ];
    const report = {};

    for (const vp of viewports) {
      await cdp.send("Emulation.setDeviceMetricsOverride", {
        width: vp.width,
        height: vp.height,
        deviceScaleFactor: 1,
        mobile: vp.width < 600,
      });
      await cdp.send("Page.navigate", { url: "http://127.0.0.1:" + port + "/#/operar" });
      await waitFor(() => cdp.eval('Boolean(document.getElementById("visual-layer-svg") && document.querySelector("#visual-layer-svg [data-overlay-layer=moving_averages]"))'));

      const metrics = await cdp.eval([
        "(() => {",
        '  const sec = document.getElementById("front-r-visual-section");',
        '  const svg = document.getElementById("visual-layer-svg");',
        '  const scan = document.getElementById("visual-scanner-panel");',
        '  const exp = document.getElementById("visual-explanation-panel");',
        "  const overflowX = document.documentElement.scrollWidth - window.innerWidth;",
        "  const rS = scan.getBoundingClientRect();",
        "  const rE = exp.getBoundingClientRect();",
        "  const overlap = !(rS.right <= rE.left + 1 || rE.right <= rS.left + 1 || rS.bottom <= rE.top + 1 || rE.bottom <= rS.top + 1);",
        "  return {",
        "    renderTarget: sec?.dataset?.renderTarget,",
        "    overflowX,",
        "    overlaps: overlap ? 1 : 0,",
        '    hasMa: Boolean(svg.querySelector("[data-overlay-layer=moving_averages]")),',
        '    hasCh: Boolean(svg.querySelector("[data-overlay-layer=trend_channel]")),',
        '    hasSw: Boolean(svg.querySelector("[data-overlay-layer=swings]")),',
        '    qualityPill: document.getElementById("vr-quality-pill")?.textContent,',
        '    foot: document.getElementById("vr-exp-foot")?.textContent,',
        "  };",
        "})()",
      ].join("\n"));

      assert.equal(metrics.renderTarget, "TITAN_INTERNAL_UI_ONLY");
      assert.ok(metrics.overflowX <= 0, "Overflow horizontal em " + vp.name + ": " + metrics.overflowX);
      assert.equal(metrics.overlaps, 0, "Sobreposição de painéis R4/R5 em " + vp.name);
      assert.ok(metrics.hasMa && metrics.hasCh && metrics.hasSw);
      assert.ok(metrics.foot.includes("candles="), "Rodapé deve exibir candles utilizados");
      assert.ok(metrics.foot.includes("versão=front-r-visual-v1"), "Rodapé deve exibir versão do cálculo");

      report[vp.name] = { overflowX: metrics.overflowX, overlaps: metrics.overlaps, status: "PASS" };

      if (SCREENSHOT_DIR) {
        fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
        await cdp.eval('document.getElementById("front-r-visual-section")?.scrollIntoView({ behavior: "instant", block: "start" })');
        await new Promise((r) => setTimeout(r, 120));
        const shot = await cdp.send("Page.captureScreenshot", { format: "png" });
        fs.writeFileSync(path.join(SCREENSHOT_DIR, "front-s-" + vp.name + ".png"), Buffer.from(shot.data, "base64"));
      }
    }

    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

    // 1. Atualização contínua (entrada de novo candle fechado)
    const beforeState = await cdp.eval("window.__TITAN_VISUAL_LAYER__.getState()");
    mode.candleCount = 49;
    mode.endOffsetMs = 60_000;
    await cdp.eval("window.__TITAN_VISUAL_LAYER__.fetchNow(false)");
    await waitFor(() => cdp.eval("window.__TITAN_VISUAL_LAYER__.getState().data?.candles_used === 49"));
    const afterUpdate = await cdp.eval("window.__TITAN_VISUAL_LAYER__.getState()");
    assert.ok(afterUpdate.data.data_timestamp > beforeState.data.data_timestamp, "data_timestamp deve avançar com novo candle fechado");

    // 2. Resposta antiga atrasada chegando DEPOIS de resposta mais nova
    mode.scenario = "hold_once";
    await cdp.eval("void window.__TITAN_VISUAL_LAYER__.fetchNow(true)");
    await waitFor(() => Promise.resolve(mode.heldResponses.length >= 1));
    const updatingPill = await cdp.eval('document.getElementById("vr-quality-pill")?.textContent');
    assert.ok(updatingPill.includes("UPDATING") || updatingPill.includes("ATUALIZANDO"), "Estado de atualização deve estar visível: " + updatingPill);

    mode.candleCount = 50;
    mode.endOffsetMs = 120_000;
    await cdp.eval("void window.__TITAN_VISUAL_LAYER__.fetchNow(true)");
    await waitFor(() => cdp.eval("window.__TITAN_VISUAL_LAYER__.getState().data?.candles_used === 50"));
    const newerTrace = await cdp.eval("window.__TITAN_VISUAL_LAYER__.getState().data.trace_id");

    for (const flush of mode.heldResponses.splice(0)) flush();
    await new Promise((r) => setTimeout(r, 200));
    const afterStaleFlush = await cdp.eval("window.__TITAN_VISUAL_LAYER__.getState()");
    assert.equal(afterStaleFlush.data.trace_id, newerTrace, "Resposta antiga NUNCA pode substituir análise mais recente!");
    assert.equal(afterStaleFlush.data.candles_used, 50);

    // 3. Regressão de timestamp no mesmo contexto
    mode.scenario = "regress_ts";
    await cdp.eval("window.__TITAN_VISUAL_LAYER__.fetchNow(true)");
    await new Promise((r) => setTimeout(r, 250));
    const afterRegress = await cdp.eval("window.__TITAN_VISUAL_LAYER__.getState()");
    assert.equal(afterRegress.data.trace_id, newerTrace, "Resposta com data_timestamp regredido deve ser rejeitada!");
    assert.ok(afterRegress.staleResponsesRejected >= 1, "Contador staleResponsesRejected deve incrementar");

    // 4. Erro HTTP 500 — overlays e explicação antiga DEVEM ser limpos!
    mode.scenario = "http500";
    await cdp.eval("window.__TITAN_VISUAL_LAYER__.fetchNow(true)");
    await waitFor(() => cdp.eval('document.getElementById("vr-quality-pill")?.textContent?.includes("ERRO")'));
    const errCheck = await cdp.eval([
      "({",
      '  svgChildren: document.getElementById("visual-layer-svg")?.children.length,',
      '  emptyVisible: !document.getElementById("visual-layer-empty")?.classList.contains("hidden"),',
      '  identifiedText: document.getElementById("vr-exp-identified")?.textContent,',
      '  footText: document.getElementById("vr-exp-foot")?.textContent,',
      "  updateStatus: window.__TITAN_VISUAL_LAYER__.getState().updateStatus,",
      "})",
    ].join("\n"));
    assert.equal(errCheck.svgChildren, 0, "Overlays SVG devem ser limpos em HTTP 500");
    assert.equal(errCheck.emptyVisible, true, "Estado vazio/erro deve aparecer em HTTP 500");
    assert.ok(errCheck.identifiedText.includes("Nenhum elemento confirmado"), "Explicação R5 antiga deve ser limpa em HTTP 500");
    assert.ok(errCheck.footText.includes("trace_id=AUSENTE"), "Rodapé não pode exibir trace_id antigo em HTTP 500");
    assert.equal(errCheck.updateStatus, "ERROR");

    if (SCREENSHOT_DIR) {
      await cdp.eval('document.getElementById("front-r-visual-section")?.scrollIntoView({ behavior: "instant", block: "start" })');
      await new Promise((r) => setTimeout(r, 100));
      const shotErr = await cdp.send("Page.captureScreenshot", { format: "png" });
      fs.writeFileSync(path.join(SCREENSHOT_DIR, "front-s-http500-error-state.png"), Buffer.from(shotErr.data, "base64"));
    }

    // 5. Resposta vazia {}
    mode.scenario = "empty";
    await cdp.eval("window.__TITAN_VISUAL_LAYER__.fetchNow(true)");
    await waitFor(() => cdp.eval('window.__TITAN_VISUAL_LAYER__.getState().error?.includes("vazia")'));
    assert.equal(await cdp.eval('document.getElementById("visual-layer-svg")?.children.length'), 0);

    // 6. Retorno da fonte
    mode.scenario = "normal";
    mode.candleCount = 51;
    mode.endOffsetMs = 180_000;
    await cdp.eval("window.__TITAN_VISUAL_LAYER__.fetchNow(true)");
    await waitFor(() => cdp.eval("window.__TITAN_VISUAL_LAYER__.getState().data?.candles_used === 51"));
    assert.ok(await cdp.eval('Boolean(document.querySelector("#visual-layer-svg [data-overlay-layer=moving_averages]"))'));

    // 7. Troca de ativo e troca de timeframe (M1 -> M5 -> M15)
    mode.selectedSymbol = "ETHUSDT.OTC";
    await cdp.eval('window.__TITAN_VISUAL_LAYER__.syncForDesk({ symbol: "ETHUSDT.OTC", market_domain: "XGLOBAL_OTC" })');
    await cdp.eval('document.querySelector("[data-visual-tf=M5]").click()');
    await waitFor(() => cdp.eval('document.getElementById("vr-exp-trace")?.textContent?.includes("M5")'));
    await cdp.eval('document.querySelector("[data-visual-tf=M15]").click()');
    await waitFor(() => cdp.eval('document.getElementById("vr-exp-trace")?.textContent?.includes("M15")'));

    // 8. Estado sem dados (INSUFFICIENT_DATA)
    mode.scenario = "insufficient";
    await cdp.eval('document.querySelector("[data-visual-tf=M1]").click()');
    await waitFor(() => cdp.eval('!document.getElementById("visual-layer-empty").classList.contains("hidden") && window.__TITAN_VISUAL_LAYER__.getState().updateStatus === "UNAVAILABLE"'));

    report.continuousUpdate = "PASS";
    report.outOfOrderProtection = "PASS";
    report.timestampRegressionProtection = "PASS";
    report.http500AndRecovery = "PASS";
    report.emptyResponseHandling = "PASS";
    report.timeframeAndAssetSwitch = "PASS";
    report.insufficientData = "PASS";

    console.log("FRONT_S_BROWSER_BINARY:", chromeBin);
    console.log("FRONT_S_BROWSER_REPORT:", JSON.stringify(report));
    console.log("FRONT_S_BROWSER_ACCEPTANCE_TESTS_PASSED: 100%");
  } finally {
    cdp.close();
    server.close();
    try { proc.kill("SIGTERM"); } catch {}
    try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
