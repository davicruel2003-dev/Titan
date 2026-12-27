// Frente R — Validação em Navegador Real (Google Chrome via CDP nativo Node.js)
// Viewports obrigatórios: 1440x900, 390x844, 360x740. Zero dependências externas.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

const FRONTEND_DIR = path.resolve(process.cwd(), "frontend");
const SCREENSHOT_DIR = process.env.FRONT_R_SCREENSHOT_DIR || "";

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

function makeCandles(tf, count = 48) {
  const tfMs = tf === "M15" ? 900_000 : tf === "M5" ? 300_000 : 60_000;
  const start = Date.now() - count * tfMs - 10_000;
  const out = [];
  for (let i = 0; i < count; i++) {
    const wave = Math.sin(i * 0.65) * 1.6;
    const base = 68200 + i * (tf === "M15" ? 18 : tf === "M5" ? 11 : 6) + wave * 12;
    const prev = 68200 + Math.max(0, i - 1) * (tf === "M15" ? 18 : tf === "M5" ? 11 : 6) + Math.sin(Math.max(0, i - 1) * 0.65) * 19.2;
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

function buildVisualPayload(symbol, tf, insufficient = false) {
  const domain = symbol.endsWith(".OTC") ? "XGLOBAL_OTC" : "CRYPTO_FUTURES";
  const traceId = "titan-r-browser-" + tf.toLowerCase() + "-" + (insufficient ? "empty" : "ok");
  if (insufficient) {
    return {
      layer_version: "front-r-visual-v1",
      symbol,
      timeframe: tf,
      market_domain: domain,
      contract_type: domain === "XGLOBAL_OTC" ? "OTC_BINARY_OPTION" : "PERPETUAL_FUTURES",
      trace_id: traceId,
      decision: "AGUARDAR",
      render_target: "TITAN_INTERNAL_UI_ONLY",
      xglobal_injection: false,
      visualization: { candles: [], overlays: { moving_averages: {}, trend_channel: {}, swings: {} } },
      causal_features: {
        data_quality: { status: "INSUFFICIENT_DATA", closed_count: 0, issues: ["MISSING_CANDLES"] },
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
          wait_conditions: ["Sem candles fechados suficientes."],
        },
        r5_explanation: {
          symbol,
          timeframe: tf,
          market_domain: domain,
          cost_status: "DATA_BLOCKED",
          trace_id: traceId,
          identified_elements: [],
          agreeing_elements: [],
          diverging_elements: ["Sem dados suficientes."],
          missing_data: ["MISSING_CANDLES"],
          blocking_conditions: ["Camada visual descritiva; decisão bloqueada em AGUARDAR."],
          why_aguardar: "AGUARDAR em " + symbol + " (" + tf + " · " + domain + "): dados insuficientes.",
        },
      },
      predictive_influence: { predictive_influence_authorized: false },
    };
  }

  const candles = makeCandles(tf, 48);
  const ema9 = candles.slice(8).map((c, idx) => ({ index: idx + 8, open_time_ms: c.open_time_ms, value: Number((c.close - 5).toFixed(2)) }));
  const ema21 = candles.slice(20).map((c, idx) => ({ index: idx + 20, open_time_ms: c.open_time_ms, value: Number((c.close - 18).toFixed(2)) }));
  const seg = candles.slice(-20);
  const upper = seg.map((c, idx) => ({ index: 28 + idx, open_time_ms: c.open_time_ms, value: Number((c.high + 22).toFixed(2)) }));
  const middle = seg.map((c, idx) => ({ index: 28 + idx, open_time_ms: c.open_time_ms, value: Number(c.close.toFixed(2)) }));
  const lower = seg.map((c, idx) => ({ index: 28 + idx, open_time_ms: c.open_time_ms, value: Number((c.low - 22).toFixed(2)) }));
  const sh = [candles[14], candles[28], candles[40]].map((c, i) => ({ kind: "SWING_HIGH", pivot_index: i * 12 + 14, confirmed_at_index: i * 12 + 16, open_time_ms: c.open_time_ms, price: c.high, confirmed_closed_candle: true }));
  const sl = [candles[10], candles[24], candles[36]].map((c, i) => ({ kind: "SWING_LOW", pivot_index: i * 12 + 10, confirmed_at_index: i * 12 + 12, open_time_ms: c.open_time_ms, price: c.low, confirmed_closed_candle: true }));

  return {
    layer_version: "front-r-visual-v1",
    symbol,
    timeframe: tf,
    market_domain: domain,
    contract_type: domain === "XGLOBAL_OTC" ? "OTC_BINARY_OPTION" : "PERPETUAL_FUTURES",
    trace_id: traceId,
    decision: "AGUARDAR",
    render_target: "TITAN_INTERNAL_UI_ONLY",
    xglobal_injection: false,
    visualization: {
      candles,
      overlays: {
        moving_averages: { ema_9: ema9, ema_21: ema21, sma_50: [] },
        trend_channel: { upper, middle, lower },
        swings: {
          swing_highs: sh,
          swing_lows: sl,
          support_levels: [{ price: sl[sl.length - 1].price, distance_bps: 12.4 }],
          resistance_levels: [{ price: sh[sh.length - 1].price, distance_bps: 9.8 }],
        },
      },
    },
    causal_features: {
      data_quality: { status: "OK", closed_count: candles.length, issues: [] },
      r4_scanner: {
        status: "OK",
        trend: "UPTREND",
        market_regime: "TRENDING",
        slope_bps_per_bar: 1.45,
        volatility_bps: 6.2,
        price_structure: "ASCENDING_HH_HL",
        nearest_support_bps: 12.4,
        nearest_resistance_bps: 9.8,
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
          "Topos/Fundos causais (k=2): 3 SH, 3 SL — ASCENDING_HH_HL",
        ],
        agreeing_elements: ["Direção de alta concordante em R1_MA, R2_CHANNEL, R3_SWINGS."],
        diverging_elements: [],
        missing_data: [],
        blocking_conditions: [
          "Domínio " + domain + " sem autorização operacional (DATA_BLOCKED).",
          "Camada visual é estritamente descritiva/explicativa (influência preditiva bloqueada).",
        ],
        why_aguardar: "AGUARDAR em " + symbol + " (" + tf + " · " + domain + "): contrato backend-first mantém REAL_ORDERS=0 e custos=DATA_BLOCKED.",
      },
    },
    predictive_influence: { predictive_influence_authorized: false },
  };
}

function startServer() {
  const mode = { insufficient: false, visualRequests: [] };
  const now = () => Date.now();
  const buildState = () => {
    const ts = now() - 1200;
    const dec = {
      symbol: "BTCUSDT.OTC",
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
      trace_id: "titan-r-browser-state-001",
    };
    return {
      selected: "BTCUSDT.OTC",
      session: { started_at_ms: ts - 600_000 },
      decisions: { "BTCUSDT.OTC": dec },
      probabilities: { rows: [dec] },
      paper: { account: { balance: 20.0, wins: 0, losses: 0, hypothetical_payout: 0.85 }, open_trades: [], closed_trades: [] },
      auto: { enabled: false, portfolio_mode: "10_ATIVOS", account: { balance: 20.0, wins: 0, losses: 0 }, open_trades: [], closed_trades: [], log: [] },
      scanner: { ranked: [dec] },
      traces: [],
    };
  };

  const server = http.createServer((req, res) => {
    const urlObj = new URL(req.url, "http://127.0.0.1");
    const pathname = urlObj.pathname;

    if (pathname === "/api/state") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(buildState()));
      return;
    }
    if (pathname === "/api/candles") {
      const candles = makeCandles("M1", 40);
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ symbol: "BTCUSDT.OTC", interval: "1m", candles, forming: null }));
      return;
    }
    if (pathname === "/api/visual-layer") {
      const sym = urlObj.searchParams.get("symbol") || "BTCUSDT.OTC";
      const tf = (urlObj.searchParams.get("tf") || "M1").toUpperCase();
      mode.visualRequests.push({ sym, tf });
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(buildVisualPayload(sym, tf, mode.insufficient)));
      return;
    }
    if (pathname === "/api/version") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ commit: "front-r-test" }));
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
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolve({ server, port: addr.port, mode });
    });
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
    if (res.exceptionDetails) {
      throw new Error("JS exception: " + (res.exceptionDetails.exception?.description || res.exceptionDetails.text));
    }
    return res.result?.value;
  }
  close() {
    try { this.ws.close(); } catch {}
  }
}

async function launchChrome(chromeBin) {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "titan-front-r-chrome-"));
  const proc = spawn(chromeBin, [
    "--headless=new",
    "--no-sandbox",
    "--disable-gpu",
    "--disable-dev-shm-usage",
    "--remote-debugging-port=0",
    "--user-data-dir=" + userDataDir,
    "about:blank",
  ], { stdio: ["ignore", "pipe", "pipe"] });

  const wsEndpoint = await new Promise((resolve, reject) => {
    let stderrBuf = "";
    const timer = setTimeout(() => reject(new Error("Chrome startup timeout: " + stderrBuf)), 15000);
    proc.stderr.on("data", (chunk) => {
      stderrBuf += chunk.toString();
      const m = stderrBuf.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (m) {
        clearTimeout(timer);
        resolve(m[1]);
      }
    });
    proc.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error("Chrome exited early (" + code + "): " + stderrBuf));
    });
  });

  const debugPort = new URL(wsEndpoint).port;
  const targets = await (await fetch("http://127.0.0.1:" + debugPort + "/json/list")).json();
  const pageTarget = targets.find((t) => t.type === "page") || targets[0];
  return { proc, userDataDir, pageWsUrl: pageTarget.webSocketDebuggerUrl };
}

async function waitFor(fn, timeoutMs = 8000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const val = await fn();
    if (val) return val;
    await new Promise((r) => setTimeout(r, 120));
  }
  throw new Error("Timed out waiting for condition");
}

async function main() {
  const chromeBin = findChromeBinary();
  if (!chromeBin) {
    console.log("FRONT_R_BROWSER_SKIPPED: Chrome/Chromium binary not found");
    process.exit(0);
  }

  const { server, port, mode } = await startServer();
  const { proc, userDataDir, pageWsUrl } = await launchChrome(chromeBin);
  const cdp = new CDPClient(pageWsUrl);
  const baseUrl = "http://127.0.0.1:" + port + "/";
  const report = {};

  try {
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");

    const viewports = [
      { name: "desktop-1440x900", width: 1440, height: 900, mobile: false, file: "titan-visual-desktop-1440x900.png" },
      { name: "mobile-390x844", width: 390, height: 844, mobile: true, file: "titan-visual-mobile-390x844.png" },
      { name: "mobile-360x740", width: 360, height: 740, mobile: true, file: "titan-visual-mobile-360x740.png" },
    ];

    for (const vp of viewports) {
      await cdp.send("Emulation.setDeviceMetricsOverride", {
        width: vp.width,
        height: vp.height,
        deviceScaleFactor: 1,
        mobile: vp.mobile,
      });
      await cdp.send("Page.navigate", { url: baseUrl });
      await waitFor(() => cdp.eval(`Boolean(document.querySelector('#visual-layer-svg [data-overlay-layer="moving_averages"]'))`));

      const metrics = await cdp.eval(`(() => {
        const sec = document.getElementById("front-r-visual-section");
        const svg = document.getElementById("visual-layer-svg");
        const scan = document.getElementById("visual-scanner-panel");
        const exp = document.getElementById("visual-explanation-panel");
        const overflowX = document.documentElement.scrollWidth - window.innerWidth;
        const buttons = Array.from(sec.querySelectorAll("button")).map((b) => b.getBoundingClientRect());
        let overlaps = 0;
        for (let i = 0; i < buttons.length; i++) {
          for (let j = i + 1; j < buttons.length; j++) {
            const a = buttons[i], b = buttons[j];
            if (a.left < b.right - 1 && a.right > b.left + 1 && a.top < b.bottom - 1 && a.bottom > b.top + 1) overlaps++;
          }
        }
        return {
          renderTarget: sec.dataset.renderTarget,
          scopeBadge: document.getElementById("vr-scope-badge")?.textContent,
          decisionBadge: document.getElementById("vr-decision-badge")?.textContent,
          symbolPill: document.getElementById("vr-symbol-pill")?.textContent,
          domainPill: document.getElementById("vr-domain-pill")?.textContent,
          hasMA: Boolean(svg.querySelector('[data-overlay-layer="moving_averages"]')),
          hasChannel: Boolean(svg.querySelector('[data-overlay-layer="trend_channel"]')),
          hasSwings: Boolean(svg.querySelector('[data-overlay-layer="swings"]')),
          scannerTrend: document.getElementById("vr-scan-trend")?.textContent,
          expWhy: document.getElementById("vr-exp-why")?.textContent,
          expFoot: document.getElementById("vr-exp-foot")?.textContent,
          secWidth: sec.getBoundingClientRect().width,
          scanVisible: scan.getBoundingClientRect().height > 40,
          expVisible: exp.getBoundingClientRect().height > 40,
          overflowX,
          overlaps,
        };
      })()`);

      assert.equal(metrics.renderTarget, "TITAN_INTERNAL_UI_ONLY");
      assert.ok(metrics.scopeBadge.includes("SOMENTE TITAN"));
      assert.equal(metrics.decisionBadge, "AGUARDAR");
      assert.equal(metrics.symbolPill, "BTCUSDT.OTC");
      assert.equal(metrics.domainPill, "XGLOBAL_OTC");
      assert.equal(metrics.hasMA, true);
      assert.equal(metrics.hasChannel, true);
      assert.equal(metrics.hasSwings, true);
      assert.equal(metrics.scannerTrend, "UPTREND");
      assert.ok(metrics.expWhy.includes("AGUARDAR"));
      assert.ok(metrics.expFoot.includes("REAL_ORDERS=0"));
      assert.equal(metrics.scanVisible, true);
      assert.equal(metrics.expVisible, true);
      assert.ok(metrics.overflowX <= 0, vp.name + " horizontal overflow: " + metrics.overflowX);
      assert.equal(metrics.overlaps, 0, vp.name + " button overlaps: " + metrics.overlaps);

      if (SCREENSHOT_DIR) {
        fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
        // Rola suavemente até a seção visual para a captura mostrar o gráfico + scanner + explicação
        await cdp.eval(`document.getElementById("front-r-visual-section")?.scrollIntoView({ block: "start" })`);
        await new Promise((r) => setTimeout(r, 150));
        const shot = await cdp.send("Page.captureScreenshot", { format: "png" });
        fs.writeFileSync(path.join(SCREENSHOT_DIR, vp.file), Buffer.from(shot.data, "base64"));
      }

      report[vp.name] = { overflowX: metrics.overflowX, overlaps: metrics.overlaps, overlays: "R1+R2+R3" };
    }

    // Teste interativo real no Chrome: toggles R1/R2/R3 e troca de timeframe M1 -> M5 -> M15
    await cdp.eval(`document.querySelector('[data-overlay="moving_averages"]').click()`);
    const maOff = await cdp.eval(`Boolean(document.querySelector('#visual-layer-svg [data-overlay-layer="moving_averages"]'))`);
    assert.equal(maOff, false, "Toggle R1 deve desligar médias móveis");
    await cdp.eval(`document.querySelector('[data-overlay="moving_averages"]').click()`);
    const maOn = await cdp.eval(`Boolean(document.querySelector('#visual-layer-svg [data-overlay-layer="moving_averages"]'))`);
    assert.equal(maOn, true, "Toggle R1 deve religar médias móveis");

    await cdp.eval(`document.querySelector('[data-overlay="trend_channel"]').click()`);
    assert.equal(await cdp.eval(`Boolean(document.querySelector('#visual-layer-svg [data-overlay-layer="trend_channel"]'))`), false);
    await cdp.eval(`document.querySelector('[data-overlay="trend_channel"]').click()`);

    await cdp.eval(`document.querySelector('[data-overlay="swings"]').click()`);
    assert.equal(await cdp.eval(`Boolean(document.querySelector('#visual-layer-svg [data-overlay-layer="swings"]'))`), false);
    await cdp.eval(`document.querySelector('[data-overlay="swings"]').click()`);

    // Troca de timeframe para M5 e M15
    await cdp.eval(`document.querySelector('[data-visual-tf="M5"]').click()`);
    await waitFor(() => cdp.eval(`document.getElementById("vr-exp-trace")?.textContent?.includes("M5")`));
    await cdp.eval(`document.querySelector('[data-visual-tf="M15"]').click()`);
    await waitFor(() => cdp.eval(`document.getElementById("vr-exp-trace")?.textContent?.includes("M15")`));

    // Cenário de dados insuficientes
    mode.insufficient = true;
    await cdp.eval(`document.querySelector('[data-visual-tf="M1"]').click()`);
    await waitFor(() => cdp.eval(`!document.getElementById("visual-layer-empty").classList.contains("hidden")`));
    const emptyTrend = await cdp.eval(`document.getElementById("vr-scan-trend")?.textContent`);
    assert.equal(emptyTrend, "INSUFFICIENT_DATA");

    report.toggles = "PASS";
    report.timeframeSwitch = "M1->M5->M15 PASS";
    report.insufficientData = "PASS";
    console.log("FRONT_R_BROWSER_BINARY:", chromeBin);
    console.log("FRONT_R_BROWSER_REPORT:", JSON.stringify(report));
    console.log("FRONT_R_BROWSER_ACCEPTANCE_TESTS_PASSED: 100%");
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
