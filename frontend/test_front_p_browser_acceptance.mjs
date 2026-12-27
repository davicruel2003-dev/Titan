// Frente P — Validação Visual Automatizada em Navegador Real (Chromium/Chrome via CDP nativo Node.js)
// Zero dependências externas: usa http, child_process, fs e WebSocket/fetch nativos do Node.js >= 22.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

const FRONTEND_DIR = path.resolve(process.cwd(), "frontend");
const SCREENSHOT_DIR = process.env.FRONT_P_SCREENSHOT_DIR || "";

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

function startIsolatedTestServer() {
  const mode = { failState: false, delayMs: 0, domainIndex: 0 };
  const now = () => Date.now();
  const buildState = () => {
    const ts = now() - 1500;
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
      decision_reason: "AGUARDAR — domínio XGLOBAL_OTC bloqueado (custos desconhecidos / sem autorização operacional).",
      p_up: 0.512,
      p_down: 0.488,
      confidence: 0.02,
      consensus: 0.5,
      trace_id: "titan-p-browser-trace-001",
    };
    return {
      selected: "BTCUSDT.OTC",
      session: { started_at_ms: ts - 600_000 },
      decisions: { "BTCUSDT.OTC": dec },
      probabilities: { rows: [dec] },
      paper: { account: { balance: 20.0, wins: 0, losses: 0, hypothetical_payout: 0.85 }, open_trades: [], closed_trades: [] },
      auto: { enabled: false, portfolio_mode: "10_ATIVOS", account: { balance: 20.0, wins: 0, losses: 0 }, open_trades: [], closed_trades: [] },
      scanner: { ranked: [{ symbol: "BTCUSDT.OTC", verdict: "AGUARDAR", consensus: 0.5, votes: [] }] },
      log: [{ symbol: "BTCUSDT.OTC", reason: "AGUARDAR — contrato operacional ativo", decided_at_ms: ts }],
      safety: {
        REAL_ORDERS: 0,
        LIVE_EXECUTION: "DISABLED",
        XGLOBAL_DEPENDENCY_ENABLED: false,
        MARTINGALE: "1.0x_HARD_BLOCKED",
      },
    };
  };

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    if (url.pathname === "/" || url.pathname === "/index.html") {
      res.writeHead(200, { "Content-Type": MIME[".html"] });
      res.end(fs.readFileSync(path.join(FRONTEND_DIR, "index.html")));
      return;
    }
    if (url.pathname === "/manifest.webmanifest") {
      res.writeHead(200, { "Content-Type": MIME[".webmanifest"] });
      res.end(fs.readFileSync(path.join(FRONTEND_DIR, "manifest.webmanifest")));
      return;
    }
    if (url.pathname.startsWith("/static/")) {
      const rel = path.basename(url.pathname);
      const fp = path.join(FRONTEND_DIR, rel);
      if (fs.existsSync(fp)) {
        const ext = path.extname(fp);
        res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
        res.end(fs.readFileSync(fp));
        return;
      }
    }
    if (url.pathname === "/api/state") {
      if (mode.delayMs > 0) await new Promise((r) => setTimeout(r, mode.delayMs));
      if (mode.failState) {
        res.writeHead(500, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ detail: "Simulated API outage for Front P audit" }));
        return;
      }
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(buildState()));
      return;
    }
    if (url.pathname === "/api/candles") {
      const base = Math.floor(Date.now() / 60000) * 60000;
      const candles = Array.from({ length: 20 }, (_, i) => ({
        open_time_ms: base - (20 - i) * 60000,
        open: 88000 + i * 5,
        high: 88020 + i * 5,
        low: 87980 + i * 5,
        close: 88010 + i * 5,
        volume: 12,
      }));
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({
        symbol: "BTCUSDT.OTC",
        interval: "1m",
        market_domain: "XGLOBAL_OTC",
        decision: "AGUARDAR",
        trace_id: "titan-p-candles-001",
        candles,
      }));
      return;
    }
    if (url.pathname === "/api/scanner") {
      const st = buildState();
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ rows: st.probabilities.rows }));
      return;
    }
    if (url.pathname === "/api/version") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ version: "front-p-audit" }));
      return;
    }
    if (url.pathname === "/api/stream") {
      res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
      res.write(": ping\n\n");
      return;
    }
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ ok: true, decision: "AGUARDAR", real_orders: 0 }));
  });

  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      resolve({ server, baseUrl: `http://127.0.0.1:${port}`, mode });
    });
  });
}

class CDPClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.seq = 0;
    this.pending = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener("open", () => resolve());
      this.ws.addEventListener("error", (e) => reject(e));
    });
    this.ws.addEventListener("message", (ev) => {
      const msg = JSON.parse(String(ev.data));
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message || JSON.stringify(msg.error)));
        else resolve(msg.result);
      }
    });
  }
  async send(method, params = {}) {
    await this.ready;
    const id = ++this.seq;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression) {
    const res = await this.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (res.exceptionDetails) throw new Error("Page eval exception: " + JSON.stringify(res.exceptionDetails));
    return res.result?.value;
  }
  close() {
    try { this.ws.close(); } catch {}
  }
}

async function launchChrome() {
  const bin = findChromeBinary();
  if (!bin) return null;
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "titan-front-p-chrome-"));
  const proc = spawn(bin, [
    "--headless=new",
    "--no-sandbox",
    "--disable-gpu",
    "--disable-dev-shm-usage",
    "--disable-extensions",
    "--remote-debugging-port=0",
    `--user-data-dir=${userDataDir}`,
    "about:blank",
  ], { stdio: ["ignore", "pipe", "pipe"] });

  const wsUrl = await new Promise((resolve, reject) => {
    let stderr = "";
    const timer = setTimeout(() => reject(new Error("Timed out waiting for Chrome DevTools WS: " + stderr)), 15000);
    proc.stderr.on("data", (chunk) => {
      stderr += chunk.toString();
      const match = stderr.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (match) {
        clearTimeout(timer);
        resolve(match[1]);
      }
    });
    proc.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`Chrome exited prematurely (${code}): ${stderr}`));
    });
  });

  // Get first page target WS URL
  const httpBase = wsUrl.replace(/^ws:\/\//, "http://").replace(/\/devtools\/browser\/.*$/, "");
  const targets = await (await fetch(`${httpBase}/json/list`)).json();
  const pageTarget = targets.find((t) => t.type === "page") || targets[0];
  assert.ok(pageTarget?.webSocketDebuggerUrl, "No page target found in Chrome");
  return { bin, proc, userDataDir, pageWsUrl: pageTarget.webSocketDebuggerUrl };
}

async function waitForSelectorText(cdp, selector, predicateSrc, timeoutMs = 8000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const ok = await cdp.eval(`(() => {
      const el = document.querySelector(${JSON.stringify(selector)});
      if (!el) return false;
      const txt = (el.textContent || "").trim();
      return (${predicateSrc})(txt);
    })()`);
    if (ok) return;
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error(`Timed out waiting for ${selector}`);
}

async function auditViewport(cdp, baseUrl, vpName, width, height, screenshotName) {
  await cdp.send("Emulation.setDeviceMetricsOverride", {
    width,
    height,
    deviceScaleFactor: 1,
    mobile: width < 700,
  });
  await cdp.send("Page.navigate", { url: baseUrl + "/?vp=" + encodeURIComponent(vpName) + "#operar" });
  await waitForSelectorText(cdp, "#desk-trace-id", "(t) => t.includes('titan-p-browser-trace-001')");

  const report = await cdp.eval(`(() => {
    const ids = [
      "desk-root",
      "desk-ticker",
      "desk-contract-card",
      "desk-market-info",
      "desk-decision-badge",
      "desk-op-state",
      "desk-domain-validation",
      "desk-cost-status",
      "desk-probs",
      "desk-timeframe",
      "desk-horizon",
      "desk-data-source",
      "desk-trace-id",
      "desk-abstention-reason"
    ];
    const items = {};
    for (const id of ids) {
      const el = document.getElementById(id);
      if (!el) { items[id] = { present: false }; continue; }
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      const txt = (el.textContent || "").trim();
      items[id] = {
        present: true,
        visible: r.width > 0 && r.height > 0 && cs.visibility !== "hidden" && cs.display !== "none" && Number(cs.opacity) > 0,
        fontSize: parseFloat(cs.fontSize || "0"),
        text: txt.slice(0, 140),
        hasBadValue: /\b(NaN|undefined|null|\[object Object\])\b/.test(txt),
        rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) },
      };
    }
    // Check overlap inside .v2-contract-grid cells
    const cells = Array.from(document.querySelectorAll(".v2-contract-grid > div")).map((el) => el.getBoundingClientRect());
    let overlaps = 0;
    for (let i = 0; i < cells.length; i++) {
      for (let j = i + 1; j < cells.length; j++) {
        const a = cells[i], b = cells[j];
        const ox = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (ox > 1 && oy > 1) overlaps += 1;
      }
    }
    const overflowX = document.documentElement.scrollWidth - window.innerWidth;
    return { items, overlaps, overflowX, innerWidth: window.innerWidth, scrollWidth: document.documentElement.scrollWidth };
  })()`);

  for (const [id, info] of Object.entries(report.items)) {
    assert.equal(info.present, true, `[${vpName}] missing #${id}`);
    assert.equal(info.visible, true, `[${vpName}] not visible #${id}`);
    assert.equal(info.hasBadValue, false, `[${vpName}] bad value in #${id}: ${info.text}`);
    assert.ok(info.fontSize >= 10, `[${vpName}] illegible fontSize in #${id}: ${info.fontSize}`);
  }
  assert.equal(report.overlaps, 0, `[${vpName}] detected ${report.overlaps} overlapping contract grid cells`);
  assert.ok(report.overflowX <= 2, `[${vpName}] horizontal overflow ${report.overflowX}px (scroll=${report.scrollWidth}, inner=${report.innerWidth})`);
  assert.equal(report.items["desk-decision-badge"].text, "AGUARDAR");
  assert.ok(report.items["desk-market-info"].text.includes("BTCUSDT.OTC"));
  assert.ok(report.items["desk-market-info"].text.includes("XGLOBAL_OTC"));
  assert.equal(report.items["desk-domain-validation"].text, "DATA_BLOCKED");
  assert.equal(report.items["desk-cost-status"].text, "DATA_BLOCKED");
  assert.equal(report.items["desk-timeframe"].text, "1m");
  assert.equal(report.items["desk-horizon"].text, "1");
  assert.equal(report.items["desk-data-source"].text, "XGLOBAL_OBSERVATION");
  assert.equal(report.items["desk-trace-id"].text, "titan-p-browser-trace-001");

  if (SCREENSHOT_DIR && screenshotName) {
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
    const shot = await cdp.send("Page.captureScreenshot", { format: "png" });
    fs.writeFileSync(path.join(SCREENSHOT_DIR, screenshotName), Buffer.from(shot.data, "base64"));
  }
  return report;
}

async function run() {
  const chrome = await launchChrome();
  if (!chrome) {
    console.error("FRONT_P_BROWSER_UNAVAILABLE: No Chrome/Chromium binary found.");
    process.exit(2);
  }
  const { server, baseUrl, mode } = await startIsolatedTestServer();
  const cdp = new CDPClient(chrome.pageWsUrl);
  try {
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");

    // 1. Desktop 1440x900
    const rDesk = await auditViewport(cdp, baseUrl, "desktop-1440x900", 1440, 900, "desktop-1440x900.png");

    // 2. Reload verification on desktop
    await cdp.send("Page.reload", { ignoreCache: true });
    await waitForSelectorText(cdp, "#desk-trace-id", "(t) => t.includes('titan-p-browser-trace-001')");
    const decAfterReload = await cdp.eval("document.getElementById('desk-decision-badge').textContent.trim()");
    assert.equal(decAfterReload, "AGUARDAR");

    // 3. Radar view verification on desktop
    await cdp.eval("go('radar')");
    await waitForSelectorText(cdp, "#view-radar", "(t) => t.includes('Radar')");
    const radarOk = await cdp.eval(`(() => {
      const el = document.getElementById('view-radar');
      const r = el.getBoundingClientRect();
      return { visible: r.width > 0 && r.height > 0, hasOtc: el.textContent.includes('.OTC'), hasAguardar: !el.innerHTML.includes('<em>COMPRAR</em>') && !el.innerHTML.includes('<em>VENDER</em>') };
    })()`);
    assert.equal(radarOk.visible, true);
    assert.equal(radarOk.hasOtc, true);
    assert.equal(radarOk.hasAguardar, true);
    if (SCREENSHOT_DIR) {
      const shot = await cdp.send("Page.captureScreenshot", { format: "png" });
      fs.writeFileSync(path.join(SCREENSHOT_DIR, "radar-1440x900.png"), Buffer.from(shot.data, "base64"));
    }

    // 4. Mobile 1: 390x844
    const rMob1 = await auditViewport(cdp, baseUrl, "mobile-390x844", 390, 844, "mobile-390x844.png");

    // 5. Mobile 2: 360x740
    const rMob2 = await auditViewport(cdp, baseUrl, "mobile-360x740", 360, 740, "mobile-360x740.png");

    // 6. Delayed API response (350ms) on desktop
    mode.delayMs = 350;
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    await cdp.send("Page.navigate", { url: baseUrl + "/?case=delayed#operar" });
    await waitForSelectorText(cdp, "#desk-trace-id", "(t) => t.includes('titan-p-browser-trace-001')", 10000);
    assert.equal(await cdp.eval("document.getElementById('desk-decision-badge').textContent.trim()"), "AGUARDAR");
    mode.delayMs = 0;

    // 7. API unavailable (HTTP 500) on desktop
    mode.failState = true;
    await cdp.send("Page.navigate", { url: baseUrl + "/?case=outage#operar" });
    await waitForSelectorText(cdp, "#desk-data-source", "(t) => t === 'API_UNAVAILABLE'", 8000);
    const failState = await cdp.eval(`({
      decision: document.getElementById('desk-decision-badge').textContent.trim(),
      opState: document.getElementById('desk-op-state').textContent.trim(),
      source: document.getElementById('desk-data-source').textContent.trim(),
      traceId: document.getElementById('desk-trace-id').textContent.trim(),
      reason: document.getElementById('desk-abstention-reason').textContent.trim(),
    })`);
    assert.equal(failState.decision, "AGUARDAR");
    assert.equal(failState.source, "API_UNAVAILABLE");
    assert.equal(failState.traceId, "AUSENTE");
    assert.ok(failState.opState.includes("API_UNAVAILABLE"));
    assert.ok(failState.reason.includes("API indisponível"));
    if (SCREENSHOT_DIR) {
      const shot = await cdp.send("Page.captureScreenshot", { format: "png" });
      fs.writeFileSync(path.join(SCREENSHOT_DIR, "api-unavailable-1440x900.png"), Buffer.from(shot.data, "base64"));
    }

    console.log("FRONT_P_BROWSER_BINARY:", chrome.bin);
    console.log("FRONT_P_BROWSER_VIEWPORTS_PASSED:", JSON.stringify({
      "desktop-1440x900": { overlaps: rDesk.overlaps, overflowX: rDesk.overflowX },
      "mobile-390x844": { overlaps: rMob1.overlaps, overflowX: rMob1.overflowX },
      "mobile-360x740": { overlaps: rMob2.overlaps, overflowX: rMob2.overflowX },
      reload: "PASS",
      radar: "PASS",
      delayedApi350ms: "PASS",
      apiUnavailable500: "PASS",
    }));
    console.log("FRONT_P_BROWSER_VISUAL_ACCEPTANCE_TESTS_PASSED: 100%");
  } finally {
    cdp.close();
    server.close();
    chrome.proc.kill("SIGKILL");
    try { fs.rmSync(chrome.userDataDir, { recursive: true, force: true }); } catch {}
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
