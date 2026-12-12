const ASSETS = ["ADAUSDT.OTC","BTCUSDT.OTC","ETHUSDT.OTC","SOLUSDT.OTC","XRPUSDT.OTC","EURUSD.OTC","GBPUSD.OTC","EURGBP.OTC","USDJPY.OTC","GOOGLUSDT.OTC"];
const MODES = { Cauteloso: 0.60, Equilibrado: 0.55, Ousado: 0.52 };
const state = {
  view: "inicio",
  symbol: "BTCUSDT.OTC",
  interval: "1m",
  horizon: 1,
  mode: "Equilibrado",
  configOpen: false,
  payload: null,
  candles: [],
  ranking: null,
  radar: [],
};

const $ = (id) => document.getElementById(id);

function money(value) {
  return new Intl.NumberFormat("pt-BR", { style: "currency", currency: "USD" }).format(Number(value) || 0);
}

function streamUrl() {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return proto + "//" + window.location.host + "/ws";
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || response.statusText);
  return data;
}

function spToday() {
  return new Intl.DateTimeFormat("pt-BR", { timeZone: "America/Sao_Paulo" }).format(new Date());
}

function spKey(ms) {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "America/Sao_Paulo" }).format(new Date(ms));
}

function letter(ms) {
  const name = new Intl.DateTimeFormat("en-US", { timeZone: "America/Sao_Paulo", weekday: "short" }).format(new Date(ms));
  return { Sun: "D", Mon: "S", Tue: "T", Wed: "Q", Thu: "Q", Fri: "S", Sat: "S" }[name] || "·";
}

function rowFor(symbol) {
  const rows = state.payload?.probabilities?.rows || [];
  return rows.find((row) => row.symbol === symbol) || {};
}

function localSuggestion(row) {
  const threshold = MODES[state.mode];
  const pUp = Number(row.p_up);
  const server = row.suggestion || "AGUARDAR";
  const pSide = Number.isFinite(pUp) ? (server === "VENDA" ? 1 - pUp : pUp) : null;
  if (!Number.isFinite(pUp) || server === "AGUARDAR") {
    return { suggestion: "AGUARDAR", reason: row.reason || "sem probabilidade medida", threshold, pSide };
  }
  if (pSide < threshold) {
    return { suggestion: "AGUARDAR", reason: `modo ${state.mode} exige p ≥ ${threshold.toFixed(2)}; o painel ficou em AGUARDAR`, threshold, pSide };
  }
  const payout = state.payload?.paper?.account?.hypothetical_payout;
  if (payout) {
    const line = 1 / (1 + Number(payout));
    if (pSide < line) return { suggestion: "AGUARDAR", reason: `p=${pSide.toFixed(3)} abaixo do break-even ${line.toFixed(3)}`, threshold, pSide };
  }
  return { suggestion: server, reason: `p=${pSide.toFixed(3)} acima do limiar ${threshold.toFixed(2)}`, threshold, pSide };
}

function evText(row) {
  const payout = state.payload?.paper?.account?.hypothetical_payout;
  const guess = localSuggestion(row);
  if (!payout) return "EV: informe o payout hipotético. Break-even indisponível.";
  const p = guess.pSide ?? Math.max(Number(row.p_up) || 0, 1 - (Number(row.p_up) || 0));
  const ev = p * payout - (1 - p);
  const be = 1 / (1 + payout);
  return `EV hipotético ${ev.toFixed(3)} por unidade · break-even ${be.toFixed(3)} · HIPOTÉTICO — NÃO AUTENTICADO`;
}

function drawChart(canvas) {
  if (!canvas) return;
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth || 360;
  const height = canvas.clientHeight || 230;
  canvas.width = Math.floor(width * dpr);
  canvas.height = Math.floor(height * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#000000";
  ctx.fillRect(0, 0, width, height);
  const rows = state.candles.slice(-48);
  if (!rows.length) {
    ctx.fillStyle = "#8d8d8d";
    ctx.font = "14px system-ui";
    ctx.fillText("Sem candles reais neste recorte.", 16, height / 2);
    return;
  }
  const max = Math.max(...rows.map((c) => c.high));
  const min = Math.min(...rows.map((c) => c.low));
  const pad = (max - min) * 0.08 || max * 0.002;
  const y = (price) => 16 + (1 - (price - (min - pad)) / (max - min + pad * 2)) * (height - 32);
  ctx.strokeStyle = "#1a1a1a";
  for (let i = 1; i < 4; i++) {
    ctx.beginPath();
    ctx.moveTo(0, (height / 4) * i);
    ctx.lineTo(width, (height / 4) * i);
    ctx.stroke();
  }
  const slot = width / rows.length;
  rows.forEach((candle, i) => {
    const x = i * slot + slot / 2;
    const up = candle.close >= candle.open;
    ctx.strokeStyle = up ? "#00ff7f" : "#ff4d6a";
    ctx.fillStyle = ctx.strokeStyle;
    ctx.beginPath();
    ctx.moveTo(x, y(candle.high));
    ctx.lineTo(x, y(candle.low));
    ctx.stroke();
    const top = y(Math.max(candle.open, candle.close));
    const bot = y(Math.min(candle.open, candle.close));
    ctx.fillRect(x - Math.max(2, slot * 0.28), top, Math.max(3, slot * 0.5), Math.max(1, bot - top));
  });
  const last = rows[rows.length - 1].close;
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = "#00ff7f";
  ctx.beginPath();
  ctx.moveTo(0, y(last));
  ctx.lineTo(width - 78, y(last));
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = "#00ff7f";
  ctx.fillRect(width - 76, y(last) - 10, 72, 20);
  ctx.fillStyle = "#04140c";
  ctx.font = "11px system-ui";
  ctx.fillText(last.toFixed(last < 10 ? 4 : 2), width - 72, y(last) + 4);
}

function weekBars(trades) {
  const days = [];
  for (let i = 6; i >= 0; i--) {
    const ms = Date.now() - i * 86400000;
    days.push({ key: spKey(ms), letter: letter(ms), wins: 0, n: 0 });
  }
  (trades || []).forEach((trade) => {
    if (!trade.closed_at_ms || !trade.result) return;
    const key = spKey(trade.closed_at_ms);
    const day = days.find((item) => item.key === key);
    if (!day) return;
    day.n += 1;
    if (trade.result === "WIN") day.wins += 1;
  });
  return days;
}

function statsOf(trades) {
  const closed = (trades || []).filter((trade) => trade.result);
  const wins = closed.filter((trade) => trade.result === "WIN").length;
  const pnl = closed.reduce((sum, trade) => sum + (Number(trade.pnl) || 0), 0);
  return { n: closed.length, wins, pnl, rate: closed.length ? wins / closed.length : 0 };
}

function autoBook() {
  return state.payload?.auto || {
    status: "OFF",
    enabled: false,
    account: { balance: 20 },
    open_trades: [],
    trades: [],
    stake: 1,
    goal_120: 120,
    goal_1000_locked: true,
    assumed_payout_label: "PAYOUT SUPOSITO 80% — NÃO AUTENTICADO",
    payout_autenticado: "NÃO AUTENTICADO",
  };
}

function tradeLine(trade) {
  const label = trade.label ? ` · ${trade.label}` : "";
  return `<div class="flag"><span>${trade.symbol} ${trade.direction}${label}</span><b>${trade.result || "aberta"}</b></div>`;
}

async function setAuto(enabled) {
  await api("/api/auto", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
  await refresh();
}

function renderInicio() {
  const paper = state.payload?.paper?.account || { balance: 20 };
  const auto = autoBook();
  const goal = 120;
  const progress = Math.max(0, Math.min(1, (Number(paper.balance) - 20) / (goal - 20)));
  const dash = 251.3;
  const rows = state.payload?.probabilities?.rows || [];
  const sample = rows.find((row) => row.symbol === "BTCUSDT.OTC") || rows[0] || {};
  const band = sample.band || {};
  const wilson = band.wilson95 || [];
  const rate = band.freq_up;
  const bars = weekBars(state.payload?.experimental?.trades);
  $("view-inicio").innerHTML = `
    <div class="brand"><span class="mark">T</span> TITAN VISION AI</div>
    <section class="card">
      <div class="row"><span class="badge">PAPER</span><span class="muted">meta 1000 bloqueada</span></div>
      <div class="arc-wrap">
        <svg viewBox="0 0 200 120" aria-hidden="true">
          <path d="M20 100 A80 80 0 0 1 180 100" fill="none" stroke="#1a1a1a" stroke-width="14" stroke-linecap="round"/>
          <path d="M20 100 A80 80 0 0 1 180 100" fill="none" stroke="#00ff7f" stroke-width="14" stroke-linecap="round" stroke-dasharray="${(progress * dash).toFixed(1)} ${dash}"/>
        </svg>
        <div class="arc-label"><span class="muted">Saldo paper</span><strong>${money(paper.balance)}</strong><span class="muted">rumo a ${money(goal)}</span></div>
      </div>
      <p class="muted">Operar automático ${auto.status} · saldo paper automático ${money(auto.account.balance)} · meta US$ 120 · US$ 1.000 bloqueada</p>
      <div class="split">
        <button type="button" class="btn ghost" id="go-reset">Resetar paper</button>
        <button type="button" class="btn solid" id="go-sim">Simular</button>
      </div>
    </section>
    <section class="card">
      <div class="row"><h2>Inteligência da IA</h2><span class="muted">estudo</span></div>
      <p class="signal-word wait">${rate == null ? "—" : (rate * 100).toFixed(1) + "%"}</p>
      <p class="muted">Acerto fora da amostra na faixa da probabilidade. IC 95% ${wilson.length ? (wilson[0] * 100).toFixed(1) + "–" + (wilson[1] * 100).toFixed(1) + "%" : "—"} · n=${band.n || 0}</p>
      <p class="muted">Brier ${sample.brier_oos == null ? "—" : Number(sample.brier_oos).toFixed(3)} · uma moeda fica em 0,250</p>
      <p><b>LIMITE DE ACERTIVIDADE COMPLETO</b></p>
      <p class="seal">NOT_CERTIFIED — EVIDÊNCIA INSUFICIENTE</p>
      <div class="bars">${bars.map((day) => `<div><i class="${day.n ? "on" : ""}" style="height:${day.n ? Math.max(18, (day.wins / day.n) * 72) : 18}px"></i><span>${day.letter}</span></div>`).join("")}</div>
      <p class="muted">${bars.some((day) => day.n) ? "Acerto do paper experimental por dia." : "Sem operações experimentais fechadas nestes 7 dias."}</p>
    </section>
    <h3 class="muted">Ferramentas</h3>
    ${[
      ["operar", "Operar", "Gráfico, sinal e paper"],
      ["radar", "Radar", "Os dez ativos autorizados"],
      ["avancado", "Mesa avançada", "Comitê e operação manual"],
      ["historico", "Histórico", "Resultado do dia"],
      ["estudo", "Estudo / Auditoria", "Limite, relatório e fontes"],
      ["inicio", "Simulação", "Monte Carlo 20 → 1000"],
    ].map(([go, title, note]) => `<button type="button" class="tool" data-go="${go}" data-sim="${title === "Simulação" ? "1" : ""}"><span><b>${title}</b><span class="muted"> ${note}</span></span><span>›</span></button>`).join("")}
  `;
  $("go-reset").onclick = () => $("confirm").classList.remove("hidden");
  $("go-sim").onclick = () => openSim();
  $("view-inicio").querySelectorAll("[data-go]").forEach((button) => {
    button.onclick = () => {
      if (button.dataset.sim === "1") openSim();
      else go(button.dataset.go);
    };
  });
}

function renderOperar() {
  const row = rowFor(state.symbol);
  const guess = localSuggestion(row);
  const paper = state.payload?.paper?.account || { balance: 20 };
  const auto = autoBook();
  const disabled = guess.suggestion === "AGUARDAR";
  const open = state.configOpen ? "open" : "";
  const opened = auto.open_trades || [];
  const recent = (auto.trades || []).slice(0, 8);
  $("view-operar").innerHTML = `
    <div class="topbar"><div class="brand"><span class="mark">T</span> TITAN</div><b>${money(auto.account.balance)}</b></div>
    <button type="button" class="btn ${auto.enabled ? "auto-on" : "auto-off"}" id="auto-toggle">Operar ${auto.status}</button>
    <section class="card">
      <div class="row"><span class="badge">PAPER</span><b>${auto.status}</b></div>
      <p><span class="muted">Saldo paper</span> <strong>${money(auto.account.balance)}</strong></p>
      <p class="muted">Começa em US$ 20. Meta US$ 120. Meta de US$ 1.000 bloqueada.</p>
      <p class="muted">Stake fixa ${money(auto.stake || 1)}. ${auto.assumed_payout_label}. Payout autenticado: ${auto.payout_autenticado}.</p>
      <p class="muted">Sugestão sem certificado entra como TESTE — NÃO CERTIFICADO. AGUARDAR não opera.</p>
      <h3>Abertas</h3>
      ${opened.length ? opened.map(tradeLine).join("") : "<p class='muted'>Nenhuma operação paper aberta.</p>"}
      <h3>Histórico</h3>
      ${recent.length ? recent.map(tradeLine).join("") : "<p class='muted'>Sem histórico do paper automático.</p>"}
    </section>
    <div class="row" style="margin-top:8px">
      <div><b>${state.symbol}</b><div class="muted">ativo autorizado</div></div>
      <button type="button" class="btn ghost" id="swap" style="width:auto">Trocar ativo</button>
    </div>
    <canvas class="chart" id="chart"></canvas>
    <div class="tfs" id="tfs"></div>
    <section class="card">
      <div class="muted">SINAL</div>
      <div class="signal-word ${guess.suggestion === "COMPRA" ? "buy" : guess.suggestion === "VENDA" ? "sell" : "wait"}">${guess.suggestion}</div>
      <p>P(alta) ${row.p_up == null ? "—" : (row.p_up * 100).toFixed(1) + "%"} · P(baixa) ${row.p_down == null ? "—" : (row.p_down * 100).toFixed(1) + "%"}</p>
      <p class="seal">${row.seal || "NÃO CERTIFICADO — probabilidade estimada"}</p>
      <p class="muted">${evText(row)}</p>
      <p class="muted">${guess.reason || ""}</p>
    </section>
    <section class="acc ${open}" id="config">
      <button type="button" id="config-toggle">Configurações <span class="muted">entrada ${money(0.4)} · meta 120 · expira ${state.horizon}</span></button>
      <div class="body">
        <div class="field"><span>ENTRADA</span><b>US$ 0,40 fixos</b><div class="muted">Stake do paper experimental. Não muda com o modo.</div></div>
        <div class="field"><span>META</span><b>US$ 120</b><div class="muted">US$ 1.000 bloqueada.</div></div>
        <div class="field"><span>STOP LOSS (paper)</span><b>pausa por drawdown e perda diária</b><div class="muted">Limites do simulador. Não aumenta a mão.</div></div>
        <div class="field"><span>EXPIRAÇÃO</span><select id="horizon">${[1,2,3,4,5].map((n) => `<option ${n === state.horizon ? "selected" : ""}>${n}</option>`).join("")}</select></div>
        <div class="field"><span>PAYOUT HIPOTÉTICO</span><input id="payout" inputmode="decimal" placeholder="lucro % ex. 80" /></div>
        <button type="button" class="btn ghost" id="save-payout">Guardar payout hipotético</button>
        <div class="field"><span>MODO</span><div class="modes" id="modes">${Object.keys(MODES).map((name) => `<button type="button" data-mode="${name}" class="${name === state.mode ? "on" : ""}">${name}</button>`).join("")}</div><div class="muted">Só muda o limiar da probabilidade.</div></div>
      </div>
    </section>
    <section class="card">
      <div class="row"><b>Operações</b><button type="button" class="btn ghost" id="see-history" style="width:auto">Ver histórico completo</button></div>
    </section>
    <button type="button" class="btn solid fab" id="do-trade" ${disabled ? "disabled" : ""}>Operar (paper)</button>
    <p class="muted" id="trade-reason">${disabled ? guess.reason : ""}</p>
    <p class="foot">Simulação em PAPER. Nenhuma ordem real. Não é recomendação de investimento.</p>
  `;
  drawChart($("chart"));
  $("tfs").innerHTML = ["1m","5m","15m","30m","1h"].map((tf) => `<button type="button" data-tf="${tf}" class="${tf === state.interval ? "on" : ""}">${tf.toUpperCase()}</button>`).join("");
  $("tfs").onclick = async (event) => {
    if (!event.target.dataset.tf) return;
    state.interval = event.target.dataset.tf;
    await loadCandles();
    render();
  };
  $("swap").onclick = () => openAssets();
  $("config-toggle").onclick = () => { state.configOpen = !state.configOpen; render(); };
  $("horizon").onchange = (event) => { state.horizon = Number(event.target.value); render(); };
  $("modes").onclick = (event) => {
    if (!event.target.dataset.mode) return;
    state.mode = event.target.dataset.mode;
    render();
  };
  $("save-payout").onclick = async () => {
    const raw = $("payout").value.trim();
    if (!raw) return;
    await api("/api/paper/hypothetical-payout", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ percent: Number(raw) }) });
    await refresh();
  };
  $("see-history").onclick = () => go("historico");
  $("auto-toggle").onclick = () => setAuto(!auto.enabled);
  $("do-trade").onclick = () => place(guess.suggestion, false);
  if (state.configOpen && !state.configScrolled) {
    state.configScrolled = true;
    window.scrollTo(0, 150);
  }
}

function renderHistorico() {
  const trades = state.payload?.experimental?.trades || [];
  const autoTrades = state.payload?.auto?.trades || [];
  const today = spKey(Date.now());
  const todays = trades.filter((trade) => spKey(trade.opened_at_ms) === today);
  const autoToday = autoTrades.filter((trade) => spKey(trade.opened_at_ms) === today);
  const stats = statsOf(autoToday.filter((trade) => trade.result).concat(todays.filter((trade) => trade.result)));
  $("view-historico").innerHTML = `
    <div class="topbar"><button type="button" class="back" id="back">←</button><div><b>Histórico</b><div class="muted">Operações de hoje · ${spToday()}</div></div><button type="button" class="btn ghost" id="reload" style="width:auto">Atualizar</button></div>
    <div class="metrics">
      <div><span class="muted">RESULTADO</span><b>${money(stats.pnl)}</b></div>
      <div><span class="muted">OPERAÇÕES</span><b>${stats.n}</b></div>
      <div><span class="muted">ACERTO</span><b>${stats.n ? (stats.rate * 100).toFixed(0) + "%" : "0%"}</b></div>
    </div>
    <section class="card">
      <h3>Paper automático</h3>
      ${autoToday.length ? autoToday.map(tradeLine).join("") : "<p>Nenhuma operação automática hoje.</p>"}
      <p class="muted">Stake fixa de US$ 1. Payout suposto de 80%, não autenticado. TESTE — NÃO CERTIFICADO marca sugestão sem certificado.</p>
    </section>
    <section class="card">${todays.length ? todays.map((trade) => `<div class="flag"><span>${trade.symbol} ${trade.direction} ${trade.payout_source === "MANUAL" ? "MANUAL" : ""}</span><b>${trade.result || "aberta"}</b></div>`).join("") : "<p>Nenhuma operação experimental hoje.</p>"}</section>
    <p class="muted">Paper experimental, não certificado. O paper do sinal certificado não recebe estas ordens.</p>
  `;
  $("back").onclick = () => go("operar");
  $("reload").onclick = () => refresh();
}

function renderRadar() {
  const blips = ASSETS.map((symbol, index) => {
    const angle = (-Math.PI / 2) + (index / ASSETS.length) * Math.PI * 2;
    const x = 50 + Math.cos(angle) * 38;
    const y = 50 + Math.sin(angle) * 38;
    const found = state.radar.find((item) => item.symbol === symbol);
    return `<div class="blip" style="left:${x}%;top:${y}%">${symbol.replace("USDT.OTC","").replace(".OTC","")}${found ? `<em>${found.suggestion === "AGUARDAR" ? "aguardar" : found.suggestion}</em>` : ""}</div>`;
  }).join("");
  const allWait = state.radar.length && state.radar.every((item) => item.suggestion === "AGUARDAR");
  $("view-radar").innerHTML = `
    <h2>Radar</h2>
    <p class="muted">Varre os dez ativos autorizados e mostra a condição, sem certificar.</p>
    <div class="radar-stage"><div class="radar"></div><div class="sweep"></div><div class="hub">IA</div>${blips}</div>
    <button type="button" class="btn solid" id="scan">Iniciar varredura</button>
    <section class="card" id="scan-out">${allWait ? "<b>Nenhum ativo em condição — AGUARDAR</b><p class='seal'>NÃO CERTIFICADO — probabilidade estimada</p>" : (state.radar[0] ? `<b>${state.radar[0].symbol}</b><p class="seal">${state.radar[0].seal || "NÃO CERTIFICADO"}</p><p class="muted">Maior distância de 50% nesta varredura. Não é ordem.</p>` : "<p class='muted'>A varredura ainda não rodou.</p>")}</section>
  `;
  $("scan").onclick = scan;
}

function renderAvancado() {
  const row = rowFor(state.symbol);
  const votes = (state.payload?.decisions?.[state.symbol]?.votes) || [];
  $("view-avancado").innerHTML = `
    <div class="topbar"><b>Mesa avançada</b><span class="badge">PAPER</span></div>
    <div class="row"><b>${state.symbol}</b><button type="button" class="btn ghost" id="swap2" style="width:auto">Trocar ativo</button></div>
    <canvas class="chart" id="chart2"></canvas>
    <button type="button" class="btn solid" id="analyze" style="margin-top:10px;background:#d6ff4a;color:#04140c">Análise com IA</button>
    <div class="split" style="margin-top:10px">
      <button type="button" class="btn buy" id="buy">Comprar (paper)</button>
      <button type="button" class="btn down" id="sell">Vender (paper)</button>
    </div>
    <p class="muted">Manual. Não conta para certificação.</p>
    <section class="acc" id="acc-config"><button type="button">Configurações</button><div class="body"><p>Entrada fixa US$ 0,40. Meta US$ 120. Expiração ${state.horizon}. Modo ${state.mode}.</p></div></section>
    <section class="acc" id="acc-perf"><button type="button">Desempenho</button><div class="body"><p>Brier ${row.brier_oos == null ? "—" : Number(row.brier_oos).toFixed(3)}. ${row.seal || ""}</p><p>LIMITE DE ACERTIVIDADE COMPLETO. NOT_CERTIFIED.</p></div></section>
    <section class="acc" id="acc-ops"><button type="button">Operações da sessão</button><div class="body" id="session-ops"></div></section>
    <div id="committee" class="hidden"></div>
    <p class="foot">Simulação em PAPER. Nenhuma ordem real. Não é recomendação de investimento.</p>
  `;
  drawChart($("chart2"));
  $("swap2").onclick = () => openAssets();
  $("view-avancado").querySelectorAll(".acc > button").forEach((button) => {
    button.onclick = () => button.parentElement.classList.toggle("open");
  });
  $("analyze").onclick = () => {
    const box = $("committee");
    box.classList.toggle("hidden");
    box.innerHTML = votes.length ? votes.map((vote) => `<article class="vote"><b>${vote.member}</b> ${vote.direction} · peso ${Number(vote.weight || 0).toFixed(2)}<p class="muted">${vote.rationale || ""}</p></article>`).join("") + `<p class="muted">Regime: ${state.payload?.decisions?.[state.symbol]?.regime || "—"}</p>` : "<p class='muted'>Os votos de cada modelo aparecem quando uma vela fecha no feed. A calibração medida está no card de desempenho.</p>";
  };
  $("buy").onclick = () => place("COMPRA", true);
  $("sell").onclick = () => place("VENDA", true);
  const ops = (state.payload?.experimental?.trades || []).slice(0, 6);
  $("session-ops").innerHTML = ops.map((trade) => `<div class="flag"><span>${trade.symbol} ${trade.direction} ${trade.payout_source === "MANUAL" ? "MANUAL" : ""}</span><span>${trade.result || "aberta"}</span></div>`).join("") || "<p>Nenhuma operação nesta sessão.</p>";
}

function renderPerfil() {
  const safety = state.payload?.safety || {};
  const flags = ["PAPER_ONLY","XGLOBAL_ONLY","SHADOW_ONLY","REAL_ORDERS","LIVE_EXECUTION","EXTERNAL_FALLBACKS_DISABLED","EXTENSION_TAMPERMONKEY","MARTINGALE","KELLY"];
  $("view-perfil").innerHTML = `
    <div class="brand"><span class="mark">T</span> TITAN VISION AI</div>
    <section class="card">
      <div class="row"><b>Modo</b><span class="badge">PAPER</span></div>
      <p class="muted">Sem login, sem e-mail e sem conta de corretora.</p>
      ${flags.map((flag) => `<div class="flag"><span>${flag}</span><b>${String(safety[flag] ?? "—")}</b></div>`).join("")}
      <div class="flag"><span>Conexão com a XGlobal</span><b>dados públicos (sem conta)</b></div>
      <div class="flag"><span>Payout</span><b>${safety.payout_autenticado || "NÃO AUTENTICADO"}</b></div>
      <div class="flag"><span>Versão</span><b id="commit">47de427</b></div>
      <div class="flag"><span>Idioma</span><b>PT-BR</b></div>
    </section>
  `;
}

function renderEstudo() {
  const notes = state.ranking?.notes || [];
  const limit = state.payload?.limit;
  $("view-estudo").innerHTML = `
    <div class="topbar"><button type="button" class="back" id="back">←</button><b>Estudo / Auditoria</b></div>
    <section class="card">
      <p><b>${limit?.verdict || "LIMITE DE ACERTIVIDADE COMPLETO"}</b></p>
      <p class="seal">NOT_CERTIFIED — EVIDÊNCIA INSUFICIENTE</p>
      <p class="muted">${(notes || []).join(" ")}</p>
      <p class="muted">Relatório em docs/RELATORIO_EXECUCAO.md. Limite e fontes em docs/LIMITE_ACERTIVIDADE.md.</p>
    </section>
  `;
  $("back").onclick = () => go("inicio");
}

function render() {
  ["inicio","operar","historico","radar","avancado","perfil","estudo"].forEach((name) => {
    $("view-" + name).classList.toggle("hidden", name !== state.view);
  });
  document.querySelectorAll("#dock button").forEach((button) => button.classList.toggle("on", button.dataset.go === state.view));
  if (state.view === "inicio") renderInicio();
  if (state.view === "operar") renderOperar();
  if (state.view === "historico") renderHistorico();
  if (state.view === "radar") renderRadar();
  if (state.view === "avancado") renderAvancado();
  if (state.view === "perfil") renderPerfil();
  if (state.view === "estudo") renderEstudo();
}

function go(name) {
  state.view = name;
  if (name !== "operar") state.configOpen = false;
  history.replaceState(null, "", "#" + name);
  render();
  if (name === "radar" && !state.radar.length) scan();
}

async function refresh() {
  state.payload = await api("/api/state");
  if (state.payload.selected) state.symbol = state.payload.selected;
  await loadCandles();
  render();
  if (state.view === "radar" && !state.scanned) {
    state.scanned = true;
    scan();
  }
}

async function loadCandles() {
  const data = await api(`/api/candles?symbol=${encodeURIComponent(state.symbol)}&interval=${encodeURIComponent(state.interval)}`);
  state.candles = data.candles || [];
  if (state.view === "operar" || state.view === "avancado") drawChart($("chart") || $("chart2"));
}

function openAssets() {
  $("sheet-title").textContent = "Trocar ativo";
  $("sheet-body").innerHTML = ASSETS.map((symbol) => `<button type="button" class="tool" data-symbol="${symbol}">${symbol}</button>`).join("");
  $("sheet").classList.remove("hidden");
  $("sheet-body").querySelectorAll("[data-symbol]").forEach((button) => {
    button.onclick = async () => {
      const result = await api("/api/select", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ symbol: button.dataset.symbol }) });
      if (!result.ok) return;
      state.symbol = result.selected;
      $("sheet").classList.add("hidden");
      await refresh();
    };
  });
}

async function place(direction, manual) {
  const result = await api("/api/experimental/open", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol: state.symbol, direction, manual, horizon: state.horizon, interval: state.interval }),
  });
  if (!result.opened) {
    const node = $("trade-reason");
    if (node) node.textContent = result.reason || "não abriu";
    return;
  }
  await refresh();
  go("historico");
}

async function openSim() {
  const row = rowFor(state.symbol);
  const hold = row.holdout_suggestions || {};
  const rate = hold.hit_rate;
  const payout = state.payload?.paper?.account?.hypothetical_payout;
  $("sheet-title").textContent = "Simulação";
  if (!payout || rate == null) {
    $("sheet-body").innerHTML = "<p>Informe o payout hipotético em Operar. A simulação usa a taxa medida e esse payout. Não é promessa.</p>";
  } else {
    const data = await api(`/api/montecarlo?symbol=${encodeURIComponent(state.symbol)}&interval=${encodeURIComponent(state.interval)}&seed=7`);
    $("sheet-body").innerHTML = `<p>${data.premise}</p><p>P(120) ${(data.p_reach_120 * 100).toFixed(1)}% · P(1000) ${(data.p_reach_1000 * 100).toFixed(1)}% · ruína ${(data.p_ruin * 100).toFixed(1)}%</p><p class="muted">${data.stake_rule} Stake ${money(data.stake)}. ${data.payout_label}</p>`;
  }
  $("sheet").classList.remove("hidden");
}

async function scan() {
  const data = await api(`/api/probabilities?interval=${encodeURIComponent(state.interval)}`);
  state.radar = (data.rows || []).map((row) => {
    const distance = Math.abs((Number(row.p_up) || 0.5) - 0.5);
    const hist = row.band?.freq_up ?? row.holdout_suggestions?.hit_rate ?? 0;
    return { ...row, rank: distance * (0.5 + Number(hist) || 0) };
  }).sort((a, b) => b.rank - a.rank);
  render();
}

function bootRoute() {
  const name = (location.hash || "#inicio").slice(1).split("&")[0];
  if ($( "view-" + name)) state.view = name;
  state.configOpen = location.hash.includes("config=1") || location.search.includes("config=1");
  document.querySelectorAll("#dock button").forEach((button) => {
    button.onclick = () => go(button.dataset.go);
  });
  $("sheet-close").onclick = () => $("sheet").classList.add("hidden");
  $("confirm-no").onclick = () => $("confirm").classList.add("hidden");
  $("confirm-yes").onclick = async () => {
    await api("/api/paper/reset", { method: "POST" });
    $("confirm").classList.add("hidden");
    await refresh();
  };
}

bootRoute();
refresh().catch(() => render());
let polling = false;
function startPoll() {
  if (polling) return;
  polling = true;
  setInterval(() => refresh().catch(() => {}), 4000);
}
function connectStream() {
  let socket;
  let opened = false;
  try { socket = new WebSocket(streamUrl()); } catch (err) { startPoll(); return; }
  socket.onopen = () => { opened = true; };
  socket.onmessage = () => refresh().catch(() => {});
  socket.onclose = () => {
    if (opened) setTimeout(connectStream, 4000);
    else startPoll();
  };
}
connectStream();
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
