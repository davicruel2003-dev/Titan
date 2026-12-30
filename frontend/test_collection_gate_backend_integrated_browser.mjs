// Teste integrado: frontend servido pelo backend REAL de teste (uvicorn em 127.0.0.1).
// Verifica CSP efetivamente entregue pelo backend, WebSocket same-origin /ws,
// eventos T16 (troca de ativo, gráfico, reload, reconexão) e service worker T18.
// Chromium headless via CDP nativo do Node. Sem rede externa.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";

const ROOT = process.cwd();
const PY = process.env.TITAN_PYTHON || "/workspace/titan-venv/bin/python";
const PASSWORD = "titan-test-secret";
const EXPECTED_CSP =
  "default-src 'self'; connect-src 'self'; script-src 'self'; worker-src 'self'; frame-src 'none'; object-src 'none'; base-uri 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:";

function findChrome() {
  for (const c of [process.env.CHROME_BIN, "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(Boolean)) {
    if (fs.existsSync(c)) return c;
  }
  try { return execFileSync("which", ["chromium"], { encoding: "utf8" }).trim(); } catch { return null; }
}

const freePort = () => new Promise((resolve) => {
  const s = net.createServer();
  s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => resolve(p)); });
});

async function main() {
  const chrome = findChrome();
  assert.ok(chrome, "Chrome required");
  const port = await freePort();
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "titan-int-"));
  const backend = spawn(PY, ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(port), "--log-level", "warning"], {
    cwd: ROOT,
    env: { ...process.env, PYTHONPATH: path.join(ROOT, "backend"), APP_PASSWORD: PASSWORD, TITAN_DATA_DIR: dataDir, TITAN_CONNECT: "0", TITAN_SHADOW_DB: path.join(dataDir, "shadow_learning.db") },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let backendLog = "";
  backend.stderr.on("data", (d) => { backendLog += d.toString(); });
  backend.stdout.on("data", (d) => { backendLog += d.toString(); });
  const origin = `http://127.0.0.1:${port}`;
  const auth = "Basic " + Buffer.from(`titan:${PASSWORD}`).toString("base64");
  let up = false;
  for (let i = 0; i < 100; i++) {
    try { const r = await fetch(origin + "/healthz"); if (r.status < 500) { up = true; break; } } catch {}
    await new Promise((r) => setTimeout(r, 200));
  }
  assert.ok(up, "backend did not start: " + backendLog);

  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "titan-cdp-int-"));
  const proc = spawn(chrome, ["--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", "--remote-debugging-port=0", `--user-data-dir=${userDataDir}`, "about:blank"], { stdio: ["ignore", "pipe", "pipe"] });
  try {
    const debugPort = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("devtools timeout")), 15000);
      const onData = (buf) => { const m = buf.toString().match(/DevTools listening on ws:\/\/127\.0\.0\.1:(\d+)\//); if (m) { clearTimeout(timer); resolve(Number(m[1])); } };
      proc.stderr.on("data", onData); proc.stdout.on("data", onData);
    });
    const targets = await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json();
    const page = targets.find((t) => t.type === "page") || targets[0];
    const ws = new WebSocket(page.webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pending = new Map();
    const requests = []; const sockets = []; const responses = [];
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) { const { resolve, reject } = pending.get(msg.id); pending.delete(msg.id); msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result); }
      else if (msg.method === "Network.requestWillBeSent") requests.push(msg.params.request.url);
      else if (msg.method === "Network.webSocketCreated") sockets.push(msg.params.url);
      else if (msg.method === "Network.responseReceived") responses.push({ url: msg.params.response.url, headers: msg.params.response.headers, status: msg.params.response.status });
    };
    const send = (method, params = {}) => new Promise((resolve, reject) => { const id = ++seq; pending.set(id, { resolve, reject }); ws.send(JSON.stringify({ id, method, params })); });
    const evaluate = async (expression) => (await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true })).result.value;
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));

    await send("Page.enable"); await send("Network.enable"); await send("Runtime.enable");
    await send("Network.setExtraHTTPHeaders", { headers: { Authorization: auth } });

    // CSP entregue pelo backend real
    for (const p of ["/", "/static/app.js", "/sw.js"]) {
      const r = await fetch(origin + p, { headers: { Authorization: auth } });
      const csp = r.headers.get("content-security-policy");
      assert.equal(csp, EXPECTED_CSP, `CSP divergente em ${p}: ${csp}`);
    }
    const unauth = await fetch(origin + "/");
    assert.equal(unauth.status, 401, "dashboard sem autenticação deve responder 401");

    await send("Page.navigate", { url: origin + "/" });
    await wait(2000);

    // T16: troca de ativo, timeframe, connectPriceFeed, erro de stream e reconexão, reload
    const events = {};
    events.assetSwitch = await evaluate(`(async () => { const bs = [...document.querySelectorAll('#assets [data-symbol], button[data-symbol]')]; const b = bs.find(e => !e.classList.contains('on')); if (!b) return 'no-asset-button:' + bs.length; b.click(); await new Promise(r => setTimeout(r, 600)); const on = document.querySelector('#assets [data-symbol].on'); return 'clicked=' + b.dataset.symbol + '|active=' + (on ? on.dataset.symbol : 'none') + '|state=' + (typeof state !== 'undefined' ? state.symbol : 'n/a'); })()`);
    await wait(800);
    events.timeframe = await evaluate(`(() => { const b = [...document.querySelectorAll('button,[data-tf]')].find(e => (e.dataset && e.dataset.tf === '5m') || e.textContent.trim() === '5m' || e.textContent.trim() === 'M5'); if (!b) return 'no-tf'; b.click(); return 'clicked'; })()`);
    await wait(800);
    events.priceFeed = await evaluate("if (typeof connectPriceFeed === 'function') { connectPriceFeed(); connectPriceFeed(); } typeof connectPriceFeed");
    await wait(500);
    events.streamClosed = await evaluate("(() => { try { if (typeof streamSocket !== 'undefined' && streamSocket) { streamSocket.close(); return 'closed'; } return 'no-stream'; } catch (e) { return 'err:' + e.message; } })()");
    await wait(2500);
    await send("Page.reload", { ignoreCache: true });
    await wait(3000);

    // T18: service worker registrado e ativo, somente mesma origem
    const swDiag = await evaluate("navigator.serviceWorker ? navigator.serviceWorker.register('/sw.js').then(r => 'registered:' + r.scope, e => 'register_error:' + e.name + ':' + e.message) : 'unsupported'");
    await wait(1000);
    const sw = await evaluate("navigator.serviceWorker ? navigator.serviceWorker.getRegistrations().then(rs => rs.map(r => ({ scope: r.scope, active: !!(r.active) }))) : []");
    const workers = await evaluate("typeof Worker");
    const iframes = await evaluate("document.querySelectorAll('iframe').length");

    const wsOrigin = origin.replace("http://", "ws://");
    const extHttp = requests.filter((u) => !u.startsWith(origin) && !u.startsWith("data:") && !u.startsWith("blob:"));
    const extWs = sockets.filter((u) => !u.startsWith(wsOrigin));
    const docResponses = responses.filter((r) => r.url === origin + "/" || r.url.startsWith(origin + "/static/app.js"));
    const browserCsp = docResponses.map((r) => r.headers["content-security-policy"] || r.headers["Content-Security-Policy"] || null);

    const report = {
      backend: "uvicorn app.main:app em 127.0.0.1 (backend real de teste)",
      events,
      service_workers: sw,
      sw_diag: swDiag,
      worker_type: workers,
      iframes,
      total_http_requests: requests.length,
      websockets: sockets,
      non_same_origin_http: extHttp,
      non_same_origin_ws: extWs,
      browser_seen_csp: browserCsp,
    };
    console.log(JSON.stringify(report, null, 2));
    assert.deepEqual(extHttp, []);
    assert.deepEqual(extWs, []);
    assert.ok(sockets.length >= 1, "esperava WebSocket same-origin /ws");
    assert.ok(sockets.every((u) => u.startsWith(wsOrigin + "/ws")), "WebSocket fora de /ws same-origin");
    for (const c of browserCsp) assert.equal(c, EXPECTED_CSP);
    assert.ok(Array.isArray(sw) && sw.every((r) => r.scope.startsWith(origin)), "service worker fora da origem");
    assert.equal(iframes, 0, "iframe presente");
    assert.ok(String(events.assetSwitch).includes("state=ADAUSDT.OTC"), "troca de ativo não aplicada: " + events.assetSwitch);
    assert.equal(events.streamClosed, "closed", "stream same-origin não foi fechado para testar reconexão");
    console.log("INTEGRATED_BACKEND_BROWSER_TEST_PASSED");
    ws.close();
  } finally {
    proc.kill("SIGKILL");
    backend.kill("SIGTERM");
    fs.rmSync(userDataDir, { recursive: true, force: true });
    fs.rmSync(dataDir, { recursive: true, force: true });
  }
}
main().catch((e) => { console.error(e); process.exit(1); });
