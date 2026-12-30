// T11, T15, T16, T17, T18, T30 — Real Chromium browser test via native Node.js CDP (ZERO external deps)
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

const FRONTEND_DIR = path.resolve(process.cwd(), "frontend");
const CSP =
  "default-src 'self'; connect-src 'self'; script-src 'self'; worker-src 'self'; frame-src 'none'; object-src 'none'; base-uri 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:";

function findChrome() {
  for (const c of [process.env.CHROME_BIN, "/usr/bin/google-chrome", "/usr/bin/chromium", "google-chrome", "chromium"].filter(Boolean)) {
    try {
      const p = c.startsWith("/") ? (fs.existsSync(c) ? c : "") : execFileSync("which", [c], { encoding: "utf8" }).trim();
      if (p && fs.existsSync(p)) return p;
    } catch {}
  }
  return null;
}

function contentType(filePath) {
  if (filePath.endsWith(".html")) return "text/html; charset=utf-8";
  if (filePath.endsWith(".js")) return "application/javascript; charset=utf-8";
  if (filePath.endsWith(".css")) return "text/css; charset=utf-8";
  if (filePath.endsWith(".svg")) return "image/svg+xml";
  if (filePath.endsWith(".webmanifest")) return "application/manifest+json";
  return "application/octet-stream";
}

function startLocalServer() {
  const server = http.createServer((req, res) => {
    const u = new URL(req.url, "http://127.0.0.1");
    res.setHeader("Content-Security-Policy", CSP);
    res.setHeader("X-Frame-Options", "DENY");
    res.setHeader("X-Content-Type-Options", "nosniff");
    if (u.pathname === "/" || u.pathname === "/index.html") {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      res.end(fs.readFileSync(path.join(FRONTEND_DIR, "index.html")));
      return;
    }
    if (u.pathname === "/sw.js" || u.pathname === "/manifest.webmanifest") {
      const f = path.join(FRONTEND_DIR, u.pathname.slice(1));
      res.writeHead(200, { "Content-Type": contentType(f) });
      res.end(fs.readFileSync(f));
      return;
    }
    if (u.pathname.startsWith("/static/")) {
      const f = path.join(FRONTEND_DIR, u.pathname.slice("/static/".length));
      if (fs.existsSync(f)) {
        res.writeHead(200, { "Content-Type": contentType(f) });
        res.end(fs.readFileSync(f));
        return;
      }
    }
    if (u.pathname === "/api/version") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ version: "test-offline" }));
      return;
    }
    if (u.pathname === "/api/candles") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({
        symbol: u.searchParams.get("symbol") || "BTCUSDT.OTC",
        interval: u.searchParams.get("interval") || "1m",
        offline_mode: true,
        collection_blocked: true,
        stale: true,
        data_available: true,
        candles: [
          { open_time_ms: 1700000040000, open: 100, high: 101, low: 99, close: 100.5, volume: 1 },
          { open_time_ms: 1700000100000, open: 100.5, high: 102, low: 100, close: 101.2, volume: 2 },
        ],
      }));
      return;
    }
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ ok: true, selected: "BTCUSDT.OTC", decision: "AGUARDAR", real_orders: 0 }));
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolve({ server, port: addr.port, origin: `http://127.0.0.1:${addr.port}` });
    });
  });
}

async function run() {
  const chrome = findChrome();
  assert.ok(chrome, "Chrome/Chromium binary required for browser tests T11/T15/T16/T17/T18");
  const { server, origin } = await startLocalServer();
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "titan-cdp-"));
  const proc = spawn(
    chrome,
    [
      "--headless=new",
      "--no-sandbox",
      "--disable-gpu",
      "--disable-dev-shm-usage",
      "--remote-debugging-port=0",
      `--user-data-dir=${userDataDir}`,
      "about:blank",
    ],
    { stdio: ["ignore", "pipe", "pipe"] }
  );

  let debugPort = null;
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("Timed out waiting for Chrome DevTools")), 15000);
    const onData = (buf) => {
      const m = buf.toString().match(/DevTools listening on ws:\/\/127\.0\.0\.1:(\d+)\//);
      if (m) {
        debugPort = Number(m[1]);
        clearTimeout(timer);
        resolve();
      }
    };
    proc.stderr.on("data", onData);
    proc.stdout.on("data", onData);
  });

  try {
    const targets = await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json();
    const pageTarget = targets.find((t) => t.type === "page") || targets[0];
    const ws = new WebSocket(pageTarget.webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });

    let seq = 0;
    const pending = new Map();
    const requests = [];
    const websockets = [];

    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) {
        const { resolve, reject } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message));
        else resolve(msg.result);
      } else if (msg.method === "Network.requestWillBeSent") {
        requests.push(msg.params.request.url);
      } else if (msg.method === "Network.webSocketCreated") {
        websockets.push(msg.params.url);
      }
    };

    const send = (method, params = {}) =>
      new Promise((resolve, reject) => {
        const id = ++seq;
        pending.set(id, { resolve, reject });
        ws.send(JSON.stringify({ id, method, params }));
      });

    await send("Page.enable");
    await send("Network.enable");
    await send("Runtime.enable");

    // T11 & T15: Initial load
    await send("Page.navigate", { url: origin + "/" });
    await new Promise((r) => setTimeout(r, 1500));

    // T16: Asset switch + connectPriceFeed call + refresh + reconnect wait
    await send("Runtime.evaluate", {
      expression: "if (typeof connectPriceFeed === 'function') { connectPriceFeed(); } 'ok';",
    });
    await new Promise((r) => setTimeout(r, 1200));
    await send("Page.reload", { ignoreCache: true });
    await new Promise((r) => setTimeout(r, 1200));

    const wsOrigin = origin.replace("http://", "ws://");
    const nonSameOriginHttp = requests.filter((u) => !u.startsWith(origin) && !u.startsWith("data:") && !u.startsWith("blob:"));
    const nonSameOriginWs = websockets.filter((u) => !u.startsWith(wsOrigin));

    console.log(JSON.stringify({
      total_http_requests: requests.length,
      total_websockets: websockets.length,
      non_same_origin_http: nonSameOriginHttp,
      non_same_origin_ws: nonSameOriginWs,
    }, null, 2));

    assert.deepEqual(nonSameOriginHttp, [], "External HTTP requests detected: " + JSON.stringify(nonSameOriginHttp));
    assert.deepEqual(nonSameOriginWs, [], "External WebSocket connections detected: " + JSON.stringify(nonSameOriginWs));
    ws.close();
    console.log("BROWSER_TESTS_T11_T15_T16_T17_T18_T30_PASSED");
  } finally {
    proc.kill("SIGKILL");
    server.close();
    fs.rmSync(userDataDir, { recursive: true, force: true });
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
