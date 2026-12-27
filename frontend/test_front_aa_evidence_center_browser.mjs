// Frente AA — Validação Real em Google Chrome (CDP nativo) da Central de Evidências e Governança,
// Preservação dos Overlays R1-R5, Acessibilidade, Erro de API (HTTP 500), Estado Vazio e 3 Viewports.
// Viewports obrigatórios: 1440x900, 390x844 (compatível Galaxy S24 FE), 360x740. Zero dependências externas.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

const FRONTEND_DIR = path.resolve(process.cwd(), "frontend");
const SCREENSHOT_DIR = process.env.FRONT_AA_SCREENSHOT_DIR || "";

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

function makeEvidenceCenterFixture() {
  return {
    center_version: "1.0.0-front-aa",
    title: "Central de Evidências e Governança",
    render_target: "TITAN_INTERNAL_UI_ONLY",
    xglobal_interface_modified: false,
    paid_or_paywall_required: false,
    decision: "AGUARDAR",
    lock_state: {
      REAL_ORDERS: 0,
      LIVE_EXECUTION: "DISABLED",
      HOLDOUT: "FROZEN_AND_UNTOUCHED",
      XGLOBAL_DEPENDENCY_ENABLED: false,
    },
    visual_overlays_policy: {
      visual_overlays_descriptive_only: true,
      predictive_influence_authorized: false,
    },
    section_a_general_state: {
      operational_decision: "AGUARDAR",
      security_status: "ALL_LOCKS_ACTIVE",
      last_audited_commit: "41d9f5b69fd3e310585e1cc50c95973aa2f7ca8a",
      tests_status: "GREEN_TECHNICAL_ONLY",
      economic_validation_status: "REJECTED (0/24 EV_LCB_95 > 0)",
    },
    section_b_predictive_evidence: {
      hypotheses_evaluated: 24,
      hypotheses_approved: 0,
      hypotheses_rejected: 24,
      ev_lcb_95_positive_count: 0,
      bh_fdr_approved_count: 0,
      bonferroni_approved_count: 0,
      positive_folds_count: 0,
      total_folds_evaluated: 120,
      directional_vs_volatility_note: "Volatilidade previsível não implica vantagem direcional líquida.",
      audited_highlights: [
        { symbol: "BTCUSDT", horizon: "M1", ev_gross_bps: -0.0429, ev_net_bps: -8.0641, ci95_low_bps: -8.1139, ci95_high_bps: -8.0206, ev_lcb_95_bps: -8.1139, positive_folds: 0, n_folds: 5 },
        { symbol: "ETHUSDT", horizon: "M5", ev_gross_bps: -0.2344, ev_net_bps: -8.2719, ci95_low_bps: -8.3649, ci95_high_bps: -8.1703, ev_lcb_95_bps: -8.3649, positive_folds: 0, n_folds: 5 },
        { symbol: "SOLUSDT", horizon: "H1", ev_gross_bps: -0.3081, ev_net_bps: -8.4195, ci95_low_bps: -9.0648, ci95_high_bps: -7.7697, ev_lcb_95_bps: -9.0648, positive_folds: 0, n_folds: 5 },
      ],
    },
    section_c_data_quality: {
      historical_coverage: "270/270 ativo-dias BookTicker L1 Q1 2024",
      bars_observed: 388350,
      bars_stale: 450,
      bars_missing: 0,
      bars_invalid: 0,
      domain: "CRYPTO_FUTURES",
      source: "Binance Public Data Vision",
      cutoff: "2024-03-31T00:00:00Z",
      causality_max_abs_diff: 0.0,
      limitations: ["L1 restrito ao Q1 2024.", "Sem extrapolação para OTC."],
    },
    section_d_costs: {
      spread_convention: "ROUND_TRIP_FULL_SPREAD (1.0 * spread_bps)",
      unknown_never_zero: true,
      categories: {
        KNOWN: [{ name: "Taxa taker RT", value: 8.0, unit: "bps_rt" }],
        OBSERVED: [{ name: "Spread L1 BTCUSDT", value: 0.02125, unit: "bps_rt" }],
        DERIVED: [{ name: "Piso mínimo BTCUSDT", value: 8.02125, unit: "bps_rt" }],
        UNKNOWN: [{ name: "slippage_bps", value: null, display: "UNKNOWN (nunca 0)", unit: "bps_rt" }],
        UNAVAILABLE: [{ name: "orderbook_depth_l2_plus", value: null, display: "UNAVAILABLE", unit: "L2/L3" }],
      },
    },
    section_e_aguardar_reasons: {
      decision: "AGUARDAR",
      approval_criteria_passed: 5,
      approval_criteria_failed: 5,
      approval_criteria_total: 10,
      objective_blockers: [
        "Ausência de EV_LCB_95 positivo (0/24).",
        "Custos de execução incompletos (UNKNOWN/UNAVAILABLE).",
      ],
    },
    evidence_contract: {
      states: {
        CODE_TESTED: { status: "SATISFIED", summary: "Testes técnicos verdes." },
        ECONOMICALLY_SUPPORTED: { status: "NOT_SATISFIED", summary: "24/24 negativas." },
        OPERATIONALLY_AUTHORIZED: { status: "BLOCKED", summary: "AGUARDAR." },
      },
      non_equivalence_rules: [{ id: "R1", rule: "CI verde não significa vantagem preditiva." }],
    },
    latency_methodological_correction: {
      latency_measurement_status: "UNKNOWN",
      tested_discrete_delays: [0, 1, 2],
      all_tested_delay_scenarios_economically_negative: true,
      continuous_latency_threshold: "NOT_ESTIMABLE",
      explanation: "Atrasos discretos d=0,1,2 não estabelecem limite contínuo de 0 ms.",
    },
    readiness_matrix: [
      { dimension: "TECHNICAL_READINESS", classification: "READY_TECHNICAL_AUDIT", evidence: "CI verde", limitations: "Não implica edge", reference_commit_or_date: "41d9f5b6" },
      { dimension: "ECONOMIC_READINESS", classification: "NOT_READY_ECONOMICALLY_NEGATIVE", evidence: "0/24", limitations: "EV negativo", reference_commit_or_date: "41d9f5b6" },
      { dimension: "WEB_PRODUCT_READINESS", classification: "READY_TRANSPARENT_WEB_CONSULTATION_ONLY", evidence: "3 viewports", limitations: "Apenas consulta web", reference_commit_or_date: "Front AA" },
    ],
    fronts_registry: [
      { front_id: "B", pr_number: 74, commit: "a7e7d8a4", domain: "XGLOBAL_OTC", result: "EV_LCB_95 <= 0; AGUARDAR", approval_status: "TECH_TESTED_ECONOMICALLY_REJECTED" },
      { front_id: "Y", pr_number: 96, commit: "dd1afc29", domain: "CRYPTO_FUTURES", result: "270/270; 0/24 positivas; AGUARDAR", approval_status: "TECH_TESTED_ECONOMICALLY_REJECTED" },
      { front_id: "Z", pr_number: 97, commit: "41d9f5b6", domain: "CRYPTO_FUTURES", result: "24/24 negativas; AGUARDAR", approval_status: "TECH_TESTED_ECONOMICALLY_REJECTED" },
    ],
    fronts_historical_notes: { F: "NOT_CREATED_IN_HISTORY" },
  };
}

function makeVisualFixture() {
  const now = Date.now();
  const candles = Array.from({ length: 30 }, (_, i) => ({
    open_time_ms: now - (30 - i) * 60000,
    close_time_ms: now - (29 - i) * 60000,
    open: 68000 + i * 5,
    high: 68020 + i * 5,
    low: 67980 + i * 5,
    close: 68005 + i * 5,
    volume: 100,
    is_closed: true,
  }));
  return {
    layer_version: "front-r-visual-v1",
    calculation_version: "front-r-visual-v1",
    symbol: "BTCUSDT.OTC",
    timeframe: "M1",
    market_domain: "XGLOBAL_OTC",
    trace_id: "titan-aa-vis-1",
    data_timestamp: now,
    candles_used: candles.length,
    data_quality_status: "OK",
    update_status: "FRESH",
    candles,
    r1_moving_averages: {
      ema_9: candles.map((c) => ({ time_ms: c.close_time_ms, value: c.close })),
      ema_21: candles.map((c) => ({ time_ms: c.close_time_ms, value: c.close - 5 })),
      sma_50: candles.map((c) => ({ time_ms: c.close_time_ms, value: c.close - 10 })),
    },
    r2_trend_channel: { available: true, upper: [{ time_ms: candles[0].close_time_ms, value: 68050 }, { time_ms: candles[29].close_time_ms, value: 68200 }], lower: [{ time_ms: candles[0].close_time_ms, value: 67950 }, { time_ms: candles[29].close_time_ms, value: 68100 }] },
    r3_swings_and_structure: { swing_highs: [], swing_lows: [], structure: "LATERAL" },
    r4_visual_scanner: { trend: "LATERAL", regime: "NORMAL", slope: 0.1, volatility: "MEDIA", structure: "LATERAL", alignment: "MISTO", nearest_support: 67980, nearest_resistance: 68170, data_quality: "OK", wait_conditions: ["AGUARDAR ativo"] },
    r5_explanation: { timeframe: "M1", market_domain: "XGLOBAL_OTC", why_aguardar: "AGUARDAR — camada visual descritiva.", identified_elements: ["EMA9", "EMA21", "SMA50"], agreeing_elements: [], diverging_elements: [], missing_data: [], blocking_conditions: ["Sem vantagem econômica comprovada"], trace_id: "titan-aa-vis-1", cost_status: "DATA_BLOCKED" },
  };
}

function makeStateFixture() {
  return {
    selected: "BTCUSDT.OTC",
    assets: [{ symbol: "BTCUSDT.OTC", name: "Bitcoin OTC", domain: "XGLOBAL_OTC", price: 68150 }],
    scanner: { ranked: [{ symbol: "BTCUSDT.OTC", domain: "XGLOBAL_OTC", decision: "AGUARDAR", trace: { trace_id: "titan-aa-1" } }] },
    auto: { enabled: false, portfolio_mode: "SNIPER", open_trades: [] },
    safety: { real_orders: 0, live_execution: "DISABLED" },
    traces: [],
  };
}

async function startFixtureServer() {
  const mode = { evidenceMode: "ok", evidenceCalls: 0 };
  const server = http.createServer((req, res) => {
    const urlObj = new URL(req.url || "/", "http://127.0.0.1");
    const p = urlObj.pathname;
    if (p === "/api/evidence-center") {
      mode.evidenceCalls += 1;
      if (mode.evidenceMode === "error") {
        res.writeHead(500, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ detail: "Simulated Evidence Center HTTP 500" }));
        return;
      }
      if (mode.evidenceMode === "empty") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({}));
        return;
      }
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(makeEvidenceCenterFixture()));
      return;
    }
    if (p === "/api/visual-layer") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(makeVisualFixture()));
      return;
    }
    if (p === "/api/state") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(makeStateFixture()));
      return;
    }
    if (p.startsWith("/api/")) {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ ok: true, decision: "AGUARDAR", items: [], candles: [] }));
      return;
    }
    const rel = p === "/" ? "index.html" : p.replace(/^\/static\//, "").replace(/^\//, "");
    const full = path.join(FRONTEND_DIR, rel);
    if (fs.existsSync(full) && fs.statSync(full).isFile()) {
      const ext = path.extname(full);
      res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
      fs.createReadStream(full).pipe(res);
      return;
    }
    res.writeHead(404);
    res.end("Not found");
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  return { server, baseUrl: `http://127.0.0.1:${port}`, mode };
}

class CDPClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.id = 0;
    this.pending = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener("open", resolve);
      this.ws.addEventListener("error", reject);
    });
    this.ws.addEventListener("message", (ev) => {
      const msg = JSON.parse(String(ev.data));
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
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression) {
    const res = await this.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (res.exceptionDetails) throw new Error(res.exceptionDetails.text || "JS eval error");
    return res.result?.value;
  }
  close() {
    try { this.ws.close(); } catch {}
  }
}

async function run() {
  const chromeBin = findChromeBinary();
  assert.ok(chromeBin, "Chrome/Chromium binary not found");

  const { server, baseUrl, mode } = await startFixtureServer();
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "titan-front-aa-chrome-"));
  const chrome = spawn(chromeBin, [
    "--headless=new",
    "--no-sandbox",
    "--disable-gpu",
    "--disable-dev-shm-usage",
    "--remote-debugging-port=0",
    `--user-data-dir=${userDataDir}`,
    "about:blank",
  ], { stdio: ["ignore", "pipe", "pipe"] });

  let wsEndpoint = "";
  const deadline = Date.now() + 15000;
  chrome.stderr.on("data", (chunk) => {
    const m = String(chunk).match(/DevTools listening on (ws:\/\/[^\s]+)/);
    if (m) wsEndpoint = m[1];
  });
  while (!wsEndpoint && Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 100));
  }
  assert.ok(wsEndpoint, "Chrome CDP endpoint failed to start");

  const debugPort = new URL(wsEndpoint).port;
  const targets = await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json();
  const pageTarget = targets.find((t) => t.type === "page") || targets[0];
  const cdp = new CDPClient(pageTarget.webSocketDebuggerUrl);

  try {
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");

    const viewports = [
      { name: "desktop_1440x900", width: 1440, height: 900, mobile: false },
      { name: "mobile_s24fe_390x844", width: 390, height: 844, mobile: true },
      { name: "mobile_360x740", width: 360, height: 740, mobile: true },
    ];

    if (SCREENSHOT_DIR) fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });

    for (const vp of viewports) {
      mode.evidenceMode = "ok";
      await cdp.send("Emulation.setDeviceMetricsOverride", {
        width: vp.width,
        height: vp.height,
        deviceScaleFactor: vp.mobile ? 2 : 1,
        mobile: vp.mobile,
      });
      await cdp.send("Page.navigate", { url: `${baseUrl}/?vp=${vp.name}#operar` });
      const waitEnd = Date.now() + 5000;
      while (Date.now() < waitEnd) {
        const st = await cdp.eval(`document.getElementById("ec-status-pill")?.textContent || ""`);
        if (st && st !== "CARREGANDO") break;
        await new Promise((r) => setTimeout(r, 100));
      }

      const snap = await cdp.eval(`(() => {
        const ec = document.getElementById("front-aa-evidence-center");
        const vr = document.getElementById("front-r-visual-section");
        const banner = document.getElementById("vr-descriptive-banner");
        const pill = document.getElementById("ec-status-pill");
        const body = document.getElementById("ec-body");
        return {
          ecExists: Boolean(ec),
          vrExists: Boolean(vr),
          bannerText: banner?.textContent || "",
          role: ec?.getAttribute("role"),
          ariaLabel: ec?.getAttribute("aria-label"),
          status: pill?.textContent || "",
          hasSectionA: Boolean(document.getElementById("ec-section-a")),
          hasSectionB: Boolean(document.getElementById("ec-section-b")),
          hasSectionC: Boolean(document.getElementById("ec-section-c")),
          hasSectionD: Boolean(document.getElementById("ec-section-d")),
          hasSectionE: Boolean(document.getElementById("ec-section-e")),
          hasLatencyBox: Boolean(document.getElementById("ec-latency-correction")),
          text: body?.textContent || "",
          overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        };
      })()`);

      assert.equal(snap.ecExists, true, `Evidence Center missing on ${vp.name}`);
      assert.equal(snap.vrExists, true, `Visual Layer R1-R5 missing on ${vp.name}`);
      assert.match(snap.bannerText, /descritivas/i, `Descriptive banner missing on ${vp.name}`);
      assert.equal(snap.role, "region");
      assert.equal(snap.ariaLabel, "Central de Evidências e Governança");
      assert.equal(snap.status, "AUDITADO");
      assert.equal(snap.hasSectionA, true);
      assert.equal(snap.hasSectionB, true);
      assert.equal(snap.hasSectionC, true);
      assert.equal(snap.hasSectionD, true);
      assert.equal(snap.hasSectionE, true);
      assert.equal(snap.hasLatencyBox, true);
      assert.match(snap.text, /UNKNOWN \(nunca 0\)/);
      assert.match(snap.text, /NOT_ESTIMABLE/);
      assert.ok(snap.overflowX <= 2, `Horizontal overflow on ${vp.name}: ${snap.overflowX}px`);

      if (SCREENSHOT_DIR) {
        const shot = await cdp.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
        fs.writeFileSync(path.join(SCREENSHOT_DIR, `front_aa_${vp.name}.png`), Buffer.from(shot.data, "base64"));
      }
    }

    // Test tab switching: Prontidão & Contrato + Inventário B-Z
    await cdp.eval(`window.__TITAN_EVIDENCE_CENTER__.setTab("prontidao")`);
    const prontText = await cdp.eval(`document.getElementById("ec-body")?.textContent || ""`);
    assert.match(prontText, /WEB_PRODUCT_READINESS/);
    assert.match(prontText, /ECONOMIC_READINESS/);
    assert.match(prontText, /CI verde não significa vantagem preditiva/);

    await cdp.eval(`window.__TITAN_EVIDENCE_CENTER__.setTab("frentes")`);
    const frentesText = await cdp.eval(`document.getElementById("ec-body")?.textContent || ""`);
    assert.match(frentesText, /Frente B/);
    assert.match(frentesText, /Frente Z/);
    assert.match(frentesText, /NOT_CREATED_IN_HISTORY/);

    // Test API error state (HTTP 500) via manual refresh button
    mode.evidenceMode = "error";
    await cdp.eval(`document.getElementById("ec-refresh-btn").click()`);
    await new Promise((r) => setTimeout(r, 400));
    const errSnap = await cdp.eval(`({
      status: document.getElementById("ec-status-pill")?.textContent,
      errVisible: !document.getElementById("ec-error-box")?.classList.contains("hidden"),
      errText: document.getElementById("ec-error-box")?.textContent || "",
      bodyHtml: document.getElementById("ec-body")?.innerHTML || "",
    })`);
    assert.equal(errSnap.status, "ERRO_API");
    assert.equal(errSnap.errVisible, true);
    assert.match(errSnap.errText, /AGUARDAR/);
    assert.equal(errSnap.bodyHtml, "");

    // Test empty / missing data state ({})
    mode.evidenceMode = "empty";
    await cdp.eval(`document.getElementById("ec-refresh-btn").click()`);
    await new Promise((r) => setTimeout(r, 400));
    const emptySnap = await cdp.eval(`({
      status: document.getElementById("ec-status-pill")?.textContent,
      emptyVisible: !document.getElementById("ec-empty-box")?.classList.contains("hidden"),
      emptyText: document.getElementById("ec-empty-box")?.textContent || "",
    })`);
    assert.equal(emptySnap.status, "SEM_DADOS");
    assert.equal(emptySnap.emptyVisible, true);
    assert.match(emptySnap.emptyText, /AGUARDAR/);

    // Restore OK state and verify recovery
    mode.evidenceMode = "ok";
    await cdp.eval(`window.__TITAN_EVIDENCE_CENTER__.setTab("resumo"); document.getElementById("ec-refresh-btn").click()`);
    await new Promise((r) => setTimeout(r, 400));
    const recStatus = await cdp.eval(`document.getElementById("ec-status-pill")?.textContent`);
    assert.equal(recStatus, "AUDITADO");

    console.log("PASS: Front AA Chrome real acceptance (3 viewports, R1-R5 preserved, tabs, HTTP 500, empty state, accessibility).");
  } finally {
    cdp.close();
    chrome.kill("SIGKILL");
    server.close();
    fs.rmSync(userDataDir, { recursive: true, force: true });
  }
}

run().catch((err) => {
  console.error("FAIL:", err);
  process.exit(1);
});
