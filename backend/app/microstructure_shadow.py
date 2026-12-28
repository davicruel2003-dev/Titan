"""Coletor sombra de microestrutura ao vivo (CVD + OBI + spread) — custo R$ 0.

Somente leitura de APIs públicas gratuitas (Kraken -> Coinbase -> Binance), sem chaves.
Todas as features são estritamente causais: nada com timestamp > captured_at_ms entra.
A avaliação é prospectiva e somente sombra: DECISION=AGUARDAR, REAL_ORDERS=0,
shadow_only=True, synthetic_data=False. Nunca envia ordens.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import sqlite3
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("titan.microstructure_shadow")

DOMAIN = "CRYPTO_SPOT"
SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT")
_KRAKEN_PAIR = {"BTCUSDT": "XBTUSD", "ETHUSDT": "ETHUSD", "SOLUSDT": "SOLUSD", "XRPUSDT": "XRPUSD", "ADAUSDT": "ADAUSD"}
_COINBASE_PRODUCT = {"BTCUSDT": "BTC-USD", "ETHUSDT": "ETH-USD", "SOLUSDT": "SOL-USD", "XRPUSDT": "XRP-USD", "ADAUSDT": "ADA-USD"}

HORIZONS_MIN: tuple[int, ...] = (1, 5, 15)
PAYOUT_85 = 0.85
BREAKEVEN_HIT_RATE = 1.0 / (1.0 + PAYOUT_85)  # 0.54054...
TARGET_PROFITABLE_HIT_RATE = 0.58
TARGET_MIN_SAMPLES = 30
GATE_MIN_SAMPLES = 20
Z95 = 1.959963984540054

OBI_THRESHOLD = 0.20
AGGRESSOR_THRESHOLD = 0.15
MAX_SPREAD_BPS = 5.0

# Limiares mínimos reais de força para confluência HIGH / SNIPER (evita disparo com +0,01)
SNIPER_MIN_OBI_L1 = 0.15
SNIPER_MIN_OBI_L5 = 0.15
SNIPER_MIN_AGGRESSOR_60S = 0.15
SNIPER_MIN_AGGRESSOR_300S = 0.10
SNIPER_MIN_MICROPRICE_BPS = 0.05

# Deduplicação e filtro causal de gráfico no Modo Sniper
SNIPER_SYMBOL_COOLDOWN_MS = 300_000
SNIPER_CORRELATED_WINDOW_MS = 300_000
SNIPER_CHART_MIN_CANDLES = 20
SNIPER_POST_JUMP_BAR_MULT = 2.2
SNIPER_POST_JUMP_MID_MULT = 1.8
DEFAULT_PAYOUT_SOURCE = "ASSUMPTION_85_SHADOW_ONLY"

COLLECT_INTERVAL_S = 30.0
HTTP_TIMEOUT_S = 6.0
CYCLE_BUDGET_S = 25.0
SCORE_TOLERANCE_MS = 120_000
PRICE_MAX_STALENESS_MS = 120_000

SHADOW_UP = "SHADOW_UP"
SHADOW_DOWN = "SHADOW_DOWN"
SHADOW_ABSTAIN = "SHADOW_ABSTAIN"

HttpGet = Callable[[str], Any]


def collector_enabled() -> bool:
    """Coletor público sombra (R$ 0) ligado por padrão em produção, inclusive com TITAN_CONNECT=0.

    TITAN_CONNECT controla apenas a execução em corretoras reais; os dados públicos de sombra
    continuam sendo coletados 24/7. Desligado automaticamente durante pytest
    (PYTEST_CURRENT_TEST ou pytest carregado) ou com TITAN_MICROSTRUCTURE_COLLECTOR=0.
    """
    import sys

    flag = os.environ.get("TITAN_MICROSTRUCTURE_COLLECTOR", "").strip().lower()
    if flag in {"0", "off", "false", "no"}:
        return False
    if "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules:
        return False
    return True


def resolve_microstructure_db_path(data_dir: str | Path) -> Path:
    override = os.environ.get("TITAN_MICROSTRUCTURE_DB", "").strip()
    if override:
        return Path(override)
    shadow = os.environ.get("TITAN_SHADOW_DB", "").strip()
    if shadow:
        return Path(shadow)
    data = Path("/data")
    if data.is_dir() and os.access(data, os.W_OK):
        return data / "shadow_learning.db"
    return Path(data_dir) / "shadow_learning.db"


def _default_http_get(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "TITAN-microstructure-shadow/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _f(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


# ---------------------------------------------------------------------------
# Parsers (normalizam para bids/asks [(price, qty, ts_ms|None)] e trades)
# ---------------------------------------------------------------------------


def _levels(raw: Any, ts_index: int | None) -> list[tuple[float, float, int | None]]:
    out: list[tuple[float, float, int | None]] = []
    if not isinstance(raw, list):
        return out
    for lvl in raw:
        if not isinstance(lvl, (list, tuple)) or len(lvl) < 2:
            continue
        p, q = _f(lvl[0]), _f(lvl[1])
        if p is None or q is None or p <= 0 or q < 0:
            continue
        ts = None
        if ts_index is not None and len(lvl) > ts_index:
            t = _f(lvl[ts_index])
            ts = int(round(t * 1000)) if t is not None else None
        out.append((p, q, ts))
    return out


def parse_kraken_depth(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("KRAKEN_DEPTH_ERROR")
    books = [v for v in (payload.get("result") or {}).values() if isinstance(v, dict)]
    if not books:
        raise ValueError("KRAKEN_DEPTH_EMPTY")
    return {"bids": _levels(books[0].get("bids"), 2), "asks": _levels(books[0].get("asks"), 2), "source": "KRAKEN_PUBLIC_DEPTH"}


def parse_kraken_trades(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("KRAKEN_TRADES_ERROR")
    rows = [v for k, v in (payload.get("result") or {}).items() if k != "last" and isinstance(v, list)]
    if not rows:
        raise ValueError("KRAKEN_TRADES_EMPTY")
    out = []
    for r in rows[0]:
        if not isinstance(r, list) or len(r) < 4:
            continue
        p, q, t = _f(r[0]), _f(r[1]), _f(r[2])
        side = str(r[3]).lower()
        if p is None or q is None or t is None or q < 0 or side not in {"b", "s"}:
            continue
        out.append({"price": p, "qty": q, "ts_ms": int(round(t * 1000)), "aggressor": "buy" if side == "b" else "sell"})
    return out


def parse_coinbase_book(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or "bids" not in payload or "asks" not in payload:
        raise ValueError("COINBASE_BOOK_ERROR")
    return {"bids": _levels(payload.get("bids"), None), "asks": _levels(payload.get("asks"), None), "source": "COINBASE_PUBLIC_BOOK"}


def _iso_to_ms(value: Any) -> int | None:
    try:
        text = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(round(dt.timestamp() * 1000))
    except (TypeError, ValueError):
        return None


def parse_coinbase_trades(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ValueError("COINBASE_TRADES_ERROR")
    out = []
    for r in payload:
        if not isinstance(r, dict):
            continue
        p, q, t = _f(r.get("price")), _f(r.get("size")), _iso_to_ms(r.get("time"))
        maker = str(r.get("side", "")).lower()
        if p is None or q is None or t is None or q < 0 or maker not in {"buy", "sell"}:
            continue
        # Coinbase informa o lado do MAKER: maker "sell" => agressor comprador.
        out.append({"price": p, "qty": q, "ts_ms": t, "aggressor": "buy" if maker == "sell" else "sell"})
    return out


def parse_binance_depth(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or "bids" not in payload or "asks" not in payload:
        raise ValueError("BINANCE_DEPTH_ERROR")
    return {"bids": _levels(payload.get("bids"), None), "asks": _levels(payload.get("asks"), None), "source": "BINANCE_PUBLIC_DEPTH"}


def parse_binance_trades(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ValueError("BINANCE_TRADES_ERROR")
    out = []
    for r in payload:
        if not isinstance(r, dict):
            continue
        p, q, t = _f(r.get("price")), _f(r.get("qty")), _f(r.get("time"))
        if p is None or q is None or t is None or q < 0:
            continue
        buyer_maker = bool(r.get("isBuyerMaker"))
        out.append({"price": p, "qty": q, "ts_ms": int(t), "aggressor": "sell" if buyer_maker else "buy"})
    return out


def _sources(symbol: str):
    kp, cp = _KRAKEN_PAIR[symbol], _COINBASE_PRODUCT[symbol]
    return (
        ("kraken", f"https://api.kraken.com/0/public/Depth?pair={kp}&count=10", parse_kraken_depth,
         f"https://api.kraken.com/0/public/Trades?pair={kp}", parse_kraken_trades),
        ("coinbase", f"https://api.exchange.coinbase.com/products/{cp}/book?level=2", parse_coinbase_book,
         f"https://api.exchange.coinbase.com/products/{cp}/trades?limit=1000", parse_coinbase_trades),
        ("binance", f"https://data-api.binance.vision/api/v3/depth?symbol={symbol}&limit=10", parse_binance_depth,
         f"https://data-api.binance.vision/api/v3/trades?symbol={symbol}&limit=1000", parse_binance_trades),
    )


def fetch_public_microstructure(symbol: str, *, http_get: HttpGet | None = None) -> tuple[dict[str, Any], list[dict[str, Any]], str, list[dict[str, str]]]:
    """Livro + trades públicos reais com failover Kraken -> Coinbase -> Binance (mesma fonte para ambos)."""
    if symbol not in SYMBOLS:
        raise ValueError("SYMBOL_NOT_IN_PUBLIC_SPOT_UNIVERSE")
    getter = http_get or _default_http_get
    errors: list[dict[str, str]] = []
    for name, book_url, book_parser, trades_url, trades_parser in _sources(symbol):
        try:
            book = book_parser(getter(book_url))
            trades = trades_parser(getter(trades_url))
            if not book["bids"] or not book["asks"]:
                raise ValueError("EMPTY_BOOK")
            return book, trades, name, errors
        except Exception as exc:  # isolamento: tenta a próxima fonte pública
            errors.append({"source": name, "error": type(exc).__name__ + ": " + str(exc)[:120]})
    raise RuntimeError("ALL_PUBLIC_SOURCES_FAILED " + json.dumps(errors))


# ---------------------------------------------------------------------------
# Features causais
# ---------------------------------------------------------------------------


def _causal_levels(levels: list[tuple[float, float, int | None]], captured_at_ms: int, *, reverse: bool) -> list[tuple[float, float]]:
    kept = [(p, q) for p, q, ts in levels if ts is None or ts <= captured_at_ms]
    kept.sort(key=lambda x: x[0], reverse=reverse)
    return kept


def _imbalance(bids: list[tuple[float, float]], asks: list[tuple[float, float]], n: int, weighted: bool) -> float | None:
    b = bids[:n]
    a = asks[:n]
    if not b or not a:
        return None
    if weighted:
        bq = sum(q / (i + 1) for i, (_, q) in enumerate(b))
        aq = sum(q / (i + 1) for i, (_, q) in enumerate(a))
    else:
        bq = sum(q for _, q in b)
        aq = sum(q for _, q in a)
    tot = bq + aq
    if tot <= 0:
        return 0.0
    return (bq - aq) / tot


def book_features(book: dict[str, Any], captured_at_ms: int) -> dict[str, float | None]:
    bids = _causal_levels(book.get("bids") or [], captured_at_ms, reverse=True)
    asks = _causal_levels(book.get("asks") or [], captured_at_ms, reverse=False)
    out: dict[str, float | None] = {
        "mid_price": None, "best_bid": None, "best_ask": None, "spread_bps": None,
        "obi_l1": None, "obi_l5": None, "obi_l10": None, "microprice_offset_bps": None,
    }
    if not bids or not asks:
        return out
    bid1, bq1 = bids[0]
    ask1, aq1 = asks[0]
    if ask1 < bid1:
        return out  # livro cruzado: descarta
    mid = (bid1 + ask1) / 2.0
    out["best_bid"], out["best_ask"], out["mid_price"] = bid1, ask1, mid
    out["spread_bps"] = (ask1 - bid1) / mid * 10000.0
    out["obi_l1"] = _imbalance(bids, asks, 1, weighted=False)
    out["obi_l5"] = _imbalance(bids, asks, 5, weighted=True)
    out["obi_l10"] = _imbalance(bids, asks, 10, weighted=True)
    if bq1 + aq1 > 0:
        micro = (ask1 * bq1 + bid1 * aq1) / (bq1 + aq1)
        out["microprice_offset_bps"] = (micro - mid) / mid * 10000.0
    else:
        out["microprice_offset_bps"] = 0.0
    return out


def trade_flow_features(trades: list[dict[str, Any]], captured_at_ms: int) -> dict[str, float | int | None]:
    out: dict[str, float | int | None] = {}
    causal = [t for t in trades if int(t["ts_ms"]) <= captured_at_ms]
    for window_s in (60, 300):
        lo = captured_at_ms - window_s * 1000
        sel = [t for t in causal if int(t["ts_ms"]) >= lo]
        buy = sum(float(t["qty"]) for t in sel if t["aggressor"] == "buy")
        sell = sum(float(t["qty"]) for t in sel if t["aggressor"] == "sell")
        out[f"cvd_{window_s}s"] = buy - sell
        out[f"aggressor_imbalance_{window_s}s"] = (buy - sell) / (buy + sell) if (buy + sell) > 0 else 0.0
        out[f"trades_{window_s}s"] = len(sel)
    out["trade_intensity_60s"] = float(out["trades_60s"] or 0) / 60.0
    # Cobertura: o trade mais antigo recebido; se for posterior a captured-300s a janela de 300s pode estar truncada.
    out["trades_oldest_ts_ms"] = min((int(t["ts_ms"]) for t in trades), default=None)
    return out


def compute_features(book: dict[str, Any], trades: list[dict[str, Any]], captured_at_ms: int) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    feats.update(book_features(book, captured_at_ms))
    feats.update(trade_flow_features(trades, captured_at_ms))
    return feats


def aligned_signal(
    feats: dict[str, Any],
    *,
    obi_threshold: float = OBI_THRESHOLD,
    aggressor_threshold: float = AGGRESSOR_THRESHOLD,
    max_spread_bps: float = MAX_SPREAD_BPS,
) -> str:
    """obi_cvd_aligned: SHADOW_UP se OBI e fluxo agressor ambos positivos e fortes com spread apertado."""
    obi = feats.get("obi_l5")
    agg = feats.get("aggressor_imbalance_60s")
    spread = feats.get("spread_bps")
    if obi is None or agg is None or spread is None or feats.get("mid_price") is None:
        return SHADOW_ABSTAIN
    if spread > max_spread_bps or spread < 0:
        return SHADOW_ABSTAIN
    if obi >= obi_threshold and agg >= aggressor_threshold:
        return SHADOW_UP
    if obi <= -obi_threshold and agg <= -aggressor_threshold:
        return SHADOW_DOWN
    return SHADOW_ABSTAIN


def direction_of(signal: str) -> str | None:
    if signal == SHADOW_UP:
        return "CALL"
    if signal == SHADOW_DOWN:
        return "PUT"
    return None


# ---------------------------------------------------------------------------
# Estatística
# ---------------------------------------------------------------------------


def wilson_bounds_95(hits: int, n: int, z: float = Z95) -> tuple[float | None, float | None]:
    if n <= 0:
        return None, None
    p = hits / n
    denom = 1.0 + z * z / n
    center = p + z * z / (2.0 * n)
    margin = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n))
    return max(0.0, (center - margin) / denom), min(1.0, (center + margin) / denom)


def metric_block(hits: int, losses: int, ties: int = 0) -> dict[str, Any]:
    n = hits + losses
    rate = hits / n if n else None
    lcb, ucb = wilson_bounds_95(hits, n)
    return {
        "hits": hits,
        "losses": losses,
        "ties": ties,
        "total": n,
        "hit_rate": None if rate is None else round(rate, 6),
        "wilson_lcb_95": None if lcb is None else round(lcb, 6),
        "wilson_ucb_95": None if ucb is None else round(ucb, 6),
        "ev_at_85_payout": None if rate is None else round(rate * PAYOUT_85 - (1.0 - rate), 6),
        "breakeven_hit_rate": round(BREAKEVEN_HIT_RATE, 6),
        "target_profitable_hit_rate": TARGET_PROFITABLE_HIT_RATE,
        "meets_breakeven": bool(lcb is not None and lcb >= BREAKEVEN_HIT_RATE),
        "meets_58_target": bool(rate is not None and rate >= TARGET_PROFITABLE_HIT_RATE and n >= TARGET_MIN_SAMPLES),
    }


def direction_gate_state(call: dict[str, Any], put: dict[str, Any]) -> dict[str, Any]:
    """Gate direcional independente: suprime só a direção comprovadamente fraca ao vivo.

    Uma direção é suprimida quando tem n >= GATE_MIN_SAMPLES e seu Wilson UCB 95% fica
    abaixo do breakeven de 85% (não consegue ser lucrativa nem no melhor caso plausível).
    """
    out: dict[str, Any] = {}
    for name, m in (("CALL", call), ("PUT", put)):
        n = int(m.get("total") or 0)
        ucb = m.get("wilson_ucb_95")
        suppressed = bool(n >= GATE_MIN_SAMPLES and ucb is not None and ucb < BREAKEVEN_HIT_RATE)
        out[name] = {
            "released": not suppressed,
            "reason": "SUPPRESSED_UCB_BELOW_BREAKEVEN" if suppressed else ("COLLECTING_EVIDENCE" if n < GATE_MIN_SAMPLES else "NOT_PROVEN_WEAK"),
            "n": n,
            "hit_rate": m.get("hit_rate"),
            "meets_58_target": m.get("meets_58_target"),
        }
    return out


def apply_direction_gate(signal: str, gates: dict[str, Any]) -> str:
    d = direction_of(signal)
    if d is None:
        return SHADOW_ABSTAIN
    return signal if gates.get(d, {}).get("released", True) else SHADOW_ABSTAIN


CONFLUENCE_FACTOR_NAMES: tuple[str, ...] = (
    "obi_l1", "obi_l5", "aggressor_imbalance_60s", "aggressor_imbalance_300s", "tight_spread", "microprice_offset_bps",
)


_CONFLUENCE_MIN_STRENGTH: tuple[tuple[str, float], ...] = (
    ("obi_l1", SNIPER_MIN_OBI_L1),
    ("obi_l5", SNIPER_MIN_OBI_L5),
    ("aggressor_imbalance_60s", SNIPER_MIN_AGGRESSOR_60S),
    ("aggressor_imbalance_300s", SNIPER_MIN_AGGRESSOR_300S),
    ("microprice_offset_bps", SNIPER_MIN_MICROPRICE_BPS),
)


def confluence_priority(feats: dict[str, Any], raw_signal: str) -> dict[str, Any]:
    """Confluência multifator estritamente causal com limiares mínimos reais de força.

    Conta, para CALL e para PUT separadamente, quantos dos 6 fatores superam o limiar mínimo
    de força naquela direção (evitando disparos com desequilíbrio residual tipo +0,01):
    obi_l1 >= 0.15, obi_l5 >= 0.15, aggressor_imbalance_60s >= 0.15,
    aggressor_imbalance_300s >= 0.10, microprice_offset_bps >= 0.05 bps e spread <= 5 bps.
    Também reporta os 4 grupos independentes (book_imbalance, flow_60s, flow_300s, tight_spread)
    para evitar redundância enganosa entre fatores de topo de livro.
    """
    spread = feats.get("spread_bps")
    tight = spread is not None and 0 <= float(spread) <= MAX_SPREAD_BPS

    def _count(sign: float) -> tuple[int, list[str], list[str]]:
        aligned: list[str] = []
        for name, min_val in _CONFLUENCE_MIN_STRENGTH:
            v = feats.get(name)
            if v is not None and sign * float(v) >= min_val:
                aligned.append(name)
        if tight:
            aligned.append("tight_spread")
        groups: list[str] = []
        if {"obi_l1", "obi_l5", "microprice_offset_bps"} <= set(aligned):
            groups.append("book_imbalance")
        if "aggressor_imbalance_60s" in aligned:
            groups.append("flow_60s")
        if "aggressor_imbalance_300s" in aligned:
            groups.append("flow_300s")
        if "tight_spread" in aligned:
            groups.append("tight_spread")
        return len(aligned), aligned, groups

    call_n, call_f, call_g = _count(1.0)
    put_n, put_f, put_g = _count(-1.0)
    if call_n > put_n:
        direction, n, factors, groups = "CALL", call_n, call_f, call_g
    elif put_n > call_n:
        direction, n, factors, groups = "PUT", put_n, put_f, put_g
    else:
        direction, n, factors, groups = None, call_n, [], []
    raw_dir = direction_of(raw_signal)
    if n == len(CONFLUENCE_FACTOR_NAMES) and direction is not None and (raw_dir is None or raw_dir == direction):
        priority = "HIGH"
    elif raw_dir is not None:
        priority = "NORMAL"
    else:
        priority = "NONE"
    if priority == "HIGH":
        signal = SHADOW_UP if direction == "CALL" else SHADOW_DOWN
    elif priority == "NORMAL":
        signal = raw_signal
    else:
        signal = SHADOW_ABSTAIN
    return {
        "confluence_factors": n,
        "confluence_score": round(n / len(CONFLUENCE_FACTOR_NAMES), 6),
        "confluence_direction": direction,
        "confluence_call_factors": call_n,
        "confluence_put_factors": put_n,
        "confluence_aligned": factors,
        "confluence_independent_groups": groups,
        "priority": priority,
        "priority_signal": signal,
    }


SNIPER_TARGET_DAILY_CADENCE = 24
SNIPER_SIM_START_BANKROLL = 20.0
SNIPER_SIM_STAKE = 1.0
SNIPER_SIM_HORIZON_MIN = 5
SNIPER_MARTINGALE = "1.0x_HARD_BLOCKED"
_SNIPER_SIM_CAPITAL_BLOCKS = frozenset({
    "DAILY_MAX_LOSS_BREAKER",
    "TRAILING_DRAWDOWN_BREAKER",
    "LOSS_STREAK_COOLDOWN",
    "NEGATIVE_EXPECTANCY_BUCKET_VETO",
    "DELEVERAGE_STAKE_ZERO",
    "DAILY_STOP_WIN_LOCK",
    "INSUFFICIENT_SIM_BANKROLL",
})
try:
    from zoneinfo import ZoneInfo

    _BRT = ZoneInfo("America/Sao_Paulo")
except Exception:  # pragma: no cover
    _BRT = timezone(timedelta(hours=-3))
SNIPER_MIN_SAMPLES = 30


def sniper_signal(conf: dict[str, Any]) -> str:
    """SNIPER: só dispara com confluência total (priority HIGH); caso contrário abstém, sem forçar volume."""
    if conf.get("priority") != "HIGH":
        return SHADOW_ABSTAIN
    sig = conf.get("priority_signal")
    return sig if sig in (SHADOW_UP, SHADOW_DOWN) else SHADOW_ABSTAIN


def _causal_ema_trend(closes: list[float]) -> str:
    """Tendência causal usando somente fechamentos já encerrados (EMA5 vs EMA15 + retorno líquido 5 barras)."""
    if len(closes) < 15:
        return "NEUTRAL"
    ema_fast = closes[0]
    ema_slow = closes[0]
    a_fast = 2.0 / (5.0 + 1.0)
    a_slow = 2.0 / (15.0 + 1.0)
    for c in closes[1:]:
        ema_fast = a_fast * c + (1.0 - a_fast) * ema_fast
        ema_slow = a_slow * c + (1.0 - a_slow) * ema_slow
    net5 = closes[-1] - closes[-6]
    if ema_fast > ema_slow and net5 > 0 and closes[-1] >= ema_slow:
        return "CALL"
    if ema_fast < ema_slow and net5 < 0 and closes[-1] <= ema_slow:
        return "PUT"
    return "NEUTRAL"


def evaluate_sniper_chart_context(
    candles_5m: list[dict[str, Any]],
    candles_15m: list[dict[str, Any]],
    direction: str,
    captured_at_ms: int,
    mid_price: float | None = None,
) -> dict[str, Any]:
    """Filtro estritamente causal de gráfico, tendência (5m + 15m), regime e pós-salto para o SNIPER.

    Usa APENAS velas já fechadas até captured_at_ms (open_time_ms + step_ms <= captured_at_ms).
    Bloqueia:
      - histórico insuficiente (< 20 velas fechadas em 5m ou 15m)
      - regime LOW_VOL_CHOP ou HIGH_VOL_EXTREME em 5m ou 15m
      - desalinhamento de tendência/estrutura em 5m ou 15m com a direção do sinal
      - entrada atrasada logo após salto brusco de preço (última vela 5m ou mid_price)
    """
    from .shadow_optimizer import classify_causal_context

    c5 = sorted(
        [c for c in candles_5m if int(c["open_time_ms"]) + 300_000 <= captured_at_ms],
        key=lambda c: int(c["open_time_ms"]),
    )
    c15 = sorted(
        [c for c in candles_15m if int(c["open_time_ms"]) + 900_000 <= captured_at_ms],
        key=lambda c: int(c["open_time_ms"]),
    )
    reasons: list[str] = []
    if len(c5) < SNIPER_CHART_MIN_CANDLES or len(c15) < SNIPER_CHART_MIN_CANDLES:
        reasons.append("CHART_HISTORY_INSUFFICIENT")
        return {
            "allowed": False,
            "reasons": reasons,
            "regime_5m": None,
            "vol_5m": None,
            "regime_15m": None,
            "vol_15m": None,
            "trend_5m": None,
            "trend_15m": None,
            "candles_5m_used": len(c5),
            "candles_15m_used": len(c15),
        }

    closes_5m = [float(c["close"]) for c in c5[-60:]]
    closes_15m = [float(c["close"]) for c in c15[-60:]]
    regime_5m, vol_5m = classify_causal_context(closes_5m)
    regime_15m, vol_15m = classify_causal_context(closes_15m)
    trend_5m = _causal_ema_trend(closes_5m)
    trend_15m = _causal_ema_trend(closes_15m)

    if regime_5m == "LOW_VOL_CHOP" or regime_15m == "LOW_VOL_CHOP":
        reasons.append("CHART_REGIME_LOW_VOL_CHOP")
    if regime_5m == "HIGH_VOL_EXTREME" or regime_15m == "HIGH_VOL_EXTREME":
        reasons.append("CHART_REGIME_HIGH_VOL_EXTREME")

    expected_regime = "TREND_UP" if direction == "CALL" else "TREND_DOWN"
    opposed_regime = "TREND_DOWN" if direction == "CALL" else "TREND_UP"

    ok_5m = (trend_5m == direction or regime_5m == expected_regime) and regime_5m != opposed_regime
    ok_15m = (trend_15m == direction or regime_15m == expected_regime) and regime_15m != opposed_regime
    if not ok_5m:
        reasons.append("CHART_TREND_5M_MISALIGNED")
    if not ok_15m:
        reasons.append("CHART_TREND_15M_MISALIGNED")

    # Anti-chasing: bloqueia entrada logo após salto de preço na última vela 5m ou no mid_price
    abs_moves = [abs(closes_5m[i] - closes_5m[i - 1]) for i in range(1, len(closes_5m))]
    base_moves = abs_moves[-15:-1] if len(abs_moves) >= 15 else abs_moves[:-1]
    mean_move = (sum(base_moves) / len(base_moves)) if base_moves else 0.0
    if mean_move > 0.0:
        last_bar_move = abs_moves[-1] if abs_moves else 0.0
        mid_jump = abs(float(mid_price) - closes_5m[-1]) if mid_price is not None else 0.0
        if last_bar_move > SNIPER_POST_JUMP_BAR_MULT * mean_move or mid_jump > SNIPER_POST_JUMP_MID_MULT * mean_move:
            reasons.append("CHART_POST_JUMP_LATE_ENTRY")

    return {
        "allowed": len(reasons) == 0,
        "reasons": reasons,
        "regime_5m": regime_5m,
        "vol_5m": vol_5m,
        "regime_15m": regime_15m,
        "vol_15m": vol_15m,
        "trend_5m": trend_5m,
        "trend_15m": trend_15m,
        "candles_5m_used": len(c5),
        "candles_15m_used": len(c15),
    }


def sniper_release_gate(metrics: dict[str, Any]) -> dict[str, Any]:
    """Gate sombra >= 58%: exige amostra suficiente e limite inferior de Wilson 95% >= 58% (critério estrito).

    Reporta também o critério mais frouxo (estimativa pontual >= 58%) apenas como informação.
    """
    n = int(metrics.get("total") or 0)
    rate = metrics.get("hit_rate")
    lcb = metrics.get("wilson_lcb_95")
    enough = n >= SNIPER_MIN_SAMPLES
    strict = bool(enough and lcb is not None and lcb >= TARGET_PROFITABLE_HIT_RATE)
    point = bool(enough and rate is not None and rate >= TARGET_PROFITABLE_HIT_RATE)
    if not enough:
        reason = "INSUFFICIENT_SAMPLE"
    elif strict:
        reason = "WILSON_LCB_AT_OR_ABOVE_58"
    elif point:
        reason = "POINT_ESTIMATE_ABOVE_58_BUT_LCB_BELOW"
    else:
        reason = "BELOW_58_TARGET"
    return {
        "sniper_release_allowed": strict,
        "reason": reason,
        "n": n,
        "hit_rate": rate,
        "wilson_lcb_95": lcb,
        "min_samples": SNIPER_MIN_SAMPLES,
        "target": TARGET_PROFITABLE_HIT_RATE,
        "point_estimate_meets_58_with_min_samples": point,
        "criterion": "wilson_lcb_95 >= 0.58 and n >= 30",
        "shadow_only": True,
        "DECISION": "AGUARDAR",
        "REAL_ORDERS": 0,
    }


# ---------------------------------------------------------------------------
# Persistência + avaliação prospectiva
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS microstructure_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  domain TEXT NOT NULL,
  symbol TEXT NOT NULL,
  captured_at_ms INTEGER NOT NULL,
  source TEXT NOT NULL,
  mid_price REAL NOT NULL,
  best_bid REAL, best_ask REAL,
  spread_bps REAL,
  obi_l1 REAL, obi_l5 REAL, obi_l10 REAL,
  microprice_offset_bps REAL,
  cvd_60s REAL, aggressor_imbalance_60s REAL,
  cvd_300s REAL, aggressor_imbalance_300s REAL,
  trade_intensity_60s REAL,
  trades_60s INTEGER, trades_300s INTEGER,
  raw_signal TEXT NOT NULL,
  gated_signal TEXT NOT NULL,
  confluence_factors INTEGER NOT NULL DEFAULT 0,
  confluence_score REAL NOT NULL DEFAULT 0,
  confluence_direction TEXT,
  priority TEXT NOT NULL DEFAULT 'NONE',
  priority_signal TEXT NOT NULL DEFAULT 'SHADOW_ABSTAIN',
  sniper_signal TEXT NOT NULL DEFAULT 'SHADOW_ABSTAIN',
  synthetic_data INTEGER NOT NULL DEFAULT 0,
  UNIQUE (symbol, captured_at_ms)
);
CREATE INDEX IF NOT EXISTS idx_micro_snap_symbol_time ON microstructure_snapshots (symbol, captured_at_ms);
CREATE TABLE IF NOT EXISTS microstructure_outcomes (
  snapshot_id INTEGER NOT NULL,
  horizon_min INTEGER NOT NULL,
  symbol TEXT NOT NULL,
  target_ms INTEGER NOT NULL,
  entry_price REAL NOT NULL,
  exit_price REAL NOT NULL,
  exit_price_source TEXT NOT NULL,
  exit_price_ts_ms INTEGER NOT NULL,
  outcome TEXT NOT NULL,
  raw_signal TEXT NOT NULL,
  gated_signal TEXT NOT NULL,
  raw_hit INTEGER,
  gated_hit INTEGER,
  scored_at_ms INTEGER NOT NULL,
  PRIMARY KEY (snapshot_id, horizon_min)
);
CREATE TABLE IF NOT EXISTS sniper_sim_trades (
  snapshot_id INTEGER NOT NULL,
  horizon_min INTEGER NOT NULL,
  symbol TEXT NOT NULL,
  captured_at_ms INTEGER NOT NULL,
  settled_at_ms INTEGER NOT NULL,
  date_brt TEXT NOT NULL,
  date_utc TEXT NOT NULL,
  direction TEXT NOT NULL,
  interval TEXT NOT NULL DEFAULT '5m',
  timestamp_ms INTEGER NOT NULL DEFAULT 0,
  entry_price REAL,
  exit_price REAL,
  outcome TEXT NOT NULL,
  result TEXT NOT NULL,
  stake REAL NOT NULL,
  pnl REAL NOT NULL,
  bankroll_after REAL NOT NULL,
  PRIMARY KEY (snapshot_id, horizon_min)
);
CREATE TABLE IF NOT EXISTS sniper_risk_guard_log (
  snapshot_id INTEGER NOT NULL,
  horizon_min INTEGER NOT NULL,
  symbol TEXT NOT NULL,
  direction TEXT NOT NULL,
  captured_at_ms INTEGER NOT NULL,
  settled_at_ms INTEGER NOT NULL,
  risk_guard_allowed INTEGER NOT NULL,
  risk_guard_reasons TEXT NOT NULL,
  stake_multiplier REAL NOT NULL,
  sim_executed INTEGER NOT NULL,
  sim_skip_reasons TEXT NOT NULL,
  PRIMARY KEY (snapshot_id, horizon_min)
);
CREATE TABLE IF NOT EXISTS sniper_daily_ledger (
  date_brt TEXT PRIMARY KEY,
  date_utc TEXT NOT NULL,
  horizon_min INTEGER NOT NULL,
  starting_bankroll REAL NOT NULL,
  ending_bankroll REAL NOT NULL,
  daily_pnl REAL NOT NULL,
  trades INTEGER NOT NULL,
  wins INTEGER NOT NULL,
  losses INTEGER NOT NULL,
  ties INTEGER NOT NULL,
  skipped_insufficient_bankroll INTEGER NOT NULL DEFAULT 0,
  hit_rate REAL,
  max_drawdown REAL NOT NULL,
  updated_at_ms INTEGER NOT NULL
);
"""

_SNAP_COLS = (
    "mid_price", "best_bid", "best_ask", "spread_bps", "obi_l1", "obi_l5", "obi_l10", "microprice_offset_bps",
    "cvd_60s", "aggressor_imbalance_60s", "cvd_300s", "aggressor_imbalance_300s", "trade_intensity_60s",
    "trades_60s", "trades_300s",
)



def evaluate_sniper_champion_alignment(
    candles_1m: list[dict[str, Any]],
    candles_15m: list[dict[str, Any]],
    direction: str,
    symbol: str,
    captured_at_ms: int,
    *,
    consec_losses_1m: int = 0,
    consec_losses_15m: int = 0,
) -> dict[str, Any]:
    """Avaliação estritamente causal da aderência do sinal Sniper ao motor campeão
    (Exaustão Gráfica + Freio Anti-Loss Explicável Nível 1 + tag htf_trend_aligned).
    """
    from .chart_exhaustion_shadow import (
        evaluate_explainable_anti_loss,
        predict_shadow_chart_signal,
    )

    dir_upper = str(direction or "").upper()
    if dir_upper not in ("CALL", "PUT"):
        return {
            "aligned": False,
            "anti_loss_allowed": False,
            "htf_trend_aligned": False,
            "veto_reasons": ["INVALID_DIRECTION"],
            "interval_evaluated": None,
            "strictly_causal": True,
        }

    # Filtra estritamente candles fechados até captured_at_ms
    closed_1m = [c for c in candles_1m if int(c["open_time_ms"]) + 60_000 <= int(captured_at_ms)]
    closed_15m = [c for c in candles_15m if int(c["open_time_ms"]) + 900_000 <= int(captured_at_ms)]

    pred_1m = predict_shadow_chart_signal(closed_1m) if closed_1m else None
    pred_15m = predict_shadow_chart_signal(closed_15m) if closed_15m else None

    chosen_iv = None
    chosen_pred = None
    chosen_losses = 0
    if pred_1m and pred_1m.get("direction") in ("CALL", "PUT"):
        chosen_iv = "1m"
        chosen_pred = pred_1m
        chosen_losses = int(consec_losses_1m)
    elif pred_15m and pred_15m.get("direction") in ("CALL", "PUT"):
        chosen_iv = "15m"
        chosen_pred = pred_15m
        chosen_losses = int(consec_losses_15m)

    if chosen_pred is None or chosen_iv is None:
        return {
            "aligned": False,
            "anti_loss_allowed": False,
            "htf_trend_aligned": False,
            "veto_reasons": ["NO_CHART_EXHAUSTION_SIGNAL"],
            "interval_evaluated": None,
            "model_direction": None,
            "strictly_causal": True,
        }

    anti = evaluate_explainable_anti_loss(
        interval=chosen_iv,
        direction=str(chosen_pred["direction"]),
        diagnostics=chosen_pred.get("anti_loss_diagnostics") or {},
        consec_losses=chosen_losses,
    )
    dir_match = str(chosen_pred["direction"]) == dir_upper
    veto_reasons = list(anti.get("veto_reasons") or [])
    if not dir_match:
        veto_reasons.append("CHART_EXHAUSTION_DIRECTION_MISMATCH")

    return {
        "symbol": symbol,
        "captured_at_ms": int(captured_at_ms),
        "interval_evaluated": chosen_iv,
        "model_direction": chosen_pred.get("direction"),
        "sniper_direction": dir_upper,
        "p_up": chosen_pred.get("p_up"),
        "aligned": bool(dir_match and anti.get("allowed")),
        "anti_loss_allowed": bool(anti.get("allowed")),
        "htf_trend_aligned": bool(anti.get("htf_trend_aligned")),
        "veto_reasons": veto_reasons,
        "level2_inversion_enabled": False,
        "strictly_causal": True,
    }


def _replay_focused_simulation(
    trades: list[dict[str, Any]],
    *,
    start_bankroll: float = SNIPER_SIM_START_BANKROLL,
) -> dict[str, Any]:
    """Reexecuta de forma causal e isolada a simulação de banca ($20) para um subconjunto de trades."""
    bankroll = float(start_bankroll)
    peak = bankroll
    max_dd = 0.0
    wins = 0
    losses = 0
    ties = 0
    total_pnl = 0.0
    executed = 0

    for t in trades:
        if bankroll <= 0.0:
            break
        stake = min(float(t.get("stake") or 0.0), bankroll)
        if stake <= 0.0:
            continue
        result = str(t.get("result") or "")
        payout = float(t.get("observed_payout") if t.get("observed_payout") is not None else PAYOUT_85)
        if result == "WIN":
            pnl = round(stake * payout, 6)
            wins += 1
        elif result == "LOSS":
            pnl = round(-stake, 6)
            losses += 1
        elif result == "TIE":
            pnl = 0.0
            ties += 1
        else:
            continue
        executed += 1
        bankroll = round(max(0.0, bankroll + pnl), 6)
        total_pnl = round(total_pnl + pnl, 6)
        peak = max(peak, bankroll)
        max_dd = round(max(max_dd, peak - bankroll), 6)

    mb = metric_block(wins, losses, ties)
    return {
        "trades": executed,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "hit_rate": mb["hit_rate"],
        "wilson_lcb_95": mb["wilson_lcb_95"],
        "ev_at_85_payout": mb["ev_at_85_payout"],
        "starting_bankroll": round(float(start_bankroll), 6),
        "simulated_bankroll": round(bankroll, 6),
        "total_pnl": round(total_pnl, 6),
        "max_drawdown": round(max_dd, 6),
        "isolated_bankroll_cap": round(float(start_bankroll), 6),
        "martingale": "1.0x_HARD_BLOCKED",
    }


class MicrostructureShadowCollector:
    def __init__(
        self,
        db_path: str | Path,
        *,
        http_get: HttpGet | None = None,
        enabled: bool | None = None,
        symbols: tuple[str, ...] = SYMBOLS,
    ) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.http_get = http_get
        self.enabled = collector_enabled() if enabled is None else bool(enabled)
        self.symbols = tuple(symbols)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=5.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SCHEMA)
        existing = {r[1] for r in self._conn.execute("PRAGMA table_info(sniper_sim_trades)")}
        for col, decl in (
            ("risk_guard_allowed", "INTEGER"),
            ("risk_guard_reasons", "TEXT"),
            ("stake_multiplier", "REAL"),
            ("observed_payout", "REAL"),
            ("payout_source", "TEXT"),
        ):
            if col not in existing:
                self._conn.execute(f"ALTER TABLE sniper_sim_trades ADD COLUMN {col} {decl}")
        snap_existing = {r[1] for r in self._conn.execute("PRAGMA table_info(microstructure_snapshots)")}
        for col, decl in (
            ("sniper_filter_reason", "TEXT"),
            ("chart_regime_5m", "TEXT"),
            ("chart_regime_15m", "TEXT"),
            ("chart_vol_5m", "TEXT"),
            ("chart_vol_15m", "TEXT"),
            ("observed_payout", "REAL"),
            ("payout_source", "TEXT"),
        ):
            if col not in snap_existing:
                self._conn.execute(f"ALTER TABLE microstructure_snapshots ADD COLUMN {col} {decl}")
        rg_existing = {r[1] for r in self._conn.execute("PRAGMA table_info(sniper_risk_guard_log)")}
        for col, decl in (
            ("observed_payout", "REAL"),
            ("payout_source", "TEXT"),
        ):
            if col not in rg_existing:
                self._conn.execute(f"ALTER TABLE sniper_risk_guard_log ADD COLUMN {col} {decl}")
        self._conn.commit()
        self.loop_running = False
        self.loop_iterations = 0
        self.cycles = 0
        self.last_cycle_ms: int | None = None
        self.last_cycle_duration_s: float | None = None
        self.last_error: str | None = None
        self.source_errors: dict[str, list[dict[str, str]]] = {}
        self.snapshots_written = 0

    def close(self) -> None:
        self._closed = True
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # -- coleta -------------------------------------------------------------
    def _load_closed_candles(self, symbol: str, interval: str, captured_at_ms: int, limit: int = 80) -> list[dict[str, Any]]:
        step_ms = 300_000 if interval == "5m" else (900_000 if interval == "15m" else 60_000)
        rows = self._conn.execute(
            "SELECT open_time_ms, open, high, low, close FROM shadow_candles "
            "WHERE symbol=? AND domain=? AND interval=? AND open_time_ms + ? <= ? "
            "ORDER BY open_time_ms DESC LIMIT ?",
            (symbol, DOMAIN, interval, step_ms, int(captured_at_ms), limit),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def record_snapshot(
        self,
        symbol: str,
        book: dict[str, Any],
        trades: list[dict[str, Any]],
        captured_at_ms: int,
        source: str,
        *,
        observed_payout: float | None = None,
        payout_source: str | None = None,
    ) -> dict[str, Any] | None:
        ts_ms = int(captured_at_ms)
        feats = compute_features(book, trades, ts_ms)
        if feats.get("mid_price") is None:
            return None
        raw = aligned_signal(feats)
        conf = confluence_priority(feats, raw)
        filter_reasons: list[str] = []
        chart_ctx: dict[str, Any] | None = None
        with self._lock:
            gates = self._gates_as_of(ts_ms)
            gated = apply_direction_gate(raw, gates)
            if direction_of(conf["priority_signal"]) and apply_direction_gate(conf["priority_signal"], gates) == SHADOW_ABSTAIN:
                conf = {**conf, "priority_signal": SHADOW_ABSTAIN}
            sniper = sniper_signal(conf)
            if sniper in (SHADOW_UP, SHADOW_DOWN):
                sniper_dir = direction_of(sniper)
                # Item 1: filtro causal de gráfico (5m + 15m), regime e anti-chasing quando shadow_candles existe
                if self._has_shadow_candles() and sniper_dir is not None:
                    c5 = self._load_closed_candles(symbol, "5m", ts_ms)
                    c15 = self._load_closed_candles(symbol, "15m", ts_ms)
                    chart_ctx = evaluate_sniper_chart_context(
                        c5, c15, sniper_dir, ts_ms, mid_price=feats.get("mid_price")
                    )
                    if not chart_ctx["allowed"]:
                        filter_reasons.extend(chart_ctx["reasons"])
                # Item 2a: cooldown de 5 min por ativo para impedir sinais duplicados/invertidos em sequência
                recent_sym = self._conn.execute(
                    "SELECT 1 FROM microstructure_snapshots "
                    "WHERE symbol=? AND sniper_signal <> 'SHADOW_ABSTAIN' AND captured_at_ms > ? AND captured_at_ms < ? LIMIT 1",
                    (symbol, ts_ms - SNIPER_SYMBOL_COOLDOWN_MS, ts_ms),
                ).fetchone()
                if recent_sym is not None:
                    filter_reasons.append("SYMBOL_COOLDOWN_5M")
                # Item 2b: no máximo 1 exposição direcional por janela de 5 min entre ativos cripto correlacionados
                recent_corr = self._conn.execute(
                    "SELECT 1 FROM microstructure_snapshots "
                    "WHERE symbol <> ? AND sniper_signal = ? AND captured_at_ms > ? AND captured_at_ms <= ? LIMIT 1",
                    (symbol, sniper, ts_ms - SNIPER_CORRELATED_WINDOW_MS, ts_ms),
                ).fetchone()
                if recent_corr is not None:
                    filter_reasons.append("CORRELATED_DIRECTION_CAP")
                if filter_reasons:
                    sniper = SHADOW_ABSTAIN
            reason_str = ",".join(filter_reasons) if filter_reasons else None
            eff_payout = float(observed_payout) if observed_payout is not None else None
            eff_payout_src = str(payout_source) if payout_source else (DEFAULT_PAYOUT_SOURCE if eff_payout is None else "OBSERVED_LIVE")
            cols = ", ".join(_SNAP_COLS)
            marks = ", ".join("?" for _ in _SNAP_COLS)
            cur = self._conn.execute(
                f"INSERT OR IGNORE INTO microstructure_snapshots "
                f"(domain, symbol, captured_at_ms, source, {cols}, raw_signal, gated_signal, "
                f"confluence_factors, confluence_score, confluence_direction, priority, priority_signal, sniper_signal, "
                f"sniper_filter_reason, chart_regime_5m, chart_regime_15m, chart_vol_5m, chart_vol_15m, "
                f"observed_payout, payout_source, synthetic_data) "
                f"VALUES (?, ?, ?, ?, {marks}, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                (
                    DOMAIN, symbol, ts_ms, source, *[feats.get(c) for c in _SNAP_COLS], raw, gated,
                    conf["confluence_factors"], conf["confluence_score"], conf["confluence_direction"],
                    conf["priority"], conf["priority_signal"], sniper,
                    reason_str,
                    None if chart_ctx is None else chart_ctx.get("regime_5m"),
                    None if chart_ctx is None else chart_ctx.get("regime_15m"),
                    None if chart_ctx is None else chart_ctx.get("vol_5m"),
                    None if chart_ctx is None else chart_ctx.get("vol_15m"),
                    eff_payout, eff_payout_src,
                ),
            )
            self._conn.commit()
            if cur.rowcount:
                self.snapshots_written += 1
        return {
            **feats,
            "symbol": symbol,
            "captured_at_ms": ts_ms,
            "source": source,
            "raw_signal": raw,
            "gated_signal": gated,
            **conf,
            "sniper_signal": sniper,
            "sniper_filter_reason": reason_str,
            "chart_context": chart_ctx,
            "observed_payout": eff_payout,
            "payout_source": eff_payout_src,
        }

    def collect_once(self, now_ms: int | None = None) -> dict[str, Any]:
        started = time.monotonic()
        report: dict[str, Any] = {"symbols": {}, "errors": {}}
        for sym in self.symbols:
            if time.monotonic() - started > CYCLE_BUDGET_S:
                report["errors"][sym] = "CYCLE_BUDGET_EXCEEDED"
                continue
            try:
                book, trades, source, errs = fetch_public_microstructure(sym, http_get=self.http_get)
                captured = int(time.time() * 1000) if now_ms is None else int(now_ms)
                snap = self.record_snapshot(sym, book, trades, captured, source.upper())
                self.source_errors[sym] = errs
                report["symbols"][sym] = None if snap is None else {"source": source, "raw_signal": snap["raw_signal"], "gated_signal": snap["gated_signal"]}
            except Exception as exc:
                report["errors"][sym] = type(exc).__name__ + ": " + str(exc)[:160]
        return report

    # -- preços reais para avaliação ---------------------------------------
    def _has_shadow_candles(self) -> bool:
        row = self._conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shadow_candles'").fetchone()
        return row is not None

    def _real_price_at(self, symbol: str, target_ms: int) -> tuple[float, str, int] | None:
        """Último preço real conhecido em target_ms (estritamente já ocorrido até target_ms)."""
        if self._has_shadow_candles():
            row = self._conn.execute(
                "SELECT close, open_time_ms FROM shadow_candles WHERE symbol=? AND domain=? AND interval='1m' "
                "AND open_time_ms + 60000 <= ? AND open_time_ms + 60000 >= ? ORDER BY open_time_ms DESC LIMIT 1",
                (symbol, DOMAIN, target_ms, target_ms - PRICE_MAX_STALENESS_MS),
            ).fetchone()
            if row is not None:
                return float(row["close"]), "SHADOW_CANDLES_1M_CLOSE", int(row["open_time_ms"]) + 60000
        row = self._conn.execute(
            "SELECT mid_price, captured_at_ms FROM microstructure_snapshots WHERE symbol=? AND captured_at_ms <= ? "
            "AND captured_at_ms >= ? ORDER BY captured_at_ms DESC LIMIT 1",
            (symbol, target_ms, target_ms - PRICE_MAX_STALENESS_MS),
        ).fetchone()
        if row is not None:
            return float(row["mid_price"]), "MICROSTRUCTURE_MID", int(row["captured_at_ms"])
        return None

    def score_pending(self, now_ms: int | None = None) -> int:
        now = int(time.time() * 1000) if now_ms is None else int(now_ms)
        scored = 0
        with self._lock:
            for h in HORIZONS_MIN:
                h_ms = h * 60_000
                rows = self._conn.execute(
                    "SELECT s.* FROM microstructure_snapshots s LEFT JOIN microstructure_outcomes o "
                    "ON o.snapshot_id = s.id AND o.horizon_min = ? WHERE o.snapshot_id IS NULL AND s.captured_at_ms + ? <= ? "
                    "ORDER BY s.captured_at_ms ASC LIMIT 2000",
                    (h, h_ms, now),
                ).fetchall()
                for s in rows:
                    target = int(s["captured_at_ms"]) + h_ms
                    px = self._real_price_at(s["symbol"], target)
                    if px is None:
                        if now - target > 6 * 3_600_000:
                            # sem preço real disponível: marca indisponível para não reprocessar para sempre
                            self._conn.execute(
                                "INSERT OR IGNORE INTO microstructure_outcomes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)",
                                (s["id"], h, s["symbol"], target, s["mid_price"], s["mid_price"], "UNAVAILABLE", target, "UNAVAILABLE", s["raw_signal"], s["gated_signal"], now),
                            )
                        continue
                    exit_price, src, ts = px
                    entry = float(s["mid_price"])
                    outcome = "UP" if exit_price > entry else ("DOWN" if exit_price < entry else "TIE")

                    def _hit(sig: str) -> int | None:
                        if sig == SHADOW_UP:
                            return 1 if outcome == "UP" else 0
                        if sig == SHADOW_DOWN:
                            return 1 if outcome == "DOWN" else 0
                        return None

                    self._conn.execute(
                        "INSERT OR IGNORE INTO microstructure_outcomes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (s["id"], h, s["symbol"], target, entry, exit_price, src, ts, outcome, s["raw_signal"], s["gated_signal"], _hit(s["raw_signal"]), _hit(s["gated_signal"]), now),
                    )
                    scored += 1
            self._conn.commit()
        if scored:
            self.rebuild_sniper_ledger(now)
        return scored

    # -- métricas -----------------------------------------------------------
    def _counts(self, where: str, params: tuple[Any, ...], signal_col: str, hit_col: str) -> dict[str, Any]:
        row = self._conn.execute(
            f"SELECT SUM(CASE WHEN {hit_col}=1 THEN 1 ELSE 0 END) AS h, SUM(CASE WHEN {hit_col}=0 AND outcome<>'TIE' THEN 1 ELSE 0 END) AS l, "
            f"SUM(CASE WHEN {hit_col}=0 AND outcome='TIE' THEN 1 ELSE 0 END) AS t FROM microstructure_outcomes "
            f"WHERE outcome <> 'UNAVAILABLE' AND {signal_col} <> 'SHADOW_ABSTAIN' {where}",
            params,
        ).fetchone()
        return metric_block(int(row["h"] or 0), int(row["l"] or 0), int(row["t"] or 0))

    def _direction_metrics(self, signal_col: str, hit_col: str, where: str = "", params: tuple[Any, ...] = (), as_of_ms: int | None = None) -> dict[str, Any]:
        extra = where
        p = list(params)
        if as_of_ms is not None:
            extra += " AND scored_at_ms <= ? AND target_ms <= ?"
            p += [as_of_ms, as_of_ms]
        call = self._counts(extra + f" AND {signal_col}='SHADOW_UP'", tuple(p), signal_col, hit_col)
        put = self._counts(extra + f" AND {signal_col}='SHADOW_DOWN'", tuple(p), signal_col, hit_col)
        overall = self._counts(extra, tuple(p), signal_col, hit_col)
        return {"overall": overall, "CALL": call, "PUT": put}

    def _gates_as_of(self, captured_at_ms: int) -> dict[str, Any]:
        m = self._direction_metrics("raw_signal", "raw_hit", as_of_ms=captured_at_ms)
        return direction_gate_state(m["CALL"], m["PUT"])

    def status(self, *, max_active_assets: int | None = None) -> dict[str, Any]:
        with self._lock:
            counts = {r["symbol"]: int(r["n"]) for r in self._conn.execute("SELECT symbol, COUNT(*) AS n FROM microstructure_snapshots GROUP BY symbol")}
            latest: dict[str, Any] = {}
            for sym in self.symbols:
                r = self._conn.execute("SELECT * FROM microstructure_snapshots WHERE symbol=? ORDER BY captured_at_ms DESC LIMIT 1", (sym,)).fetchone()
                if r is None:
                    continue
                latest[sym] = {k: r[k] for k in ("captured_at_ms", "source", "mid_price", "spread_bps", "obi_l1", "obi_l5", "obi_l10", "microprice_offset_bps", "cvd_60s", "aggressor_imbalance_60s", "cvd_300s", "aggressor_imbalance_300s", "trade_intensity_60s", "raw_signal", "gated_signal", "confluence_factors", "confluence_score", "confluence_direction", "priority")}
            total = int(self._conn.execute("SELECT COUNT(*) FROM microstructure_snapshots").fetchone()[0])
            synthetic = int(self._conn.execute("SELECT COUNT(*) FROM microstructure_snapshots WHERE synthetic_data<>0").fetchone()[0])
            evaluation: dict[str, Any] = {}
            for h in HORIZONS_MIN:
                w = " AND horizon_min=?"
                raw = self._direction_metrics("raw_signal", "raw_hit", w, (h,))
                gated = self._direction_metrics("gated_signal", "gated_hit", w, (h,))
                by_symbol = {}
                for sym in self.symbols:
                    by_symbol[sym] = self._direction_metrics("raw_signal", "raw_hit", w + " AND symbol=?", (h, sym))
                evaluation[f"{h}m"] = {"raw_obi_cvd_aligned": raw, "gated": gated, "by_symbol_raw": by_symbol}
            priority_eval: dict[str, Any] = {}
            for h in HORIZONS_MIN:
                block: dict[str, Any] = {}
                for pr in ("HIGH", "NORMAL"):
                    sub: dict[str, Any] = {}
                    for d, sig in (("CALL", SHADOW_UP), ("PUT", SHADOW_DOWN)):
                        row = self._conn.execute(
                            "SELECT SUM(CASE WHEN o.outcome=? THEN 1 ELSE 0 END) AS h, SUM(CASE WHEN o.outcome NOT IN (?, 'TIE') THEN 1 ELSE 0 END) AS l, "
                            "SUM(CASE WHEN o.outcome='TIE' THEN 1 ELSE 0 END) AS t FROM microstructure_outcomes o "
                            "JOIN microstructure_snapshots s ON s.id = o.snapshot_id "
                            "WHERE o.horizon_min=? AND o.outcome <> 'UNAVAILABLE' AND s.priority=? AND s.priority_signal=?",
                            ("UP" if d == "CALL" else "DOWN", "UP" if d == "CALL" else "DOWN", h, pr, sig),
                        ).fetchone()
                        sub[d] = metric_block(int(row["h"] or 0), int(row["l"] or 0), int(row["t"] or 0))
                    sub["overall"] = metric_block(
                        sub["CALL"]["hits"] + sub["PUT"]["hits"],
                        sub["CALL"]["losses"] + sub["PUT"]["losses"],
                        sub["CALL"]["ties"] + sub["PUT"]["ties"],
                    )
                    block[pr] = sub
                priority_eval[f"{h}m"] = block
            sniper_eval: dict[str, Any] = {}
            for h in HORIZONS_MIN:
                sub = {}
                for d, sig in (("CALL", SHADOW_UP), ("PUT", SHADOW_DOWN)):
                    win = "UP" if d == "CALL" else "DOWN"
                    row = self._conn.execute(
                        "SELECT SUM(CASE WHEN o.outcome=? THEN 1 ELSE 0 END) AS h, SUM(CASE WHEN o.outcome NOT IN (?, 'TIE') THEN 1 ELSE 0 END) AS l, "
                        "SUM(CASE WHEN o.outcome='TIE' THEN 1 ELSE 0 END) AS t FROM microstructure_outcomes o "
                        "JOIN microstructure_snapshots s ON s.id = o.snapshot_id "
                        "WHERE o.horizon_min=? AND o.outcome <> 'UNAVAILABLE' AND s.sniper_signal=?",
                        (win, win, h, sig),
                    ).fetchone()
                    sub[d] = metric_block(int(row["h"] or 0), int(row["l"] or 0), int(row["t"] or 0))
                sub["overall"] = metric_block(
                    sub["CALL"]["hits"] + sub["PUT"]["hits"], sub["CALL"]["losses"] + sub["PUT"]["losses"], sub["CALL"]["ties"] + sub["PUT"]["ties"]
                )
                sub["release_gate"] = {k: sniper_release_gate(sub[k]) for k in ("overall", "CALL", "PUT")}
                sniper_eval[f"{h}m"] = sub
            ref_ms = self._conn.execute("SELECT MAX(captured_at_ms) FROM microstructure_snapshots").fetchone()[0]
            sniper_24h = 0
            sniper_total = int(self._conn.execute("SELECT COUNT(*) FROM microstructure_snapshots WHERE sniper_signal <> 'SHADOW_ABSTAIN'").fetchone()[0])
            if ref_ms is not None:
                sniper_24h = int(self._conn.execute(
                    "SELECT COUNT(*) FROM microstructure_snapshots WHERE sniper_signal <> 'SHADOW_ABSTAIN' AND captured_at_ms > ? AND captured_at_ms <= ?",
                    (int(ref_ms) - 86_400_000, int(ref_ms)),
                ).fetchone()[0])
            last_sniper = self._conn.execute(
                "SELECT symbol, captured_at_ms, sniper_signal FROM microstructure_snapshots WHERE sniper_signal <> 'SHADOW_ABSTAIN' ORDER BY captured_at_ms DESC LIMIT 1"
            ).fetchone()
            priority_counts = {r["priority"]: int(r["n"]) for r in self._conn.execute("SELECT priority, COUNT(*) AS n FROM microstructure_snapshots GROUP BY priority")}
            all_raw = self._direction_metrics("raw_signal", "raw_hit")
            gates_now = direction_gate_state(all_raw["CALL"], all_raw["PUT"])
            pending = int(self._conn.execute(
                "SELECT COUNT(*) FROM microstructure_snapshots s WHERE (SELECT COUNT(*) FROM microstructure_outcomes o WHERE o.snapshot_id=s.id) < ?",
                (len(HORIZONS_MIN),),
            ).fetchone()[0])
            price_sources = {r["exit_price_source"]: int(r["n"]) for r in self._conn.execute("SELECT exit_price_source, COUNT(*) AS n FROM microstructure_outcomes GROUP BY exit_price_source")}
            filter_block_counts: dict[str, int] = {}
            for r in self._conn.execute(
                "SELECT sniper_filter_reason FROM microstructure_snapshots WHERE sniper_filter_reason IS NOT NULL AND sniper_filter_reason <> ''"
            ):
                for code in str(r["sniper_filter_reason"]).split(","):
                    code = code.strip()
                    if code:
                        filter_block_counts[code] = filter_block_counts.get(code, 0) + 1
        return {
            "module": "microstructure_shadow",
            "collector": {
                "enabled": self.enabled,
                "loop_running": self.loop_running,
                "loop_iterations": self.loop_iterations,
                "cycles": self.cycles,
                "last_cycle_ms": self.last_cycle_ms,
                "last_cycle_duration_s": self.last_cycle_duration_s,
                "last_error": self.last_error,
                "interval_s": COLLECT_INTERVAL_S,
                "sources": ["kraken", "coinbase", "binance"],
                "source_errors": self.source_errors,
                "db_path": str(self.path),
            },
            "snapshots_total": total,
            "snapshots_by_symbol": {s: counts.get(s, 0) for s in self.symbols},
            "latest_by_symbol": latest,
            "signal": {
                "name": "obi_cvd_aligned",
                "obi_threshold": OBI_THRESHOLD,
                "aggressor_threshold": AGGRESSOR_THRESHOLD,
                "max_spread_bps": MAX_SPREAD_BPS,
            },
            "evaluation": evaluation,
            "by_direction_all_horizons_raw": {"CALL": all_raw["CALL"], "PUT": all_raw["PUT"], "overall": all_raw["overall"]},
            "direction_gates": gates_now,
            "confluence": {
                "factors": list(CONFLUENCE_FACTOR_NAMES),
                "priority_rule": "HIGH = todos os 6 fatores alinhados na mesma direção; NORMAL = sinal direcional sem confluência total; NONE = sem sinal direcional",
                "snapshots_by_priority": {k: priority_counts.get(k, 0) for k in ("HIGH", "NORMAL", "NONE")},
                "empirical_hit_rate_by_priority": priority_eval,
                "note": "Taxas empíricas prospectivas medidas em preços reais posteriores; nenhuma probabilidade é atribuída a priori.",
            },
            "modes": ["NORMAL", "SNIPER"],
            "sniper_mode": {
                "mandatory_filter": "priority == HIGH (obi_l1, obi_l5, aggressor_imbalance_60s, aggressor_imbalance_300s, spread_bps apertado e microprice_offset_bps todos alinhados na mesma direção)",
                "quality_over_volume": True,
                "forces_trade_for_volume": False,
                "target_daily_cadence": SNIPER_TARGET_DAILY_CADENCE,
                "observed_signals_per_24h": sniper_24h,
                "signals_total": sniper_total,
                "cadence_reference_ms": ref_ms,
                "last_signal": None if last_sniper is None else dict(last_sniper),
                "empirical_hit_rate": sniper_eval,
                "raw_high_vs_filtered": {
                    h: {
                        "raw_high_overall": priority_eval[h]["HIGH"]["overall"],
                        "sniper_filtered_overall": sniper_eval[h]["overall"],
                    }
                    for h in sniper_eval
                },
                "filter_block_counts": filter_block_counts,
                "strength_thresholds": {
                    "obi_l1": SNIPER_MIN_OBI_L1,
                    "obi_l5": SNIPER_MIN_OBI_L5,
                    "aggressor_imbalance_60s": SNIPER_MIN_AGGRESSOR_60S,
                    "aggressor_imbalance_300s": SNIPER_MIN_AGGRESSOR_300S,
                    "microprice_offset_bps": SNIPER_MIN_MICROPRICE_BPS,
                    "max_spread_bps": MAX_SPREAD_BPS,
                },
                "chart_filter_policy": {
                    "enabled_when_shadow_candles_present": True,
                    "timeframes_aligned": ["5m", "15m"],
                    "min_closed_candles": SNIPER_CHART_MIN_CANDLES,
                    "blocked_regimes": ["LOW_VOL_CHOP", "HIGH_VOL_EXTREME"],
                    "post_jump_bar_mult": SNIPER_POST_JUMP_BAR_MULT,
                    "post_jump_mid_mult": SNIPER_POST_JUMP_MID_MULT,
                    "strictly_causal": True,
                },
                "deduplication_policy": {
                    "symbol_cooldown_ms": SNIPER_SYMBOL_COOLDOWN_MS,
                    "correlated_direction_window_ms": SNIPER_CORRELATED_WINDOW_MS,
                    "max_correlated_same_direction": 1,
                },
                "release_gate_by_horizon": {h: sniper_eval[h]["release_gate"]["overall"] for h in sniper_eval},
                "sniper_release_allowed": any(sniper_eval[h]["release_gate"]["overall"]["sniper_release_allowed"] for h in sniper_eval),
                "simulation": self.sniper_simulation(),
                "asymmetric_payoff_shadow": self.asymmetric_payoff_evaluation(),
                **self.sniper_champion_engine(max_active_assets=max_active_assets),
                "shadow_only": True,
                "DECISION": "AGUARDAR",
                "REAL_ORDERS": 0,
                "cost": "R$ 0",
            },
            "pending_snapshots": pending,
            "exit_price_sources": price_sources,
            "target_profitable_hit_rate": TARGET_PROFITABLE_HIT_RATE,
            "breakeven_hit_rate": round(BREAKEVEN_HIT_RATE, 6),
            "payout": PAYOUT_85,
            "synthetic_rows": synthetic,
            "synthetic_data": False,
            "shadow_only": True,
            "DECISION": "AGUARDAR",
            "REAL_ORDERS": 0,
            "cost": "R$ 0",
        }

    def snapshots(self, limit: int = 50, symbol: str | None = None) -> dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        with self._lock:
            if symbol:
                rows = self._conn.execute("SELECT * FROM microstructure_snapshots WHERE symbol=? ORDER BY captured_at_ms DESC LIMIT ?", (symbol, limit)).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM microstructure_snapshots ORDER BY captured_at_ms DESC LIMIT ?", (limit,)).fetchall()
        return {
            "snapshots": [dict(r) for r in rows],
            "count": len(rows),
            "shadow_only": True,
            "synthetic_data": False,
            "DECISION": "AGUARDAR",
            "REAL_ORDERS": 0,
            "cost": "R$ 0",
        }


    # -- ledger isolado de simulação SNIPER ---------------------------------
    def rebuild_sniper_ledger(self, now_ms: int | None = None) -> None:
        """Reconstrói deterministicamente o ledger SNIPER a partir SOMENTE de sinais sniper_signal resolvidos.

        Contabilidade 100% separada: nunca lê nem escreve métricas/banca do modo NORMAL.
        A camada anti-perda sniper_risk_guard é avaliada em cada entrada SNIPER (replay causal em
        ordem de tempo) e o resultado de cada trade simulado executado é registrado nela.
        Bootstrap da sombra: gates estatísticos/de liberação real (payout >= 88%, p_LCB >= 58%,
        EV_LCB > 0) são registrados como risk_guard_* mas NÃO impedem a simulação isolada de $20
        de coletar amostra prospectiva. As travas de capital (perda diária, drawdown trailing,
        pausa por sequência, veto de bucket negativo, escada anti-martingale, stop-win diário)
        são aplicadas diretamente na banca simulada.
        """
        from .sniper_risk_guard import SniperRiskGuard

        now = int(time.time() * 1000) if now_ms is None else int(now_ms)
        h = SNIPER_SIM_HORIZON_MIN
        with self._lock:
            rows = self._conn.execute(
                "SELECT o.snapshot_id, o.symbol, o.target_ms, o.outcome, o.entry_price, o.exit_price, "
                "s.captured_at_ms, s.sniper_signal, s.observed_payout, s.payout_source "
                "FROM microstructure_outcomes o JOIN microstructure_snapshots s ON s.id = o.snapshot_id "
                "WHERE o.horizon_min=? AND o.outcome <> 'UNAVAILABLE' AND s.sniper_signal <> 'SHADOW_ABSTAIN' "
                "ORDER BY o.target_ms ASC, o.snapshot_id ASC",
                (h,),
            ).fetchall()
            self._conn.execute("DELETE FROM sniper_sim_trades")
            self._conn.execute("DELETE FROM sniper_daily_ledger")
            self._conn.execute("DELETE FROM sniper_risk_guard_log")
            guard = SniperRiskGuard(":memory:")
            try:
                bankroll = SNIPER_SIM_START_BANKROLL
                days: dict[str, dict[str, Any]] = {}
                order: list[str] = []
                # Replay causal: liquidações antes de entradas no mesmo instante.
                events: list[tuple[int, int, int, Any]] = []
                for r in rows:
                    events.append((int(r["captured_at_ms"]), 1, int(r["snapshot_id"]), ("entry", r)))
                    events.append((int(r["target_ms"]), 0, int(r["snapshot_id"]), ("settle", r)))
                events.sort(key=lambda e: (e[0], e[1], e[2]))
                pending: dict[int, dict[str, Any]] = {}
                settled_hist: dict[str, list[int]] = {"CALL": [], "PUT": []}
                for ts, _k, sid, (kind, r) in events:
                    direction = direction_of(r["sniper_signal"]) or "CALL"
                    if kind == "entry":
                        hist = settled_hist[direction]
                        n_dec = len(hist)
                        p_lcb = wilson_bounds_95(sum(hist), n_dec)[0] if n_dec > 0 else None
                        eff_payout = float(r["observed_payout"]) if r["observed_payout"] is not None else PAYOUT_85
                        eff_payout_src = str(r["payout_source"]) if r["payout_source"] else DEFAULT_PAYOUT_SOURCE
                        decision = guard.evaluate_entry(
                            symbol=r["symbol"],
                            interval=f"{h}m",
                            direction=direction,
                            payout=eff_payout,
                            p_lcb=p_lcb,
                            now_ms=int(r["captured_at_ms"]),
                            mode="SNIPER",
                            confluence_ok=True,
                        )
                        reasons = list(decision.reason_codes)
                        capital_blocks = [x for x in reasons if x in _SNIPER_SIM_CAPITAL_BLOCKS]
                        mult = min(1.0, max(0.0, float(decision.stake_multiplier)))
                        if not capital_blocks and mult <= 0.0:
                            capital_blocks = ["DELEVERAGE_STAKE_ZERO"]
                        stake = round(SNIPER_SIM_STAKE * mult, 6)
                        if not capital_blocks and bankroll < stake:
                            capital_blocks = ["INSUFFICIENT_SIM_BANKROLL"]
                        executed = not capital_blocks
                        pending[sid] = {
                            "executed": executed,
                            "stake": stake if executed else 0.0,
                            "mult": mult,
                            "allowed": bool(decision.allowed),
                            "reasons": reasons,
                            "skip": capital_blocks,
                            "direction": direction,
                            "payout": eff_payout,
                            "payout_source": eff_payout_src,
                        }
                        self._conn.execute(
                            "INSERT OR REPLACE INTO sniper_risk_guard_log "
                            "(snapshot_id, horizon_min, symbol, direction, captured_at_ms, settled_at_ms, "
                            "risk_guard_allowed, risk_guard_reasons, stake_multiplier, sim_executed, sim_skip_reasons, "
                            "observed_payout, payout_source) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (sid, h, r["symbol"], direction, int(r["captured_at_ms"]), int(r["target_ms"]),
                             int(bool(decision.allowed)), ",".join(reasons), mult, int(executed), ",".join(capital_blocks),
                             eff_payout, eff_payout_src),
                        )
                        continue
                    info = pending.pop(sid, None)
                    if info is None:
                        continue
                    settled = int(r["target_ms"])
                    d_brt = datetime.fromtimestamp(settled / 1000, tz=_BRT).date().isoformat()
                    d_utc = datetime.fromtimestamp(settled / 1000, tz=timezone.utc).date().isoformat()
                    if d_brt not in days:
                        days[d_brt] = {"date_utc": d_utc, "start": bankroll, "peak": bankroll, "max_dd": 0.0, "wins": 0, "losses": 0, "ties": 0, "skipped": 0, "pnl": 0.0}
                        order.append(d_brt)
                    day = days[d_brt]
                    outcome = r["outcome"]
                    if outcome == "TIE":
                        result = "TIE"
                    elif (direction == "CALL" and outcome == "UP") or (direction == "PUT" and outcome == "DOWN"):
                        result = "WIN"
                    else:
                        result = "LOSS"
                    # Amostra empírica causal por direção (todos os sinais SNIPER resolvidos, executados ou não).
                    if result != "TIE":
                        settled_hist[direction].append(1 if result == "WIN" else 0)
                    if not info["executed"]:
                        day["skipped"] += 1
                        continue
                    stake = float(info["stake"])
                    trade_payout = float(info["payout"])
                    if result == "TIE":
                        pnl = 0.0
                        day["ties"] += 1
                    elif result == "WIN":
                        pnl = stake * trade_payout
                        day["wins"] += 1
                    else:
                        pnl = -stake
                        day["losses"] += 1
                    guard.record_outcome(
                        symbol=r["symbol"], interval=f"{h}m", direction=direction, outcome=result,
                        stake_usd=stake, payout=trade_payout, entry_ms=int(r["captured_at_ms"]), settled_ms=settled,
                    )
                    bankroll = round(bankroll + pnl, 6)
                    day["pnl"] += pnl
                    day["peak"] = max(day["peak"], bankroll)
                    day["max_dd"] = max(day["max_dd"], day["peak"] - bankroll)
                    self._conn.execute(
                        "INSERT INTO sniper_sim_trades (snapshot_id, horizon_min, symbol, captured_at_ms, settled_at_ms, date_brt, date_utc, direction, interval, timestamp_ms, entry_price, exit_price, outcome, result, stake, pnl, bankroll_after, risk_guard_allowed, risk_guard_reasons, stake_multiplier, observed_payout, payout_source) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (r["snapshot_id"], h, r["symbol"], r["captured_at_ms"], settled, d_brt, d_utc, direction, f"{h}m", int(r["captured_at_ms"]),
                         r["entry_price"], r["exit_price"], outcome, result, stake, round(pnl, 6), bankroll,
                         int(info["allowed"]), ",".join(info["reasons"]), info["mult"], trade_payout, info["payout_source"]),
                    )
            finally:
                guard.close()
            for d in order:
                day = days[d]
                n = day["wins"] + day["losses"]
                end = day["start"] + day["pnl"]
                self._conn.execute(
                    "INSERT INTO sniper_daily_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (d, day["date_utc"], h, round(day["start"], 6), round(end, 6), round(day["pnl"], 6), n, day["wins"], day["losses"], day["ties"], day["skipped"],
                     (day["wins"] / n) if n else None, round(day["max_dd"], 6), now),
                )
            self._conn.commit()

    def sniper_simulation(self) -> dict[str, Any]:
        with self._lock:
            ledger = [dict(r) for r in self._conn.execute("SELECT * FROM sniper_daily_ledger ORDER BY date_brt ASC")]
            agg = self._conn.execute(
                "SELECT SUM(CASE WHEN result='WIN' THEN 1 ELSE 0 END) AS w, SUM(CASE WHEN result='LOSS' THEN 1 ELSE 0 END) AS l, "
                "SUM(CASE WHEN result='TIE' THEN 1 ELSE 0 END) AS t, MIN(bankroll_after) AS mn FROM sniper_sim_trades"
            ).fetchone()
            curve = [SNIPER_SIM_START_BANKROLL] + [float(r["bankroll_after"]) for r in self._conn.execute("SELECT bankroll_after FROM sniper_sim_trades ORDER BY settled_at_ms ASC, snapshot_id ASC")]
        current = curve[-1]
        peak, max_dd = curve[0], 0.0
        for v in curve:
            peak = max(peak, v)
            max_dd = max(max_dd, peak - v)
        wins, losses, ties = int(agg["w"] or 0), int(agg["l"] or 0), int(agg["t"] or 0)
        for i, row in enumerate(ledger, start=1):
            row["day_index"] = i
            row["hit_rate"] = None if row["hit_rate"] is None else round(float(row["hit_rate"]), 6)
        today_brt = datetime.now(tz=_BRT).date().isoformat()
        today_row = next((r for r in ledger if r["date_brt"] == today_brt), None)
        if today_row is None:
            today_summary = {
                "date_brt": today_brt, "trades": 0, "wins": 0, "losses": 0, "ties": 0,
                "intraday_pnl": 0.0, "starting_bankroll": round(current, 6), "simulated_bankroll": round(current, 6),
                "hit_rate": None, "max_drawdown": 0.0,
            }
        else:
            today_summary = {
                "date_brt": today_brt, "trades": today_row["trades"], "wins": today_row["wins"], "losses": today_row["losses"], "ties": today_row["ties"],
                "intraday_pnl": today_row["daily_pnl"], "starting_bankroll": today_row["starting_bankroll"], "simulated_bankroll": today_row["ending_bankroll"],
                "hit_rate": today_row["hit_rate"], "max_drawdown": today_row["max_drawdown"],
            }
        with self._lock:
            per_symbol = {}
            for r in self._conn.execute(
                "SELECT symbol, SUM(CASE WHEN result='WIN' THEN 1 ELSE 0 END) AS w, SUM(CASE WHEN result='LOSS' THEN 1 ELSE 0 END) AS l "
                "FROM sniper_sim_trades GROUP BY symbol"
            ):
                w, l = int(r["w"] or 0), int(r["l"] or 0)
                per_symbol[r["symbol"]] = {"wins": w, "losses": l, "n": w + l, "hit_rate": (w / (w + l)) if (w + l) else None}
            recent = [dict(r) for r in self._conn.execute(
                "SELECT symbol, direction, interval, timestamp_ms, settled_at_ms, entry_price, exit_price, outcome, result, stake, pnl, bankroll_after, "
                "risk_guard_allowed, risk_guard_reasons, stake_multiplier, observed_payout, payout_source "
                "FROM sniper_sim_trades ORDER BY timestamp_ms DESC, snapshot_id DESC LIMIT 50"
            )]
            ga_agg = self._conn.execute(
                "SELECT SUM(CASE WHEN result='WIN' THEN 1 ELSE 0 END) AS w, "
                "SUM(CASE WHEN result='LOSS' THEN 1 ELSE 0 END) AS l, "
                "SUM(CASE WHEN result='TIE' THEN 1 ELSE 0 END) AS t, "
                "COALESCE(SUM(pnl), 0.0) AS pnl, "
                "SUM(CASE WHEN payout_source IS NOT NULL AND payout_source <> ? THEN 1 ELSE 0 END) AS obs_cnt "
                "FROM sniper_sim_trades WHERE risk_guard_allowed=1",
                (DEFAULT_PAYOUT_SOURCE,),
            ).fetchone()
            boot_obs_cnt = int(self._conn.execute(
                "SELECT COUNT(*) FROM sniper_sim_trades WHERE payout_source IS NOT NULL AND payout_source <> ?",
                (DEFAULT_PAYOUT_SOURCE,),
            ).fetchone()[0])
            payout_sources_all = {
                (r["payout_source"] or DEFAULT_PAYOUT_SOURCE): int(r["n"])
                for r in self._conn.execute("SELECT payout_source, COUNT(*) AS n FROM sniper_sim_trades GROUP BY payout_source")
            }
            payout_sources_ga = {
                (r["payout_source"] or DEFAULT_PAYOUT_SOURCE): int(r["n"])
                for r in self._conn.execute("SELECT payout_source, COUNT(*) AS n FROM sniper_sim_trades WHERE risk_guard_allowed=1 GROUP BY payout_source")
            }
            rg = self._conn.execute(
                "SELECT COUNT(*) AS n, SUM(CASE WHEN risk_guard_allowed=0 THEN 1 ELSE 0 END) AS blocked, "
                "SUM(CASE WHEN sim_executed=0 THEN 1 ELSE 0 END) AS skipped FROM sniper_risk_guard_log"
            ).fetchone()
            rg_skips = [dict(r) for r in self._conn.execute(
                "SELECT snapshot_id, symbol, direction, captured_at_ms, risk_guard_allowed, risk_guard_reasons, stake_multiplier, sim_skip_reasons "
                "FROM sniper_risk_guard_log WHERE sim_executed=0 ORDER BY captured_at_ms DESC LIMIT 20"
            )]
        ranked = sorted(
            (s for s, m in per_symbol.items() if m["hit_rate"] is not None),
            key=lambda s: (-per_symbol[s]["hit_rate"], -per_symbol[s]["n"], s),
        )
        best = ranked[0] if ranked else None
        for t in recent:
            m = per_symbol.get(t["symbol"], {})
            t["asset_hit_rate"] = None if m.get("hit_rate") is None else round(m["hit_rate"], 6)
            t["asset_n"] = m.get("n", 0)
            t["is_highest_accuracy_asset"] = best is not None and t["symbol"] == best
        # Mais recentes primeiro; em empate de tempo, o ativo de maior acerto vem antes.
        recent.sort(key=lambda t: (t["timestamp_ms"], t["asset_hit_rate"] if t["asset_hit_rate"] is not None else -1.0), reverse=True)
        ga_w, ga_l, ga_t = int(ga_agg["w"] or 0), int(ga_agg["l"] or 0), int(ga_agg["t"] or 0)
        ga_dec = ga_w + ga_l
        ga_pnl = round(float(ga_agg["pnl"] or 0.0), 6)
        boot_dec = wins + losses
        bootstrap_scoreboard = {
            "scope": "BOOTSTRAP_COLLECTION_SIMULATION",
            "trades": boot_dec,
            "wins": wins,
            "losses": losses,
            "ties": ties,
            "hit_rate": round(wins / boot_dec, 6) if boot_dec else None,
            "wilson_lcb_95": round(wilson_bounds_95(wins, boot_dec)[0], 6) if boot_dec else None,
            "starting_bankroll": SNIPER_SIM_START_BANKROLL,
            "current_bankroll": round(current, 6),
            "cumulative_pnl": round(current - SNIPER_SIM_START_BANKROLL, 6),
            "observed_payout_count": boot_obs_cnt,
            "payout_sources": payout_sources_all,
            "note": "Placar de coleta inicial em sombra ($20); inclui trades onde o guard bloqueou conta real por bootstrap.",
        }
        guard_approved_scoreboard = {
            "scope": "STRICT_RISK_GUARD_APPROVED_ONLY",
            "trades": ga_dec,
            "wins": ga_w,
            "losses": ga_l,
            "ties": ga_t,
            "hit_rate": round(ga_w / ga_dec, 6) if ga_dec else None,
            "wilson_lcb_95": round(wilson_bounds_95(ga_w, ga_dec)[0], 6) if ga_dec else None,
            "starting_bankroll": SNIPER_SIM_START_BANKROLL,
            "current_bankroll": round(SNIPER_SIM_START_BANKROLL + ga_pnl, 6),
            "cumulative_pnl": ga_pnl,
            "observed_payout_count": int(ga_agg["obs_cnt"] or 0),
            "payout_sources": payout_sources_ga,
            "note": "Placar estrito contendo SOMENTE entradas com risk_guard_allowed == 1 (payout >= 88%, p_LCB >= 58%, EV_LCB > 0).",
        }
        return {
            "today_summary": today_summary,
            "recent_trades": recent[:20],
            "bootstrap_collection_scoreboard": bootstrap_scoreboard,
            "guard_approved_scoreboard": guard_approved_scoreboard,
            "highest_accuracy_asset": None if best is None else {"symbol": best, **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in per_symbol[best].items()}},
            "by_symbol": {s: {**m, "hit_rate": None if m["hit_rate"] is None else round(m["hit_rate"], 6)} for s, m in per_symbol.items()},
            "trades_table": "sniper_sim_trades",
            "isolated_from_normal_mode": True,
            "risk_guard": {
                "wired": True,
                "scope": "SNIPER_ONLY",
                "evaluated_entries": int(rg["n"] or 0),
                "risk_guard_blocked_count": int(rg["blocked"] or 0),
                "sim_skipped_by_capital_gates": int(rg["skipped"] or 0),
                "recent_sim_skips": rg_skips,
                "bootstrap_note": "Gates de liberação real (payout >= 88%, p_LCB >= 58%, EV_LCB > 0) ficam registrados por trade; a simulação sombra de $20 continua coletando amostra. Travas de capital são aplicadas na banca simulada.",
                "enforced_on_sim_bankroll": sorted(_SNIPER_SIM_CAPITAL_BLOCKS),
            },
            "ledger_table": "sniper_daily_ledger",
            "simulation_horizon": f"{SNIPER_SIM_HORIZON_MIN}m",
            "starting_bankroll": SNIPER_SIM_START_BANKROLL,
            "current_simulated_bankroll": round(current, 6),
            "cumulative_pnl": round(current - SNIPER_SIM_START_BANKROLL, 6),
            "stake": SNIPER_SIM_STAKE,
            "stake_mode": "ANTI_MARTINGALE_LADDER_MAX_1.0x",
            "MARTINGALE": SNIPER_MARTINGALE,
            "payout_assumption": PAYOUT_85,
            "payout_label": "85% payout assumption — shadow simulation only",
            "wins": wins,
            "losses": losses,
            "ties": ties,
            "trades": wins + losses,
            "hit_rate": round(wins / (wins + losses), 6) if (wins + losses) else None,
            "max_drawdown": round(max_dd, 6),
            "days_recorded": len(ledger),
            "daily_history": ledger,
            "timezone_daily": "America/Sao_Paulo",
            "shadow_only": True,
            "synthetic_data": False,
            "DECISION": "AGUARDAR",
            "REAL_ORDERS": 0,
            "cost": "R$ 0",
        }

    def sniper_champion_engine(self, *, max_active_assets: int | None = None) -> dict[str, Any]:
        """Integra o Modo Sniper ao motor campeão (Exaustão Gráfica + Freio Anti-Loss Nível 1 +
        htf_trend_aligned) e à rotação dinâmica do ativo campeão + seletor multi-ativo (1..20).
        Consulta O(N) em passagem única no SQLite, sem impacto em latência.
        """
        from .all_assets_scanner import scan_shadow_opportunities

        shadow_scan = scan_shadow_opportunities(self.path, max_active_assets=max_active_assets)
        dyn_champ = shadow_scan.get("dynamic_champion") or {}
        multi_ranking = shadow_scan.get("qualified_multi_asset_ranking") or {}
        champ_asset = dyn_champ.get("current_champion_asset")
        champ_symbol = str(champ_asset["symbol"]) if isinstance(champ_asset, dict) and champ_asset.get("symbol") else None
        active_multi_symbols = {
            str(a["symbol"])
            for a in (multi_ranking.get("active_assets") or [])
            if isinstance(a, dict) and a.get("symbol")
        }

        with self._lock:
            has_ces = (
                self._conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chart_exhaustion_shadow_signals'"
                ).fetchone()
                is not None
            )
            all_trades = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT snapshot_id, symbol, direction, interval, timestamp_ms, settled_at_ms, "
                    "result, stake, pnl, bankroll_after, risk_guard_allowed, observed_payout "
                    "FROM sniper_sim_trades ORDER BY settled_at_ms ASC, snapshot_id ASC"
                ).fetchall()
            ]
            # O(N) single pass: carrega último estado causal de chart_exhaustion_shadow_signals por símbolo
            ces_by_symbol: dict[str, list[dict[str, Any]]] = {}
            ces_summary: dict[str, Any] = {
                "available": False,
                "level2_inversion_enabled": False,
                "unfiltered": metric_block(0, 0, 0),
                "level1_filtered": metric_block(0, 0, 0),
                "htf_selective": metric_block(0, 0, 0),
            }
            if has_ces:
                ces_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(chart_exhaustion_shadow_signals)")}
                time_col = "target_open_time_ms" if "target_open_time_ms" in ces_cols else ("basis_open_time_ms" if "basis_open_time_ms" in ces_cols else "signal_time_ms")
                hit_col = "hit_close_to_close" if "hit_close_to_close" in ces_cols else ("hit" if "hit" in ces_cols else "NULL")
                settled_expr = "settled" if "settled" in ces_cols else (f"CASE WHEN {hit_col} IS NOT NULL THEN 1 ELSE 0 END")
                has_al = "anti_loss_allowed" in ces_cols
                has_htf = "htf_trend_aligned" in ces_cols
                sel_al = "anti_loss_allowed" if has_al else "1 AS anti_loss_allowed"
                sel_htf = "htf_trend_aligned" if has_htf else "0 AS htf_trend_aligned"
                ces_rows = self._conn.execute(
                    f"SELECT symbol, interval, {time_col} AS signal_time_ms, direction, {settled_expr} AS settled, {hit_col} AS hit, {sel_al}, {sel_htf} "
                    "FROM chart_exhaustion_shadow_signals "
                    "WHERE direction IN ('CALL', 'PUT') "
                    f"ORDER BY {time_col} ASC"
                ).fetchall()
                u_w = u_l = u_t = 0
                l1_w = l1_l = l1_t = 0
                htf_w = htf_l = htf_t = 0
                for r in ces_rows:
                    row_d = dict(r)
                    ces_by_symbol.setdefault(str(row_d["symbol"]), []).append(row_d)
                    if int(row_d["settled"] or 0) == 1:
                        h = row_d["hit"]
                        al_ok = int(row_d["anti_loss_allowed"] if row_d["anti_loss_allowed"] is not None else 1) == 1
                        htf_ok = int(row_d["htf_trend_aligned"] or 0) == 1
                        if h == 1:
                            u_w += 1
                            if al_ok:
                                l1_w += 1
                                if htf_ok:
                                    htf_w += 1
                        elif h == 0:
                            u_l += 1
                            if al_ok:
                                l1_l += 1
                                if htf_ok:
                                    htf_l += 1
                        else:
                            u_t += 1
                            if al_ok:
                                l1_t += 1
                                if htf_ok:
                                    htf_t += 1
                ces_summary = {
                    "available": True,
                    "level2_inversion_enabled": False,
                    "unfiltered": metric_block(u_w, u_l, u_t),
                    "level1_filtered": metric_block(l1_w, l1_l, l1_t),
                    "htf_selective": metric_block(htf_w, htf_l, htf_t),
                }

        # Associação causal O(N) via ponteiro monotônico por símbolo (signal_time_ms <= trade.timestamp_ms)
        ces_ptr: dict[str, int] = {sym: 0 for sym in ces_by_symbol}
        champion_focused_trades: list[dict[str, Any]] = []
        multi_asset_focused_trades: list[dict[str, Any]] = []
        level1_aligned_trades: list[dict[str, Any]] = []
        htf_aligned_trades: list[dict[str, Any]] = []

        for tr in all_trades:
            sym = str(tr["symbol"])
            if champ_symbol is not None and sym == champ_symbol:
                champion_focused_trades.append(tr)
            if sym in active_multi_symbols:
                multi_asset_focused_trades.append(tr)
            sym_ces = ces_by_symbol.get(sym)
            if sym_ces:
                idx = ces_ptr[sym]
                ts = int(tr["timestamp_ms"])
                while idx + 1 < len(sym_ces) and int(sym_ces[idx + 1]["signal_time_ms"]) <= ts:
                    idx += 1
                ces_ptr[sym] = idx
                latest_ces = sym_ces[idx] if int(sym_ces[idx]["signal_time_ms"]) <= ts else None
                if latest_ces is not None:
                    al_ok = int(latest_ces["anti_loss_allowed"] if latest_ces["anti_loss_allowed"] is not None else 1) == 1
                    dir_ok = str(latest_ces["direction"]) == str(tr["direction"])
                    if al_ok and dir_ok:
                        level1_aligned_trades.append(tr)
                        if int(latest_ces["htf_trend_aligned"] or 0) == 1:
                            htf_aligned_trades.append(tr)

        return {
            "dynamic_champion": dyn_champ,
            "qualified_multi_asset_ranking": multi_ranking,
            "sniper_champion_engine": {
                "engine_name": "CHART_EXHAUSTION_ANTILOSS_L1_PLUS_DYNAMIC_CHAMPION",
                "strictly_causal": True,
                "level2_inversion_enabled": False,
                "chart_exhaustion_level1_summary": ces_summary,
                "champion_focus_symbol": champ_symbol,
                "active_multi_asset_symbols": sorted(active_multi_symbols),
                "simulation_comparison": {
                    "all_assets": _replay_focused_simulation(all_trades),
                    "dynamic_champion_focused": _replay_focused_simulation(champion_focused_trades),
                    "multi_asset_focused": _replay_focused_simulation(multi_asset_focused_trades),
                    "champion_engine_level1_aligned": _replay_focused_simulation(level1_aligned_trades),
                    "champion_engine_htf_aligned": _replay_focused_simulation(htf_aligned_trades),
                },
                "risk_guard_preserved": True,
                "isolated_bankroll_usd": SNIPER_SIM_START_BANKROLL,
                "shadow_only": True,
                "DECISION": "AGUARDAR",
                "REAL_ORDERS": 0,
                "MARTINGALE": "1.0x_HARD_BLOCKED",
                "cost": "R$ 0",
            },
        }

    def asymmetric_payoff_evaluation(self) -> dict[str, Any]:
        """Avaliação em sombra de payoff assimétrico (triple-barrier com taxas reais) sobre sinais filtrados."""
        from .triple_barrier_shadow import evaluate_filtered_signals_asymmetric

        return evaluate_filtered_signals_asymmetric(self.path)

    # -- ciclo / loop -------------------------------------------------------
    def run_cycle(self, now_ms: int | None = None) -> dict[str, Any]:
        started = time.monotonic()
        report = self.collect_once(now_ms)
        report["scored"] = self.score_pending(now_ms)
        self.cycles += 1
        self.last_cycle_ms = int(time.time() * 1000)
        self.last_cycle_duration_s = round(time.monotonic() - started, 3)
        return report

    async def loop(self, interval_s: float = COLLECT_INTERVAL_S) -> None:
        if not self.enabled:
            return
        self.loop_running = True
        try:
            while not self._closed:
                try:
                    await asyncio.wait_for(asyncio.to_thread(self.run_cycle), timeout=CYCLE_BUDGET_S + 20.0)
                    self.last_error = None
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.last_error = type(exc).__name__ + ": " + str(exc)[:200]
                    log.warning("microstructure loop: ciclo falhou: %s", self.last_error)
                self.loop_iterations += 1
                await asyncio.sleep(interval_s)
        finally:
            self.loop_running = False
