// TITAN frontend — syntax validation target
const ASSETS = ["ADAUSDT.OTC","BTCUSDT.OTC","ETHUSDT.OTC","SOLUSDT.OTC","XRPUSDT.OTC","EURUSD.OTC","GBPUSD.OTC","EURGBP.OTC","USDJPY.OTC","GOOGLUSDT.OTC"];
const MODES = { Cauteloso: 0.60, Equilibrado: 0.55, Ousado: 0.52 };
const state = {
  view: "operar",
  symbol: "BTCUSDT.OTC",
  interval: "1m",
  horizon: 1,
  mode: "Equilibrado",
  configOpen: false,
  payload: null,
  candles: [],
  ranking: null,
  radar: [],
  m1: [],
  m1Loaded: false,
  forming: null,
  refreshGen: 0,
  latestDecisionTs: {},
  latestDecisionMeta: {},
  apiError: null,
  streamUp: false,
  lastTickAt: {},
  relayMs: null,
  seriesStamp: "",
  chartFitted: false,
  manualAsset: false,
};
const BANCA_KEY = "titan.banca.xglobal";
const GOAL_PAYOUT_KEY = "titan.goal.payout";
const GOAL_FRACTION_KEY = "titan.goal.fraction";
let goalSeq = 0;
const CHART_TF = { "1m": 60000, "5m": 300000, "15m": 900000, "30m": 1800000, "1h": 3600000 };
const XGLOBAL_WS = "wss://symbol-ws.mybrokerdev.com/ws?slot=mybroker-8";
const EASE_MS = 200;
const PRICE_DECIMALS = {
  "ADAUSDT.OTC": 4,
  "BTCUSDT.OTC": 2,
  "ETHUSDT.OTC": 2,
  "SOLUSDT.OTC": 2,
  "XRPUSDT.OTC": 4,
  "EURUSD.OTC": 4,
  "GBPUSD.OTC": 4,
  "EURGBP.OTC": 4,
  "USDJPY.OTC": 4,
  "GOOGLUSDT.OTC": 2,
};
let liveChart = null;
let liveSeries = null;
let liveVolume = null;
let liveLabel = null;
let priceFeed = null;
let priceFeedAttempt = 0;
let priceFeedSymbol = "";
let drawn = null;
let easeToken = 0;
const feedLog = {};

const $ = (id) => document.getElementById(id);

// GB-59 flicker fix: only touch the DOM when the value really changed (rewriting identical
// textContent recreates the text node and makes labels blink on mobile), and never blank a label.
function setTextStable(node, text) {
  if (!node) return;
  const next = text == null ? "" : String(text);
  if (!next && node.textContent) return;
  if (node.textContent !== next) node.textContent = next;
}
function setClassStable(node, cls) {
  if (node && node.className !== cls) node.className = cls;
}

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

const MAX_FUTURE_DECISION_SKEW_MS = 5000;

function _safeBlockedDecision(sym, inc, reason) {
  return {
    ...(inc && typeof inc === "object" ? inc : {}),
    symbol: (inc && inc.symbol) || sym,
    decision: "AGUARDAR",
    signal: "AGUARDAR",
    suggestion: "AGUARDAR",
    market_validation_status: "DATA_BLOCKED",
    cost_status: (inc && inc.cost_status) || "DATA_BLOCKED",
    decision_reason: reason,
    reason,
  };
}

function acceptPayloadDecisions(nextPayload) {
  if (!nextPayload || typeof nextPayload !== "object") return nextPayload;
  const nowMs = Date.now();
  const prevDecisions = (state.payload && state.payload.decisions) || {};
  const nextDecisions = nextPayload.decisions && typeof nextPayload.decisions === "object" ? { ...nextPayload.decisions } : {};
  const merged = {};
  const symbols = new Set([...Object.keys(prevDecisions), ...Object.keys(nextDecisions)]);
  for (const sym of symbols) {
    const inc = nextDecisions[sym];
    const prev = prevDecisions[sym];
    if (!inc) {
      if (prev) merged[sym] = prev;
      continue;
    }
    const rawTs = inc.decision_timestamp !== undefined && inc.decision_timestamp !== null && inc.decision_timestamp !== ""
      ? inc.decision_timestamp
      : inc.decided_at_ms;
    const tsMissing = rawTs === undefined || rawTs === null || rawTs === "";
    const incTs = tsMissing ? NaN : Number(rawTs);
    const tsInvalid = !tsMissing && (!Number.isFinite(incTs) || incTs <= 0);
    const tsFuture = Number.isFinite(incTs) && incTs > nowMs + MAX_FUTURE_DECISION_SKEW_MS;

    const incTf = String(inc.timeframe || inc.interval || state.interval || "1m").trim();
    const incDom = String(inc.market_domain || "UNKNOWN").trim().toUpperCase();
    const prevMeta = (state.latestDecisionMeta && state.latestDecisionMeta[sym]) || null;
    const contextChanged = Boolean(
      prevMeta && (prevMeta.timeframe !== incTf || prevMeta.market_domain !== incDom)
    );

    if (tsMissing || tsInvalid || tsFuture) {
      const reason = tsMissing
        ? "AGUARDAR — decision_timestamp ausente; impossível estabelecer atualidade."
        : tsInvalid
          ? "AGUARDAR — decision_timestamp inválido; impossível estabelecer atualidade."
          : "AGUARDAR — decision_timestamp no futuro (violação de causalidade temporal).";
      if (prev && !contextChanged) {
        merged[sym] = prev;
      } else {
        merged[sym] = _safeBlockedDecision(sym, inc, reason);
      }
      continue;
    }

    const lastAcceptedTs = Number(state.latestDecisionTs[sym] ?? NaN);
    if (!contextChanged && Number.isFinite(lastAcceptedTs) && incTs < lastAcceptedTs) {
      if (prev) merged[sym] = prev;
      continue;
    }
    state.latestDecisionTs[sym] = incTs;
    if (!state.latestDecisionMeta) state.latestDecisionMeta = {};
    state.latestDecisionMeta[sym] = { ts: incTs, timeframe: incTf, market_domain: incDom };
    merged[sym] = inc;
  }
  return { ...nextPayload, decisions: merged };
}

function rowFor(symbol) {
  if (state.apiError) {
    return {
      symbol,
      market_domain: "UNKNOWN",
      contract_type: "UNKNOWN_CONTRACT",
      market_validation_status: "DATA_BLOCKED",
      cost_status: "DATA_BLOCKED",
      data_source: "API_UNAVAILABLE",
      timeframe: state.interval,
      horizon: state.horizon,
      decision: "AGUARDAR",
      suggestion: "AGUARDAR",
      decision_reason: `AGUARDAR — API indisponível (${state.apiError}).`,
      reason: `AGUARDAR — API indisponível (${state.apiError}).`,
      trace_id: "",
    };
  }
  const rows = state.payload?.probabilities?.rows || [];
  const row = rows.find((item) => item.symbol === symbol) || {};
  const decision = state.payload?.decisions?.[symbol];
  const decidedAt = Number(decision?.decided_at_ms);
  const decisionIsCurrent = decision
    && decision.interval === state.interval
    && Number.isFinite(decidedAt)
    && Date.now() >= decidedAt
    && Date.now() - decidedAt <= 90_000
    && decision.p_up != null
    && Number.isFinite(Number(decision.p_up));
  if (!decisionIsCurrent) return row;
  return {
    ...row,
    p_up: Number(decision.p_up),
    p_down: Number.isFinite(Number(decision.p_down)) ? Number(decision.p_down) : 1 - Number(decision.p_up),
    suggestion: decision.signal || "AGUARDAR",
    decision: decision.decision || decision.signal || "AGUARDAR",
    decision_reason: decision.decision_reason || decision.justification || decision.reason || row.decision_reason || "AGUARDAR — decisão operacional bloqueada pelo contrato de domínio.",
    reason: decision.decision_reason || decision.justification || decision.reason || "Decisão calculada no fechamento mais recente.",
    market_domain: decision.market_domain || row.market_domain || "UNKNOWN",
    contract_type: decision.contract_type || row.contract_type || "UNKNOWN_CONTRACT",
    cost_status: decision.cost_status || row.cost_status || "DATA_BLOCKED",
    market_validation_status: decision.market_validation_status || row.market_validation_status || "DATA_BLOCKED",
    execution_simulation_status: decision.execution_simulation_status || row.execution_simulation_status || "DATA_BLOCKED",
    evidence_status: decision.evidence_status || row.evidence_status || "DATA_BLOCKED",
    data_source: decision.data_source || row.data_source || "UNKNOWN",
    source_timestamp: decision.source_timestamp ?? row.source_timestamp ?? null,
    available_timestamp: decision.available_timestamp ?? row.available_timestamp ?? null,
    decision_timestamp: decision.decision_timestamp ?? row.decision_timestamp ?? decidedAt,
    horizon: decision.horizon ?? row.horizon ?? 1,
    timeframe: decision.timeframe || decision.interval || row.timeframe || state.interval,
    trace_id: decision.trace_id || row.trace_id || "",
    market_label: decision.market_label || row.market_label || formatMarketLabel(symbol, decision.market_domain || row.market_domain),
    live_probability: true,
    probability_source: "DECISAO_AO_VIVO",
    probability_as_of_ms: decidedAt,
  };
}

const KNOWN_MARKET_DOMAINS = new Set(["CRYPTO_FUTURES", "CRYPTO_SPOT", "FX_SPOT", "CONVENTIONAL_OTHER", "XGLOBAL_OTC"]);
const VALID_VALIDATION_STATUSES = new Set(["VALIDATED", "RESEARCH_ONLY", "INSUFFICIENT_EVIDENCE", "DATA_BLOCKED"]);
const VALID_COST_STATUSES = new Set(["KNOWN", "PARTIALLY_KNOWN", "UNKNOWN", "DATA_BLOCKED"]);
const BLOCKED_CANDLE_STATUSES = new Set(["STALE", "DUPLICATE", "OUT_OF_ORDER", "EMPTY"]);

function formatMarketLabel(symbol, marketDomain, contractType) {
  const sym = String(symbol || "").trim() || "UNKNOWN_SYMBOL";
  const dom = String(marketDomain || "").trim().toUpperCase() || "DATA_BLOCKED";
  if (contractType) {
    return `${sym} — ${dom} (${String(contractType).trim().toUpperCase()})`;
  }
  return `${sym} — ${dom}`;
}

function resolveBackendDecision(row) {
  const safeRow = row && typeof row === "object" ? row : {};
  const symbol = String(safeRow.symbol || "").trim();
  const domain = String(safeRow.market_domain || "").trim().toUpperCase();
  const contractType = String(safeRow.contract_type || "").trim().toUpperCase();
  const validationStatus = String(safeRow.market_validation_status || "DATA_BLOCKED").trim().toUpperCase();
  const costStatus = String(safeRow.cost_status || "DATA_BLOCKED").trim().toUpperCase();
  const candleStatus = String(safeRow.candle_status || "").trim().toUpperCase();
  const traceId = String(safeRow.trace_id || "").trim();
  const backendDecision = String(safeRow.decision || safeRow.suggestion || "AGUARDAR").trim().toUpperCase();
  const explicitReason = String(safeRow.decision_reason || safeRow.reason || "").trim();
  const safeCostStatus = VALID_COST_STATUSES.has(costStatus) ? costStatus : "DATA_BLOCKED";

  if (!domain || domain === "UNKNOWN" || !KNOWN_MARKET_DOMAINS.has(domain)) {
    return {
      locked: true,
      decision: "AGUARDAR",
      reason: explicitReason || "AGUARDAR — domínio de mercado ausente ou ambíguo (DATA_BLOCKED).",
      market_domain: domain || "UNKNOWN",
      contract_type: contractType || "UNKNOWN_CONTRACT",
      market_validation_status: "DATA_BLOCKED",
      cost_status: safeCostStatus,
    };
  }
  if (!contractType || contractType === "UNKNOWN_CONTRACT") {
    return {
      locked: true,
      decision: "AGUARDAR",
      reason: explicitReason || "AGUARDAR — tipo de contrato ausente (DATA_BLOCKED).",
      market_domain: domain,
      contract_type: "UNKNOWN_CONTRACT",
      market_validation_status: "DATA_BLOCKED",
      cost_status: safeCostStatus,
    };
  }
  const symUpper = symbol.toUpperCase();
  if (symUpper && ((symUpper.endsWith(".OTC") && domain !== "XGLOBAL_OTC") || (!symUpper.endsWith(".OTC") && domain === "XGLOBAL_OTC"))) {
    return {
      locked: true,
      decision: "AGUARDAR",
      reason: explicitReason || `AGUARDAR — incompatibilidade entre símbolo ${symbol} e domínio ${domain} (DATA_BLOCKED).`,
      market_domain: domain,
      contract_type: contractType,
      market_validation_status: "DATA_BLOCKED",
      cost_status: safeCostStatus,
    };
  }
  if (candleStatus && BLOCKED_CANDLE_STATUSES.has(candleStatus)) {
    return {
      locked: true,
      decision: "AGUARDAR",
      reason: explicitReason || `AGUARDAR — qualidade de candle bloqueada (${candleStatus}).`,
      market_domain: domain,
      contract_type: contractType,
      market_validation_status: "DATA_BLOCKED",
      cost_status: safeCostStatus,
    };
  }
  if (backendDecision !== "AGUARDAR" && !traceId) {
    return {
      locked: true,
      decision: "AGUARDAR",
      reason: explicitReason || "AGUARDAR — trace_id ausente; decisão direcional bloqueada.",
      market_domain: domain,
      contract_type: contractType,
      market_validation_status: "DATA_BLOCKED",
      cost_status: safeCostStatus,
    };
  }
  if (backendDecision === "AGUARDAR" || validationStatus !== "VALIDATED" || costStatus !== "KNOWN") {
    const fallbackReason = explicitReason || (
      `AGUARDAR — domínio ${domain} em ${validationStatus} · custos ${costStatus} (sem autorização operacional).`
    );
    return {
      locked: true,
      decision: "AGUARDAR",
      reason: fallbackReason,
      market_domain: domain,
      contract_type: contractType,
      market_validation_status: VALID_VALIDATION_STATUSES.has(validationStatus) ? validationStatus : "DATA_BLOCKED",
      cost_status: safeCostStatus,
    };
  }
  return {
    locked: false,
    decision: backendDecision,
    reason: explicitReason || "AGUARDAR",
    market_domain: domain,
    contract_type: contractType,
    market_validation_status: validationStatus,
    cost_status: costStatus,
  };
}

function localSuggestion(row) {
  const threshold = MODES[state.mode];
  const backendGuard = resolveBackendDecision(row);
  if (backendGuard.locked) {
    return {
      suggestion: "AGUARDAR",
      reason: backendGuard.reason,
      threshold,
      pSide: null,
      market_domain: backendGuard.market_domain,
      contract_type: backendGuard.contract_type,
      market_validation_status: backendGuard.market_validation_status,
      cost_status: backendGuard.cost_status,
    };
  }
  if (row.live_probability !== true) {
    return {
      suggestion: "AGUARDAR",
      reason: row.probability_source === "HISTORICA"
        ? "Probabilidade histórica — não é previsão ao vivo."
        : "Aguardando uma probabilidade atualizada ao vivo.",
      threshold,
      pSide: null,
    };
  }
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
  if (row.live_probability !== true) return "EV indisponível: probabilidade histórica ou sem dado ao vivo.";
  const guess = localSuggestion(row);
  if (!payout) return "EV: informe o payout hipotético. Break-even indisponível.";
  const p = guess.pSide ?? Math.max(Number(row.p_up) || 0, 1 - (Number(row.p_up) || 0));
  const ev = p * payout - (1 - p);
  const be = 1 / (1 + payout);
  return `EV hipotético ${ev.toFixed(3)} por unidade · break-even ${be.toFixed(3)} · HIPOTÉTICO — NÃO AUTENTICADO`;
}

function bancaNumber() {
  const raw = localStorage.getItem(BANCA_KEY);
  if (raw == null || raw === "") return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
}

function bancaText() {
  const n = bancaNumber();
  return n == null ? "—" : money(n);
}

function shortAsset(symbol) {
  return String(symbol || "").trim();
}

function axisTime(openMs) {
  return Math.floor(Number(openMs) / 1000);
}

function formatSaoPaulo(time, withDate) {
  const ms = (typeof time === "number" ? time : 0) * 1000;
  const options = { timeZone: "America/Sao_Paulo", hour: "2-digit", minute: "2-digit" };
  if (withDate) {
    options.day = "2-digit";
    options.month = "2-digit";
  }
  return new Intl.DateTimeFormat("pt-BR", options).format(new Date(ms));
}

function tfSize() {
  return CHART_TF[state.interval] || 60000;
}

function dedupedM1() {
  const map = new Map();
  (state.m1 || []).forEach((candle) => map.set(candle.open_time_ms, candle));
  if (state.forming && state.forming.symbol === state.symbol) map.set(state.forming.open_time_ms, state.forming);
  return [...map.values()].sort((a, b) => a.open_time_ms - b.open_time_ms);
}

function displayBars() {
  const size = tfSize();
  const all = dedupedM1();
  if (!all.length) return [];
  const current = Math.floor(all[all.length - 1].open_time_ms / size) * size;
  const groups = new Map();
  all.forEach((candle) => {
    const bucket = Math.floor(candle.open_time_ms / size) * size;
    if (!groups.has(bucket)) groups.set(bucket, []);
    groups.get(bucket).push(candle);
  });
  const need = size / 60000;
  const out = [];
  [...groups.keys()].sort((a, b) => a - b).forEach((bucket) => {
    const parts = groups.get(bucket).slice().sort((a, b) => a.open_time_ms - b.open_time_ms);
    const uniq = [];
    const seen = new Set();
    parts.forEach((candle) => {
      if (seen.has(candle.open_time_ms)) uniq[uniq.length - 1] = candle;
      else { seen.add(candle.open_time_ms); uniq.push(candle); }
    });
    let complete = uniq.length === need;
    if (complete) {
      for (let i = 0; i < need; i += 1) if (!seen.has(bucket + i * 60000)) complete = false;
    }
    if (bucket !== current && !complete) return;
    out.push({
      open_time_ms: bucket,
      open: uniq[0].open,
      high: Math.max(...uniq.map((candle) => candle.high)),
      low: Math.min(...uniq.map((candle) => candle.low)),
      close: uniq[uniq.length - 1].close,
      volume: Number(uniq[uniq.length - 1].volume) || 0,
    });
  });
  return out;
}

function seriesPoints(bars) {
  return bars.map((candle) => ({
    time: axisTime(candle.open_time_ms),
    open: candle.open,
    high: candle.high,
    low: candle.low,
    close: candle.close,
    volume: Number(candle.volume) || 0,
  }));
}

function priceFormat(symbol) {
  const precision = PRICE_DECIMALS[symbol] || 4;
  return { type: "price", precision, minMove: 10 ** -precision };
}

function formatPrice(symbol, value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return "";
  return n.toFixed(PRICE_DECIMALS[symbol] || 4);
}

const TOOL_KEY = "titan.chart.tools";
const TOOL_DEFAULTS = { ema: true, trend: true, sr: true, bb: true, rsi: false, macd: false, pattern: false };
let overlay = {};

function chartTools() {
  try {
    return { ...TOOL_DEFAULTS, ...JSON.parse(localStorage.getItem(TOOL_KEY) || "{}") };
  } catch (err) {
    return { ...TOOL_DEFAULTS };
  }
}

function saveTools(tools) {
  localStorage.setItem(TOOL_KEY, JSON.stringify(tools));
}

function emaValues(values, length) {
  const alpha = 2 / (length + 1);
  const out = [];
  let acc = values[0];
  values.forEach((value, index) => {
    acc = index === 0 ? value : alpha * value + (1 - alpha) * acc;
    out.push(acc);
  });
  return out;
}

function bollingerValues(values, length, mult) {
  const mid = [];
  const upper = [];
  const lower = [];
  for (let i = 0; i < values.length; i += 1) {
    if (i + 1 < length) {
      mid.push(null);
      upper.push(null);
      lower.push(null);
      continue;
    }
    const slice = values.slice(i + 1 - length, i + 1);
    const mean = slice.reduce((sum, value) => sum + value, 0) / length;
    const variance = slice.reduce((sum, value) => sum + (value - mean) ** 2, 0) / length;
    const sd = Math.sqrt(variance);
    mid.push(mean);
    upper.push(mean + mult * sd);
    lower.push(mean - mult * sd);
  }
  return { mid, upper, lower };
}

function rsiValues(values, length) {
  const out = values.map(() => null);
  if (values.length <= length) return out;
  let gain = 0;
  let loss = 0;
  for (let i = 1; i <= length; i += 1) {
    const diff = values[i] - values[i - 1];
    gain += Math.max(diff, 0);
    loss += Math.max(-diff, 0);
  }
  gain /= length;
  loss /= length;
  out[length] = 100 - 100 / (1 + gain / (loss || 1e-12));
  for (let i = length + 1; i < values.length; i += 1) {
    const diff = values[i] - values[i - 1];
    gain = (gain * (length - 1) + Math.max(diff, 0)) / length;
    loss = (loss * (length - 1) + Math.max(-diff, 0)) / length;
    out[i] = 100 - 100 / (1 + gain / (loss || 1e-12));
  }
  return out;
}

function macdValues(values) {
  const fast = emaValues(values, 12);
  const slow = emaValues(values, 26);
  const line = fast.map((value, index) => value - slow[index]);
  const signal = emaValues(line, 9);
  const hist = line.map((value, index) => value - signal[index]);
  return { line, signal, hist };
}

function linePoints(bars, values) {
  const out = [];
  bars.forEach((bar, index) => {
    const value = values[index];
    if (!Number.isFinite(value)) return;
    out.push({ time: axisTime(bar.open_time_ms), value });
  });
  return out;
}

function swingPoints(bars) {
  const highs = [];
  const lows = [];
  for (let i = 2; i < bars.length - 2; i += 1) {
    const high = bars[i].high;
    const low = bars[i].low;
    const higher = high >= bars[i - 1].high && high >= bars[i - 2].high && high >= bars[i + 1].high && high >= bars[i + 2].high;
    const lower = low <= bars[i - 1].low && low <= bars[i - 2].low && low <= bars[i + 1].low && low <= bars[i + 2].low;
    if (higher) highs.push({ time: axisTime(bars[i].open_time_ms), value: high, index: i });
    if (lower) lows.push({ time: axisTime(bars[i].open_time_ms), value: low, index: i });
  }
  return { highs, lows };
}

function extendLine(older, newer, lastTime, bars) {
  if (!older || !newer || newer.time <= older.time || lastTime < newer.time) return [];
  const slope = (newer.value - older.value) / (newer.time - older.time);
  let end = newer.value + slope * (lastTime - newer.time);
  // Keep the projected trend inside the candle price band so it can never stretch the price scale
  // and squash the candles (a steep slope projected far ahead produced values like 146k on BTC ~116k).
  if (bars && bars.length) {
    const hi = Math.max(...bars.map((b) => b.high));
    const lo = Math.min(...bars.map((b) => b.low));
    const pad = Math.max((hi - lo) * 0.08, Math.abs(hi) * 1e-6);
    if (Number.isFinite(hi) && Number.isFinite(lo)) end = Math.min(hi + pad, Math.max(lo - pad, end));
  }
  if (!Number.isFinite(end)) return [];
  return [
    { time: older.time, value: older.value },
    { time: lastTime, value: end },
  ];
}

function patternMarkers(bars) {
  if (!chartTools().pattern) return [];
  const markers = [];
  let streak = 1;
  bars.forEach((bar, index) => {
    const range = Math.max(bar.high - bar.low, 1e-12);
    const body = Math.abs(bar.close - bar.open);
    const upper = bar.high - Math.max(bar.open, bar.close);
    const lower = Math.min(bar.open, bar.close) - bar.low;
    let text = "";
    if (body / range < 0.15) text = "DOJI";
    else if (lower > body * 2 && upper < body) text = "MARTELO";
    else if (index > 0) {
      const prev = bars[index - 1];
      const up = bar.close >= bar.open && prev.close < prev.open && bar.close >= prev.open && bar.open <= prev.close;
      const down = bar.close < bar.open && prev.close >= prev.open && bar.open >= prev.close && bar.close <= prev.open;
      if (up || down) text = "ENGOLFO";
    }
    if (index > 0) streak = (bar.close >= bar.open) === (bars[index - 1].close >= bars[index - 1].open) ? streak + 1 : 1;
    if (streak >= 4 && index === bars.length - 1) text = text || `${streak} ${bar.close >= bar.open ? "altas" : "baixas"}`;
    if (!text || index < bars.length - 12) return;
    markers.push({
      time: axisTime(bar.open_time_ms),
      position: bar.close >= bar.open ? "belowBar" : "aboveBar",
      color: "#c9c9c9",
      shape: "circle",
      text,
    });
  });
  return markers;
}

function setLine(series, points) {
  if (!series) return;
  try { series.setData(points); } catch (err) { series.setData([]); }
}

function syncOverlays(bars) {
  if (!overlay.ema9 || !bars) return;
  const tools = chartTools();
  const closes = bars.map((bar) => bar.close);
  const ema9 = emaValues(closes, 9);
  const ema21 = emaValues(closes, 21);
  const bands = bollingerValues(closes, 20, 2);
  setLine(overlay.ema9, tools.ema ? linePoints(bars, ema9) : []);
  setLine(overlay.ema21, tools.ema ? linePoints(bars, ema21) : []);
  setLine(overlay.bbMid, tools.bb ? linePoints(bars, bands.mid) : []);
  setLine(overlay.bbUp, tools.bb ? linePoints(bars, bands.upper) : []);
  setLine(overlay.bbLow, tools.bb ? linePoints(bars, bands.lower) : []);
  const swings = swingPoints(bars);
  const lastTime = bars.length ? axisTime(bars[bars.length - 1].open_time_ms) : 0;
  const highLine = tools.trend && swings.highs.length >= 2 ? extendLine(swings.highs[swings.highs.length - 2], swings.highs[swings.highs.length - 1], lastTime, bars) : [];
  const lowLine = tools.trend && swings.lows.length >= 2 ? extendLine(swings.lows[swings.lows.length - 2], swings.lows[swings.lows.length - 1], lastTime, bars) : [];
  setLine(overlay.trendHigh, highLine);
  setLine(overlay.trendLow, lowLine);
  (overlay.levels || []).forEach((line) => { try { liveSeries.removePriceLine(line); } catch (err) { /* linha já removida */ } });
  overlay.levels = [];
  if (tools.sr && liveSeries) {
    const level = (price, title) => overlay.levels.push(liveSeries.createPriceLine({ price, color: "#c9c9c9", lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title }));
    if (swings.highs.length) level(swings.highs[swings.highs.length - 1].value, "R");
    if (swings.lows.length) level(swings.lows[swings.lows.length - 1].value, "S");
  }
  const rsi = rsiValues(closes, 14);
  const macd = macdValues(closes);
  setLine(overlay.rsi, tools.rsi ? linePoints(bars, rsi) : []);
  setLine(overlay.macdLine, tools.macd ? linePoints(bars, macd.line) : []);
  setLine(overlay.macdSignal, tools.macd ? linePoints(bars, macd.signal) : []);
  if (overlay.macdHist) {
    const hist = tools.macd ? linePoints(bars, macd.hist).map((point, index, all) => ({ ...point, color: point.value >= 0 ? "#00FF7F" : "#ff4d6a" })) : [];
    setLine(overlay.macdHist, hist);
  }
  const rsiWrap = $("rsi-wrap");
  const macdWrap = $("macd-wrap");
  if (rsiWrap) rsiWrap.classList.toggle("hidden", !tools.rsi);
  if (macdWrap) macdWrap.classList.toggle("hidden", !tools.macd);
}

function mountOverlays() {
  if (!liveChart || !window.LightweightCharts) return;
  const line = (color, width) => liveChart.addLineSeries({ color, lineWidth: width, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
  overlay = {
    ema9: line("#F28C28", 2),
    ema21: line("#1E6BFF", 2),
    bbMid: line("#5c5c5c", 1),
    bbUp: line("#8d8d8d", 1),
    bbLow: line("#8d8d8d", 1),
    trendHigh: liveChart.addLineSeries({ color: "#ffb020", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, autoscaleInfoProvider: () => null }),
    trendLow: liveChart.addLineSeries({ color: "#7eb6ff", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, autoscaleInfoProvider: () => null }),
    levels: [],
  };
  const sub = (id) => {
    const el = $(id);
    if (!el) return null;
    return window.LightweightCharts.createChart(el, {
      autoSize: true,
      layout: { background: { type: "solid", color: "#000000" }, textColor: "#8d8d8d" },
      grid: { vertLines: { color: "#1a1a1a" }, horzLines: { color: "#1a1a1a" } },
      rightPriceScale: { borderColor: "#2a2a2a" },
      timeScale: { visible: false, rightOffset: 1 },
      handleScroll: false,
      handleScale: false,
    });
  };
  const rsiChart = sub("rsi-chart");
  const macdChart = sub("macd-chart");
  if (rsiChart) overlay.rsi = rsiChart.addLineSeries({ color: "#00FF7F", lineWidth: 2, priceLineVisible: false });
  if (macdChart) {
    overlay.macdHist = macdChart.addHistogramSeries({ priceLineVisible: false });
    overlay.macdLine = macdChart.addLineSeries({ color: "#00FF7F", lineWidth: 2, priceLineVisible: false });
    overlay.macdSignal = macdChart.addLineSeries({ color: "#ffb020", lineWidth: 1, priceLineVisible: false });
  }
}

function analysisCaption() {
  const row = (state.payload?.scanner?.ranked || []).find((item) => item.symbol === state.symbol);
  const version = state.payload?.scanner?.model_version || state.evolution?.model_version || "overlay-scanner-v1";
  const pUp = row && row.p_up != null ? `${(row.p_up * 100).toFixed(1)}%` : "—";
  const pDown = row && row.p_up != null ? `${((1 - row.p_up) * 100).toFixed(1)}%` : "—";
  const expiry = row?.best_expiry || "—";
  const ev = row?.estimated_ev == null ? "—" : Number(row.estimated_ev).toFixed(3);
  return `Análise da rede — não é sinal certificado · ${version} · P(alta) ${pUp} · P(baixa) ${pDown} · melhor expiração ${expiry} · EV ${ev}`;
}

function syncMarkers() {
  if (!liveSeries) return;
  const size = tfSize();
  const auto = state.payload?.auto || {};
  const trades = [].concat(auto.open_trades || [], auto.trades || []).filter((trade) => trade.symbol === state.symbol && trade.opened_at_ms);
  const byTime = new Map();
  trades.forEach((trade) => {
    const openMs = Math.floor(trade.opened_at_ms / size) * size;
    const time = axisTime(openMs);
    const buy = trade.direction === "COMPRA";
    if (!byTime.has(time)) {
      byTime.set(time, {
        time,
        position: buy ? "belowBar" : "aboveBar",
        color: buy ? "#00FF7F" : "#ff4d6a",
        shape: buy ? "arrowUp" : "arrowDown",
        text: trade.direction === "COMPRA" ? "Buy" : "Sell",
      });
    }
  });
  const markers = [...byTime.values(), ...patternMarkers(displayBars())];
  liveSeries.setMarkers(markers.sort((a, b) => a.time - b.time || a.text.localeCompare(b.text)));
}

function syncLiveSeries(fit) {
  if (!liveSeries) return;
  const bars = displayBars();
  state.candles = bars;
  const last = (state.m1 || [])[(state.m1 || []).length - 1];
  const stamp = [state.symbol, state.interval, (state.m1 || []).length, last ? last.open_time_ms : 0].join("|");
  const points = seriesPoints(bars);
  if (stamp !== state.seriesStamp) {
    state.seriesStamp = stamp;
    if (points.length) liveSeries.applyOptions({ priceFormat: priceFormat(state.symbol) });
    liveSeries.setData(points.map((point) => ({ time: point.time, open: point.open, high: point.high, low: point.low, close: point.close })));
    if (liveVolume) {
      const bars = points.filter((point) => point.volume > 0).map((point) => ({
        time: point.time,
        value: point.volume,
        color: point.close >= point.open ? "rgba(0,255,127,0.45)" : "rgba(229,72,77,0.45)",
      }));
      liveVolume.setData(bars);
    }
    if (fit || !state.chartFitted) {
      liveChart.timeScale().fitContent();
      liveChart.timeScale().scrollToRealTime();
      state.chartFitted = true;
    }
    syncOverlays(bars);
    const lastBar = bars[bars.length - 1];
    if (lastBar) {
      drawn = { open_time_ms: lastBar.open_time_ms, open: lastBar.open, high: lastBar.high, low: lastBar.low, close: lastBar.close };
      snapLabel(lastBar.close);
    }
  }
  syncMarkers();
  const empty = $("chart-empty");
  if (empty) empty.classList.toggle("hidden", points.length > 0);
  scheduleChartOrbTrack();
}

function mountLiveChart() {
  const container = $("live-chart");
  if (!container || !window.LightweightCharts) {
    if (container) container.textContent = "Gráfico indisponível neste aparelho.";
    return;
  }
  try {
  liveLabel = null;
  liveChart = window.LightweightCharts.createChart(container, {
    autoSize: true,
    layout: { background: { type: "solid", color: "#0B0E14" }, textColor: "#8B95A5" },
    grid: { vertLines: { color: "#1c2130" }, horzLines: { color: "#1c2130" } },
    localization: {
      timeFormatter: (time) => formatSaoPaulo(time, true),
      tickMarkFormatter: (time) => formatSaoPaulo(time, false),
    },
    rightPriceScale: { borderColor: "#2a2a2a" },
    timeScale: { borderColor: "#2a2a2a", timeVisible: true, secondsVisible: false, rightOffset: 1, shiftVisibleRangeOnNewBar: true, barSpacing: 8, minBarSpacing: 3 },
    crosshair: { mode: window.LightweightCharts.CrosshairMode.Normal },
    handleScroll: true,
    handleScale: true,
  });
  liveSeries = liveChart.addCandlestickSeries({
    upColor: "#20E5B6",
    downColor: "#FF3366",
    borderUpColor: "#20E5B6",
    borderDownColor: "#FF3366",
    wickUpColor: "#20E5B6",
    wickDownColor: "#FF3366",
    priceLineVisible: false,
    lastValueVisible: false,
    priceFormat: priceFormat(state.symbol),
  });
  liveVolume = liveChart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "vol",
    lastValueVisible: false,
    priceLineVisible: false,
  });
  liveChart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  mountOverlays();
  syncLiveSeries(true);
  try { liveChart.timeScale().subscribeVisibleLogicalRangeChange(() => scheduleChartOrbTrack()); } catch (err) { /* older chart build */ }
  } catch (err) {
    container.textContent = "Gráfico indisponível neste aparelho.";
  }
}

function upsertM1(candle) {
  const rows = state.m1 || [];
  const idx = rows.findIndex((item) => item.open_time_ms === candle.open_time_ms);
  if (idx >= 0) rows[idx] = candle;
  else rows.push(candle);
  rows.sort((a, b) => a.open_time_ms - b.open_time_ms);
  state.m1 = rows;
}

function directFeedOpen() {
  return !!(priceFeed && priceFeed.readyState === WebSocket.OPEN && priceFeedSymbol === state.symbol);
}

function snapLabel(price) {
  if (!liveSeries || !Number.isFinite(price)) return;
  if (!liveLabel) {
    liveLabel = liveSeries.createPriceLine({
      price,
      color: "#00FF7F",
      lineWidth: 1,
      lineStyle: 2,
      axisLabelVisible: true,
    });
    return;
  }
  liveLabel.applyOptions({ price });
}

// ---- GB-59 animation pass: SCAN orb follows the live price Y coordinate ----
let chartOrbPrevPrice = null;
let chartOrbRaf = 0;

function currentChartPrice() {
  if (state.forming && state.forming.symbol === state.symbol && Number.isFinite(state.forming.close)) return state.forming.close;
  const rows = state.candles || [];
  const last = rows[rows.length - 1];
  return last && Number.isFinite(last.close) ? last.close : null;
}

function trackChartOrb(price) {
  const orb = $("chart-orb");
  const stage = orb ? orb.parentElement && orb.parentElement.parentElement : null;
  if (!orb || !stage || !liveSeries || typeof liveSeries.priceToCoordinate !== "function") return;
  const px = Number.isFinite(price) ? price : currentChartPrice();
  if (!Number.isFinite(px)) return;
  let y = null;
  try { y = liveSeries.priceToCoordinate(px); } catch (err) { y = null; }
  if (y == null || !Number.isFinite(y)) { orb.classList.add("off-scale"); return; }
  orb.classList.remove("off-scale");
  const h = stage.clientHeight || 230;
  const yc = Math.max(0, Math.min(h, y));
  orb.style.top = yc.toFixed(1) + "px";
  const tip = $("chart-live-tip");
  const lastBar = state.forming && state.forming.symbol === state.symbol ? state.forming : (state.candles || [])[(state.candles || []).length - 1];
  let x = null;
  if (lastBar && liveChart) {
    try { x = liveChart.timeScale().timeToCoordinate(axisTime(lastBar.open_time_ms)); } catch (err) { x = null; }
  }
  if (tip) {
    tip.style.top = yc.toFixed(1) + "px";
    if (x != null && Number.isFinite(x)) tip.style.left = x.toFixed(1) + "px";
    tip.classList.toggle("hidden", x == null || !Number.isFinite(x));
  }
  const tether = $("chart-tether-v");
  if (tether) {
    const orbX = orb.offsetLeft + orb.offsetWidth / 2;
    tether.style.left = orbX.toFixed(1) + "px";
  }
  if (chartOrbPrevPrice != null && px !== chartOrbPrevPrice) {
    const node = $("chart-price");
    if (node) {
      node.classList.remove("flash-up", "flash-down");
      void node.offsetWidth;
      node.classList.add(px > chartOrbPrevPrice ? "flash-up" : "flash-down");
    }
    if (tip) {
      tip.classList.remove("tick-up", "tick-down");
      void tip.offsetWidth;
      tip.classList.add(px > chartOrbPrevPrice ? "tick-up" : "tick-down");
    }
  }
  chartOrbPrevPrice = px;
}

function scheduleChartOrbTrack(price) {
  if (chartOrbRaf) return;
  const run = () => { chartOrbRaf = 0; trackChartOrb(price); };
  chartOrbRaf = typeof requestAnimationFrame === "function" ? requestAnimationFrame(run) : setTimeout(run, 16);
}

function paintBar(bar) {
  if (!liveSeries) return;
  const point = {
    time: axisTime(bar.open_time_ms),
    open: bar.open,
    high: bar.high,
    low: bar.low,
    close: bar.close,
  };
  try {
    liveSeries.update(point);
  } catch (err) {
    state.seriesStamp = "";
    syncLiveSeries(false);
  }
  drawn = { open_time_ms: bar.open_time_ms, open: bar.open, high: bar.high, low: bar.low, close: bar.close };
  scheduleChartOrbTrack(bar.close);
}

function notePaint(tick, paintedAt) {
  const row = {
    tickToRecv: tick.wall - tick.time,
    procToRecv: Number.isFinite(tick.processedAt) ? tick.wall - tick.processedAt : null,
    recvToPaint: paintedAt - tick.receivedAt,
  };
  const list = feedLog[state.symbol] || (feedLog[state.symbol] = []);
  list.push(row);
  if (list.length > 120) list.shift();
}

function easeTo(target, tick) {
  const from = drawn && drawn.open_time_ms === target.open_time_ms ? { ...drawn } : { ...target };
  const token = ++easeToken;
  const step = (now) => {
    if (token !== easeToken) return;
    const t = Math.max(0, Math.min(1, (now - start) / EASE_MS));
    const k = 1 - (1 - t) * (1 - t);
    if (t >= 1) {
      paintBar(target);
      return;
    }
    paintBar({
      open_time_ms: target.open_time_ms,
      open: target.open,
      high: from.high + (target.high - from.high) * k,
      low: from.low + (target.low - from.low) * k,
      close: from.close + (target.close - from.close) * k,
    });
    requestAnimationFrame(step);
  };
  const start = performance.now();
  requestAnimationFrame(() => {
    const paintedAt = performance.now();
    notePaint(tick, paintedAt);
    step(paintedAt);
  });
}

function paintChartTick(bar, fresh, tick) {
  if (!liveSeries || state.view !== "operar") return;
  snapLabel(bar.close);
  const empty = $("chart-empty");
  if (empty) empty.classList.add("hidden");
  if (fresh) {
    easeToken += 1;
    if (state.seriesStamp === "") syncLiveSeries(false);
    paintBar(bar);
    requestAnimationFrame(() => notePaint(tick, performance.now()));
    return;
  }
  easeTo(bar, tick);
}

function minuteOpen(bucket, tick) {
  if (tick.time - bucket <= 1500) return tick.open;
  const prev = (state.m1 || []).filter((candle) => candle.open_time_ms < bucket).pop();
  if (prev && bucket - prev.open_time_ms === 60000) return prev.close;
  return tick.open;
}

function applyDirectTick(tick) {
  if (!tick || ![tick.time, tick.open, tick.high, tick.low, tick.close].every(Number.isFinite)) return;
  if (tick.time <= 0 || tick.open <= 0 || tick.high <= 0 || tick.low <= 0 || tick.close <= 0) return;
  if (tick.high < Math.max(tick.open, tick.close, tick.low) || tick.low > Math.min(tick.open, tick.close, tick.high)) return;
  state.lastTickEventMs = state.lastTickEventMs || {};
  const lastEvent = state.lastTickEventMs[state.symbol];
  if (Number.isFinite(lastEvent) && tick.time < lastEvent) return;
  const bucket = Math.floor(tick.time / 60000) * 60000;
  const prev = state.forming && state.forming.symbol === state.symbol ? state.forming : null;
  if (prev && bucket < prev.open_time_ms) return;
  state.lastTickEventMs[state.symbol] = tick.time;
  let bar;
  let fresh = false;
  if (prev && prev.open_time_ms === bucket) {
    bar = {
      symbol: state.symbol,
      open_time_ms: bucket,
      open: prev.open,
      high: Math.max(prev.high, tick.high),
      low: Math.min(prev.low, tick.low),
      close: tick.close,
    };
  } else {
    if (prev && bucket > prev.open_time_ms) {
      upsertM1({ open_time_ms: prev.open_time_ms, open: prev.open, high: prev.high, low: prev.low, close: prev.close });
      state.seriesStamp = "";
    }
    const open = minuteOpen(bucket, tick);
    bar = {
      symbol: state.symbol,
      open_time_ms: bucket,
      open,
      high: Math.max(open, tick.high),
      low: Math.min(open, tick.low),
      close: tick.close,
    };
    fresh = true;
  }
  state.forming = bar;
  state.lastTickAt[state.symbol] = tick.wall;
  paintLiveBadge();
  paintChartTick(bar, fresh, tick);
}

function connectPriceFeed() {
  const attempt = ++priceFeedAttempt;
  const symbol = state.symbol;
  priceFeedSymbol = symbol;
  if (priceFeed) {
    try { priceFeed.onclose = null; priceFeed.close(); } catch (err) { /* socket já fechado */ }
    priceFeed = null;
  }
  let socket;
  try { socket = new WebSocket(XGLOBAL_WS); } catch (err) { return; }
  priceFeed = socket;
  socket.onopen = () => {
    if (attempt !== priceFeedAttempt) return;
    socket.send(JSON.stringify({ action: "subscribe", pair: symbol, slot: "mybroker-8", market: "otc" }));
  };
  socket.onmessage = (event) => {
    if (attempt !== priceFeedAttempt) return;
    const receivedAt = performance.now();
    const wall = Date.now();
    let msg;
    try { msg = JSON.parse(event.data); } catch (err) { return; }
    if (msg.event !== "symbol.price.update") return;
    const payload = msg.payload || {};
    if (payload.pair !== symbol || payload.pair !== state.symbol) return;
    const tick = {
      time: Number(payload.time),
      processedAt: Number(payload.processedAt),
      open: Number(payload.openPrice),
      high: Number(payload.highPrice),
      low: Number(payload.lowPrice),
      close: Number(payload.closePrice),
      receivedAt,
      wall,
    };
    if (![tick.time, tick.open, tick.high, tick.low, tick.close].every(Number.isFinite)) return;
    applyDirectTick(tick);
  };
  socket.onclose = () => {
    if (attempt !== priceFeedAttempt) return;
    setTimeout(connectPriceFeed, 1000);
  };
}

function onTick(msg) {
  if (!msg || msg.type !== "tick" || !msg.symbol) return;
  if (directFeedOpen()) return;
  if (Number.isFinite(msg.received_at_ms)) {
    const relay = Date.now() - msg.received_at_ms;
    if (relay >= 0 && relay < 5000) state.relayMs = relay;
  }
  if (msg.symbol !== state.symbol || !msg.forming || !msg.forming.open_time_ms) {
    state.lastTickAt[msg.symbol] = Date.now();
    paintLiveBadge();
    return;
  }
  const forming = {
    symbol: msg.symbol,
    open_time_ms: Number(msg.forming.open_time_ms),
    open: Number(msg.forming.open),
    high: Number(msg.forming.high),
    low: Number(msg.forming.low),
    close: Number(msg.forming.close),
  };
  if (![forming.open_time_ms, forming.open, forming.high, forming.low, forming.close].every(Number.isFinite)) return;
  if (forming.open_time_ms <= 0 || [forming.open, forming.high, forming.low, forming.close].some((price) => price <= 0)) return;
  if (forming.high < Math.max(forming.open, forming.close, forming.low) || forming.low > Math.min(forming.open, forming.close, forming.high)) return;
  const prev = state.forming;
  if (prev && prev.symbol === msg.symbol && forming.open_time_ms < prev.open_time_ms) return;
  state.lastTickAt[msg.symbol] = Date.now();
  if (prev && prev.symbol === msg.symbol && forming.open_time_ms > prev.open_time_ms) {
    upsertM1(prev);
    state.seriesStamp = "";
  }
  state.forming = forming;
  if (liveSeries && state.view === "operar") {
    snapLabel(forming.close);
    easeToken += 1;
    try { paintBar(forming); } catch (err) { state.seriesStamp = ""; syncLiveSeries(false); }
    const empty = $("chart-empty");
    if (empty) empty.classList.add("hidden");
  }
  paintLiveBadge();
}

function paintLiveBadge() {
  const node = $("chart-live");
  if (!node) return;
  const at = state.lastTickAt[state.symbol];
  let price = "";
  if (state.forming && state.forming.symbol === state.symbol && Number.isFinite(state.forming.close)) {
    state.badgePrice = { symbol: state.symbol, close: state.forming.close };
  }
  if (state.badgePrice && state.badgePrice.symbol === state.symbol) price = ` · ${formatPrice(state.symbol, state.badgePrice.close)}`;
  if (!at) {
    setTextStable(node, `ATRASADO · sem tick${price}`);
    setClassStable(node, "pill late");
    return;
  }
  const age = Date.now() - at;
  const label = age < 1000 ? `${(age / 1000).toFixed(1)}s` : `${Math.round(age / 1000)}s`;
  if (age > 5000) {
    setTextStable(node, `ATRASADO · ${label}${price}`);
    setClassStable(node, "pill late");
  } else {
    setTextStable(node, `AO VIVO · ${label}${price}`);
    setClassStable(node, "pill live");
  }
}

// Cancelamentos permanecem no histórico, mas não contam como operações liquidadas.
function isSettledTrade(trade) {
  return Boolean(trade && ["WIN", "LOSS", "EMPATE"].includes(trade.result));
}

function weekBars(trades) {
  const days = [];
  for (let i = 6; i >= 0; i--) {
    const ms = Date.now() - i * 86400000;
    days.push({ key: spKey(ms), letter: letter(ms), wins: 0, n: 0 });
  }
  (trades || []).forEach((trade) => {
    if (!trade.closed_at_ms || !isSettledTrade(trade)) return;
    const key = spKey(trade.closed_at_ms);
    const day = days.find((item) => item.key === key);
    if (!day) return;
    day.n += 1;
    if (trade.result === "WIN") day.wins += 1;
  });
  return days;
}

function statsOf(trades) {
  const closed = (trades || []).filter(isSettledTrade);
  const wins = closed.filter((trade) => trade.result === "WIN").length;
  const pnl = closed.reduce((sum, trade) => sum + (Number(trade.pnl) || 0), 0);
  return { n: closed.length, wins, pnl, rate: closed.length ? wins / closed.length : 0 };
}

function autoBook() {
  return state.payload?.auto || {
    status: "OFF",
    enabled: false,
    portfolio_mode: "10_ATIVOS",
    portfolio_mode_label: "10 ativos (conforme banca)",
    max_assets_allowed: 4,
    bankroll_asset_cap: 4,
    active_assets_count: 0,
    account: { balance: 20 },
    open_trades: [],
    trades: [],
    stake: 1,
    goal_120: 120,
    goal_1000_locked: true,
    assumed_payout_label: "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
    payout_autenticado: "NÃO AUTENTICADO",
  };
}

function tradeLine(trade) {
  const label = trade.label ? ` · ${trade.label}` : "";
  return `<div class="flag"><span>${trade.symbol} ${trade.direction}${label}</span><b>${trade.result || "aberta"}</b></div>`;
}

let autoToggleBusy = false;
async function setAuto(enabled) {
  if (autoToggleBusy) return;
  autoToggleBusy = true;
  try {
    const result = await api("/api/auto", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    if (result && typeof result.enabled === "boolean") {
      if (!state.payload) state.payload = {};
      state.payload.auto = result;
      paintOperarState();
    }
    await refresh();
  } catch (err) {
    const note = $("desk-portfolio-note");
    if (note) note.textContent = "Não foi possível " + (enabled ? "ligar" : "desligar") + " o OPERAR: " + (err && err.message ? err.message : "erro");
  } finally {
    autoToggleBusy = false;
  }
}
async function toggleAutoFromDock() {
  const on = autoBook().enabled === true;
  const wasOperar = state.view === "operar";
  if (state.view !== "operar") go("operar");
  // OFF -> always turn ON. ON -> turn OFF only when already on the OPERAR screen (else just navigate back).
  if (!on) await setAuto(true);
  else if (wasOperar) await setAuto(false);
}

async function setPortfolioMode(portfolio_mode) {
  await api("/api/auto", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ portfolio_mode }),
  });
  await refresh();
}

function goalInputs() {
  const payout = Number(localStorage.getItem(GOAL_PAYOUT_KEY) || 85);
  const fraction = Number(localStorage.getItem(GOAL_FRACTION_KEY) || 2);
  return {
    payout: Number.isFinite(payout) && payout >= 1 ? payout : 85,
    fraction: Math.min(5, Math.max(1, Number.isFinite(fraction) ? fraction : 2)),
  };
}

function goalSide(side) {
  if (!side || !(side.g > 0) || side.trades == null) return "Meta inviável com o acerto atual";
  return `g ${Number(side.g).toFixed(4)} · cerca de ${Math.ceil(side.trades)} operações`;
}

function goalHtml(data) {
  const rate = data.win_rate == null ? "—" : `${(data.win_rate * 100).toFixed(1)}%`;
  const lower = data.wilson95 ? `${(data.wilson95[0] * 100).toFixed(1)}%` : "—";
  const upper = data.wilson95 ? `${(data.wilson95[1] * 100).toFixed(1)}%` : "—";
  const be = `${(data.breakeven * 100).toFixed(1)}%`;
  const measured = data.n ? goalSide(data.point) : "sem acerto medido";
  const bound = data.n ? goalSide(data.lower) : "sem limite inferior";
  return `
    <p>${data.n} operações forward · ${data.wins} acertos · ${data.losses} erros · acerto ${rate}</p>
    <p>IC 95% Wilson ${lower}–${upper} · break-even ${be}</p>
    <p>Stake da projeção nesta banca: <b>${money(data.stake)}</b> · ${Number(data.fraction_percent).toFixed(1)}% de ${money(data.bank)}</p>
    <p>Com o acerto medido: ${measured}</p>
    <p>Com o limite inferior: ${bound}</p>
    ${data.message ? `<p><b>${data.message}</b></p>` : ""}
    <p class="muted">${data.certify_note || ""}</p>
    <p class="muted">${data.note || ""}</p>
  `;
}

function paintGoal() {
  const host = $("goal-body");
  if (!host || state.view !== "inicio") return;
  const seq = ++goalSeq;
  const inputs = goalInputs();
  api(`/api/goal?payout_percent=${encodeURIComponent(inputs.payout)}&fraction_percent=${encodeURIComponent(inputs.fraction)}`).then((data) => {
    if (seq !== goalSeq || state.view !== "inicio" || !$("goal-body")) return;
    $("goal-body").innerHTML = goalHtml(data);
  }).catch(() => {
    if (seq !== goalSeq || !$("goal-body")) return;
    $("goal-body").innerHTML = "<p class='muted'>Não foi possível ler o diário de decisões.</p>";
  });
}

function renderInicio() {
  const paper = state.payload?.paper?.account || { balance: 20 };
  const auto = autoBook();
  const goal = 120;
  const progress = Math.max(0, Math.min(1, (Number(paper.balance) - 20) / (goal - 20)));
  const dash = 251.3;
  $("view-inicio").innerHTML = `
    <div class="brand"><span class="mark">T</span> TITAN VISION AI</div>
    <section class="card">
      <div class="row"><span class="badge">PAPER</span><span class="muted">meta 1000 bloqueada</span></div>
      <div class="arc-wrap">
        <svg viewBox="0 0 200 120" aria-hidden="true">
          <path d="M20 100 A80 80 0 0 1 180 100" fill="none" stroke="#1a1a1a" stroke-width="14" stroke-linecap="round"/>
          <path d="M20 100 A80 80 0 0 1 180 100" fill="none" stroke="#00ff7f" stroke-width="14" stroke-linecap="round" stroke-dasharray="${(progress * dash).toFixed(1)} ${dash}"/>
        </svg>
        <div class="arc-label"><span class="muted">Saldo paper</span><strong>${money(paper.balance)}</strong><span class="muted">Banca XGlobal ${bancaText()} · informado manualmente</span></div>
      </div>
      <p class="muted">Operar automático ${auto.status} · saldo paper automático ${money(auto.account.balance)} · meta US$ 120 · US$ 1.000 bloqueada</p>
      <div class="split">
        <button type="button" class="btn solid" id="go-sim">Simular</button>
      </div>
    </section>
    <section class="card" id="goal-panel">
      <h3>Meta $1000</h3>
      <p class="muted">Projeção da banca paper de US$ 20 até US$ 1.000. Só exibição. Payout ${goalInputs().payout}% informado manualmente, não autenticado.</p>
      <label class="field">Payout hipotético %
        <span class="muted">informado manualmente · NÃO AUTENTICADO</span>
        <input id="goal-payout" inputmode="decimal" value="${goalInputs().payout}" />
      </label>
      <label class="field">Fração da banca %
        <span class="muted">de 1 a 5 · a stake do paper continua US$ 1</span>
        <input id="goal-fraction" inputmode="decimal" value="${goalInputs().fraction}" />
      </label>
      <div id="goal-body"><p class="muted">Lendo o diário de decisões…</p></div>
    </section>
    <h3 class="muted">Ferramentas</h3>
    ${[
      ["operar", "Operar", "Gráfico, sinal e paper"],
      ["radar", "Radar", "Os dez ativos autorizados"],
      ["historico", "Histórico", "Resultado do dia"],
      ["estudo", "Estudo / Auditoria", "Limite, relatório e fontes"],
      ["inicio", "Simular", "Win e loss reais, sem apagar o histórico"],
    ].map(([go, title, note]) => `<button type="button" class="tool" data-go="${go}" data-sim="${title === "Simular" ? "1" : ""}"><span><b>${title}</b><span class="muted"> ${note}</span></span><span>›</span></button>`).join("")}
  `;
  $("go-sim").onclick = () => startSim();
  const payoutInput = $("goal-payout");
  const fractionInput = $("goal-fraction");
  const onGoal = () => {
    const payout = Number(String(payoutInput.value).replace(",", "."));
    const fraction = Number(String(fractionInput.value).replace(",", "."));
    if (Number.isFinite(payout) && payout >= 1) localStorage.setItem(GOAL_PAYOUT_KEY, String(payout));
    if (Number.isFinite(fraction)) localStorage.setItem(GOAL_FRACTION_KEY, String(Math.min(5, Math.max(1, fraction))));
    paintGoal();
  };
  if (payoutInput) payoutInput.oninput = onGoal;
  if (fractionInput) fractionInput.oninput = onGoal;
  paintGoal();
  $("view-inicio").querySelectorAll("[data-go]").forEach((button) => {
    button.onclick = () => {
      if (button.dataset.sim === "1") startSim();
      else go(button.dataset.go);
    };
  });
}

function operarTemplate() {
  const auto = autoBook();
  const saved = bancaNumber();
  return `
    <div class="topbar">
      <div class="brand"><span class="mark">T</span> TITAN</div>
      <div class="balances">
        <b id="paper-read">${money(auto.account.balance)}</b>
        <span class="muted">paper · Banca XGlobal <b id="banca-read">${bancaText()}</b> informado manualmente</span>
      </div>
    </div>
    <button type="button" class="btn ${auto.enabled ? "auto-on" : "auto-off"}" id="auto-toggle" aria-pressed="${auto.enabled ? "true" : "false"}">Operar ${auto.status} · ${auto.enabled ? "LIGADO" : "DESLIGADO"}</button>
    <div class="portfolio-modes" id="portfolio-modes" role="group" aria-label="Modo de carteira">
      <button type="button" data-portfolio="SNIPER" data-mode="SNIPER" class="mode-sniper ${auto.portfolio_mode === "SNIPER" ? "on" : ""}"><svg class="sniper-ico" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><circle cx="8" cy="8" r="5" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="8" cy="8" r="1.4" fill="currentColor"/><path d="M8 1v2.6M8 12.4V15M1 8h2.6M12.4 8H15" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>SNIPER</button>
      <button type="button" data-portfolio="3_ATIVOS" data-mode="3_ATIVOS" class="${auto.portfolio_mode === "3_ATIVOS" ? "on" : ""}">3 ativos</button>
      <button type="button" data-portfolio="10_ATIVOS" data-mode="10_ATIVOS" class="${auto.portfolio_mode !== "3_ATIVOS" && auto.portfolio_mode !== "SNIPER" ? "on" : ""}">10 ativos</button>
    </div>
    <p class="muted portfolio-note" id="portfolio-note"></p>
    <div class="assets" id="assets">${ASSETS.map((symbol) => `<button type="button" data-symbol="${symbol}" class="${symbol === state.symbol ? "on" : ""}">${shortAsset(symbol)}</button>`).join("")}</div>
    <div class="chart-wrap" id="chart-wrap">
      <div id="live-chart"></div>
      <div class="chart-hud">
        <span class="pill late" id="chart-live">ATRASADO · sem tick</span>
        <span class="pill wait" id="chart-signal">AGUARDAR</span>
      </div>
      <div class="chart-empty" id="chart-empty">Sem candles reais neste recorte.</div>
    </div>
    <p class="muted" id="chart-model">Análise da rede — não é sinal certificado</p>
    <div class="tfs" id="tfs">${["1m", "5m", "15m"].map((tf) => `<button type="button" data-tf="${tf}" class="${tf === state.interval ? "on" : ""}">${tf.toUpperCase()}</button>`).join("")}</div>
    <div class="tool-row" id="chart-tools">${[
      ["ema", "EMA"],
      ["trend", "Tendência"],
      ["sr", "S/R"],
      ["bb", "Bollinger"],
      ["rsi", "RSI"],
      ["macd", "MACD"],
      ["pattern", "Padrões"],
    ].map(([id, label]) => `<button type="button" data-tool="${id}" class="${chartTools()[id] ? "on" : ""}">${label}</button>`).join("")}</div>
    <div id="rsi-wrap" class="subchart ${chartTools().rsi ? "" : "hidden"}"><div id="rsi-chart"></div></div>
    <div id="macd-wrap" class="subchart ${chartTools().macd ? "" : "hidden"}"><div id="macd-chart"></div></div>
    <section class="card" id="signal-card">
      <div class="muted">CONTRATO · <b id="signal-symbol">${state.symbol}</b></div>
      <div class="muted" id="signal-contract">Domínio: DATA_BLOCKED · Custos: DATA_BLOCKED</div>
      <div class="signal-word wait" id="signal-word">AGUARDAR</div>
      <p id="signal-probs"></p>
      <p class="seal" id="signal-seal"></p>
      <p class="muted" id="signal-ev"></p>
      <p class="muted" id="signal-reason"></p>
    </section>
    <section class="card" id="scanner-card">
      <h3>Scanner</h3>
      <div id="scanner-body"></div>
    </section>
    <section class="card">
      <label class="field">Banca XGlobal
        <span class="muted">informado manualmente, só neste aparelho</span>
        <input id="banca" inputmode="decimal" placeholder="saldo na XGlobal" value="${saved == null ? "" : saved}" />
      </label>
    </section>
    <section class="card">
      <div class="row"><span class="badge">PAPER</span><b id="auto-status">${auto.status}</b></div>
      <p><span class="muted">Saldo paper</span> <strong id="paper-read-2">${money(auto.account.balance)}</strong></p>
      <p class="muted">Começa em US$ 20. Meta US$ 120. Meta de US$ 1.000 bloqueada.</p>
      <p class="muted" id="auto-payout">Stake fixa ${money(auto.stake || 1)}. ${auto.assumed_payout_label}. Payout autenticado: ${auto.payout_autenticado}.</p>
      <p class="muted">Sugestão sem certificado entra como TESTE — NÃO CERTIFICADO. AGUARDAR não opera.</p>
      <h3>Abertas</h3>
      <div id="open-list"></div>
      <h3>Histórico</h3>
      <div id="hist-list"></div>
    </section>
    <section class="acc ${state.configOpen ? "open" : ""}" id="config">
      <button type="button" id="config-toggle">Configurações <span class="muted">entrada ${money(0.4)} · meta 120 · expira ${state.horizon}</span></button>
      <div class="body">
        <div class="field"><span>BACKUP DO BANCO</span><a class="btn ghost" id="download-sqlite-backup" href="/api/backup/sqlite">Baixar backup SQLite</a><div class="muted">Baixa uma cópia consistente do banco, incluindo candles, operações e auditoria. Guarde o arquivo fora deste servidor.</div></div>
        <div class="field"><span>ENTRADA</span><b>US$ 0,40 fixos</b><div class="muted">Stake do paper experimental. Não muda com o modo.</div></div>
        <div class="field"><span>META</span><b>US$ 120</b><div class="muted">US$ 1.000 bloqueada.</div></div>
        <div class="field"><span>STOP LOSS (paper)</span><b>pausa por drawdown e perda diária</b><div class="muted">Limites do simulador. Não aumenta a mão.</div></div>
        <div class="field"><span>EXPIRAÇÃO</span><select id="horizon">${[1, 2, 3, 4, 5].map((n) => `<option ${n === state.horizon ? "selected" : ""}>${n}</option>`).join("")}</select></div>
        <div class="field"><span>PAYOUT HIPOTÉTICO</span><input id="payout" inputmode="decimal" placeholder="lucro % ex. 80" /></div>
        <button type="button" class="btn ghost" id="save-payout">Guardar payout hipotético</button>
        <div class="field"><span>MODO</span><div class="modes" id="modes">${Object.keys(MODES).map((name) => `<button type="button" data-mode="${name}" class="${name === state.mode ? "on" : ""}">${name}</button>`).join("")}</div><div class="muted">Só muda o limiar da probabilidade.</div></div>
      </div>
    </section>
    <section class="card">
      <div class="row"><b>Operações</b><button type="button" class="btn ghost" id="see-history" style="width:auto">Ver histórico completo</button></div>
    </section>
    <button type="button" class="btn solid fab" id="do-trade">Operar (paper)</button>
    <p class="muted" id="trade-reason"></p>
    <p class="foot">Simulação em PAPER. Nenhuma ordem real. Não é recomendação de investimento.</p>
  `;
}

function patchOperar() {
  const row = rowFor(state.symbol);
  const guess = localSuggestion(row);
  const auto = autoBook();
  const word = guess.suggestion === "COMPRA" ? "buy" : guess.suggestion === "VENDA" ? "sell" : "wait";
  const set = (id, text) => { const node = $(id); if (node) node.textContent = text; };
  set("paper-read", money(auto.account.balance));
  set("paper-read-2", money(auto.account.balance));
  set("banca-read", bancaText());
  set("auto-status", auto.enabled ? "LIGADO (ON)" : "DESLIGADO (OFF)");
  const contractDomain = row.market_domain || guess.market_domain || "UNKNOWN";
  const contractType = row.contract_type || guess.contract_type || "UNKNOWN_CONTRACT";
  const valStatus = row.market_validation_status || guess.market_validation_status || "DATA_BLOCKED";
  const costStatus = row.cost_status || guess.cost_status || "DATA_BLOCKED";
  set("signal-symbol", formatMarketLabel(state.symbol, contractDomain));
  set(
    "signal-contract",
    `Contrato: ${contractType} · Timeframe: ${row.timeframe || state.interval} · Horizonte: ${row.horizon ?? state.horizon} · Fonte: ${row.data_source || "UNKNOWN"} · Validação: ${valStatus} · Custos: ${costStatus} · Trace: ${row.trace_id || "AUSENTE"}`
  );
  set("signal-word", guess.suggestion);
  const liveDec = state.payload?.decisions?.[state.symbol];
  const isLiveProbability = row.live_probability === true;
  const pUpVal = isLiveProbability ? Number(row.p_up) : null;
  const pDownVal = isLiveProbability
    ? (row.p_down != null && Number.isFinite(Number(row.p_down)) ? Number(row.p_down) : 1 - pUpVal)
    : null;
  const currentDecision = row.probability_source === "DECISAO_AO_VIVO" ? liveDec : null;
  const confText = currentDecision?.confidence != null ? ` · Confiança ${(currentDecision.confidence * 100).toFixed(0)}%` : "";
  const consText = currentDecision?.consensus != null ? ` · Consenso ${(currentDecision.consensus * 100).toFixed(0)}%` : "";
  const sourceText = isLiveProbability
    ? (row.probability_source === "DECISAO_AO_VIVO" ? " · DECISÃO AO VIVO" : " · PROBABILIDADE AO VIVO")
    : (row.probability_source === "HISTORICA" ? " · HISTÓRICA — NÃO É PREVISÃO ATUAL" : " · SEM PREVISÃO AO VIVO");
  set("signal-probs", `P(alta) ${pUpVal == null ? "—" : (pUpVal * 100).toFixed(1) + "%"} · P(baixa) ${pDownVal == null ? "—" : (pDownVal * 100).toFixed(1) + "%"}${confText}${consText}${sourceText}`);
  set("signal-seal", row.seal || "NÃO CERTIFICADO — probabilidade estimada");
  set("signal-ev", evText(row));
  set("signal-reason", guess.reason || "");
  set("chart-signal", guess.suggestion);
  set("auto-payout", `Stake fixa ${money(auto.stake || 1)}. ${auto.assumed_payout_label}. Payout autenticado: ${auto.payout_autenticado}.`);
  const signal = $("signal-word");
  if (signal) signal.className = `signal-word ${word}`;
  const badge = $("chart-signal");
  if (badge) badge.className = `pill ${word}`;
  const toggle = $("auto-toggle");
  if (toggle) {
    toggle.textContent = `Operar ${auto.status} · ${auto.enabled ? "LIGADO" : "DESLIGADO"}`;
    toggle.className = `btn ${auto.enabled ? "auto-on" : "auto-off"}`;
    toggle.setAttribute("aria-pressed", auto.enabled ? "true" : "false");
  }
  const activeMode = auto.portfolio_mode === "SNIPER" ? "SNIPER" : (auto.portfolio_mode === "3_ATIVOS" ? "3_ATIVOS" : "10_ATIVOS");
  document.querySelectorAll("#portfolio-modes button").forEach((button) => {
    button.classList.toggle("on", button.dataset.portfolio === activeMode);
  });
  const maxAllowed = auto.max_assets_allowed ?? (activeMode === "SNIPER" ? 1 : (activeMode === "3_ATIVOS" ? 3 : 4));
  const inUse = auto.active_assets_count ?? (auto.open_trades || []).length;
  const sniperExp = auto.sniper_selected_expiry || "5m/15m/30m";
  set(
    "portfolio-note",
    activeMode === "SNIPER"
      ? `SNIPER · 1 ativo máx · prazo ${sniperExp} · alta precisão (em uso: ${inUse}/1)`
      : (activeMode === "3_ATIVOS"
        ? `Até 3 ativos fixos (em uso: ${inUse}/${maxAllowed})`
        : `Até 10 ativos conforme banca (atual: ${maxAllowed}/10 · em uso: ${inUse})`)
  );
  const opened = auto.open_trades || [];
  const recent = (auto.trades || []).slice(0, 8);
  const openList = $("open-list");
  if (openList) openList.innerHTML = opened.length ? opened.map(tradeLine).join("") : "<p class='muted'>Nenhuma operação paper aberta.</p>";
  const histList = $("hist-list");
  if (histList) histList.innerHTML = recent.length ? recent.map(tradeLine).join("") : "<p class='muted'>Sem histórico do paper automático.</p>";
  document.querySelectorAll("#assets button").forEach((button) => button.classList.toggle("on", button.dataset.symbol === state.symbol));
  document.querySelectorAll("#tfs button").forEach((button) => button.classList.toggle("on", button.dataset.tf === state.interval));
  document.querySelectorAll("#modes button").forEach((button) => button.classList.toggle("on", button.dataset.mode === state.mode));
  const trade = $("do-trade");
  if (trade) trade.disabled = guess.suggestion === "AGUARDAR";
  set("trade-reason", guess.suggestion === "AGUARDAR" ? (guess.reason || "") : "");
  paintScanner();
  paintLiveBadge();
  const model = $("chart-model");
  if (model) model.textContent = analysisCaption();
}

function paintScanner() {
  const node = $("scanner-body");
  if (!node) return;
  const book = state.payload?.scanner;
  if (!book || !(book.ranked || []).length) {
    node.innerHTML = "<p>ESPERANDO</p><p class='muted'>A varredura paper ainda não tem uma leitura. O sinal público não muda por causa dela.</p>";
    return;
  }
  const rows = book.ranked.map((row) => {
    const chance = row.p_up == null ? "—" : `${(row.p_up * 100).toFixed(1)}%`;
    const ev = row.estimated_ev == null ? "—" : Number(row.estimated_ev).toFixed(3);
    return `<div class="flag"><span>${row.rank}. ${row.symbol}<br><span class="muted">${row.reason || "—"} · expiração ${row.best_expiry || "—"} · EV ${ev}</span></span><b>${row.state}<br>${chance}</b></div>`;
  }).join("");
  const cadence = book.cadence_s ? ` · a cada ${book.cadence_s}s` : "";
  node.innerHTML = `<p><b>${book.global_state}</b> · stake ${money(book.stake || 1)}${cadence}</p><p class="muted">${book.payout_label || ""} ${book.note || ""}</p>${rows}`;
}

function bindOperar() {
  const host = $("view-operar");
  host.addEventListener("click", async (event) => {
    const tool = event.target.closest("[data-tool]")?.dataset.tool;
    if (tool) {
      const tools = chartTools();
      tools[tool] = !tools[tool];
      saveTools(tools);
      event.target.closest("[data-tool]").classList.toggle("on", tools[tool]);
      syncOverlays(displayBars());
      syncMarkers();
      return;
    }
    const symbol = event.target.closest("[data-symbol]")?.dataset.symbol;
    if (symbol) { state.manualAsset = true; await chooseSymbol(symbol); return; }
    const tf = event.target.closest("[data-tf]")?.dataset.tf;
    if (tf) {
      state.interval = tf;
      state.chartFitted = false;
      state.seriesStamp = "";
      await loadCandles();
      syncLiveSeries(true);
      await refresh();
      return;
    }
    const portfolio = event.target.closest("[data-portfolio]")?.dataset.portfolio;
    if (portfolio) { await setPortfolioMode(portfolio); return; }
    const mode = event.target.closest("[data-mode]")?.dataset.mode;
    if (mode) { state.mode = mode; patchOperar(); return; }
    if (event.target.closest("#auto-toggle")) { await setAuto(!autoBook().enabled); return; }
    if (event.target.id === "do-trade") {
      const guess = localSuggestion(rowFor(state.symbol));
      if (guess.suggestion !== "AGUARDAR") await place(guess.suggestion, false);
      return;
    }
    if (event.target.id === "config-toggle") {
      state.configOpen = !state.configOpen;
      $("config").classList.toggle("open", state.configOpen);
      return;
    }
    if (event.target.id === "save-payout") {
      const raw = $("payout").value.trim();
      if (!raw) return;
      await api("/api/paper/hypothetical-payout", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ percent: Number(raw) }) });
      await refresh();
      return;
    }
    if (event.target.id === "see-history") go("historico");
  });
  $("horizon").onchange = (event) => { state.horizon = Number(event.target.value); };
  $("banca").addEventListener("input", () => {
    const raw = $("banca").value.trim().replace(",", ".");
    if (!raw) localStorage.removeItem(BANCA_KEY);
    else if (Number.isFinite(Number(raw))) localStorage.setItem(BANCA_KEY, String(Number(raw)));
    const node = $("banca-read");
    if (node) node.textContent = bancaText();
  });
}

async function chooseSymbol(symbol) {
  if (!symbol || symbol === state.symbol) return;
  const result = await api("/api/select", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ symbol }) });
  if (!result.ok) return;
  state.symbol = result.selected;
  state.forming = null;
  state.chartFitted = false;
  state.seriesStamp = "";
  easeToken += 1;
  drawn = null;
  if (liveLabel && liveSeries) {
    try { liveSeries.removePriceLine(liveLabel); } catch (err) { /* linha já removida */ }
  }
  liveLabel = null;
  await loadCandles();
  syncLiveSeries(true);
  connectPriceFeed();
  await refresh();
}

function renderOperar() {
  const host = $("view-operar");
  if (!host.querySelector("#live-chart")) {
    host.innerHTML = operarTemplate();
    bindOperar();
    mountLiveChart();
  }
  patchOperar();
  syncLiveSeries(false);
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
    const radarDec = found ? resolveBackendDecision(found).decision : "";
    return `<div class="blip" style="left:${x}%;top:${y}%">${shortAsset(symbol)}${found ? `<em>${radarDec}</em>` : ""}</div>`;
  }).join("");
  const allWait = state.radar.length && state.radar.every((item) => resolveBackendDecision(item).decision === "AGUARDAR");
  $("view-radar").innerHTML = `
    <h2>Radar</h2>
    <p class="muted">Varre os dez ativos autorizados e mostra a condição, sem certificar.</p>
    <div class="radar-stage"><div class="radar"></div><div class="sweep"></div><div class="hub">IA</div>${blips}</div>
    <button type="button" class="btn solid" id="scan">Iniciar varredura</button>
    <section class="card" id="scan-out">${allWait ? "<b>Nenhum ativo em condição — AGUARDAR</b><p class='seal'>NÃO CERTIFICADO — probabilidade estimada</p>" : (state.radar[0] ? `<b>${state.radar[0].symbol}</b><p class="seal">${state.radar[0].seal || "NÃO CERTIFICADO"}</p><p class="muted">Maior distância de 50% nesta varredura. Não é ordem.</p>` : "<p class='muted'>A varredura ainda não rodou.</p>")}</section>
  `;
  $("scan").onclick = scan;
}

function renderPerfil() {
  const safety = state.payload?.safety || {};
  const flags = ["PAPER_ONLY","XGLOBAL_ONLY","SHADOW_ONLY","REAL_ORDERS","LIVE_EXECUTION","EXTERNAL_FALLBACKS_DISABLED","EXTENSION_TAMPERMONKEY","MARTINGALE","KELLY"];
  const evo = state.evolution;
  const forward = evo?.forward || {};
  const wilson = forward.wilson95 ? `${(forward.wilson95[0] * 100).toFixed(1)}–${(forward.wilson95[1] * 100).toFixed(1)}%` : "—";
  const rate = forward.win_rate == null ? "—" : `${(forward.win_rate * 100).toFixed(1)}%`;
  const ev = forward.ev == null ? "—" : Number(forward.ev).toFixed(3);
  const when = (ms) => ms ? new Intl.DateTimeFormat("pt-BR", { timeZone: "America/Sao_Paulo", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }).format(new Date(ms)) : "versão base";
  const statusLabel = (status) => status === "EM TESTE" ? "em análise" : (status || "em análise");
  const versions = (evo?.versions || []).map((row) => `<div class="flag"><span>${row.version}<br><span class="muted">${when(row.created_at_ms)} · ${row.reason || ""}</span></span><b>${statusLabel(row.status)}</b></div><p class="muted">${row.change_summary || ""}</p>`).join("");
  const rules = (evo?.rules || []).map((rule) => `<article class="card"><b>${rule.name}</b><p class="muted">${when(rule.proposed_at_ms)} · ${rule.symbol || ""} · ${rule.expiry || ""}</p><p>${rule.what_happened || ""}</p><p>Regra: ${rule.rule_text}</p><p><b>${statusLabel(rule.status)}</b> · ${rule.reason || ""}</p></article>`).join("");
  const losses = (evo?.labeled_losses || []).map((row) => `<article class="card"><b>${row.symbol} · ${row.expiry} · ${row.result}</b><p>${row.pattern || "—"} · ${row.regime || "—"} · ${row.method || "—"}</p><p>${row.reason || ""}</p><p class="muted">Ferramentas: ${(row.tools_used || []).join(", ") || "nenhuma apontou o lado"}</p></article>`).join("");
  const quarantine = (evo?.quarantine || []).map((row) => `<article class="card"><b>${row.symbol} · ${row.expiry} · ${row.pattern}</b><p>${row.regime} · ${row.method} · ${row.losses} perdas</p><p><b>${row.status}</b></p><p class="muted">${row.evidence || ""}</p></article>`).join("");
  const tools = (evo?.tools || []).map((tool) => `<div class="flag"><span>${tool.name}<br><span class="muted">${tool.why || ""}</span></span><b>${tool.state}</b></div>`).join("");
  const retrain = evo?.last_retrain_ms ? when(evo.last_retrain_ms) : "ainda não";
  $("view-perfil").innerHTML = `
    <div class="brand"><span class="mark">T</span> TITAN VISION AI</div>
    <h2>Auto Evolução</h2>
    <section class="card">
      <div class="row"><b id="evo-version">${evo?.model_version || "overlay-scanner-v1"}</b><span class="badge">PAPER</span></div>
      <p class="muted">O mesmo modelo da análise no gráfico e da varredura.</p>
      <p>Última evolução: ${when(evo?.last_evolved_ms)}</p>
      <p>${evo?.change_summary || "Carregando a versão compartilhada."}</p>
      <p class="muted">${evo?.reason || ""}</p>
      <p>${forward.trades || 0} operações desde esta versão · ${forward.acertos || 0} acertos · ${forward.erros || 0} erros · acerto ${rate} · IC 95% Wilson ${wilson}</p>
      <p>O modelo leu ${evo?.samples_learned || 0} amostras (${evo?.samples_wins || 0} wins · ${evo?.samples_losses || 0} losses). Último retreino: ${retrain}.</p>
      <p>EV ${ev} · ${forward.payout_label || "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO"}</p>
      <p class="muted">${evo?.learning_note || ""}</p>
      <p class="muted">${evo?.disk_notice || "No plano grátis da Render o disco é efêmero: versões e aprendizado voltam ao modelo base quando o serviço reinicia. Um disco persistente exige plano pago."}</p>
      <p class="muted">${evo?.signal_note || "O cartão de sinal público não é forçado por estas regras."}</p>
    </section>
    <h3>Linha do tempo</h3>
    <section class="card">${versions || "<p class='muted'>Ainda só a versão base.</p>"}</section>
    <h3>Aprendizado</h3>
    <h3>Perdas etiquetadas</h3>
    ${losses || "<section class='card'><p class='muted'>Nenhuma perda etiquetada ainda. Uma ocorrência fica em análise. A recorrência entra em quarentena.</p></section>"}
    <h3>Quarentena</h3>
    ${quarantine || "<section class='card'><p class='muted'>Nenhum contexto bloqueado. AGUARDAR continua sendo a saída segura.</p></section>"}
    <h3>Ferramentas do gráfico</h3>
    <section class="card">${tools || "<p class='muted'>O registro das ferramentas aparece quando houver uma leitura.</p>"}</section>
    ${rules || "<section class='card'><p class='muted'>Nenhuma regra bloqueia ainda. Uma regra só sai de em análise com o portão de evidência.</p></section>"}
    <section class="acc" id="seguranca">
      <button type="button">Segurança</button>
      <div class="body">
        <p class="muted">Sem login, sem e-mail e sem conta de corretora.</p>
        ${flags.map((flag) => `<div class="flag"><span>${flag}</span><b>${String(safety[flag] ?? "—")}</b></div>`).join("")}
        <div class="flag"><span>Payout</span><b>${safety.payout_autenticado || "NÃO AUTENTICADO"}</b></div>
      </div>
    </section>
  `;
  const box = $("seguranca");
  if (box) box.querySelector("button").onclick = () => box.classList.toggle("open");
  if (!state.evolutionRequested) {
    state.evolutionRequested = true;
    api("/api/evolution").then((data) => {
      state.evolution = data;
      if (state.view === "perfil") renderPerfil();
    }).catch(() => { state.evolutionRequested = false; });
  }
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

const WHEEL_ASSETS = [
  ["BTCUSDT.OTC", "BT", "BTCUSDT.OTC"],
  ["ETHUSDT.OTC", "ET", "ETHUSDT.OTC"],
  ["SOLUSDT.OTC", "SO", "SOLUSDT.OTC"],
  ["XRPUSDT.OTC", "XR", "XRPUSDT.OTC"],
  ["ADAUSDT.OTC", "AD", "ADAUSDT.OTC"],
  ["EURUSD.OTC", "EU", "EURUSD.OTC"],
  ["GBPUSD.OTC", "GB", "GBPUSD.OTC"],
  ["EURGBP.OTC", "EG", "EURGBP.OTC"],
  ["USDJPY.OTC", "UJ", "USDJPY.OTC"],
  ["GOOGLUSDT.OTC", "GO", "GOOGLUSDT.OTC"],
];
const WHEEL_AGENTS = ["Tendência", "S/R", "Anatomia", "Padrões", "Momentum", "Volatilidade", "Regime", "Expectativa", "Risco", "Rede"];
const WHEEL_GLYPHS = ["↗", "≡", "▭", "✶", "M", "~", "R", "E", "!", "N"];
const WHEEL_COLORS = ["#B026FF", "#00E5FF", "#20E5B6", "#FF007F", "#8B95A5", "#B026FF", "#20E5B6", "#00E5FF", "#FF3366", "#8B95A5"];
const WHEEL_C = 250;

function deskMoney(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return "$" + n.toFixed(2);
}

function deskClock() {
  return new Intl.DateTimeFormat("pt-BR", {
    timeZone: "America/Sao_Paulo",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date());
}

function wheelSvg() {
  const c = WHEEL_C;
  const at = (i, n, r) => {
    const a = -Math.PI / 2 + (i / n) * Math.PI * 2;
    return [c + Math.cos(a) * r, c + Math.sin(a) * r, a];
  };
  const ticks = Array.from({ length: 60 }, (_, i) => {
    const a = (i / 60) * Math.PI * 2;
    const inner = 232;
    const outer = i % 5 === 0 ? 246 : 240;
    return `<line x1="${(c + Math.cos(a) * inner).toFixed(1)}" y1="${(c + Math.sin(a) * inner).toFixed(1)}" x2="${(c + Math.cos(a) * outer).toFixed(1)}" y2="${(c + Math.sin(a) * outer).toFixed(1)}" stroke="#2A2F40" stroke-width="${i % 5 === 0 ? 2 : 1}"/>`;
  }).join("");
  const agents = WHEEL_AGENTS.map((name, i) => {
    const [x, y] = at(i, 10, 92);
    return `<line x1="${c}" y1="${c}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="#243044" stroke-width="1"/><rect id="agent-${i}" data-agent="${name}" x="${(x - 15).toFixed(1)}" y="${(y - 15).toFixed(1)}" width="30" height="30" rx="8" fill="${WHEEL_COLORS[i]}" stroke="${WHEEL_COLORS[i]}" stroke-width="2"/><text x="${x.toFixed(1)}" y="${(y + 4).toFixed(1)}" text-anchor="middle" fill="#000000" font-size="12" font-weight="700">${WHEEL_GLYPHS[i]}</text>`;
  }).join("");
  const assets = WHEEL_ASSETS.map(([symbol, code, name], i) => {
    const [x, y, a] = at(i, 10, 168);
    const lx = c + Math.cos(a) * 206;
    const ly = c + Math.sin(a) * 206;
    return `<g class="asset-node" data-symbol="${symbol}"><circle id="asset-${code}" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="22" fill="${WHEEL_COLORS[i]}"/><text x="${x.toFixed(1)}" y="${(y + 4).toFixed(1)}" text-anchor="middle" fill="#000000" font-size="12" font-weight="800">${code}</text><text x="${lx.toFixed(1)}" y="${(ly - 2).toFixed(1)}" text-anchor="middle" fill="#ffffff" font-size="9">${name}</text><text id="pnl-${code}" x="${lx.toFixed(1)}" y="${(ly + 10).toFixed(1)}" text-anchor="middle" fill="#8a8a8a" font-size="8">—</text></g>`;
  }).join("");
  return `<svg viewBox="0 0 500 500" role="img" aria-label="TITAN WHEEL">
    <g class="wheel-spin">${ticks}<circle cx="${c}" cy="${c}" r="214" fill="none" stroke="#1c2130" stroke-width="16"/><circle cx="${c}" cy="${c}" r="118" fill="none" stroke="#243044" stroke-width="1" stroke-dasharray="3 4"/>${agents}</g>
    <g id="wheel-results"></g>
    <circle cx="${c}" cy="${c}" r="52" fill="#0B0E14" stroke="#00E5FF" stroke-width="4"/>
    <text x="${c}" y="${c - 4}" text-anchor="middle" fill="#ffffff" font-size="16" font-weight="800">TITAN</text>
    <text x="${c}" y="${c + 14}" text-anchor="middle" fill="#00E5FF" font-size="10">VISION</text>
    ${assets}
    <line id="wheel-line" x1="${c}" y1="${c}" x2="${c}" y2="82" stroke="#00E5FF" stroke-width="2" stroke-dasharray="5 4"/>
  </svg>`;
}

// ---- GB-59 visual components (real TITAN data only) ----
const EQUITY_BASE = 20;

function isClosedRow(row) {
  return Boolean(row && (row.marketClosed === true || row.market_closed === true));
}

function symbolWinRate(symbol) {
  const closed = (autoBook().trades || []).filter((trade) => trade.symbol === symbol && (trade.result === "WIN" || trade.result === "LOSS"));
  if (!closed.length) return null;
  return { rate: closed.filter((trade) => trade.result === "WIN").length / closed.length, n: closed.length };
}

function sideProb(row) {
  const pUp = Number(row?.p_up);
  const pDown = Number(row?.p_down);
  const vals = [pUp, pDown].filter((value) => Number.isFinite(value));
  return vals.length ? Math.max(...vals) : null;
}

// Assertividade real: taxa de acerto do ativo (>= 3 operações liquidadas); senão confiança; senão max(p_up, p_down).
function assertivenessOf(row) {
  if (!row) return null;
  const wr = symbolWinRate(row.symbol);
  if (wr && wr.n >= 3) return { score: wr.rate, basis: "acerto " + wr.n + " ops" };
  const side = sideProb(row);
  if (side != null) return { score: side, basis: "probabilidade" };
  const conf = Number(row.confidence);
  if (row.confidence != null && Number.isFinite(conf)) return { score: conf > 1 ? conf / 100 : conf, basis: "confiança" };
  return null;
}

function assetRows() {
  const ranked = state.payload?.scanner?.ranked || [];
  if (ranked.length) return ranked;
  // Operar desligado: a varredura ainda não tem ranking; usa as probabilidades reais de /api/state.
  return (state.payload?.probabilities?.rows || []).map((row) => ({
    ...row,
    p_down: row.p_down ?? (row.p_up == null ? null : 1 - Number(row.p_up)),
    confidence: null,
  }));
}

function bestAssertiveAsset() {
  const ranked = assetRows();
  let pool = ranked.filter((row) => !isClosedRow(row) && !row.pause?.paused);
  if (!pool.length) pool = ranked.filter((row) => !isClosedRow(row));
  let best = null;
  pool.forEach((row) => {
    const metric = assertivenessOf(row);
    if (!metric) return;
    if (!best || metric.score > best.score + 1e-9) best = { symbol: row.symbol, score: metric.score, basis: metric.basis };
  });
  return best;
}

function applyChartFocus() {
  if (state.manualAsset) return;
  const best = bestAssertiveAsset();
  if (best && best.symbol && best.symbol !== state.symbol) {
    state.symbol = best.symbol;
    state.forming = null;
    state.seriesStamp = "";
    state.chartFitted = false;
  }
}

function pctText(value) {
  return (value * 100).toFixed(1) + "%";
}

const ROSTER_AGENTS = [
  { id: "TREND", label: "TREND", color: "#fb7185", glow: "rgba(251,113,133,0.6)", light: "#ffe4e6", dark: "#be123c" },
  { id: "RESIST", label: "RESIST", color: "#a78bfa", glow: "rgba(167,139,250,0.6)", light: "#ede9fe", dark: "#5b21b6" },
  { id: "SUPORT", label: "SUPORT", color: "#4ade80", glow: "rgba(74,222,128,0.6)", light: "#dcfce7", dark: "#15803d" },
  { id: "SNIPER", label: "SNIPER", color: "#fbbf24", glow: "rgba(251,191,36,0.6)", light: "#fef3c7", dark: "#b45309" },
  { id: "RADAR", label: "RADAR", color: "#38e8ff", glow: "rgba(56,232,255,0.6)", light: "#e0faff", dark: "#0e7490" },
  { id: "FLUXO", label: "FLUXO", color: "#f472b6", glow: "rgba(244,114,182,0.6)", light: "#fce7f3", dark: "#be185d" },
];

const ASSET_COLORS = {
  "ADAUSDT.OTC": "#60a5fa",
  "BTCUSDT.OTC": "#f59e0b",
  "ETHUSDT.OTC": "#a78bfa",
  "SOLUSDT.OTC": "#20E5B6",
  "XRPUSDT.OTC": "#38e8ff",
  "EURUSD.OTC": "#34d399",
  "GBPUSD.OTC": "#f472b6",
  "EURGBP.OTC": "#c084fc",
  "USDJPY.OTC": "#fb923c",
  "GOOGLUSDT.OTC": "#fb7185",
};

function titanMascotSvg() {
  return '<svg class="mascot-svg" viewBox="0 0 36 36" aria-hidden="true">'
    + '<rect x="2" y="2" width="32" height="32" rx="10" fill="#181d2b" stroke="#2d364d" stroke-width="1.2"/>'
    + '<path d="M9 22 C9 12, 13 9, 18 9 C23 9, 27 12, 27 22 C27 26, 24 27, 18 27 C12 27, 9 26, 9 22 Z" fill="#f1f5f9"/>'
    + '<rect x="14.5" y="15" width="2.4" height="5.2" rx="1.2" fill="#0b0e14"/>'
    + '<rect x="19.8" y="15" width="2.4" height="5.2" rx="1.2" fill="#0b0e14"/>'
    + "</svg>";
}

function orbCharacterHtml(agent, index, active) {
  return '<div class="agent-slot' + (active ? " active" : "") + '" id="roster-agent-' + index + '" data-agent="' + agent.id + '" style="--orb-c:' + agent.color + ";--orb-glow:" + agent.glow + ";--orb-l:" + agent.light + ";--orb-d:" + agent.dark + ";--orb-delay:" + (index * 0.18).toFixed(2) + 's">'
    + '<div class="agent-orb-wrap"><span class="orb-fx" aria-hidden="true"></span><div class="agent-orb"><span class="orb-shine"></span><span class="orb-eye left"></span><span class="orb-eye right"></span></div><span class="agent-pad"></span></div>'
    + '<span class="agent-name">' + agent.label + "</span></div>";
}

function sparklineSvg(symbol, row, operating, closed) {
  const stroke = closed ? "#4b5563" : operating ? "#36f2b3" : (Number(row?.p_up) || 0.5) >= 0.5 ? "#00E5FF" : "#FF3366";
  const p = Number(row?.p_up);
  const bias = Number.isFinite(p) ? (p - 0.5) * 28 : 0;
  const seed = symbol.split("").reduce((acc, ch) => acc + ch.charCodeAt(0), 0);
  const pts = [0, 1, 2, 3, 4, 5].map((i) => {
    const x = 2 + i * 7.2;
    const wave = Math.sin(seed * 0.37 + i * 1.45) * 4.5;
    const trend = (i / 5) * (-bias);
    const y = Math.max(3, Math.min(17, 10 + wave + trend));
    return x.toFixed(1) + "," + y.toFixed(1);
  }).join(" ");
  return '<svg class="tick-spark" viewBox="0 0 40 20" aria-hidden="true"><polyline fill="none" stroke="' + stroke + '" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" points="' + pts + '"/></svg>';
}

function paintTicker() {
  const host = $("desk-ticker");
  if (!host) return;
  const ranked = assetRows();
  const open = new Set((autoBook().open_trades || []).map((trade) => trade.symbol));
  const best = bestAssertiveAsset();
  const html = ASSETS.map((symbol) => {
    const row = ranked.find((item) => item.symbol === symbol);
    const closed = isClosedRow(row) || Boolean(row?.pause?.paused);
    const operating = open.has(symbol) || row?.state === "OPERANDO";
    const dot = operating ? "op" : closed ? "wait" : row ? "scan" : "wait";
    const side = sideProb(row);
    const status = closed ? "FECHADO" : operating ? "OPERANDO" : side != null ? Math.round(side * 100) + "% · OTC" : "OTC";
    const statusCls = closed ? "st-closed" : operating ? "st-op" : side != null && side >= 0.6 ? "st-hot" : "st-scan";
    const letterCode = shortAsset(symbol).slice(0, 1);
    const color = ASSET_COLORS[symbol] || "#00E5FF";
    const star = best && best.symbol === symbol ? '<span class="tick-star" aria-hidden="true">★</span>' : "";
    return '<button type="button" role="listitem" class="tick-card ' + (symbol === state.symbol ? "on" : "") + (operating ? " live" : "") + '" data-symbol="' + symbol + '">'
      + '<span class="tick-icon" style="border-color:' + color + ";color:" + color + '">' + letterCode + '<i class="tick-dot ' + dot + '"></i></span>'
      + '<span class="tick-info"><span class="tick-sym">' + star + shortAsset(symbol) + '</span><small class="tick-sub ' + statusCls + '">' + status + "</small></span>"
      + sparklineSvg(symbol, row, operating, closed)
      + "</button>";
  }).join("");
  if (host.dataset.sig !== html) {
    const left = host.scrollLeft;
    host.innerHTML = html;
    host.dataset.sig = html;
    host.scrollLeft = left;
  }
}

function paintEquityCard() {
  const auto = autoBook();
  const balance = Number(auto.account?.balance);
  const set = (id, text, cls) => {
    const node = $(id);
    if (!node) return;
    node.textContent = text;
    if (cls !== undefined) node.className = cls;
  };
  if (!Number.isFinite(balance)) return;
  const pnl = balance - EQUITY_BASE;
  const roi = (pnl / EQUITY_BASE) * 100;
  const sign = (value) => (value > 0 ? "+" : value < 0 ? "-" : "");
  set("equity-value", deskMoney(balance));
  set("equity-pnl", sign(pnl) + deskMoney(Math.abs(pnl)), pnl > 0 ? "up" : pnl < 0 ? "down" : "neutral");
  set("equity-roi", sign(roi) + Math.abs(roi).toFixed(2) + "%", roi > 0 ? "up" : roi < 0 ? "down" : "neutral");
  const settled = (auto.trades || [])
    .filter((trade) => isSettledTrade(trade) && trade.balance_after != null && trade.closed_at_ms && Number.isFinite(Number(trade.balance_after)))
    .slice()
    .sort((a, b) => (Number(a.closed_at_ms) - Number(b.closed_at_ms)) || (Number(a.id) - Number(b.id)));
  const points = [{ val: EQUITY_BASE, tag: "S", kind: "start" }];
  settled.forEach((trade) => {
    points.push({
      val: Number(trade.balance_after),
      tag: trade.result === "WIN" ? "W" : trade.result === "LOSS" ? "L" : "E",
      kind: trade.result === "WIN" ? "win" : trade.result === "LOSS" ? "loss" : "even",
    });
  });
  if (points[points.length - 1].val !== balance) {
    points.push({ val: balance, tag: "•", kind: pnl >= 0 ? "win" : "loss" });
  }
  const openCount = (auto.open_trades || []).length;
  const scanned = (state.payload?.log || []).length + (state.payload?.scanner?.ranked || []).length;
  set("equity-scanned", String(scanned || ASSETS.length));
  set("equity-foot", "Start " + deskMoney(EQUITY_BASE));
  const pill = $("portfolio-status-pill");
  if (pill) {
    const on = Boolean(auto.enabled);
    const label = !on ? "OFF" : openCount > 0 ? "OPERANDO" : "CHECK";
    pill.textContent = label;
    pill.className = "pf-pill " + (!on ? "off" : openCount > 0 ? "op" : "check");
  }
  set("portfolio-asset-pill", "$" + shortAsset(state.symbol));

  const svg = $("equity-curve");
  if (!svg) return;
  const sig = points.map((p) => p.val.toFixed(2) + p.tag).join("|");
  if (svg.dataset.sig === sig) return;
  svg.dataset.sig = sig;
  const w = 300, h = 112, padL = 34, padR = 14, padT = 18, padB = 14;
  const vals = points.map((p) => p.val);
  const lo = Math.min(EQUITY_BASE, ...vals);
  const hi = Math.max(EQUITY_BASE + 1, ...vals);
  const span = hi - lo || 1;
  const xy = points.map((p, i) => {
    const x = points.length === 1 ? w - padR : padL + (i / (points.length - 1)) * (w - padL - padR);
    const y = h - padB - ((p.val - lo) / span) * (h - padT - padB);
    return { x, y, ...p };
  });
  if (xy.length === 1) xy.unshift({ x: padL, y: xy[0].y, val: EQUITY_BASE, tag: "S", kind: "start" });
  const line = xy.map((p, i) => (i ? "L" : "M") + p.x.toFixed(1) + " " + p.y.toFixed(1)).join(" ");
  const area = line + " L" + xy[xy.length - 1].x.toFixed(1) + " " + (h - padB) + " L" + xy[0].x.toFixed(1) + " " + (h - padB) + " Z";
  const stroke = pnl < 0 ? "#FF3366" : "#36f2b3";
  const gridLevels = [0, 0.5, 1].map((frac) => {
    const y = (h - padB - frac * (h - padT - padB)).toFixed(1);
    const delta = (lo + frac * span) - EQUITY_BASE;
    const lbl = (delta >= 0 ? "+" : "-") + Math.abs(delta).toFixed(span < 4 ? 1 : 0);
    return '<line x1="' + padL + '" y1="' + y + '" x2="' + (w - padR) + '" y2="' + y + '" stroke="#1e2536" stroke-width="1"/>'
      + '<text x="' + (padL - 5) + '" y="' + (Number(y) + 3) + '" text-anchor="end" fill="#64748b" font-size="8.5" font-family="ui-monospace,monospace">' + lbl + "</text>";
  }).join("");

  const step = Math.max(1, Math.ceil((xy.length - 1) / 5));
  let badgeIdx = 0;
  const badges = xy.filter((_, idx) => idx > 0 && (idx === xy.length - 1 || idx % step === 0)).map((p) => {
    const delay = (badgeIdx++ * 0.28).toFixed(2);
    const fill = p.kind === "win" ? "#0d2e26" : p.kind === "loss" ? "#331420" : "#1b2236";
    const ring = p.kind === "win" ? "#36f2b3" : p.kind === "loss" ? "#FF3366" : "#818cf8";
    return '<g class="eq-node" style="animation-delay:' + delay + 's"><circle class="eq-halo" cx="' + p.x.toFixed(1) + '" cy="' + p.y.toFixed(1) + '" r="6.5" fill="none" stroke="' + ring + '" stroke-width="1.2"/><circle cx="' + p.x.toFixed(1) + '" cy="' + p.y.toFixed(1) + '" r="6.5" fill="' + fill + '" stroke="' + ring + '" stroke-width="1.5"/>'
      + '<text x="' + p.x.toFixed(1) + '" y="' + (p.y + 2.8).toFixed(1) + '" text-anchor="middle" fill="' + ring + '" font-size="7.5" font-weight="800" font-family="ui-monospace,monospace">' + p.tag + "</text></g>";
  }).join("");

  const lastPt = xy[xy.length - 1];
  const floatLbl = (pnl >= 0 ? "+" : "-") + deskMoney(Math.abs(pnl));
  const floatX = Math.min(w - 28, Math.max(padL + 22, lastPt.x));
  const floatY = Math.max(11, lastPt.y - 11);

  svg.innerHTML = '<defs><linearGradient id="eq-grad" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="' + stroke + '" stop-opacity="0.34"/><stop offset="100%" stop-color="' + stroke + '" stop-opacity="0.01"/></linearGradient></defs>'
    + gridLevels
    + '<path d="' + area + '" fill="url(#eq-grad)"/>'
    + '<path d="' + line + '" fill="none" stroke="' + stroke + '" stroke-width="2.3" stroke-linejoin="round" stroke-linecap="round" style="filter:drop-shadow(0 0 5px ' + stroke + ')"/>'
    + badges
    + '<circle class="eq-tip-halo" cx="' + lastPt.x.toFixed(1) + '" cy="' + lastPt.y.toFixed(1) + '" r="5" fill="none" stroke="' + stroke + '" stroke-width="1.4"/>'
    + '<circle class="eq-tip" cx="' + lastPt.x.toFixed(1) + '" cy="' + lastPt.y.toFixed(1) + '" r="3.2" fill="' + stroke + '"/>'
    + '<text x="' + floatX.toFixed(1) + '" y="' + floatY.toFixed(1) + '" text-anchor="middle" fill="' + stroke + '" font-size="9" font-weight="800" font-family="ui-monospace,monospace">' + floatLbl + "</text>";
}

function paintSignalGauge(row) {
  const arc = $("signal-arc");
  const scoreNode = $("signal-score");
  if (!arc || !scoreNode) return;
  const conf = Number(row?.confidence);
  let score = null;
  const side = sideProb(row);
  if (side != null) score = Math.round(side * 100);
  else if (row && row.confidence != null && Number.isFinite(conf)) score = Math.round((conf > 1 ? conf / 100 : conf) * 100);
  scoreNode.textContent = score == null ? "—" : String(score);
  arc.setAttribute("stroke-dashoffset", String(score == null ? 100 : 100 - Math.max(0, Math.min(100, score))));
  const verdict = row?.verdict;
  arc.setAttribute("stroke", verdict === "VENDA" ? "#FF3366" : verdict === "COMPRA" ? "#36f2b3" : "#00E5FF");
  const asset = $("signal-asset");
  if (asset) asset.textContent = shortAsset(state.symbol);
}

function paintBestBadge() {
  const badge = $("best-asset-badge");
  if (!badge) return;
  const best = bestAssertiveAsset();
  const ranked = assetRows();
  if (state.manualAsset) {
    const row = ranked.find((item) => item.symbol === state.symbol);
    const metric = assertivenessOf(row);
    setTextStable(badge, "SELECIONADO · " + shortAsset(state.symbol) + (metric ? " · " + pctText(metric.score) : "") + (best ? " · ★ " + shortAsset(best.symbol) + " " + pctText(best.score) : ""));
    badge.classList.add("manual");
    return;
  }
  if (badge.classList.contains("manual")) badge.classList.remove("manual");
  if (best) state.lastBestBadge = "MAIOR ASSERTIVIDADE · " + shortAsset(best.symbol) + " · " + pctText(best.score);
  // keep the last known best asset while a refresh has no ranking yet (never blinks back to "—")
  setTextStable(badge, best ? state.lastBestBadge : (state.lastBestBadge || "MAIOR ASSERTIVIDADE · —"));
}

function paintPositionsAndTrades() {
  const auto = autoBook();
  const openTrades = auto.open_trades || [];
  const posHost = $("desk-positions");
  if (posHost) {
    if (openTrades.length) {
      posHost.innerHTML = openTrades.map((t) => {
        const isBuy = t.direction === "COMPRA";
        const pct = Math.min(100, Math.max(25, Math.round((Number(t.stake) || 1) * 28)));
        return '<div class="ob-row ' + (isBuy ? "buy" : "sell") + '" data-symbol="' + t.symbol + '">'
          + '<i class="ob-bar" style="width:' + pct + '%"></i>'
          + '<span class="ob-px">' + shortAsset(t.symbol) + "</span>"
          + '<span class="ob-sz">' + (isBuy ? "COMPRA" : "VENDA") + "</span>"
          + '<span class="ob-tot">' + deskMoney(t.stake) + "</span></div>";
      }).join("");
    } else {
      const rows = assetRows().filter((r) => !isClosedRow(r)).slice(0, 7);
      posHost.innerHTML = rows.length ? rows.map((r) => {
        const pUp = Number(r.p_up);
        const pDn = Number(r.p_down);
        const isBuy = !Number.isFinite(pDn) || (Number.isFinite(pUp) && pUp >= pDn);
        const prob = Math.max(Number.isFinite(pUp) ? pUp : 0.5, Number.isFinite(pDn) ? pDn : 0.5);
        const pct = Math.min(100, Math.max(18, Math.round(prob * 100)));
        return '<div class="ob-row ' + (isBuy ? "buy" : "sell") + '" data-symbol="' + r.symbol + '">'
          + '<i class="ob-bar" style="width:' + pct + '%"></i>'
          + '<span class="ob-px">' + shortAsset(r.symbol) + "</span>"
          + '<span class="ob-sz">' + (isBuy ? "ALTA" : "BAIXA") + "</span>"
          + '<span class="ob-tot">' + Math.round(prob * 100) + "%</span></div>";
      }).join("") : '<div class="ob-empty">Aguardando sinais</div>';
    }
  }
  const tradesHost = $("desk-trades");
  if (tradesHost) {
    const recent = (auto.trades || []).slice(0, 8);
    tradesHost.innerHTML = recent.length ? recent.map((t) => {
      const cls = t.result === "WIN" ? "up" : t.result === "LOSS" ? "down" : "k";
      const pnlVal = t.result === "CANCELED" ? "CANCELADA" : (t.pnl == null ? (t.direction === "COMPRA" ? "COMPRA" : "VENDA") : (Number(t.pnl) >= 0 ? "+" : "-") + deskMoney(Math.abs(Number(t.pnl))));
      const tm = (t.closed_at_ms || t.opened_at_ms)
        ? new Intl.DateTimeFormat("pt-BR", { timeZone: "America/Sao_Paulo", hour: "2-digit", minute: "2-digit" }).format(new Date(t.closed_at_ms || t.opened_at_ms))
        : "—";
      return '<div class="mt-row" data-symbol="' + (t.symbol || "") + '"><span class="' + cls + '">' + shortAsset(t.symbol || "—") + '</span><span class="' + cls + '">' + pnlVal + '</span><span class="k">' + tm + "</span></div>";
    }).join("") : '<div class="ob-empty">Sem trades liquidados</div>';
  }
}

function paintBottomStrip() {
  const auto = autoBook();
  const tab = state.bottomTab || "positions";
  document.querySelectorAll("#desk-bottom-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.btab === tab));
  const host = $("desk-bottom-metrics");
  if (!host) return;
  const bal = Number(auto.account?.balance);
  const pnl = Number.isFinite(bal) ? bal - EQUITY_BASE : 0;
  const openCount = (auto.open_trades || []).length;
  const maxAllowed = Number(auto.max_assets_allowed) || (auto.portfolio_mode === "SNIPER" ? 1 : (auto.portfolio_mode === "3_ATIVOS" ? 3 : 4));
  const wins = Number(auto.account?.wins) || 0;
  const losses = Number(auto.account?.losses) || 0;
  const total = wins + losses;
  const hit = total ? ((wins / total) * 100).toFixed(1) + "%" : "—";
  let items = [];
  if (tab === "risk") {
    const modeShort = auto.portfolio_mode === "SNIPER" ? "SNIPER (1)" : (auto.portfolio_mode === "3_ATIVOS" ? "3 ativos" : "10 ativos");
    items = [
      ["Modo", modeShort, auto.portfolio_mode === "SNIPER" ? "up" : ""],
      ["Limite", openCount + "/" + maxAllowed, ""],
      ["Martingale", "1.0× BLOQ", "up"],
      ["Stake mín.", "$1.00", ""],
      ["Ordens reais", "0 (PAPER)", "up"],
      ["Risk veto", "ATIVO", "up"],
    ];
  } else if (tab === "history") {
    items = [
      ["Trades", String(total), ""],
      ["Wins", String(wins), "up"],
      ["Losses", String(losses), losses > 0 ? "down" : ""],
      ["Assertiv.", hit, "up"],
      ["Lucro líq.", (pnl >= 0 ? "+" : "-") + deskMoney(Math.abs(pnl)), pnl >= 0 ? "up" : "down"],
      ["Saldo", deskMoney(bal), "up"],
    ];
  } else if (tab === "flow") {
    const log = state.payload?.log || [];
    const ok = log.filter((i) => i.action === "ENTER").length;
    const bloq = log.filter((i) => /E<=0|cooldown|quarentena|stop diário|limite de operações/.test(i.reason || "")).length;
    items = [
      ["Escaneados", String(log.length || ASSETS.length), ""],
      ["Aprovados", String(ok), "up"],
      ["Vetados", String(bloq), bloq > 0 ? "down" : ""],
      ["Feed", state.streamUp ? "LIVE" : "POLL", "up"],
      ["Ativo foco", shortAsset(state.symbol), ""],
      ["Expiração", auto.portfolio_mode === "SNIPER" ? ((auto.sniper_selected_expiry || "5m/15m/30m") + " SNIPER") : "1m OTC", ""],
    ];
  } else {
    items = [
      ["Início", deskMoney(EQUITY_BASE), ""],
      ["Lucro líq.", (pnl >= 0 ? "+" : "-") + deskMoney(Math.abs(pnl)), pnl >= 0 ? "up" : "down"],
      ["Saldo", deskMoney(bal), "up"],
      ["Múltiplo", Number.isFinite(bal) ? (bal / EQUITY_BASE).toFixed(2) + "×" : "1.00×", ""],
      ["Abertas", openCount + "/" + maxAllowed, ""],
      ["Status", auto.enabled ? "OPERANDO" : "DESLIGADO", auto.enabled ? "up" : "down"],
    ];
  }
  host.innerHTML = items.map(([k, v, cls]) => '<div><span>' + k + '</span><b class="' + cls + '">' + v + "</b></div>").join("");
}

function deskHtml() {
  const auto = autoBook();
  const on = Boolean(auto.enabled);
  const roster = ROSTER_AGENTS.map((a, i) => orbCharacterHtml(a, i, i === 3 || i === 4)).join("");
  return '<div id="desk-root" class="v2-terminal">'
    + '<header class="v2-topbar">'
    + '<div class="v2-brand">' + titanMascotSvg() + '<span class="v2-title">TITAN</span><span class="v2-agents-pill"><i class="live-dot"></i>6 agentes · auto</span></div>'
    + '<div class="v2-top-actions"><span class="v2-clock" id="desk-clock">' + deskClock() + '</span>'
    + '<button type="button" class="btn mode-toggle ' + (on ? "op-on" : "op-off") + '" id="auto-toggle" aria-pressed="' + (on ? "true" : "false") + '">' + (on ? "OPERAR · ON" : "DESLIGAR · OFF") + "</button>"
    + '<button type="button" class="btn solid mode-toggle hidden" id="go-sim">Simular</button></div></header>'
    + '<div class="v2-alert-bar ' + (on ? "state-on" : "state-off") + '" id="desk-alert-banner">'
    + '<div class="v2-alert-left"><div class="v2-alert-head"><b id="alert-headline">' + (on ? "TITAN · Operando ao vivo" : "TITAN · Modo standby") + '</b> <span id="alert-accent" class="up">$20.00</span></div>'
    + '<div class="v2-alert-sub" id="desk-portfolio-note">Modo: 10 ativos (4/10 pela banca) · em uso 0</div></div>'
    + '<div class="portfolio-modes desk-portfolio" id="desk-portfolio-modes" role="group" aria-label="Modo de carteira">'
    + '<button type="button" data-portfolio="SNIPER" data-mode="SNIPER" class="mode-sniper ' + (auto.portfolio_mode === "SNIPER" ? "on" : "") + '"><svg class="sniper-ico" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><circle cx="8" cy="8" r="5" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="8" cy="8" r="1.4" fill="currentColor"/><path d="M8 1v2.6M8 12.4V15M1 8h2.6M12.4 8H15" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>SNIPER</button>'
    + '<button type="button" data-portfolio="3_ATIVOS" data-mode="3_ATIVOS" class="' + (auto.portfolio_mode === "3_ATIVOS" ? "on" : "") + '">3 ativos</button>'
    + '<button type="button" data-portfolio="10_ATIVOS" data-mode="10_ATIVOS" class="' + (auto.portfolio_mode !== "3_ATIVOS" && auto.portfolio_mode !== "SNIPER" ? "on" : "") + '">10 ativos</button></div></div>'
    + '<div class="asset-ticker" id="desk-ticker" role="list" aria-label="Ativos OTC monitorados"></div>'
    + '<section class="v2-card v2-chart-card">'
    + '<div class="v2-chart-head"><div class="v2-chart-id"><span class="v2-sym-badge" id="chart-sym-badge">B</span><b id="chart-name">' + state.symbol + '</b><span class="v2-chart-px" id="chart-price">—</span><span class="v2-tf-tag">1m</span><span class="pill late" id="chart-live">titan scanning</span></div>'
    + '<div class="v2-chart-right"><span class="v2-ohlc" id="chart-ohlc">O — H — C —</span><span class="v2-hold-pill" id="chart-hold">AGUARDANDO</span></div></div>'
    + '<div class="v2-chart-subbar"><div class="best-badge" id="best-asset-badge">MAIOR ASSERTIVIDADE · —</div><span class="v2-consensus-tag">CONSENSO <b id="st-consensus">—</b></span></div>'
    + '<div class="chart-wrap v2-chart-stage"><div id="live-chart"></div><div class="chart-pos-pills" id="chart-pos-pills"></div>'
    + '<div class="chart-orb-overlay" id="chart-orb-overlay" aria-hidden="true">'
    + '<div class="chart-edge-aura" id="chart-edge-aura"></div>'
    + '<div class="chart-tether-v" id="chart-tether-v"></div>'
    + '<div class="chart-live-tip" id="chart-live-tip"><i class="tip-ring"></i><i class="tip-ring delay"></i><b class="tip-core"></b></div>'
    + '<div class="floating-orb track-price" id="chart-orb" data-kind="scan" style="--orb-c:#38e8ff;--orb-glow:rgba(56,232,255,0.65);--orb-l:#e0faff;--orb-d:#0e7490">'
    + '<div class="orb-bob"><span class="orb-ripple r1"></span><span class="orb-ripple r2"></span><span class="orb-reticle"></span>'
    + '<div class="agent-orb big"><span class="orb-shine"></span><span class="orb-eye left"></span><span class="orb-eye right"></span></div></div>'
    + '<button type="button" id="st-pill" class="orb-verdict-pill aguardar">SCAN</button></div></div>'
    + '<div class="chart-empty" id="chart-empty">Sem candles reais neste recorte.</div></div></section>'
    + '<section class="v2-card v2-contract-card" id="desk-contract-card" aria-label="Contrato operacional de mercado">'
    + '<div class="v2-contract-head"><b id="desk-market-info">' + formatMarketLabel(state.symbol, "UNKNOWN") + '</b><span class="v2-decision-badge wait" id="desk-decision-badge">AGUARDAR</span></div>'
    + '<div class="v2-contract-grid">'
    + '<div><span class="k">Estado operacional</span><b id="desk-op-state">REAL_ORDERS=0 · DISABLED</b></div>'
    + '<div><span class="k">Validação do domínio</span><b id="desk-domain-validation">DATA_BLOCKED</b></div>'
    + '<div><span class="k">Custos</span><b id="desk-cost-status">DATA_BLOCKED</b></div>'
    + '<div><span class="k">Probabilidades</span><b id="desk-probs">P(alta) — · P(baixa) —</b></div>'
    + '<div><span class="k">Timeframe</span><b id="desk-timeframe">' + state.interval + '</b></div>'
    + '<div><span class="k">Horizonte</span><b id="desk-horizon">' + state.horizon + '</b></div>'
    + '<div><span class="k">Fonte dos dados</span><b id="desk-data-source">UNKNOWN</b></div>'
    + '<div><span class="k">trace_id</span><b id="desk-trace-id">AUSENTE</b></div>'
    + '</div>'
    + '<p class="v2-abstention-reason" id="desk-abstention-reason">AGUARDAR — aguardando contrato operacional do backend.</p>'
    + '</section>'
    + visualLayerSectionHtml()
    + evidenceCenterSectionHtml()
    + execSafetySectionHtml()
    + '<section class="v2-card equity-card" id="equity-card">'
    + '<div class="pf-top"><div class="pf-top-l"><b>Portfolio</b> <span class="k" id="desk-session">—</span></div>'
    + '<div class="pf-top-c"><span class="pf-pill check" id="portfolio-status-pill">CHECK</span><span class="pf-track"><i></i><i class="on"></i><i></i><i class="on"></i><i></i></span><span class="pf-asset" id="portfolio-asset-pill">$BTC</span></div>'
    + '<div class="k pf-start" id="equity-foot">Start $20.00</div></div>'
    + '<div class="pf-body"><div class="equity-main"><div class="k">DÓLAR</div><div class="equity-value" id="equity-value">$20.00</div>'
    + '<div class="pf-net"><span>Net P&amp;L</span> <b id="equity-pnl">+$0.00</b></div>'
    + '<div class="pf-grid"><div><span class="k">ROI</span><b id="equity-roi">+0.00%</b></div><div><span class="k">Stack</span><b>1.00×</b></div><div><span class="k">Escaneados</span><b id="equity-scanned">10</b></div><div><span class="k">Risco máx</span><b>20%</b></div></div>'
    + '<div class="signal-gauge" id="signal-gauge"><svg viewBox="0 0 120 70" aria-hidden="true"><path d="M12 62 A48 48 0 0 1 108 62" fill="none" stroke="#1f2636" stroke-width="9" stroke-linecap="round"/><path id="signal-arc" d="M12 62 A48 48 0 0 1 108 62" fill="none" stroke="#00E5FF" stroke-width="9" stroke-linecap="round" pathLength="100" stroke-dasharray="100" stroke-dashoffset="100"/></svg><div><div class="k">SIGNAL 0–100</div><b id="signal-score">—</b> <span class="k" id="signal-asset">—</span></div></div></div>'
    + '<div class="pf-curve-wrap"><svg class="equity-curve" id="equity-curve" viewBox="0 0 300 112" preserveAspectRatio="none" role="img" aria-label="Curva do saldo paper"></svg></div></div></section>'
    + '<section class="v2-card v2-roster-card"><div class="v2-roster-head"><span class="k">TITAN WHEEL · 6 AGENTES</span><span class="v2-roster-feed" id="agent-feed">RISK / 20% cap · 1m OTC</span></div>'
    + '<div class="agent-roster" id="agent-roster" role="list" aria-label="6 agentes TITAN">' + roster + "</div></section>"
    + '<section class="v2-tri-grid">'
    + '<div class="v2-card v2-panel"><div class="v2-panel-head"><b>Posições</b><span class="k">Depth · OTC</span></div><div class="ob-cols"><span>Ativo</span><span>Lado</span><span>Valor</span></div><div id="desk-positions" class="ob-body"></div></div>'
    + '<div class="v2-card v2-panel"><div class="v2-panel-head"><b>Histórico</b><span class="k" id="trades-count">Paper</span></div><div class="ob-cols"><span>Ativo</span><span>PnL</span><span>Hora</span></div><div id="desk-trades" class="ob-body"></div></div>'
    + '<div class="v2-card v2-panel log-card"><div class="v2-panel-head"><b>TITAN / log</b><span class="v2-log-badge"><i class="live-dot"></i><span id="log-count">0</span> · 6 agentes</span></div><div id="desk-log"><div class="log-empty k">Sem linhas no diário.</div></div></div></section>'
    + '<section class="v2-card v2-bottom-bar"><div class="v2-btabs-head"><div class="v2-btabs" id="desk-bottom-tabs">'
    + '<button type="button" data-btab="positions" class="on">Posições</button><button type="button" data-btab="risk">Limites de risco</button><button type="button" data-btab="history">Histórico</button><button type="button" data-btab="flow">Fluxo</button></div>'
    + '<span class="v2-veto-tag">RISK · <b>Veto ativo</b></span></div><div class="v2-bmetrics" id="desk-bottom-metrics"></div></section></div>';
}

function patchDesk() {
  const auto = autoBook();
  const balance = auto.account ? Number(auto.account.balance) : null;
  const wins = Number(auto.account?.wins) || 0;
  const losses = Number(auto.account?.losses) || 0;
  const set = (id, text) => setTextStable($(id), text);

  set("desk-clock", deskClock());
  const started = state.payload?.session?.started_at_ms;
  set("desk-session", started ? new Intl.DateTimeFormat("pt-BR", { timeZone: "America/Sao_Paulo", hour: "2-digit", minute: "2-digit" }).format(new Date(started)) + " – ao vivo" : "sessão ao vivo");

  const ranked = state.payload?.scanner?.ranked || [];
  const row = ranked.find((item) => item.symbol === state.symbol) || assetRows().find((item) => item.symbol === state.symbol);
  const log = state.payload?.log || [];
  const openTrades = auto.open_trades || [];
  const open = openTrades.find((trade) => trade.symbol === state.symbol);
  const on = Boolean(auto.enabled);

  const banner = $("desk-alert-banner");
  const contractRow = rowFor(state.symbol);
  const contractGuard = resolveBackendDecision(contractRow);
  const verdict = contractGuard.decision;
  const contractDomain = contractRow.market_domain || contractGuard.market_domain || "UNKNOWN";
  const contractType = contractRow.contract_type || contractGuard.contract_type || "UNKNOWN_CONTRACT";
  const contractVal = contractRow.market_validation_status || contractGuard.market_validation_status || "DATA_BLOCKED";
  const contractCost = contractRow.cost_status || contractGuard.cost_status || "DATA_BLOCKED";
  set("desk-market-info", formatMarketLabel(state.symbol, contractDomain, contractType));
  const decBadge = $("desk-decision-badge");
  if (decBadge) {
    setTextStable(decBadge, contractGuard.decision);
    setClassStable(decBadge, "v2-decision-badge " + (contractGuard.decision === "AGUARDAR" ? "wait" : "active"));
  }
  set("desk-op-state", state.apiError ? "API_UNAVAILABLE · REAL_ORDERS=0" : "LIVE_EXECUTION=DISABLED · REAL_ORDERS=0");
  set("desk-domain-validation", contractVal);
  set("desk-cost-status", contractCost);
  const isLiveProb = contractRow.live_probability === true && Number.isFinite(Number(contractRow.p_up));
  const pUpDisp = isLiveProb ? (Number(contractRow.p_up) * 100).toFixed(1) + "%" : "—";
  const pDownDisp = isLiveProb ? ((contractRow.p_down != null && Number.isFinite(Number(contractRow.p_down)) ? Number(contractRow.p_down) : 1 - Number(contractRow.p_up)) * 100).toFixed(1) + "%" : "—";
  set("desk-probs", "P(alta) " + pUpDisp + " · P(baixa) " + pDownDisp);
  set("desk-timeframe", String(contractRow.timeframe || state.interval || "1m"));
  set("desk-horizon", String(contractRow.horizon ?? state.horizon ?? 1));
  set("desk-data-source", String(contractRow.data_source || "UNKNOWN"));
  set("desk-trace-id", String(contractRow.trace_id || "AUSENTE"));
  set("desk-abstention-reason", contractGuard.reason || contractRow.decision_reason || "AGUARDAR — sem autorização operacional.");
  syncVisualLayerForDesk(contractRow);
  const hasVeto = log[0] && /E<=0|cooldown|quarentena|stop diário|limite|bloqueado/.test(log[0].reason || "");
  if (banner) {
    banner.className = "v2-alert-bar " + (!on ? "state-off" : hasVeto ? "state-veto" : openTrades.length ? "state-on" : "state-scan");
  }
  set("alert-headline", !on ? "TITAN · Desligado (standby)" : openTrades.length ? ("TITAN · " + openTrades.length + " posição(ões) ativa(s)") : "TITAN · Escaneando 10 pares OTC");
  const accent = $("alert-accent");
  if (accent) {
    accent.textContent = balance != null ? deskMoney(balance) : "$20.00";
    accent.className = balance != null && balance < EQUITY_BASE ? "down" : "up";
  }

  const last = state.forming && state.forming.symbol === state.symbol ? state.forming.close : (state.candles[state.candles.length - 1]?.close ?? null);
  const lastBar = state.forming && state.forming.symbol === state.symbol ? state.forming : state.candles[state.candles.length - 1];
  set("chart-name", state.symbol);
  const symBadge = $("chart-sym-badge");
  if (symBadge) {
    const col = ASSET_COLORS[state.symbol] || "#00E5FF";
    symBadge.textContent = shortAsset(state.symbol).slice(0, 1);
    symBadge.style.borderColor = col;
    symBadge.style.color = col;
  }
  const pxNode = $("chart-price");
  if (pxNode) {
    pxNode.textContent = last == null ? "—" : formatPrice(state.symbol, last);
    pxNode.className = "v2-chart-px " + (lastBar && lastBar.close >= lastBar.open ? "up" : "down");
  }
  if (lastBar) {
    set("chart-ohlc", "O " + formatPrice(state.symbol, lastBar.open) + "  H " + formatPrice(state.symbol, lastBar.high) + "  C " + formatPrice(state.symbol, lastBar.close));
  }
  set("chart-hold", open ? (open.direction === "COMPRA" ? "COMPRA ATIVA" : "VENDA ATIVA") : "AGUARDANDO");
  set("st-consensus", row && row.consensus != null ? Number(row.consensus).toFixed(2) : "—");

  const pill = $("st-pill");
  const orb = $("chart-orb");
  const tether = $("chart-tether-line");
  const orbColor = verdict === "COMPRA" ? "#36f2b3" : verdict === "VENDA" ? "#fb7185" : hasVeto ? "#a78bfa" : "#38e8ff";
  const orbDark = verdict === "COMPRA" ? "#15803d" : verdict === "VENDA" ? "#be123c" : hasVeto ? "#5b21b6" : "#0e7490";
  if (pill) {
    pill.textContent = verdict === "AGUARDAR" ? (hasVeto ? "VETO" : "SCAN") : verdict;
    pill.className = "orb-verdict-pill " + (verdict === "COMPRA" ? "compra" : verdict === "VENDA" ? "venda" : hasVeto ? "veto" : "aguardar");
  }
  if (orb) {
    orb.style.setProperty("--orb-c", orbColor);
    orb.style.setProperty("--orb-d", orbDark);
    orb.style.setProperty("--orb-glow", orbColor + "99");
  }
  const kind = verdict === "COMPRA" ? "compra" : verdict === "VENDA" ? "venda" : hasVeto ? "veto" : "scan";
  if (orb && orb.dataset.kind !== kind) {
    orb.dataset.kind = kind;
    orb.style.setProperty("--orb-l", kind === "compra" ? "#dcfce7" : kind === "venda" ? "#ffe4e6" : kind === "veto" ? "#ede9fe" : "#e0faff");
  }
  scheduleChartOrbTrack();
  if (tether) tether.setAttribute("stroke", orbColor);

  const posPills = $("chart-pos-pills");
  if (posPills) {
    if (open) {
      const nowPx = last;
      const pct = nowPx ? (((nowPx - open.entry_close) / open.entry_close) * (open.direction === "VENDA" ? -100 : 100)) : 0;
      posPills.innerHTML = '<span class="c-pill ' + (open.direction === "COMPRA" ? "up" : "down") + '">' + open.direction + " · " + shortAsset(open.symbol) + "</span>"
        + '<span class="c-pill cyan">ENTRY ' + formatPrice(open.symbol, open.entry_close) + "</span>"
        + '<span class="c-pill ' + (pct >= 0 ? "up" : "down") + '">STAKE ' + deskMoney(open.stake) + " · " + (pct >= 0 ? "+" : "") + pct.toFixed(2) + "%</span>";
    } else {
      posPills.innerHTML = "";
    }
  }

  const votes = row?.votes || [];
  const activeCount = votes.filter((item) => item.vote && item.vote === (verdict === "AGUARDAR" ? row?.consensus_side : verdict)).length;
  ROSTER_AGENTS.forEach((agent, i) => {
    const el = $("roster-agent-" + i);
    if (!el) return;
    const v = votes[i];
    const isActive = Boolean(
      (v && v.vote && (verdict === "AGUARDAR" ? v.vote === row?.consensus_side : v.vote === verdict))
      || (on && (i === 1 || i === 5))
      || (open && (i === 4 || i === 8))
      || (hasVeto && i === 6)
    );
    el.classList.toggle("active", isActive);
  });
  const latestLog = log[0];
  set("agent-feed", latestLog ? ((latestLog.result || latestLog.direction || "RISK") + " / " + shortAsset(latestLog.symbol || state.symbol) + " · " + String(latestLog.reason || "1m OTC").slice(0, 34)) : ("RISK / 20% cap · " + (activeCount || 10) + " agentes ativos"));

  paintOperarState();
  paintTicker();
  paintEquityCard();
  paintSignalGauge(row);
  paintBestBadge();
  paintPositionsAndTrades();
  paintBottomStrip();

  const sim = $("go-sim");
  if (sim) sim.classList.toggle("hidden", state.view !== "simular");
  set("trades-count", wins + "W / " + losses + "L");

  const host = $("desk-log");
  if (host) {
    host.innerHTML = log.length ? log.slice(0, 18).map((item, index) => {
      const reason = item.reason || "—";
      let kind = "aguardar";
      let label = "SCAN";
      let agentTag = "SCOUT";
      let agentColor = "#38e8ff";
      if (item.result === "WIN") { kind = "win"; label = "WIN"; agentTag = "JOURNAL"; agentColor = "#36f2b3"; }
      else if (item.result === "LOSS") { kind = "loss"; label = "LOSS"; agentTag = "JOURNAL"; agentColor = "#FF3366"; }
      else if (item.direction === "COMPRA") { kind = "compra"; label = "COMPRA"; agentTag = "SNIPER"; agentColor = "#00E5FF"; }
      else if (item.direction === "VENDA") { kind = "venda"; label = "VENDA"; agentTag = "SNIPER"; agentColor = "#fb7185"; }
      else if (/^PAUSA:/.test(reason)) { kind = "bloq"; label = "PAUSA"; agentTag = "RISK"; agentColor = "#a78bfa"; }
      else if (/^RETORNO:/.test(reason)) { kind = "win"; label = "RETORNO"; agentTag = "CHIEF"; agentColor = "#4ade80"; }
      else if (/bloqueado|quarentena|E<=0|stop diário|limite/.test(reason)) { kind = "bloq"; label = "VETO"; agentTag = "RISK"; agentColor = "#c084fc"; }
      const when = item.decided_at_ms ? new Intl.DateTimeFormat("pt-BR", { timeZone: "America/Sao_Paulo", hour: "2-digit", minute: "2-digit" }).format(new Date(item.decided_at_ms)) : "—";
      return '<div class="log-row ' + (index === 0 ? "on" : "") + '" data-symbol="' + (item.symbol || "") + '"><span class="log-tm">' + when + '</span><span class="log-ag" style="color:' + agentColor + '">' + agentTag + '</span><span class="badge-mini ' + kind + '">' + label + '</span><span class="log-msg"><b>' + shortAsset(item.symbol || "—") + "</b> " + reason + "</span></div>";
    }).join("") : "<div class='log-empty k'>Sem linhas no diário.<br>Sinais recusados aparecem aqui.</div>";
    set("log-count", String(log.length));
  }
}

function paintWheelArc() {}

function openTrace(trace, title) {
  $("sheet-title").textContent = "Decisão · " + title;
  if (!trace) {
    $("sheet-body").innerHTML = "<p class='k'>Sem traço salvo para esta linha.</p>";
    $("sheet").classList.remove("hidden");
    return;
  }
  const votes = (trace.votes || []).map((item) => '<div class="flag"><span>' + item.name + "</span><b>" + (item.vote || "—") + " " + (item.strength == null ? "" : Number(item.strength).toFixed(2)) + "</b></div>").join("");
  const stages = (trace.stages || []).map((item) => '<div class="flag"><span>' + item.id + ". " + item.name + "</span><b>" + (item.pass ? "passa" : "veta") + '</b></div><p class="k">' + (item.detail || "") + "</p>").join("");
  $("sheet-body").innerHTML = "<p><b>" + (trace.final || "AGUARDAR") + "</b> · " + (trace.reason || "—") + '</p><p class="k">rede p=' + (trace.nn_p == null ? "—" : Number(trace.nn_p).toFixed(2)) + " · consenso " + (trace.consensus == null ? "—" : Number(trace.consensus).toFixed(2)) + "</p>" + stages + votes;
  $("sheet").classList.remove("hidden");
}

function bindDesk() {
  if (!state.clockOn) {
    state.clockOn = true;
    setInterval(() => { const node = $("desk-clock"); if (node) node.textContent = deskClock(); }, 1000);
  }
  const root = $("desk");
  if (!root || root.dataset.bound) return;
  root.dataset.bound = "1";
  root.addEventListener("click", async (event) => {
    if (event.target.closest("#st-pill")) {
      const row = (state.payload?.scanner?.ranked || []).find((item) => item.symbol === state.symbol);
      openTrace(row?.trace, state.symbol);
      return;
    }
    const btab = event.target.closest("[data-btab]")?.dataset.btab;
    if (btab) { state.bottomTab = btab; paintBottomStrip(); return; }
    const logRow = event.target.closest(".log-row");
    if (logRow) {
      const traces = state.payload?.traces || [];
      const found = traces.find((item) => item.symbol === logRow.dataset.symbol);
      openTrace(found?.trace, logRow.dataset.symbol);
      return;
    }
    const portfolio = event.target.closest("[data-portfolio]")?.dataset.portfolio;
    if (portfolio) { await setPortfolioMode(portfolio); return; }
    const symbol = event.target.closest("[data-symbol]")?.dataset.symbol;
    if (symbol) { state.manualAsset = true; await chooseSymbol(symbol); paintBestBadge(); return; }
    if (event.target.closest("#auto-toggle")) { await setAuto(!autoBook().enabled); return; }
    const visualTf = event.target.closest("[data-visual-tf]")?.dataset.visualTf;
    if (visualTf) { setVisualLayerTimeframe(visualTf); return; }
    const overlayKey = event.target.closest("[data-overlay]")?.dataset.overlay;
    if (overlayKey) { toggleVisualOverlay(overlayKey); return; }
    if (event.target.closest("#ec-refresh-btn")) { await fetchEvidenceCenter({ manual: true }); return; }
    if (event.target.closest("#exec-safety-refresh-btn")) { await fetchExecSafetyStatus({ manual: true }); return; }
    const ecTab = event.target.closest("[data-ec-tab]")?.dataset.ecTab;
    if (ecTab) { setEvidenceCenterTab(ecTab); return; }
    if (event.target.id === "go-sim") { await startSim(); }
  });
}

function paintOperarState() {
  const auto = autoBook();
  const on = auto.enabled === true;
  const toggle = document.querySelector("#desk #auto-toggle");
  if (toggle) {
    setTextStable(toggle, on ? "OPERAR · ON" : "DESLIGAR · OFF");
    toggle.classList.toggle("op-on", on);
    toggle.classList.toggle("op-off", !on);
    toggle.classList.toggle("hidden", state.view !== "operar");
    toggle.setAttribute("aria-pressed", on ? "true" : "false");
  }
  const activeMode = auto.portfolio_mode === "SNIPER" ? "SNIPER" : (auto.portfolio_mode === "3_ATIVOS" ? "3_ATIVOS" : "10_ATIVOS");
  document.querySelectorAll("#desk-portfolio-modes").forEach((group) => {
    group.classList.toggle("hidden", state.view !== "operar");
    group.querySelectorAll("button").forEach((button) => button.classList.toggle("on", button.dataset.portfolio === activeMode));
  });
  const note = $("desk-portfolio-note");
  if (note) {
    const maxAllowed = auto.max_assets_allowed ?? (activeMode === "SNIPER" ? 1 : (activeMode === "3_ATIVOS" ? 3 : 4));
    const inUse = auto.active_assets_count ?? (auto.open_trades || []).length;
    const sniperExp = auto.sniper_selected_expiry ? `prazo ${auto.sniper_selected_expiry}` : "5m/15m/30m";
    setTextStable(note, activeMode === "SNIPER"
      ? `SNIPER · 1 ativo · ${sniperExp} · em uso ${inUse}/1`
      : (activeMode === "3_ATIVOS"
        ? `Modo: 3 ativos (fixo) · em uso ${inUse}/${maxAllowed}`
        : `Modo: 10 ativos (${maxAllowed}/10 pela banca) · em uso ${inUse}`));
    note.classList.toggle("hidden", state.view !== "operar");
  }
  const dockOperar = document.querySelector('#dock button[data-go="operar"]');
  if (dockOperar) {
    dockOperar.classList.toggle("op-on", on);
    dockOperar.classList.toggle("op-off", !on);
    setTextStable(dockOperar, on ? "OPERAR · ON" : "OPERAR · OFF");
    dockOperar.setAttribute("aria-label", on ? "OPERAR ligado" : "OPERAR desligado");
  }
}


// ==== GB-59 choreography: roster orbs jump onto the chart, draw their glowing mark, and bounce back ====
const CHOREO_ROLES = {
  TREND: { act: "trend", label: "TENDÊNCIA", color: "#fb7185" },
  RESIST: { act: "resist", label: "RESISTÊNCIA", color: "#c4b5fd" },
  SUPORT: { act: "support", label: "SUPORTE", color: "#4ade80" },
  SNIPER: { act: "sniper", label: "MIRA", color: "#fbbf24" },
  RADAR: { act: "scout", label: "RADAR", color: "#38e8ff" },
  FLUXO: { act: "flow", label: "FLUXO", color: "#f472b6" },
};
const CHOREO_ORDER = ["TREND", "RESIST", "SUPORT", "SNIPER", "RADAR", "FLUXO"];
const choreo = { started: false, idx: 0, timers: [], fly: null, layer: null, busy: false, symbol: null };

function choreoReduced() {
  return typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function choreoLater(fn, ms) {
  const id = setTimeout(fn, ms);
  choreo.timers.push(id);
  return id;
}

function choreoEnsureDom() {
  const stage = document.querySelector(".v2-chart-stage");
  if (stage && !stage.querySelector(".choreo-marks")) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "choreo-marks");
    svg.setAttribute("aria-hidden", "true");
    stage.appendChild(svg);
  }
  if (!choreo.layer) {
    const layer = document.createElement("div");
    layer.className = "choreo-layer";
    layer.setAttribute("aria-hidden", "true");
    layer.innerHTML = '<i class="choreo-trail t1"></i><i class="choreo-trail t2"></i><i class="choreo-trail t3"></i>'
      + '<div class="choreo-fly"><div class="agent-orb"><span class="orb-shine"></span><span class="orb-eye left"></span><span class="orb-eye right"></span></div></div>';
    document.body.appendChild(layer);
    choreo.layer = layer;
    choreo.fly = layer.querySelector(".choreo-fly");
    choreo.trails = Array.from(layer.querySelectorAll(".choreo-trail"));
  }
  return stage;
}

function choreoChartGeom() {
  const stage = document.querySelector(".v2-chart-stage");
  if (!stage || !liveChart || !liveSeries) return null;
  const rect = stage.getBoundingClientRect();
  if (rect.width < 80 || rect.height < 60) return null;
  let bars = (state.candles && state.candles.length ? state.candles : displayBars()) || [];
  bars = bars.filter((b) => b && Number.isFinite(b.high) && Number.isFinite(b.low) && Number.isFinite(b.close));
  if (state.forming && state.forming.symbol === state.symbol && bars.length && state.forming.open_time_ms > bars[bars.length - 1].open_time_ms) {
    bars = bars.concat([state.forming]);
  }
  if (bars.length < 6) return null;
  const pts = [];
  bars.slice(-60).forEach((b) => {
    let x = null;
    try { x = liveChart.timeScale().timeToCoordinate(axisTime(b.open_time_ms)); } catch (err) { x = null; }
    if (x == null || !Number.isFinite(x)) return;
    const yh = liveSeries.priceToCoordinate(b.high);
    const yl = liveSeries.priceToCoordinate(b.low);
    const yc = liveSeries.priceToCoordinate(b.close);
    const yo = liveSeries.priceToCoordinate(b.open);
    if ([yh, yl, yc, yo].some((v) => v == null || !Number.isFinite(v))) return;
    pts.push({ x, yh, yl, yc, yo, b });
  });
  let paneW = rect.width - 56;
  try { const w = liveChart.timeScale().width(); if (Number.isFinite(w) && w > 40) paneW = w; } catch (err) { /* older build */ }
  const visible = pts.filter((p) => p.x >= 4 && p.x <= paneW - 2);
  const use = (visible.length >= 6 ? visible : pts).slice(-30);
  if (use.length < 6) return null;
  const top = Math.min(...use.map((p) => p.yh));
  const bot = Math.max(...use.map((p) => p.yl));
  return { stage, rect, pts: use, paneW, top, bot, first: use[0], last: use[use.length - 1] };
}

function choreoSlot(id) {
  const slot = document.querySelector('.agent-slot[data-agent="' + id + '"]');
  if (!slot) return null;
  const orb = slot.querySelector(".agent-orb") || slot;
  const r = orb.getBoundingClientRect();
  return { slot, x: r.left + r.width / 2, y: r.top + r.height / 2, size: r.width };
}

function svgEl(name, attrs) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", name);
  Object.keys(attrs || {}).forEach((k) => el.setAttribute(k, attrs[k]));
  return el;
}

function choreoPill(g, x, y, text, color, paneW) {
  const w = text.length * 6.2 + 14;
  const px = Math.max(4, Math.min(paneW - w - 4, x - w / 2));
  const py = Math.max(4, y);
  const pill = svgEl("g", { class: "ch-pill" });
  pill.appendChild(svgEl("rect", { x: px, y: py, width: w, height: 16, rx: 8, fill: "rgba(11,14,20,0.86)", stroke: color, "stroke-width": 1.2 }));
  const t = svgEl("text", { x: px + w / 2, y: py + 11.2, "text-anchor": "middle", fill: color, "font-size": 8.5, "font-weight": 800, "font-family": "ui-monospace, Menlo, monospace", "letter-spacing": 0.6 });
  t.textContent = text;
  pill.appendChild(t);
  g.appendChild(pill);
}

function choreoDraw(role, g, G, color) {
  const act = role.act;
  g.pts = G.pts; g.last = G.last; g.top = G.top; g.bot = G.bot; g.paneW = G.paneW;
  const pts = g.pts;
  const last = g.last;
  const x0 = pts[0].x;
  const x1 = last.x;
  const midY = (g.top + g.bot) / 2;
  g.tip = { x: last.x, y: last.yc };
  const glow = 'drop-shadow(0 0 4px ' + color + ') drop-shadow(0 0 9px ' + color + ')';

  if (act === "trend") {
    // swing points: lows if rising, highs if falling, across real visible candles
    const rising = last.b.close >= pts[0].b.close;
    let a = pts[0], b = last;
    if (rising) {
      const half = Math.floor(pts.length / 2);
      a = pts.slice(0, half).reduce((m, p) => (p.yl > m.yl ? p : m), pts[0]);
      b = pts.slice(half).reduce((m, p) => (p.yl > m.yl ? p : m), pts[half]);
    } else {
      const half = Math.floor(pts.length / 2);
      a = pts.slice(0, half).reduce((m, p) => (p.yh < m.yh ? p : m), pts[0]);
      b = pts.slice(half).reduce((m, p) => (p.yh < m.yh ? p : m), pts[half]);
    }
    const ay = rising ? a.yl : a.yh;
    let by = rising ? b.yl : b.yh;
    const slope = (by - ay) / Math.max(1, b.x - a.x);
    const ex = Math.min(g.paneW - 4, b.x + 26);
    const ey = by + slope * (ex - b.x);
    const line = svgEl("line", { x1: a.x, y1: ay, x2: ex, y2: ey, stroke: color, "stroke-width": 2.4, "stroke-linecap": "round", class: "ch-draw", style: "filter:" + glow });
    g.el.appendChild(line);
    const len = Math.hypot(ex - a.x, ey - ay);
    line.style.strokeDasharray = len;
    line.style.strokeDashoffset = len;
    [[a.x, ay], [b.x, by]].forEach(([cx, cy]) => g.el.appendChild(svgEl("circle", { cx, cy, r: 3.2, fill: "#fff", stroke: color, "stroke-width": 1.6, class: "ch-pop" })));
    for (let i = 0; i < 5; i++) {
      const k = 0.2 + i * 0.16;
      g.el.appendChild(svgEl("circle", { cx: a.x + (ex - a.x) * k, cy: ay + (ey - ay) * k, r: 1.8, fill: "#fff", class: "ch-spark", style: "animation-delay:" + (i * 0.18).toFixed(2) + "s" }));
    }
    choreoPill(g.el, (a.x + ex) / 2, Math.min(ay, ey) - 24, role.label, color, g.paneW);
    g.path = (k) => ({ x: a.x + (ex - a.x) * k, y: ay + (ey - ay) * k - 14 });
    g.tip = { x: ex, y: ey - 14 };
    return;
  }
  if (act === "resist" || act === "support") {
    const resist = act === "resist";
    const y = resist ? g.top : g.bot;
    const sx = Math.max(4, x0 - 6);
    const ex = Math.min(g.paneW - 4, x1 + 22);
    const band = svgEl("rect", { x: sx, y: resist ? y - 12 : y, width: ex - sx, height: 12, fill: color, opacity: 0.0, class: "ch-band" });
    g.el.appendChild(band);
    const line = svgEl("line", { x1: sx, y1: y, x2: ex, y2: y, stroke: color, "stroke-width": 2.2, "stroke-dasharray": "7 4", class: "ch-draw", style: "filter:" + glow });
    g.el.appendChild(line);
    line.style.strokeDasharray = (ex - sx) + " 0";
    line.dataset.len = String(ex - sx);
    line.style.strokeDashoffset = String(ex - sx);
    const touch = pts.filter((p) => Math.abs((resist ? p.yh : p.yl) - y) < 3).slice(0, 4);
    touch.forEach((p) => g.el.appendChild(svgEl("circle", { cx: p.x, cy: y, r: 3, fill: color, class: "ch-pop" })));
    choreoPill(g.el, sx + 50, resist ? y + 5 : y - 21, role.label, color, g.paneW);
    g.path = (k) => ({ x: sx + (ex - sx) * k, y: y + (resist ? -15 : 15) });
    g.tip = { x: ex, y: y + (resist ? -15 : 15) };
    return;
  }
  if (act === "sniper") {
    const cx = last.x, cy = last.yc;
    const grp = svgEl("g", { class: "ch-reticle", style: "transform-origin:" + cx + "px " + cy + "px; filter:" + glow });
    grp.appendChild(svgEl("circle", { cx, cy, r: 15, fill: "none", stroke: color, "stroke-width": 1.6, "stroke-dasharray": "9 5" }));
    grp.appendChild(svgEl("circle", { cx, cy, r: 7, fill: "none", stroke: color, "stroke-width": 1.2 }));
    [[-22, 0, -9, 0], [9, 0, 22, 0], [0, -22, 0, -9], [0, 9, 0, 22]].forEach(([a, b, c, d]) => grp.appendChild(svgEl("line", { x1: cx + a, y1: cy + b, x2: cx + c, y2: cy + d, stroke: color, "stroke-width": 1.6 })));
    g.el.appendChild(grp);
    g.el.appendChild(svgEl("circle", { cx, cy, r: 3, fill: "#fff", class: "ch-flash" }));
    choreoPill(g.el, cx - 26, cy - 38, role.label, color, g.paneW);
    g.tip = { x: cx, y: cy - 16 };
    return;
  }
  if (act === "scout") {
    const cx = Math.max(30, x0 + 30), cy = Math.max(26, g.top + 18);
    const fan = svgEl("g", { class: "ch-radar", style: "transform-origin:" + cx + "px " + cy + "px" });
    fan.appendChild(svgEl("path", { d: "M" + cx + " " + cy + " L" + (cx + 70) + " " + cy + " A70 70 0 0 0 " + (cx + 50) + " " + (cy - 49) + " Z", fill: color, opacity: 0.22 }));
    fan.appendChild(svgEl("line", { x1: cx, y1: cy, x2: cx + 70, y2: cy, stroke: color, "stroke-width": 1.8, style: "filter:" + glow }));
    g.el.appendChild(fan);
    [18, 36, 54].forEach((r) => g.el.appendChild(svgEl("circle", { cx, cy, r, fill: "none", stroke: color, "stroke-width": 0.8, opacity: 0.45 })));
    choreoPill(g.el, cx + 8, cy + 20, role.label, color, g.paneW);
    g.tip = { x: cx, y: cy - 16 };
    return;
  }
  if (act === "moment") {
    const up = last.b.close >= last.b.open;
    const cx = last.x - 6;
    const base = up ? last.yl + 6 : last.yh - 6;
    for (let i = 0; i < 3; i++) {
      const yy = up ? base - i * 13 : base + i * 13;
      const d = up ? "M" + (cx - 9) + " " + (yy + 6) + " L" + cx + " " + yy + " L" + (cx + 9) + " " + (yy + 6)
        : "M" + (cx - 9) + " " + (yy - 6) + " L" + cx + " " + yy + " L" + (cx + 9) + " " + (yy - 6);
      g.el.appendChild(svgEl("path", { d, fill: "none", stroke: color, "stroke-width": 2.6, "stroke-linecap": "round", "stroke-linejoin": "round", class: "ch-chev", style: "animation-delay:" + (i * 0.16).toFixed(2) + "s; filter:" + glow }));
    }
    choreoPill(g.el, cx - 34, up ? base + 12 : base - 28, role.label, color, g.paneW);
    g.tip = { x: cx, y: up ? base - 44 : base + 44 };
    return;
  }
  if (act === "flow") {
    const d = pts.map((p, i) => (i ? "L" : "M") + p.x.toFixed(1) + " " + ((p.yc + p.yo) / 2).toFixed(1)).join(" ");
    const ribbon = svgEl("path", { d, fill: "none", stroke: color, "stroke-width": 5, "stroke-linecap": "round", "stroke-linejoin": "round", opacity: 0.35, class: "ch-draw" });
    const core = svgEl("path", { d, fill: "none", stroke: "#e6feff", "stroke-width": 1.6, "stroke-linecap": "round", class: "ch-draw", style: "filter:" + glow });
    g.el.appendChild(ribbon);
    g.el.appendChild(core);
    [ribbon, core].forEach((pth) => { const len = pth.getTotalLength ? pth.getTotalLength() : 400; pth.style.strokeDasharray = len; pth.style.strokeDashoffset = len; });
    choreoPill(g.el, (x0 + x1) / 2, midY - 30, role.label, color, g.paneW);
    [0, 0.5].forEach((dl) => g.el.appendChild(svgEl("circle", { cx: last.x, cy: (last.yc + last.yo) / 2, r: 6, fill: "none", stroke: color, "stroke-width": 1.8, class: "ch-sonar", style: "transform-origin:" + last.x + "px " + ((last.yc + last.yo) / 2) + "px; animation-delay:" + dl + "s; filter:" + glow })));
    g.path = (k) => { const i = Math.min(pts.length - 1, Math.round(k * (pts.length - 1))); return { x: pts[i].x, y: (pts[i].yc + pts[i].yo) / 2 - 16 }; };
    g.tip = { x: last.x, y: last.yc - 14 };
    return;
  }
  if (act === "signal") {
    const cx = last.x, cy = last.b.close >= last.b.open ? last.yh : last.yl;
    [0, 0.45, 0.9].forEach((dl) => g.el.appendChild(svgEl("circle", { cx, cy, r: 6, fill: "none", stroke: color, "stroke-width": 1.8, class: "ch-sonar", style: "transform-origin:" + cx + "px " + cy + "px; animation-delay:" + dl + "s; filter:" + glow })));
    g.el.appendChild(svgEl("circle", { cx, cy, r: 3.4, fill: color, class: "ch-flash" }));
    choreoPill(g.el, cx - 30, cy - 40, role.label, color, g.paneW);
    g.tip = { x: cx, y: cy - 14 };
    return;
  }
  if (act === "chief") {
    const cx = Math.min(g.paneW - 30, last.x + 4), cy = Math.max(30, Math.min(last.yh, last.yc) - 30);
    const halo = svgEl("g", { class: "ch-crown", style: "transform-origin:" + cx + "px " + cy + "px" });
    halo.appendChild(svgEl("circle", { cx, cy, r: 22, fill: "none", stroke: color, "stroke-width": 1.6, "stroke-dasharray": "4 4", style: "filter:" + glow }));
    for (let i = 0; i < 8; i++) {
      const a = (i / 8) * Math.PI * 2;
      halo.appendChild(svgEl("line", { x1: cx + Math.cos(a) * 25, y1: cy + Math.sin(a) * 25, x2: cx + Math.cos(a) * 31, y2: cy + Math.sin(a) * 31, stroke: color, "stroke-width": 1.6, "stroke-linecap": "round" }));
    }
    halo.appendChild(svgEl("path", { d: "M" + (cx - 9) + " " + (cy + 5) + " L" + (cx - 9) + " " + (cy - 4) + " L" + (cx - 4.5) + " " + cy + " L" + cx + " " + (cy - 7) + " L" + (cx + 4.5) + " " + cy + " L" + (cx + 9) + " " + (cy - 4) + " L" + (cx + 9) + " " + (cy + 5) + " Z", fill: color, style: "filter:" + glow }));
    g.el.appendChild(halo);
    choreoPill(g.el, cx, cy + 26, role.label, color, g.paneW);
    g.tip = { x: cx, y: cy - 18 };
    return;
  }
  if (act === "journal") {
    const x = Math.min(g.paneW - 8, last.x + 10);
    const bar = svgEl("rect", { x: x - 3, y: g.top, width: 6, height: Math.max(10, g.bot - g.top), rx: 3, fill: color, opacity: 0.75, class: "ch-scanbar", style: "filter:" + glow });
    g.el.appendChild(bar);
    const chk = svgEl("path", { d: "M" + (x - 16) + " " + midY + " l5 6 l11 -12", fill: "none", stroke: "#fff", "stroke-width": 2.4, "stroke-linecap": "round", "stroke-linejoin": "round", class: "ch-pop", style: "filter:" + glow });
    g.el.appendChild(chk);
    choreoPill(g.el, x - 34, g.top + 2, role.label, color, g.paneW);
    g.tip = { x: x - 14, y: midY - 14 };
    g.path = (k) => ({ x: x - 14, y: g.top + (g.bot - g.top) * k - 10 });
  }
}

function choreoPlaceFly(x, y, scale, rot) {
  const f = choreo.fly;
  if (!f) return;
  const h = (choreo.size || 26) / 2;
  f.style.transform = "translate3d(" + (x - h).toFixed(1) + "px," + (y - h).toFixed(1) + "px,0) scale(" + scale.toFixed(3) + ") rotate(" + (rot || 0).toFixed(1) + "deg)";
}

function choreoArc(from, to, k, lift) {
  const cx = (from.x + to.x) / 2 + (to.x - from.x) * 0.12;
  const cy = Math.min(from.y, to.y) - lift;
  const u = 1 - k;
  return { x: u * u * from.x + 2 * u * k * cx + k * k * to.x, y: u * u * from.y + 2 * u * k * cy + k * k * to.y };
}

function choreoClearMarks() {
  document.querySelectorAll(".choreo-marks").forEach((svg) => { svg.innerHTML = ""; });
}

function choreoHideFly() {
  if (choreo.layer) choreo.layer.classList.remove("on");
  document.querySelectorAll(".agent-slot.away").forEach((s) => { s.classList.remove("away"); s.classList.remove("landing"); });
}

function choreoRun(id) {
  if (choreo.busy) return;
  const desk = document.getElementById("desk");
  if (!desk || desk.classList.contains("hidden") || document.hidden || choreoReduced()) return;
  const role = CHOREO_ROLES[id];
  const stage = choreoEnsureDom();
  const home = choreoSlot(id);
  const G = choreoChartGeom();
  if (!role || !stage || !home || !G) return;
  const svg = stage.querySelector(".choreo-marks");
  if (!svg) return;
  svg.setAttribute("viewBox", "0 0 " + G.rect.width + " " + G.rect.height);
  svg.setAttribute("width", G.rect.width);
  svg.setAttribute("height", G.rect.height);
  choreo.busy = true;
  choreo.symbol = state.symbol;
  const agent = ROSTER_AGENTS.find((a) => a.id === id) || {};
  const fly = choreo.fly;
  fly.style.setProperty("--orb-c", agent.color || role.color);
  fly.style.setProperty("--orb-l", agent.light || "#fff");
  fly.style.setProperty("--orb-d", agent.dark || "#111");
  fly.style.setProperty("--orb-glow", agent.glow || role.color);
  choreo.trails.forEach((t) => { t.style.background = agent.color || role.color; t.style.boxShadow = "0 0 8px " + (agent.color || role.color); });

  const group = { el: svgEl("g", { class: "ch-group" }) };
  svg.appendChild(group.el);
  choreoDraw(role, group, G, role.color);
  const stageRect = () => stage.getBoundingClientRect();
  const tipAbs = () => { const r = stageRect(); const t = group.tip || { x: G.paneW / 2, y: G.rect.height / 2 }; return { x: r.left + t.x, y: r.top + t.y }; };
  const homeAbs = () => { const h = choreoSlot(id); return h ? { x: h.x, y: h.y } : home; };

  choreo.size = Math.max(26, Math.round(home.size || 26));
  fly.style.width = choreo.size + "px";
  fly.style.height = choreo.size + "px";
  const flyOrb = fly.querySelector(".agent-orb");
  if (flyOrb) { flyOrb.style.width = choreo.size + "px"; flyOrb.style.height = choreo.size + "px"; }
  home.slot.classList.add("away");
  choreo.layer.classList.add("on");
  const start = homeAbs();
  choreoPlaceFly(start.x, start.y, 0.7, 0);
  fly.classList.remove("land");
  fly.classList.add("launch");

  const FLY_MS = 780;
  const ACT_MS = 1900;
  const BACK_MS = 760;
  const trailHist = [];
  const t0 = performance.now();
  const ease = (k) => 1 - Math.pow(1 - k, 3);
  const easeIO = (k) => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);

  const frame = (now) => {
    if (!choreo.busy) return;
    if (choreo.symbol !== state.symbol || desk.classList.contains("hidden")) { finish(true); return; }
    const t = now - t0;
    let pos;
    if (t < FLY_MS) {
      const k = easeIO(t / FLY_MS);
      const target = tipAbs();
      pos = choreoArc(homeAbs(), target, k, 70);
      const squash = t < 120 ? 0.8 + (t / 120) * 0.35 : 1.12 - Math.min(1, (t - 120) / (FLY_MS - 120)) * 0.12;
      choreoPlaceFly(pos.x, pos.y, squash, Math.sin(k * Math.PI) * 14);
    } else if (t < FLY_MS + ACT_MS) {
      fly.classList.remove("launch");
      const k = Math.min(1, (t - FLY_MS) / (ACT_MS * 0.62));
      const r = stageRect();
      if (group.path) { const p = group.path(ease(k)); pos = { x: r.left + p.x, y: r.top + p.y }; }
      else { const p = tipAbs(); pos = { x: p.x, y: p.y + Math.sin((t - FLY_MS) / 180) * 2.5 }; }
      choreoPlaceFly(pos.x, pos.y, 1, 0);
      // reveal drawing
      group.el.querySelectorAll(".ch-draw").forEach((el) => {
        const len = parseFloat(el.dataset.len || (el.style.strokeDasharray || "0").split(/[ ,]/)[0]) || 0;
        el.style.strokeDashoffset = String(len * (1 - ease(k)));
      });
      if (!group.shown) { group.shown = true; group.el.classList.add("show"); }
    } else if (t < FLY_MS + ACT_MS + BACK_MS) {
      if (!group.leaving) { group.leaving = true; group.el.classList.add("fade"); }
      const k = easeIO((t - FLY_MS - ACT_MS) / BACK_MS);
      const from = pos || tipAbs();
      if (!group.backFrom) group.backFrom = from;
      pos = choreoArc(group.backFrom, homeAbs(), k, 56);
      choreoPlaceFly(pos.x, pos.y, 1 - 0.08 * Math.sin(k * Math.PI), -Math.sin(k * Math.PI) * 12);
    } else {
      finish(false);
      return;
    }
    trailHist.unshift(pos);
    if (trailHist.length > 12) trailHist.pop();
    choreo.trails.forEach((tr, i) => {
      const p = trailHist[Math.min(trailHist.length - 1, (i + 1) * 3)];
      if (p) { const ts = tr.offsetWidth / 2 || 4; tr.style.transform = "translate3d(" + (p.x - ts).toFixed(1) + "px," + (p.y - ts).toFixed(1) + "px,0) scale(" + (1 - i * 0.22).toFixed(2) + ")"; }
    });
    choreo.raf = requestAnimationFrame(frame);
  };

  const finish = (abort) => {
    if (!choreo.busy) return;
    choreo.busy = false;
    if (choreo.raf) cancelAnimationFrame(choreo.raf);
    const h = homeAbs();
    if (!abort) {
      choreoPlaceFly(h.x, h.y, 1, 0);
      fly.classList.add("land");
      home.slot.classList.add("landing");
    }
    choreoLater(() => {
      choreoHideFly();
      fly.classList.remove("land");
      if (group.el && group.el.parentNode) group.el.parentNode.removeChild(group.el);
    }, abort ? 0 : 420);
  };
  choreo.raf = requestAnimationFrame(frame);
}

function choreoLoop() {
  choreoRun(CHOREO_ORDER[choreo.idx % CHOREO_ORDER.length]);
  choreo.idx += 1;
  choreoLater(choreoLoop, 4300);
}

function startChoreography() {
  if (choreo.started) return;
  choreo.started = true;
  window.addEventListener("resize", () => { choreoClearMarks(); });
  choreoLater(choreoLoop, 1600);
}

function renderDesk() {
  if (!$("desk-root")) {
    $("desk").innerHTML = deskHtml();
    bindDesk();
    fetchEvidenceCenter();
    fetchExecSafetyStatus();
    mountLiveChart();
    startChoreography();
  }
  patchDesk();
}

function render() {
  const deskOn = state.view === "operar" || state.view === "simular";
  const desk = $("desk");
  if (desk) desk.classList.toggle("hidden", !deskOn);
  ["inicio","operar","historico","radar","perfil","estudo"].forEach((name) => {
    $("view-" + name).classList.toggle("hidden", name !== state.view);
  });
  document.querySelectorAll("#dock button").forEach((button) => button.classList.toggle("on", button.dataset.go === state.view));
  paintOperarState();
  if (deskOn) renderDesk();
  if (state.view === "inicio") renderInicio();
  if (state.view === "historico") renderHistorico();
  if (state.view === "radar") renderRadar();
  if (state.view === "perfil") renderPerfil();
  if (state.view === "estudo") renderEstudo();
}

function go(name) {
  state.view = name;
  if (name === "perfil") state.evolutionRequested = false;
  if (name !== "operar") state.configOpen = false;
  history.replaceState(null, "", "#" + name);
  render();
  if (name === "radar" && !state.radar.length) scan();
}

async function refresh() {
  const gen = ++state.refreshGen;
  const prev = state.symbol;
  let nextPayload;
  try {
    nextPayload = await api("/api/state");
  } catch (err) {
    if (gen !== state.refreshGen) return;
    state.apiError = String(err?.message || "API indisponível");
    render();
    throw err;
  }
  if (gen !== state.refreshGen) return;
  state.apiError = null;
  state.payload = acceptPayloadDecisions(nextPayload);
  if (state.payload.selected) state.symbol = state.payload.selected;
  applyChartFocus();
  if (state.symbol !== prev) {
    state.forming = null;
    state.seriesStamp = "";
    easeToken += 1;
    connectPriceFeed();
  }
  if (!state.m1Loaded || state.symbol !== prev) await loadCandles();
  if (gen !== state.refreshGen) return;
  render();
  if (state.view === "radar" && !state.scanned) {
    state.scanned = true;
    scan();
  }
}

async function loadCandles() {
  const data = await api(`/api/candles?symbol=${encodeURIComponent(state.symbol)}&interval=1m`);
  state.m1 = (data.candles || []).map((candle) => ({
    open_time_ms: candle.open_time_ms,
    open: candle.open,
    high: candle.high,
    low: candle.low,
    close: candle.close,
    volume: candle.volume || 0,
  }));
  const forming = data.forming;
  const seeded = forming && forming.open_time_ms ? {
    symbol: state.symbol,
    open_time_ms: forming.open_time_ms,
    open: Number(forming.open),
    high: Number(forming.high),
    low: Number(forming.low),
    close: Number(forming.close),
  } : null;
  const local = state.forming;
  if (local && seeded && local.symbol === state.symbol && local.open_time_ms === seeded.open_time_ms) {
    state.forming = {
      symbol: state.symbol,
      open_time_ms: seeded.open_time_ms,
      open: seeded.open,
      high: Math.max(seeded.high, local.high),
      low: Math.min(seeded.low, local.low),
      close: local.close,
    };
  } else if (local && local.symbol === state.symbol && (!seeded || local.open_time_ms > seeded.open_time_ms)) {
    state.forming = local;
  } else {
    state.forming = seeded;
  }
  state.m1Loaded = true;
  state.seriesStamp = "";
  if (state.interval !== "1m" && CHART_TF[state.interval]) {
    await api(`/api/candles?symbol=${encodeURIComponent(state.symbol)}&interval=${encodeURIComponent(state.interval)}`);
  }
  state.candles = displayBars();
  if ($("live-chart")) syncLiveSeries(false);
}

function openAssets() {
  $("sheet-title").textContent = "Trocar ativo";
  $("sheet-body").innerHTML = ASSETS.map((symbol) => {
    const r = rowFor(symbol);
    const label = formatMarketLabel(symbol, r?.market_domain || "UNKNOWN");
    return `<button type="button" class="tool" data-symbol="${symbol}">${label}</button>`;
  }).join("");
  $("sheet").classList.remove("hidden");
  $("sheet-body").querySelectorAll("[data-symbol]").forEach((button) => {
    button.onclick = async () => {
      const result = await api("/api/select", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ symbol: button.dataset.symbol }) });
      if (!result.ok) return;
      state.manualAsset = true;
      state.symbol = result.selected;
      state.forming = null;
      state.seriesStamp = "";
      easeToken += 1;
      drawn = null;
      $("sheet").classList.add("hidden");
      connectPriceFeed();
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

function spStamp(ms) {
  if (!ms) return "—";
  return new Intl.DateTimeFormat("pt-BR", {
    timeZone: "America/Sao_Paulo",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(ms));
}

function px(value) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const n = Number(value);
  return n >= 100 ? n.toFixed(2) : n.toFixed(5);
}

function drawPath(canvas, path) {
  if (!canvas) return;
  const values = (path || []).map((point) => Number(point.balance ?? point)).filter((n) => Number.isFinite(n));
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth || 320;
  const height = canvas.clientHeight || 72;
  canvas.width = Math.floor(width * dpr);
  canvas.height = Math.floor(height * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#000000";
  ctx.fillRect(0, 0, width, height);
  if (values.length < 2) return;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  ctx.strokeStyle = "#00FF7F";
  ctx.lineWidth = 2;
  ctx.beginPath();
  values.forEach((value, i) => {
    const x = (i / (values.length - 1)) * (width - 8) + 4;
    const y = 8 + (1 - (value - min) / span) * (height - 16);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

function bookHtml(title, book, key) {
  if (!book || !book.n) {
    return `<section class="card"><h3>${title}</h3><p>${book?.empty || "Ainda não há operações reais neste livro."}</p><p class="muted">Saldo inicial ${money(20)}. Nenhuma operação real para traçar o caminho.</p></section>`;
  }
  const wilson = book.wilson95 ? `${(book.wilson95[0] * 100).toFixed(1)}–${(book.wilson95[1] * 100).toFixed(1)}%` : "—";
  const rate = book.win_rate == null ? "—" : `${(book.win_rate * 100).toFixed(1)}%`;
  const assets = (book.assets || []).map((asset) => {
    const assetRate = asset.win_rate == null ? "—" : `${(asset.win_rate * 100).toFixed(1)}%`;
    const assetWilson = asset.wilson95 ? `${(asset.wilson95[0] * 100).toFixed(1)}–${(asset.wilson95[1] * 100).toFixed(1)}%` : "—";
    return `<div class="flag"><span>${asset.symbol}<br><span class="muted">${asset.n} ops · ${assetRate} · IC ${assetWilson} · ${money(20)} → ${money(asset.end_balance)}</span></span><b>${asset.acertos} acertos · ${asset.erros} erros</b></div>`;
  }).join("");
  return `<section class="card"><h3>${title}</h3><p>${book.n} operações · ${book.acertos} acertos · ${book.erros} erros · ${book.empates} empates</p><p>Acerto ${rate} · IC 95% Wilson ${wilson}</p><p>Caminho de ${money(20)} com stake fixa de ${money(1)} → <b>${money(book.end_balance)}</b></p><canvas class="path" data-book="${key}"></canvas>${assets}</section>`;
}

async function paintSim(percent) {
  const query = percent == null ? "" : `?percent=${encodeURIComponent(percent)}`;
  const data = await api(`/api/simulation${query}`);
  const be = `${(data.break_even * 100).toFixed(1)}%`;
  const trades = (data.latest || []).map((trade) => `<div class="flag"><span>${spStamp(trade.time_ms)} ${trade.symbol} ${trade.direction}<br><span class="muted">${px(trade.entry)} → ${px(trade.close)} · ${trade.label || ""}</span></span><b>${trade.outcome}</b></div>`).join("");
  $("sheet-body").innerHTML = `
    <p>${data.note}</p>
    <p><b>${data.payout_label}</b></p>
    <p>Break-even deste payout: ${be}. Acerto abaixo disso não paga a stake.</p>
    <label class="field">Payout suposto, opcional
      <input id="sim-payout" inputmode="decimal" value="${Number(data.payout_percent).toFixed(0)}" />
    </label>
    <button type="button" class="btn ghost" id="sim-apply">Recalcular</button>
    ${bookHtml("Paper automático", data.auto, "auto")}
    ${bookHtml("Walk-forward", data.walkforward, "walkforward")}
    <section class="card"><h3>Últimas operações</h3>${trades || "<p>Ainda não há operações reais para listar.</p>"}</section>
  `;
  $("sheet-body").querySelectorAll("canvas.path").forEach((canvas) => {
    const book = canvas.dataset.book === "auto" ? data.auto : data.walkforward;
    if (book && book.n) drawPath(canvas, book.path);
  });
  $("sim-apply").onclick = () => {
    const raw = $("sim-payout").value.trim().replace(",", ".");
    const value = Number(raw);
    if (!Number.isFinite(value) || value <= 0) return;
    paintSim(value).catch((err) => { $("sheet-body").insertAdjacentHTML("afterbegin", `<p>${err.message}</p>`); });
  };
}

async function startSim() {
  $("sheet-title").textContent = "Simulação";
  $("sheet-body").innerHTML = "<p class='muted'>Simulando com os fechamentos reais…</p>";
  $("sheet").classList.remove("hidden");
  try {
    await api("/api/paper/simulate", { method: "POST" });
    await paintSim();
    await refresh();
  } catch (err) {
    $("sheet-body").innerHTML = `<p>${err.message || "Não foi possível simular com os fechamentos reais."}</p>`;
  }
}

async function openSim() {
  $("sheet-title").textContent = "Simulação";
  $("sheet-body").innerHTML = "<p class='muted'>Lendo operações reais…</p>";
  $("sheet").classList.remove("hidden");
  try {
    await paintSim();
  } catch (err) {
    $("sheet-body").innerHTML = `<p>${err.message || "Não foi possível ler as operações reais."}</p>`;
  }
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
  let name = (location.hash || "#operar").slice(1).split("&")[0];
  if (name === "inicio") name = "operar";
  if (name === "simular" || $("view-" + name)) state.view = name;
  state.configOpen = location.hash.includes("config=1") || location.search.includes("config=1");
  document.querySelectorAll("#dock button").forEach((button) => {
    button.onclick = () => { if (button.dataset.go === "operar") { toggleAutoFromDock(); return; } go(button.dataset.go); };
  });
  $("sheet-close").onclick = () => $("sheet").classList.add("hidden");
}


// ============================================================================
// FRENTE R — Camada Visual Preditiva, Overlays Causais e Scanner Interno TITAN
// Renderização estritamente exclusiva no TITAN (ZERO injeção na XGlobal).
// ============================================================================
const visualLayerState = {
  tf: "M1",
  symbol: "",
  domain: "",
  data: null,
  error: null,
  loading: false,
  updateStatus: "UNAVAILABLE",
  gen: 0,
  fetchCount: 0,
  lastKey: "",
  lastCandleSig: "",
  lastAcceptedTs: null,
  staleResponsesRejected: 0,
  contextMismatchRejected: 0,
  abortController: null,
  toggles: {
    moving_averages: true,
    trend_channel: true,
    swings: true,
  },
};

function visualLayerSectionHtml() {
  return '<section class="v2-card v2-visual-card" id="front-r-visual-section" data-render-target="TITAN_INTERNAL_UI_ONLY" aria-label="Camada Visual Preditiva TITAN">'
    + '<div class="vr-head">'
    + '<div class="vr-title-group">'
    + '<b>Camada Visual TITAN (R1–R5)</b>'
    + '<span class="vr-badge vr-badge-titan" id="vr-scope-badge">SOMENTE TITAN · SEM XGLOBAL</span>'
    + '<span class="vr-badge vr-badge-wait" id="vr-decision-badge">AGUARDAR</span>'
    + '</div>'
    + '<div class="vr-meta-group">'
    + '<span class="vr-meta-pill" id="vr-symbol-pill">' + state.symbol + '</span>'
    + '<span class="vr-meta-pill" id="vr-domain-pill">XGLOBAL_OTC</span>'
    + '<span class="vr-meta-pill" id="vr-quality-pill">CARREGANDO</span>'
    + '</div></div>'
    + '<div class="vr-descriptive-banner" id="vr-descriptive-banner" role="note">Ferramentas visuais descritivas (EMA9, EMA21, SMA50, canal, swings, estrutura, scanner e explicações) — sem validação de vantagem econômica e sem geração de ordens.</div>'
    + '<div class="vr-toolbar">'
    + '<div class="vr-tf-group" role="group" aria-label="Timeframe da camada visual">'
    + '<button type="button" class="vr-btn on" data-visual-tf="M1" aria-pressed="true">M1</button>'
    + '<button type="button" class="vr-btn" data-visual-tf="M5" aria-pressed="false">M5</button>'
    + '<button type="button" class="vr-btn" data-visual-tf="M15" aria-pressed="false">M15</button>'
    + '</div>'
    + '<div class="vr-toggle-group" role="group" aria-label="Controles de overlays">'
    + '<button type="button" class="vr-toggle on" data-overlay="moving_averages" aria-pressed="true">R1 Médias</button>'
    + '<button type="button" class="vr-toggle on" data-overlay="trend_channel" aria-pressed="true">R2 Canal</button>'
    + '<button type="button" class="vr-toggle on" data-overlay="swings" aria-pressed="true">R3 Topos/Fundos</button>'
    + '</div></div>'
    + '<div class="vr-chart-box">'
    + '<svg id="visual-layer-svg" class="vr-svg" viewBox="0 0 640 220" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Gráfico causal com overlays R1, R2 e R3"></svg>'
    + '<div class="vr-empty hidden" id="visual-layer-empty">Dados insuficientes para overlays causais neste recorte. Decisão mantida em AGUARDAR.</div>'
    + '</div>'
    + '<div class="vr-legend" id="visual-layer-legend">'
    + '<span><i style="background:#38E8FF"></i>EMA 9</span>'
    + '<span><i style="background:#F59E0B"></i>EMA 21</span>'
    + '<span><i style="background:#A78BFA"></i>SMA 50</span>'
    + '<span><i style="background:#36F2B3"></i>Canal Causal / Fundo (SL)</span>'
    + '<span><i style="background:#FF3366"></i>Topo Causal (SH)</span>'
    + '</div>'
    + '<div class="vr-panels">'
    + '<div class="vr-subpanel" id="visual-scanner-panel">'
    + '<div class="vr-subhead"><b>R4 · Scanner Gráfico Interno</b><span class="k" id="vr-scanner-status">—</span></div>'
    + '<div class="vr-scan-grid">'
    + '<div><span class="k">Tendência</span><b id="vr-scan-trend">—</b></div>'
    + '<div><span class="k">Regime</span><b id="vr-scan-regime">—</b></div>'
    + '<div><span class="k">Inclinação</span><b id="vr-scan-slope">—</b></div>'
    + '<div><span class="k">Volatilidade</span><b id="vr-scan-vol">—</b></div>'
    + '<div><span class="k">Estrutura</span><b id="vr-scan-struct">—</b></div>'
    + '<div><span class="k">Alinhamento</span><b id="vr-scan-align">—</b></div>'
    + '<div><span class="k">Suporte próx.</span><b id="vr-scan-sup">—</b></div>'
    + '<div><span class="k">Resistência próx.</span><b id="vr-scan-res">—</b></div>'
    + '<div><span class="k">Qualidade dados</span><b id="vr-scan-qual">—</b></div>'
    + '</div>'
    + '<div class="vr-wait-box"><span class="k">Condições de AGUARDAR</span><ul id="vr-scan-wait" class="vr-list"></ul></div>'
    + '</div>'
    + '<div class="vr-subpanel" id="visual-explanation-panel">'
    + '<div class="vr-subhead"><b>R5 · Explicação Visual Rastreável</b><span class="k" id="vr-exp-trace">—</span></div>'
    + '<p class="vr-why" id="vr-exp-why">AGUARDAR — aguardando avaliação causal da camada visual.</p>'
    + '<div class="vr-exp-cols">'
    + '<div><span class="k">Identificados</span><ul id="vr-exp-identified" class="vr-list"></ul></div>'
    + '<div><span class="k">Concordam</span><ul id="vr-exp-agree" class="vr-list"></ul></div>'
    + '<div><span class="k">Divergem</span><ul id="vr-exp-diverge" class="vr-list"></ul></div>'
    + '<div><span class="k">Ausentes / Impedimentos</span><ul id="vr-exp-missing" class="vr-list"></ul></div>'
    + '</div>'
    + '<div class="vr-trace-foot" id="vr-exp-foot">Influência preditiva: DESABILITADA · REAL_ORDERS=0</div>'
    + '</div></div></section>';
}

function _visualContextKey(sym, tf, dom) {
  return String(sym || "") + "|" + String(tf || "M1") + "|" + String(dom || "");
}

function _visualCandleSignature(sym) {
  const list = Array.isArray(state.candles) ? state.candles : [];
  const last = list.length ? list[list.length - 1] : null;
  if (!last || (last.symbol && last.symbol !== sym)) return "0";
  return String(list.length) + ":" + String(last.open_time_ms ?? "") + ":" + String(last.close ?? "");
}

function _visualPayloadTimestamp(payload) {
  if (!payload || typeof payload !== "object") return null;
  const direct = Number(payload.data_timestamp ?? payload.observability?.data_timestamp);
  if (Number.isFinite(direct) && direct > 0) return direct;
  const candles = payload.visualization?.candles;
  if (Array.isArray(candles) && candles.length) {
    const last = candles[candles.length - 1];
    const ts = Number(last?.close_time_ms ?? last?.open_time_ms);
    if (Number.isFinite(ts) && ts > 0) return ts;
  }
  return null;
}

function _vrFmtTsSp(ms) {
  const num = Number(ms);
  if (!Number.isFinite(num) || num <= 0) return "—";
  try {
    return new Intl.DateTimeFormat("pt-BR", {
      timeZone: "America/Sao_Paulo",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }).format(new Date(num)) + " BRT";
  } catch {
    return String(num);
  }
}

function clearVisualLayerOverlays() {
  const svg = $("visual-layer-svg");
  if (svg) svg.innerHTML = "";
}

function setVisualLayerTimeframe(tf) {
  const norm = ["M1", "M5", "M15"].includes(String(tf).toUpperCase()) ? String(tf).toUpperCase() : "M1";
  if (visualLayerState.tf === norm && visualLayerState.data && !visualLayerState.error) {
    renderVisualLayerPanel();
    return;
  }
  visualLayerState.tf = norm;
  visualLayerState.data = null;
  visualLayerState.error = null;
  visualLayerState.lastAcceptedTs = null;
  visualLayerState.loading = true;
  visualLayerState.updateStatus = "UPDATING";
  const sym = String(state.symbol || visualLayerState.symbol || "BTCUSDT.OTC");
  visualLayerState.symbol = sym;
  visualLayerState.lastKey = _visualContextKey(sym, norm, visualLayerState.domain);
  clearVisualLayerOverlays();
  renderVisualLayerPanel();
  fetchVisualLayer(true);
}

function toggleVisualOverlay(key) {
  if (!Object.prototype.hasOwnProperty.call(visualLayerState.toggles, key)) return;
  visualLayerState.toggles[key] = !visualLayerState.toggles[key];
  renderVisualLayerPanel();
}

function syncVisualLayerForDesk(contractRow) {
  const sym = String(state.symbol || contractRow?.symbol || "BTCUSDT.OTC");
  const dom = String(contractRow?.market_domain || "");
  const key = _visualContextKey(sym, visualLayerState.tf, dom);
  const candleSig = _visualCandleSignature(sym);
  if (key !== visualLayerState.lastKey) {
    visualLayerState.symbol = sym;
    visualLayerState.domain = dom;
    visualLayerState.lastKey = key;
    visualLayerState.lastCandleSig = candleSig;
    visualLayerState.data = null;
    visualLayerState.error = null;
    visualLayerState.lastAcceptedTs = null;
    visualLayerState.loading = true;
    visualLayerState.updateStatus = "UPDATING";
    clearVisualLayerOverlays();
    renderVisualLayerPanel();
    fetchVisualLayer(true);
  } else if (candleSig !== visualLayerState.lastCandleSig && candleSig !== "0") {
    visualLayerState.lastCandleSig = candleSig;
    fetchVisualLayer(false);
  } else {
    renderVisualLayerPanel();
  }
}

async function fetchVisualLayer(force) {
  const reqSym = String(state.symbol || visualLayerState.symbol || "BTCUSDT.OTC");
  const reqTf = visualLayerState.tf || "M1";
  const reqDom = visualLayerState.domain || "";
  const reqKey = _visualContextKey(reqSym, reqTf, reqDom);
  visualLayerState.symbol = reqSym;
  visualLayerState.lastKey = reqKey;

  if (visualLayerState.abortController) {
    try { visualLayerState.abortController.abort(); } catch {}
  }
  const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  visualLayerState.abortController = controller;

  const gen = ++visualLayerState.gen;
  visualLayerState.fetchCount += 1;
  visualLayerState.loading = true;
  visualLayerState.updateStatus = "UPDATING";
  renderVisualLayerPanel();

  const qs = "symbol=" + encodeURIComponent(reqSym) + "&tf=" + encodeURIComponent(reqTf) + (reqDom ? "&domain=" + encodeURIComponent(reqDom) : "");
  try {
    const payload = await api("/api/visual-layer?" + qs, controller ? { signal: controller.signal } : undefined);
    const currentKey = _visualContextKey(
      String(state.symbol || visualLayerState.symbol || "BTCUSDT.OTC"),
      visualLayerState.tf || "M1",
      visualLayerState.domain || ""
    );
    if (gen !== visualLayerState.gen) {
      visualLayerState.staleResponsesRejected += 1;
      return;
    }
    if (currentKey !== reqKey) {
      visualLayerState.contextMismatchRejected += 1;
      return;
    }
    if (!payload || typeof payload !== "object" || !payload.causal_features || typeof payload.causal_features !== "object") {
      visualLayerState.data = null;
      visualLayerState.loading = false;
      visualLayerState.lastAcceptedTs = null;
      visualLayerState.error = "Resposta vazia ou inválida do endpoint visual.";
      visualLayerState.updateStatus = "ERROR";
      clearVisualLayerOverlays();
      renderVisualLayerPanel();
      return;
    }
    const payloadSym = String(payload.symbol || "");
    const payloadTf = String(payload.timeframe || "").toUpperCase();
    const payloadDom = String(payload.market_domain || "");
    if (payloadSym !== reqSym || payloadTf !== reqTf || (reqDom && payloadDom && payloadDom !== reqDom)) {
      visualLayerState.contextMismatchRejected += 1;
      return;
    }
    const incomingTs = _visualPayloadTimestamp(payload);
    if (incomingTs != null && visualLayerState.lastAcceptedTs != null && incomingTs < visualLayerState.lastAcceptedTs) {
      visualLayerState.staleResponsesRejected += 1;
      visualLayerState.loading = false;
      renderVisualLayerPanel();
      return;
    }
    visualLayerState.data = payload;
    visualLayerState.error = null;
    visualLayerState.loading = false;
    if (incomingTs != null) {
      visualLayerState.lastAcceptedTs = incomingTs;
    }
    const dqStatus = String(payload.data_quality_status || payload.causal_features?.data_quality?.status || "INSUFFICIENT_DATA");
    visualLayerState.updateStatus = String(
      payload.update_status
      || (dqStatus === "OK" ? "FRESH" : dqStatus === "STALE" ? "STALE" : dqStatus === "DEGRADED" ? "DEGRADED" : "UNAVAILABLE")
    );
    renderVisualLayerPanel();
  } catch (err) {
    if (err && err.name === "AbortError") return;
    const currentKey = _visualContextKey(
      String(state.symbol || visualLayerState.symbol || "BTCUSDT.OTC"),
      visualLayerState.tf || "M1",
      visualLayerState.domain || ""
    );
    if (gen !== visualLayerState.gen || currentKey !== reqKey) {
      visualLayerState.staleResponsesRejected += 1;
      return;
    }
    visualLayerState.data = null;
    visualLayerState.loading = false;
    visualLayerState.lastAcceptedTs = null;
    visualLayerState.error = String(err?.message || "Endpoint visual indisponível");
    visualLayerState.updateStatus = "ERROR";
    clearVisualLayerOverlays();
    renderVisualLayerPanel();
  }
}

function _vrEsc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function _vrListHtml(items, fallbackText) {
  const list = Array.isArray(items) && items.length ? items : [fallbackText];
  return list.map((item) => "<li>" + _vrEsc(item) + "</li>").join("");
}

function _vrFmtBps(v) {
  if (v == null || !Number.isFinite(Number(v))) return "—";
  const num = Number(v);
  return (num > 0 ? "+" : "") + num.toFixed(2) + " bps";
}

function renderVisualLayerSvg(payload) {
  const svg = $("visual-layer-svg");
  const empty = $("visual-layer-empty");
  if (!svg) return;
  svg.innerHTML = "";
  const candles = payload?.visualization?.candles || [];
  if (!candles.length) {
    if (empty) empty.classList.remove("hidden");
    return;
  }
  if (empty) empty.classList.add("hidden");

  const W = 640;
  const H = 220;
  const padL = 10;
  const padR = 54;
  const padT = 14;
  const padB = 18;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const overlays = payload?.visualization?.overlays || {};
  const tgl = visualLayerState.toggles;
  let minP = Infinity;
  let maxP = -Infinity;
  const extend = (v) => {
    const n = Number(v);
    if (Number.isFinite(n)) {
      if (n < minP) minP = n;
      if (n > maxP) maxP = n;
    }
  };
  candles.forEach((c) => { extend(c.high); extend(c.low); });
  if (tgl.trend_channel) {
    (overlays.trend_channel?.upper || []).forEach((p) => extend(p.value));
    (overlays.trend_channel?.lower || []).forEach((p) => extend(p.value));
  }
  if (!Number.isFinite(minP) || !Number.isFinite(maxP) || maxP <= minP) {
    minP = 0; maxP = 1;
  }
  const margin = (maxP - minP) * 0.06 || 1e-6;
  minP -= margin;
  maxP += margin;

  const n = candles.length;
  const stepX = plotW / Math.max(n, 1);
  const toX = (i) => padL + (i + 0.5) * stepX;
  const toY = (p) => padT + ((maxP - p) / (maxP - minP)) * plotH;
  const tsToIdx = new Map();
  candles.forEach((c, idx) => tsToIdx.set(c.open_time_ms, idx));

  const parts = [];
  // Grade horizontal sutil
  for (let g = 0; g <= 3; g++) {
    const y = padT + (plotH * g) / 3;
    const px = maxP - ((maxP - minP) * g) / 3;
    parts.push('<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + y.toFixed(1) + '" stroke="#1e2536" stroke-width="1" />');
    parts.push('<text x="' + (W - padR + 4) + '" y="' + (y + 3).toFixed(1) + '" fill="#64748b" font-size="9" font-family="monospace">' + px.toFixed(px > 100 ? 1 : 4) + '</text>');
  }

  // R2: Canal de Tendência Causal
  if (tgl.trend_channel && overlays.trend_channel) {
    const up = (overlays.trend_channel.upper || []).filter((p) => tsToIdx.has(p.open_time_ms));
    const lo = (overlays.trend_channel.lower || []).filter((p) => tsToIdx.has(p.open_time_ms));
    const mi = (overlays.trend_channel.middle || []).filter((p) => tsToIdx.has(p.open_time_ms));
    if (up.length >= 2 && lo.length >= 2) {
      const polyPts = up.map((p) => toX(tsToIdx.get(p.open_time_ms)).toFixed(1) + "," + toY(p.value).toFixed(1))
        .concat(lo.slice().reverse().map((p) => toX(tsToIdx.get(p.open_time_ms)).toFixed(1) + "," + toY(p.value).toFixed(1)))
        .join(" ");
      parts.push('<g data-overlay-layer="trend_channel">');
      parts.push('<polygon points="' + polyPts + '" fill="rgba(54,242,179,0.08)" />');
      parts.push('<polyline fill="none" stroke="#36F2B3" stroke-width="1.3" points="' + up.map((p) => toX(tsToIdx.get(p.open_time_ms)).toFixed(1) + "," + toY(p.value).toFixed(1)).join(" ") + '" />');
      parts.push('<polyline fill="none" stroke="#36F2B3" stroke-width="1.3" points="' + lo.map((p) => toX(tsToIdx.get(p.open_time_ms)).toFixed(1) + "," + toY(p.value).toFixed(1)).join(" ") + '" />');
      if (mi.length >= 2) {
        parts.push('<polyline fill="none" stroke="#94A3B8" stroke-width="1" stroke-dasharray="4 3" points="' + mi.map((p) => toX(tsToIdx.get(p.open_time_ms)).toFixed(1) + "," + toY(p.value).toFixed(1)).join(" ") + '" />');
      }
      parts.push("</g>");
    }
  }

  // Candles fechados
  const bodyW = Math.max(2, Math.min(8, stepX * 0.62));
  parts.push('<g data-overlay-layer="candles">');
  candles.forEach((c, idx) => {
    const x = toX(idx);
    const yH = toY(c.high);
    const yL = toY(c.low);
    const yO = toY(c.open);
    const yC = toY(c.close);
    const up = c.close >= c.open;
    const col = up ? "#22c55e" : "#ef4444";
    const top = Math.min(yO, yC);
    const bh = Math.max(1.2, Math.abs(yC - yO));
    parts.push('<line x1="' + x.toFixed(1) + '" y1="' + yH.toFixed(1) + '" x2="' + x.toFixed(1) + '" y2="' + yL.toFixed(1) + '" stroke="' + col + '" stroke-width="1" />');
    parts.push('<rect x="' + (x - bodyW / 2).toFixed(1) + '" y="' + top.toFixed(1) + '" width="' + bodyW.toFixed(1) + '" height="' + bh.toFixed(1) + '" fill="' + col + '" />');
  });
  parts.push("</g>");

  // R1: Médias Móveis Visuais
  if (tgl.moving_averages && overlays.moving_averages) {
    parts.push('<g data-overlay-layer="moving_averages">');
    const maSpecs = [
      ["ema_9", "#38E8FF", "1.6"],
      ["ema_21", "#F59E0B", "1.5"],
      ["sma_50", "#A78BFA", "1.4"],
    ];
    maSpecs.forEach(([key, color, sw]) => {
      const pts = (overlays.moving_averages[key] || [])
        .filter((p) => tsToIdx.has(p.open_time_ms))
        .map((p) => toX(tsToIdx.get(p.open_time_ms)).toFixed(1) + "," + toY(p.value).toFixed(1));
      if (pts.length >= 2) {
        parts.push('<polyline fill="none" stroke="' + color + '" stroke-width="' + sw + '" points="' + pts.join(" ") + '" />');
      }
    });
    parts.push("</g>");
  }

  // R3: Topos e Fundos Causais + Regiões S/R
  if (tgl.swings && overlays.swings) {
    parts.push('<g data-overlay-layer="swings">');
    (overlays.swings.resistance_levels || []).slice(0, 2).forEach((lv) => {
      const y = toY(lv.price);
      if (y >= padT && y <= H - padB) {
        parts.push('<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + y.toFixed(1) + '" stroke="rgba(255,51,102,0.45)" stroke-width="1" stroke-dasharray="3 3" />');
      }
    });
    (overlays.swings.support_levels || []).slice(0, 2).forEach((lv) => {
      const y = toY(lv.price);
      if (y >= padT && y <= H - padB) {
        parts.push('<line x1="' + padL + '" y1="' + y.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + y.toFixed(1) + '" stroke="rgba(54,242,179,0.45)" stroke-width="1" stroke-dasharray="3 3" />');
      }
    });
    (overlays.swings.swing_highs || []).forEach((sh) => {
      if (!tsToIdx.has(sh.open_time_ms)) return;
      const x = toX(tsToIdx.get(sh.open_time_ms));
      const y = toY(sh.price);
      parts.push('<circle cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="3.2" fill="#FF3366" />');
      parts.push('<text x="' + x.toFixed(1) + '" y="' + Math.max(10, y - 5).toFixed(1) + '" text-anchor="middle" fill="#FF3366" font-size="8" font-family="monospace">SH</text>');
    });
    (overlays.swings.swing_lows || []).forEach((sl) => {
      if (!tsToIdx.has(sl.open_time_ms)) return;
      const x = toX(tsToIdx.get(sl.open_time_ms));
      const y = toY(sl.price);
      parts.push('<circle cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="3.2" fill="#36F2B3" />');
      parts.push('<text x="' + x.toFixed(1) + '" y="' + Math.min(H - 4, y + 11).toFixed(1) + '" text-anchor="middle" fill="#36F2B3" font-size="8" font-family="monospace">SL</text>');
    });
    parts.push("</g>");
  }

  svg.innerHTML = parts.join("");
}

function _vrSet(id, val) {
  const el = $(id);
  if (el) el.textContent = String(val ?? "");
}

function renderVisualLayerPanel() {
  const sec = $("front-r-visual-section");
  if (!sec) return;
  sec.querySelectorAll("[data-visual-tf]").forEach((btn) => {
    const active = btn.dataset.visualTf === visualLayerState.tf;
    btn.classList.toggle("on", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  });
  sec.querySelectorAll("[data-overlay]").forEach((btn) => {
    const on = Boolean(visualLayerState.toggles[btn.dataset.overlay]);
    btn.classList.toggle("on", on);
    btn.setAttribute("aria-pressed", on ? "true" : "false");
  });

  const payload = visualLayerState.data;
  _vrSet("vr-symbol-pill", payload?.symbol || state.symbol || "—");
  _vrSet("vr-domain-pill", payload?.market_domain || visualLayerState.domain || "DATA_BLOCKED");
  _vrSet("vr-decision-badge", "AGUARDAR");

  if (!payload) {
    const isUpdating = Boolean(visualLayerState.loading && !visualLayerState.error);
    const isError = Boolean(visualLayerState.error);
    const pillText = isUpdating ? "ATUALIZANDO..." : isError ? "ERRO · INDISPONÍVEL" : "SEM DADOS";
    const statusCode = isUpdating ? "UPDATING" : isError ? "ERROR" : "INSUFFICIENT_DATA";
    const fallbackReason = isUpdating
      ? "Atualizando análise causal para " + String(state.symbol || visualLayerState.symbol || "—") + " (" + String(visualLayerState.tf) + ")..."
      : (visualLayerState.error || "Sem candles fechados suficientes para overlays causais neste recorte.");

    _vrSet("vr-quality-pill", pillText);
    _vrSet("vr-scanner-status", statusCode);
    _vrSet("vr-scan-trend", "INSUFFICIENT_DATA");
    _vrSet("vr-scan-regime", "INSUFFICIENT_DATA");
    _vrSet("vr-scan-slope", "—");
    _vrSet("vr-scan-vol", "—");
    _vrSet("vr-scan-struct", "INSUFFICIENT_DATA");
    _vrSet("vr-scan-align", "INSUFFICIENT_DATA");
    _vrSet("vr-scan-sup", "—");
    _vrSet("vr-scan-res", "—");
    _vrSet("vr-scan-qual", isError ? visualLayerState.error : statusCode);
    const empty = $("visual-layer-empty");
    if (empty) {
      empty.textContent = fallbackReason + " Decisão mantida em AGUARDAR.";
      empty.classList.remove("hidden");
    }
    const waitEl = $("vr-scan-wait");
    if (waitEl) waitEl.innerHTML = _vrListHtml([fallbackReason], "AGUARDAR");
    _vrSet("vr-exp-trace", String(visualLayerState.tf) + " · " + String(visualLayerState.domain || "DATA_BLOCKED") + " · " + statusCode);
    _vrSet("vr-exp-why", "AGUARDAR — " + fallbackReason);
    const idEl = $("vr-exp-identified");
    if (idEl) idEl.innerHTML = _vrListHtml([], isUpdating ? "Atualizando elementos..." : "Nenhum elemento confirmado.");
    const agEl = $("vr-exp-agree");
    if (agEl) agEl.innerHTML = _vrListHtml([], "Sem concordância direcional.");
    const dvEl = $("vr-exp-diverge");
    if (dvEl) dvEl.innerHTML = _vrListHtml([], "Sem divergências registradas.");
    const msEl = $("vr-exp-missing");
    if (msEl) msEl.innerHTML = _vrListHtml([fallbackReason], "Sem pendências.");
    _vrSet(
      "vr-exp-foot",
      "trace_id=AUSENTE · estado=" + statusCode
        + " · influência preditiva=DESABILITADA · REAL_ORDERS=0"
    );
    clearVisualLayerOverlays();
    return;
  }

  const cf = payload.causal_features || {};
  const dq = cf.data_quality || {};
  const r4 = cf.r4_scanner || {};
  const r5 = cf.r5_explanation || {};

  const updBadge = visualLayerState.loading ? "UPDATING" : String(payload.update_status || visualLayerState.updateStatus || dq.status || "INSUFFICIENT_DATA");
  _vrSet("vr-quality-pill", String(dq.status || "INSUFFICIENT_DATA") + " · " + updBadge + " (" + String(payload.candles_used ?? dq.closed_count ?? 0) + " fechados)");
  _vrSet("vr-scanner-status", String(r4.status || "INSUFFICIENT_DATA"));
  _vrSet("vr-scan-trend", String(r4.trend || "INSUFFICIENT_DATA"));
  _vrSet("vr-scan-regime", String(r4.market_regime || "INSUFFICIENT_DATA"));
  _vrSet("vr-scan-slope", _vrFmtBps(r4.slope_bps_per_bar));
  _vrSet("vr-scan-vol", _vrFmtBps(r4.volatility_bps));
  _vrSet("vr-scan-struct", String(r4.price_structure || "INSUFFICIENT_DATA"));
  _vrSet("vr-scan-align", String(r4.alignment_status || "INSUFFICIENT_DATA"));
  _vrSet("vr-scan-sup", _vrFmtBps(r4.nearest_support_bps));
  _vrSet("vr-scan-res", _vrFmtBps(r4.nearest_resistance_bps));
  _vrSet("vr-scan-qual", String(dq.status || "INSUFFICIENT_DATA"));

  const waitEl = $("vr-scan-wait");
  if (waitEl) waitEl.innerHTML = _vrListHtml(r4.wait_conditions, "Decisão operacional mantida em AGUARDAR.");

  _vrSet("vr-exp-trace", String(r5.timeframe || payload.timeframe) + " · " + String(r5.market_domain || payload.market_domain));
  _vrSet("vr-exp-why", String(r5.why_aguardar || "AGUARDAR — contrato operacional ativo."));
  const idEl = $("vr-exp-identified");
  if (idEl) idEl.innerHTML = _vrListHtml(r5.identified_elements, "Nenhum elemento confirmado.");
  const agEl = $("vr-exp-agree");
  if (agEl) agEl.innerHTML = _vrListHtml(r5.agreeing_elements, "Sem concordância direcional.");
  const dvEl = $("vr-exp-diverge");
  if (dvEl) dvEl.innerHTML = _vrListHtml(r5.diverging_elements, "Sem divergências registradas.");
  const msEl = $("vr-exp-missing");
  if (msEl) msEl.innerHTML = _vrListHtml([].concat(r5.missing_data || [], r5.blocking_conditions || []), "Sem pendências.");
  const tsLabel = _vrFmtTsSp(payload.data_timestamp ?? payload.observability?.data_timestamp);
  _vrSet(
    "vr-exp-foot",
    "trace_id=" + String(r5.trace_id || payload.trace_id || "AUSENTE")
      + " · candles=" + String(payload.candles_used ?? dq.closed_count ?? 0)
      + " · dados=" + tsLabel
      + " · versão=" + String(payload.calculation_version || payload.layer_version || "front-r-visual-v1")
      + " · custos=" + String(r5.cost_status || "DATA_BLOCKED")
      + " · influência preditiva=DESABILITADA · REAL_ORDERS=0"
  );

  renderVisualLayerSvg(payload);
}

window.__TITAN_VISUAL_LAYER__ = {
  getState: () => ({
    ...visualLayerState,
    abortController: null,
    toggles: { ...visualLayerState.toggles },
  }),
  setTimeframe: setVisualLayerTimeframe,
  toggleOverlay: toggleVisualOverlay,
  clearOverlays: clearVisualLayerOverlays,
  fetchNow: fetchVisualLayer,
  syncForDesk: syncVisualLayerForDesk,
  renderWithPayload: (payload) => {
    visualLayerState.data = payload;
    visualLayerState.error = null;
    visualLayerState.loading = false;
    if (payload?.timeframe) visualLayerState.tf = payload.timeframe;
    if (payload?.symbol) visualLayerState.symbol = payload.symbol;
    if (payload?.market_domain) visualLayerState.domain = payload.market_domain;
    const ts = _visualPayloadTimestamp(payload);
    visualLayerState.lastAcceptedTs = ts;
    visualLayerState.updateStatus = payload ? String(payload.update_status || "FRESH") : "UNAVAILABLE";
    renderVisualLayerPanel();
  },
};


// =============================================================================
// FRENTE AA — CENTRAL DE EVIDÊNCIAS E GOVERNANÇA (INTERNA TITAN, SEM XGLOBAL)
// =============================================================================
const evidenceCenterState = {
  loading: false,
  error: null,
  data: null,
  activeTab: "resumo",
  lastFetchedAt: null,
  requestSeq: 0,
};

function _ecEsc(val) {
  return String(val == null ? "" : val)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function evidenceCenterSectionHtml() {
  return '<section class="v2-card v2-evidence-card" id="front-aa-evidence-center" data-render-target="TITAN_INTERNAL_UI_ONLY" role="region" aria-label="Central de Evidências e Governança" aria-live="polite">'
    + '<div class="ec-head">'
    + '<div class="ec-title-group">'
    + '<h2>Central de Evidências e Governança</h2>'
    + '<span class="ec-badge ec-badge-wait" id="ec-decision-badge">DECISION: AGUARDAR</span>'
    + '<span class="ec-badge ec-badge-scope" id="ec-scope-badge">WEB INTERNO · GRATUITO · SEM XGLOBAL</span>'
    + '</div>'
    + '<div class="ec-actions">'
    + '<span class="ec-status-pill" id="ec-status-pill">CARREGANDO</span>'
    + '<button type="button" class="ec-btn" id="ec-refresh-btn" aria-label="Atualizar Central de Evidências">Atualizar</button>'
    + '</div></div>'
    + '<div class="ec-tabs" role="tablist" aria-label="Seções da Central de Evidências">'
    + '<button type="button" class="ec-tab on" role="tab" aria-selected="true" data-ec-tab="resumo">A–E Resumo Auditado</button>'
    + '<button type="button" class="ec-tab" role="tab" aria-selected="false" data-ec-tab="prontidao">Contrato &amp; Prontidão</button>'
    + '<button type="button" class="ec-tab" role="tab" aria-selected="false" data-ec-tab="frentes">Inventário B–Z</button>'
    + '</div>'
    + '<div class="ec-alert hidden" id="ec-error-box" role="alert"></div>'
    + '<div class="ec-empty hidden" id="ec-empty-box" role="status">Nenhum registro auditado disponível no momento. Nenhum número foi inventado. Decisão mantida em AGUARDAR.</div>'
    + '<div class="ec-body" id="ec-body"></div>'
    + '<div class="ec-foot" id="ec-foot">REAL_ORDERS=0 · LIVE_EXECUTION=DISABLED · HOLDOUT=FROZEN_AND_UNTOUCHED · Sem paywall ou APK</div>'
    + '</section>';
}

function setEvidenceCenterTab(tab) {
  evidenceCenterState.activeTab = tab || "resumo";
  const sec = $("front-aa-evidence-center");
  if (sec) {
    sec.querySelectorAll("[data-ec-tab]").forEach((btn) => {
      const on = btn.dataset.ecTab === evidenceCenterState.activeTab;
      btn.classList.toggle("on", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });
  }
  renderEvidenceCenterPanel();
}

async function fetchEvidenceCenter(opts = {}) {
  const seq = ++evidenceCenterState.requestSeq;
  evidenceCenterState.loading = true;
  evidenceCenterState.error = null;
  renderEvidenceCenterPanel();
  try {
    const payload = await api("/api/evidence-center");
    if (seq !== evidenceCenterState.requestSeq) return;
    evidenceCenterState.data = payload && typeof payload === "object" ? payload : null;
    evidenceCenterState.error = null;
    evidenceCenterState.loading = false;
    evidenceCenterState.lastFetchedAt = Date.now();
    renderEvidenceCenterPanel();
  } catch (err) {
    if (seq !== evidenceCenterState.requestSeq) return;
    evidenceCenterState.loading = false;
    evidenceCenterState.data = null;
    evidenceCenterState.error = String(err?.message || err || "Falha ao consultar /api/evidence-center");
    renderEvidenceCenterPanel();
  }
}

function _ecCostListHtml(title, items, badgeClass) {
  const rows = (Array.isArray(items) ? items : []).map((it) => {
    const valText = it.display != null
      ? String(it.display)
      : (it.value == null ? "UNKNOWN (nunca 0)" : String(it.value) + (it.unit ? " " + it.unit : ""));
    return '<li><b>' + _ecEsc(it.name) + ':</b> <span class="ec-mono">' + _ecEsc(valText) + '</span>'
      + (it.note ? ' <span class="ec-muted">(' + _ecEsc(it.note) + ')</span>' : '')
      + '</li>';
  }).join("");
  return '<div class="ec-cost-box"><span class="ec-cost-tag ' + badgeClass + '">' + _ecEsc(title) + '</span><ul class="ec-list">' + (rows || '<li>Sem itens registrados.</li>') + '</ul></div>';
}

function renderEvidenceCenterPanel() {
  const sec = $("front-aa-evidence-center");
  if (!sec) return;
  const pill = $("ec-status-pill");
  const errBox = $("ec-error-box");
  const emptyBox = $("ec-empty-box");
  const body = $("ec-body");
  const foot = $("ec-foot");
  const decBadge = $("ec-decision-badge");

  sec.setAttribute("aria-busy", evidenceCenterState.loading ? "true" : "false");

  if (evidenceCenterState.loading) {
    if (pill) pill.textContent = "CARREGANDO";
    if (errBox) errBox.classList.add("hidden");
    if (emptyBox) emptyBox.classList.add("hidden");
    if (body) body.innerHTML = '<div class="ec-loading">Carregando registros auditados de /api/evidence-center...</div>';
    return;
  }

  if (evidenceCenterState.error) {
    if (pill) pill.textContent = "ERRO_API";
    if (decBadge) decBadge.textContent = "DECISION: AGUARDAR";
    if (errBox) {
      errBox.textContent = "Erro ao carregar a Central de Evidências (" + evidenceCenterState.error + "). Nenhum dado foi fabricado. Decisão operacional mantida em AGUARDAR.";
      errBox.classList.remove("hidden");
    }
    if (emptyBox) emptyBox.classList.add("hidden");
    if (body) body.innerHTML = "";
    return;
  }

  const d = evidenceCenterState.data;
  const hasCore = Boolean(d && d.section_a_general_state && d.section_b_predictive_evidence && d.section_c_data_quality && d.section_d_costs && d.section_e_aguardar_reasons);
  if (!hasCore) {
    if (pill) pill.textContent = "SEM_DADOS";
    if (errBox) errBox.classList.add("hidden");
    if (emptyBox) emptyBox.classList.remove("hidden");
    if (body) body.innerHTML = "";
    return;
  }

  if (pill) pill.textContent = "AUDITADO";
  if (errBox) errBox.classList.add("hidden");
  if (emptyBox) emptyBox.classList.add("hidden");
  if (decBadge) decBadge.textContent = "DECISION: " + String(d.decision || "AGUARDAR");

  const tab = evidenceCenterState.activeTab || "resumo";
  if (tab === "prontidao") {
    const states = d.evidence_contract?.states || {};
    const stateRows = Object.entries(states).map(([k, v]) =>
      '<tr><td class="ec-mono">' + _ecEsc(k) + '</td><td><span class="ec-st ec-st-' + _ecEsc(String(v.status || "").toLowerCase()) + '">' + _ecEsc(v.status) + '</span></td><td>' + _ecEsc(v.summary) + '</td></tr>'
    ).join("");
    const rulesHtml = (d.evidence_contract?.non_equivalence_rules || []).map((r) =>
      '<li>' + _ecEsc(r.rule) + '</li>'
    ).join("");
    const matrixRows = (d.readiness_matrix || []).map((m) =>
      '<div class="ec-readiness-card">'
      + '<div class="ec-readiness-head"><b class="ec-mono">' + _ecEsc(m.dimension) + '</b><span class="ec-mono ec-cls">' + _ecEsc(m.classification) + '</span></div>'
      + '<p><b>Evidência:</b> ' + _ecEsc(m.evidence) + '</p>'
      + '<p><b>Limitações:</b> ' + _ecEsc(m.limitations) + '</p>'
      + '<p class="ec-muted"><b>Ref.:</b> ' + _ecEsc(m.reference_commit_or_date) + '</p>'
      + '</div>'
    ).join("");
    if (body) {
      body.innerHTML =
        '<div class="ec-panel">'
        + '<h3>Contrato de Evidências (7 Estados Independentes · Zero Promoção Automática)</h3>'
        + '<div class="ec-table-wrap"><table class="ec-table"><thead><tr><th>Estado</th><th>Situação</th><th>Evidência</th></tr></thead><tbody>' + stateRows + '</tbody></table></div>'
        + '<p class="ec-subttl">Regras de Não-Equivalência:</p><ul class="ec-list">' + rulesHtml + '</ul>'
        + '</div>'
        + '<div class="ec-panel">'
        + '<h3>Matriz de Prontidão (Prontidão Web ≠ Prontidão Financeira)</h3>'
        + '<div class="ec-readiness-grid">' + matrixRows + '</div>'
        + '</div>';
    }
  } else if (tab === "frentes") {
    const rows = (d.fronts_registry || []).map((f) =>
      '<tr>'
      + '<td class="ec-mono">Frente ' + _ecEsc(f.front_id) + '</td>'
      + '<td class="ec-mono">#' + _ecEsc(f.pr_number) + '</td>'
      + '<td class="ec-mono">' + _ecEsc(f.commit) + '</td>'
      + '<td>' + _ecEsc(f.domain) + '</td>'
      + '<td>' + _ecEsc(f.result) + '</td>'
      + '<td class="ec-mono">' + _ecEsc(f.approval_status) + '</td>'
      + '</tr>'
    ).join("");
    const noteF = d.fronts_historical_notes?.F ? '<p class="ec-muted"><b>Nota histórica (F):</b> ' + _ecEsc(d.fronts_historical_notes.F) + '</p>' : '';
    if (body) {
      body.innerHTML =
        '<div class="ec-panel">'
        + '<h3>Inventário Consolidado das Frentes B até Z (PR #74–#97)</h3>'
        + noteF
        + '<div class="ec-table-wrap"><table class="ec-table"><thead><tr><th>Frente</th><th>PR</th><th>Commit</th><th>Domínio</th><th>Resultado</th><th>Estado</th></tr></thead><tbody>' + rows + '</tbody></table></div>'
        + '</div>';
    }
  } else {
    const a = d.section_a_general_state;
    const b = d.section_b_predictive_evidence;
    const c = d.section_c_data_quality;
    const costs = d.section_d_costs;
    const e = d.section_e_aguardar_reasons;
    const lat = d.latency_methodological_correction || {};
    const hypRows = (b.audited_highlights || []).map((h) =>
      '<tr>'
      + '<td class="ec-mono">' + _ecEsc(h.symbol) + '</td>'
      + '<td class="ec-mono">' + _ecEsc(h.horizon) + '</td>'
      + '<td class="ec-mono">' + _ecEsc(h.ev_gross_bps) + '</td>'
      + '<td class="ec-mono">' + _ecEsc(h.ev_net_bps) + '</td>'
      + '<td class="ec-mono">[' + _ecEsc(h.ci95_low_bps) + ', ' + _ecEsc(h.ci95_high_bps) + ']</td>'
      + '<td class="ec-mono">' + _ecEsc(h.ev_lcb_95_bps) + '</td>'
      + '<td class="ec-mono">' + _ecEsc(h.positive_folds) + '/' + _ecEsc(h.n_folds) + '</td>'
      + '</tr>'
    ).join("");
    const blockers = (e.objective_blockers || []).map((x) => '<li>' + _ecEsc(x) + '</li>').join("");
    const dataLims = (c.limitations || []).map((x) => '<li>' + _ecEsc(x) + '</li>').join("");
    const cats = costs.categories || {};

    if (body) {
      body.innerHTML =
        '<div class="ec-grid">'
        + '<div class="ec-panel" id="ec-section-a">'
        + '<h3>A. Estado Geral</h3>'
        + '<div class="ec-kv-grid">'
        + '<div><span>Decisão operacional</span><b>' + _ecEsc(a.operational_decision) + '</b></div>'
        + '<div><span>Segurança</span><b>' + _ecEsc(a.security_status) + '</b></div>'
        + '<div><span>Último commit auditado</span><b class="ec-mono">' + _ecEsc(String(a.last_audited_commit || "").slice(0, 12)) + '</b></div>'
        + '<div><span>Testes técnicos</span><b>' + _ecEsc(a.tests_status) + '</b></div>'
        + '<div><span>Validação econômica</span><b>' + _ecEsc(a.economic_validation_status) + '</b></div>'
        + '</div></div>'

        + '<div class="ec-panel" id="ec-section-e">'
        + '<h3>E. Motivos de AGUARDAR</h3>'
        + '<p class="ec-warn-line">Critérios de aprovação: <b>' + _ecEsc(e.approval_criteria_passed) + '/' + _ecEsc(e.approval_criteria_total) + ' atendidos</b> · <b>' + _ecEsc(e.approval_criteria_failed) + ' reprovados</b></p>'
        + '<ul class="ec-list">' + blockers + '</ul>'
        + '</div>'
        + '</div>'

        + '<div class="ec-panel" id="ec-section-b">'
        + '<h3>B. Evidência Preditiva (24 Hipóteses Auditadas)</h3>'
        + '<div class="ec-kpi-strip">'
        + '<span>Avaliadas: <b>' + _ecEsc(b.hypotheses_evaluated) + '</b></span>'
        + '<span>Aprovadas: <b>' + _ecEsc(b.hypotheses_approved) + '</b></span>'
        + '<span>Rejeitadas: <b>' + _ecEsc(b.hypotheses_rejected) + '</b></span>'
        + '<span>EV_LCB_95 &gt; 0: <b>' + _ecEsc(b.ev_lcb_95_positive_count) + '/24</b></span>'
        + '<span>BH/FDR: <b>' + _ecEsc(b.bh_fdr_approved_count) + '/24</b></span>'
        + '<span>Bonferroni: <b>' + _ecEsc(b.bonferroni_approved_count) + '/24</b></span>'
        + '<span>Folds positivos: <b>' + _ecEsc(b.positive_folds_count) + '/' + _ecEsc(b.total_folds_evaluated) + '</b></span>'
        + '</div>'
        + '<p class="ec-muted">' + _ecEsc(b.directional_vs_volatility_note) + '</p>'
        + '<div class="ec-table-wrap"><table class="ec-table"><thead><tr><th>Ativo</th><th>Hor.</th><th>EV Bruto</th><th>EV Líq.</th><th>IC95% (bps)</th><th>EV_LCB_95</th><th>Folds</th></tr></thead><tbody>' + hypRows + '</tbody></table></div>'
        + '</div>'

        + '<div class="ec-grid">'
        + '<div class="ec-panel" id="ec-section-c">'
        + '<h3>C. Qualidade dos Dados</h3>'
        + '<div class="ec-kv-grid">'
        + '<div><span>Cobertura</span><b>' + _ecEsc(c.historical_coverage) + '</b></div>'
        + '<div><span>OBSERVED / STALE</span><b class="ec-mono">' + _ecEsc(c.bars_observed) + ' / ' + _ecEsc(c.bars_stale) + '</b></div>'
        + '<div><span>MISSING / INVALID</span><b class="ec-mono">' + _ecEsc(c.bars_missing) + ' / ' + _ecEsc(c.bars_invalid) + '</b></div>'
        + '<div><span>Domínio / Cutoff</span><b class="ec-mono">' + _ecEsc(c.domain) + ' · ' + _ecEsc(c.cutoff) + '</b></div>'
        + '<div><span>Origem</span><b>' + _ecEsc(c.source) + '</b></div>'
        + '<div><span>Causalidade (MAX_ABS_DIFF)</span><b class="ec-mono">' + _ecEsc(c.causality_max_abs_diff) + '</b></div>'
        + '</div>'
        + '<ul class="ec-list">' + dataLims + '</ul>'
        + '</div>'

        + '<div class="ec-panel" id="ec-section-d">'
        + '<h3>D. Custos (UNKNOWN nunca exibido como 0)</h3>'
        + '<p class="ec-muted"><b>Convenção spread:</b> ' + _ecEsc(costs.spread_convention) + '</p>'
        + _ecCostListHtml("KNOWN", cats.KNOWN, "ec-tag-known")
        + _ecCostListHtml("OBSERVED", cats.OBSERVED, "ec-tag-obs")
        + _ecCostListHtml("DERIVED", cats.DERIVED, "ec-tag-der")
        + _ecCostListHtml("UNKNOWN", cats.UNKNOWN, "ec-tag-unk")
        + _ecCostListHtml("UNAVAILABLE", cats.UNAVAILABLE, "ec-tag-unav")
        + '</div>'
        + '</div>'

        + '<div class="ec-panel" id="ec-latency-correction">'
        + '<h3>Esclarecimento Metodológico da Latência (Frente AA sobre Frente Z)</h3>'
        + '<div class="ec-kpi-strip">'
        + '<span>latency_measurement_status: <b class="ec-mono">' + _ecEsc(lat.latency_measurement_status) + '</b></span>'
        + '<span>tested_discrete_delays: <b class="ec-mono">[' + _ecEsc((lat.tested_discrete_delays || []).join(", ")) + ']</b></span>'
        + '<span>all_tested_delay_scenarios_economically_negative: <b class="ec-mono">' + _ecEsc(String(lat.all_tested_delay_scenarios_economically_negative)) + '</b></span>'
        + '<span>continuous_latency_threshold: <b class="ec-mono">' + _ecEsc(lat.continuous_latency_threshold) + '</b></span>'
        + '</div>'
        + '<p class="ec-muted">' + _ecEsc(lat.explanation) + '</p>'
        + '</div>';
    }
  }

  if (foot) {
    foot.textContent = "versão=" + String(d.center_version || "1.0.0-front-aa")
      + " · REAL_ORDERS=" + String(d.lock_state?.REAL_ORDERS ?? 0)
      + " · LIVE_EXECUTION=" + String(d.lock_state?.LIVE_EXECUTION || "DISABLED")
      + " · HOLDOUT=" + String(d.lock_state?.HOLDOUT || "FROZEN_AND_UNTOUCHED")
      + " · XGLOBAL_DEPENDENCY_ENABLED=False · Gratuito/Web";
  }
}

const execSafetyState = {
  loading: false,
  error: null,
  execData: null,
  opsData: null,
  requestSeq: 0,
};

function execSafetySectionHtml() {
  return '<section class="v2-card v2-exec-safety-card" id="titan-exec-safety-card" data-render-target="TITAN_INTERNAL_UI_ONLY" role="region" aria-label="Segurança Operacional e Motor de Execução" aria-live="polite">'
    + '<div class="es-head">'
    + '<div><b>Segurança Operacional &amp; Motor de Execução</b><span class="k es-sub">Somente leitura · REAL_ORDERS=0 · Sem botões de ordem real</span></div>'
    + '<button type="button" id="exec-safety-refresh-btn" class="ec-refresh">Atualizar</button>'
    + '</div>'
    + '<div id="exec-safety-error" class="ec-alert hidden"></div>'
    + '<div id="exec-safety-badges" class="es-grid">'
    + '<div class="es-item ok"><span class="k">Sistema</span><b>Disponível</b></div>'
    + '<div class="es-item locked"><span class="k">Execução</span><b>Bloqueada (REAL_ORDERS=0)</b></div>'
    + '<div class="es-item info"><span class="k">Homologação</span><b>Validada (Simulador)</b></div>'
    + '<div class="es-item info"><span class="k">Operação</span><b>Simulada · Sem corretora</b></div>'
    + '<div class="es-item ok"><span class="k">Kill switch</span><b>Inativo</b></div>'
    + '<div class="es-item ok"><span class="k">Reconciliação</span><b>Íntegra</b></div>'
    + '<div class="es-item locked"><span class="k">Segurança</span><b>PasswordGate + 4 headers</b></div>'
    + '<div class="es-item info"><span class="k">Persistência</span><b>SQLite WAL · /data</b></div>'
    + '</div>'
    + '<p class="es-meta" id="exec-safety-meta">Carregando telemetria sob demanda de /api/engine/status e /api/ops-diagnostics...</p>'
    + '</section>';
}

async function fetchExecSafetyStatus(opts = {}) {
  const seq = ++execSafetyState.requestSeq;
  execSafetyState.loading = true;
  renderExecSafetyPanel();
  try {
    const [execRes, opsRes] = await Promise.allSettled([
      api("/api/engine/status"),
      api("/api/ops-diagnostics"),
    ]);
    if (seq !== execSafetyState.requestSeq) return;
    execSafetyState.loading = false;
    execSafetyState.execData = execRes.status === "fulfilled" ? execRes.value : null;
    execSafetyState.opsData = opsRes.status === "fulfilled" ? opsRes.value : null;
    if (!execSafetyState.execData && !execSafetyState.opsData) {
      execSafetyState.error = "Falha ao consultar /api/engine/status e /api/ops-diagnostics";
    } else {
      execSafetyState.error = null;
    }
    renderExecSafetyPanel();
  } catch (err) {
    if (seq !== execSafetyState.requestSeq) return;
    execSafetyState.loading = false;
    execSafetyState.error = String(err?.message || err || "Erro ao consultar diagnósticos");
    renderExecSafetyPanel();
  }
}

function renderExecSafetyPanel() {
  const sec = $("titan-exec-safety-card");
  if (!sec) return;
  sec.setAttribute("aria-busy", execSafetyState.loading ? "true" : "false");
  const errBox = $("exec-safety-error");
  const grid = $("exec-safety-badges");
  const meta = $("exec-safety-meta");

  if (errBox) {
    if (execSafetyState.error) {
      errBox.textContent = "Erro nos diagnósticos operacionais (" + execSafetyState.error + "). Travas mantidas em REAL_ORDERS=0 e DECISION=AGUARDAR.";
      errBox.classList.remove("hidden");
    } else {
      errBox.classList.add("hidden");
    }
  }

  const ex = execSafetyState.execData;
  const ops = execSafetyState.opsData;
  if (!ex && !ops) return;

  const sysOk = (ex ? ex.system_available !== false : true) && (ops ? ops.service_status === "healthy" : true);
  const execBlocked = ex ? ex.execution_blocked !== false : true;
  const homolOk = ex ? ex.homologation_ready !== false : true;
  const simOnly = ex ? ex.simulated_operation_only !== false : true;
  const ksActive = ex ? ex.kill_switch_active === true : false;
  const reconBad = ex ? ex.reconciliation_mismatch === true : false;
  const secStatus = ex?.security_status || "HARDENED_LOCKED";
  const volPct = ops?.volume?.usage_pct != null ? Number(ops.volume.usage_pct).toFixed(2) + "%" : "—";
  const walMode = String(ops?.database?.journal_mode || ex?.sqlite_journal_mode || "wal").toUpperCase();
  const auditEvents = ex?.total_audit_events ?? 0;
  const chainOk = ex ? ex.event_chain_valid !== false : true;

  if (grid) {
    grid.innerHTML = ''
      + '<div class="es-item ' + (sysOk ? 'ok' : 'warn') + '"><span class="k">Sistema</span><b>' + (sysOk ? 'Disponível' : 'Degradado') + '</b></div>'
      + '<div class="es-item locked"><span class="k">Execução</span><b>' + (execBlocked ? 'Bloqueada (REAL_ORDERS=0)' : 'Verificar') + '</b></div>'
      + '<div class="es-item ' + (homolOk ? 'info' : 'warn') + '"><span class="k">Homologação</span><b>' + (homolOk ? 'Validada (Simulador)' : 'Pendente') + '</b></div>'
      + '<div class="es-item info"><span class="k">Operação</span><b>' + (simOnly ? 'Simulada · Sem corretora' : 'Verificar') + '</b></div>'
      + '<div class="es-item ' + (ksActive ? 'danger' : 'ok') + '"><span class="k">Kill switch</span><b>' + (ksActive ? 'ACIONADO' : 'Inativo (Pronto)') + '</b></div>'
      + '<div class="es-item ' + (reconBad ? 'danger' : 'ok') + '"><span class="k">Reconciliação</span><b>' + (reconBad ? 'FALHA DETECTADA' : 'Íntegra') + '</b></div>'
      + '<div class="es-item ' + (chainOk ? 'locked' : 'danger') + '"><span class="k">Segurança</span><b>' + _ecEsc(secStatus) + '</b></div>'
      + '<div class="es-item ok"><span class="k">Persistência</span><b>SQLite ' + _ecEsc(walMode) + ' · /data ' + _ecEsc(volPct) + '</b></div>';
  }

  if (meta) {
    meta.textContent = "modo=" + String(ex?.mode || "BLOCKED_PRODUCTION")
      + " · adaptador=" + String(ex?.adapter_name || "blocked_live_adapter")
      + " · cadeia_auditoria=" + (chainOk ? "OK" : "ALERTA") + " (" + auditEvents + " eventos)"
      + " · auto_delete=false · DECISION=AGUARDAR";
  }
}

window.__TITAN_EVIDENCE_CENTER__ = {
  getState: () => ({ ...evidenceCenterState }),
  fetchNow: fetchEvidenceCenter,
  setTab: setEvidenceCenterTab,
  renderWithPayload: (payload) => {
    evidenceCenterState.data = payload;
    evidenceCenterState.error = null;
    evidenceCenterState.loading = false;
    renderEvidenceCenterPanel();
  },
  renderError: (msg) => {
    evidenceCenterState.data = null;
    evidenceCenterState.error = String(msg || "Erro de API");
    evidenceCenterState.loading = false;
    renderEvidenceCenterPanel();
  },
};

bootRoute();
refresh().catch(() => render());
let polling = false;
let refreshTimer = null;
function scheduleStateRefresh() {
  if (refreshTimer) return;
  refreshTimer = setTimeout(() => {
    refreshTimer = null;
    refresh().catch(() => {});
  }, 1000);
}
function startPoll() {
  if (polling) return;
  polling = true;
  setInterval(() => { if (!state.streamUp) refresh().catch(() => {}); }, 1000);
}
let streamAttempt = 0;
let streamSocket = null;
let streamRetryTimer = null;
let streamRetryMs = 1000;
const STREAM_RETRY_MIN_MS = 1000;
const STREAM_RETRY_MAX_MS = 15000;
function scheduleStreamReconnect() {
  if (streamRetryTimer) return;
  const delay = streamRetryMs;
  streamRetryMs = Math.min(streamRetryMs * 2, STREAM_RETRY_MAX_MS);
  streamRetryTimer = setTimeout(connectStream, delay);
}
function connectStream() {
  const attempt = ++streamAttempt;
  if (streamRetryTimer) {
    clearTimeout(streamRetryTimer);
    streamRetryTimer = null;
  }
  if (streamSocket) {
    try { streamSocket.onclose = null; streamSocket.onerror = null; streamSocket.close(); } catch (err) { /* socket já fechado */ }
    streamSocket = null;
  }
  let socket;
  try { socket = new WebSocket(streamUrl()); } catch (err) { startPoll(); scheduleStreamReconnect(); return; }
  streamSocket = socket;
  socket.onopen = () => {
    if (attempt !== streamAttempt) return;
    state.streamUp = true;
    streamRetryMs = STREAM_RETRY_MIN_MS;
  };
  socket.onmessage = (event) => {
    if (attempt !== streamAttempt) return;
    let msg;
    try { msg = JSON.parse(event.data); } catch (err) { return; }
    if (msg.type === "tick") { onTick(msg); return; }
    scheduleStateRefresh();
  };
  socket.onerror = () => {
    if (attempt !== streamAttempt) return;
    try { socket.close(); } catch (err) { /* socket já fechado */ }
  };
  socket.onclose = () => {
    if (attempt !== streamAttempt) return;
    streamSocket = null;
    state.streamUp = false;
    startPoll();
    scheduleStreamReconnect();
  };
}
connectStream();
connectPriceFeed();
window.__titanFeed = feedLog;
setInterval(paintLiveBadge, 250);
setInterval(() => {
  if (state.view !== "operar") return;
  fetch("/api/heartbeat").catch(() => {});
}, 20000);
const LOADED_VERSION = document.querySelector('meta[name="titan-version"]')?.content || "";
function showUpdatedToast() {
  if (sessionStorage.getItem("titan.updated") !== "1") return;
  sessionStorage.removeItem("titan.updated");
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.textContent = "Atualizado";
  document.body.appendChild(toast);
  setTimeout(() => toast.remove(), 2200);
}
function reloadForUpdate() {
  if (sessionStorage.getItem("titan.reloading") === "1") return;
  sessionStorage.setItem("titan.reloading", "1");
  sessionStorage.setItem("titan.updated", "1");
  location.reload();
}
async function checkAppVersion() {
  if (!LOADED_VERSION) return;
  try {
    const response = await fetch("/api/version", { cache: "no-store" });
    if (!response.ok) return;
    const data = await response.json();
    if (data.commit && data.commit !== LOADED_VERSION) reloadForUpdate();
  } catch (err) { /* offline: fica na versão em cache */ }
}
const justReloaded = sessionStorage.getItem("titan.reloading") === "1";
sessionStorage.removeItem("titan.reloading");
showUpdatedToast();
checkAppVersion();
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") checkAppVersion();
});
setInterval(checkAppVersion, 60000);
if ("serviceWorker" in navigator) {
  let refreshing = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (refreshing || justReloaded) return;
    refreshing = true;
    reloadForUpdate();
  });
  navigator.serviceWorker.register("/sw.js?v=" + encodeURIComponent(LOADED_VERSION || "dev")).catch(() => {});
}
