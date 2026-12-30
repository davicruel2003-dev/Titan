"""Camada A (sombra 24/7) + Camada B (modo operacional Operar ON/OFF), estritamente separadas.

Camada A — Continuous Shadow Prediction, Anti-Repeat-Loss & Auto-Optimizer Engine:
  * roda sempre em segundo plano enquanto o servidor está vivo (sem bloquear o event loop);
  * lê candles REAIS fechados de TODOS os ativos (sem limite de 1 ou 10 ativos);
  * emite apenas previsões sombra (SHADOW_UP / SHADOW_DOWN / SHADOW_ABSTAIN), pontua
    contra o próximo candle fechado real e mede hit-rate, Brier, ECE, guarda anti-loss
    por sequência e memória persistente de padrões de perda repetida;
  * dispara automaticamente o otimizador Champion-vs-Challenger por domínio e por ativo;
  * persiste SOMENTE em tabelas isoladas do SQLite WAL shadow_learning.db.

Camada B — Modo operacional (Operar = ON/OFF):
  * padrão no startup: OFF (IDLE_FROZEN);
  * só com Operar = ON o ciclo separado AGUARDAR/COMPRA/VENDA (paper/analítico) conta
    wins/losses operacionais, em tabelas próprias;
  * com Operar = OFF as métricas operacionais ficam 100% congeladas.

Nunca envia ordens: REAL_ORDERS = 0, DECISION = "AGUARDAR". Zero dado sintético.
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
from .collection_gate import IngestionType, SourceCategory, ensure_provenance_table, gated_urllib_get_bytes, get_candle_provenance, get_gate, record_provenance_in_tx
from pathlib import Path
from typing import Any, Callable

from .chart_exhaustion_shadow import ChartExhaustionShadowTracker
from .online_loss_learner import OnlineLossLearner, extract_causal_fingerprint

# Desligado do runtime: 37 acertos / 54 erros ao vivo, sem acompanhamento contrafactual.
ONLINE_LOSS_LEARNER_RUNTIME = False
# Desligado do runtime: chart_exhaustion_1m e modos 1m com lucro simulado negativo.
CHART_EXHAUSTION_RUNTIME = False
# Preditor legado e otimizador que treina nele: fora do runtime. O loop segue só como host do feed e da descoberta.
LEGACY_SHADOW_PREDICTOR_RUNTIME = False
LEGACY_SHADOW_OPTIMIZER_RUNTIME = False
from .method_discovery import (
    POLL_INTERVAL_S as DISCOVERY_POLL_S,
    MethodDiscovery,
    discovery_enabled,
    poll_and_score_sync,
    resolve_discovery_db_path,
)
from .xglobal_rest_feed import (
    POLL_INTERVAL_S,
    poll_xglobal_rest_candles_sync,
    xglobal_rest_feed_enabled,
)
from .safety import MARTINGALE, REAL_ORDERS
from .shadow_optimizer import (
    DEFAULT_MAX_CANDIDATES,
    ShadowAutoOptimizer,
    classify_causal_context,
    ev_at_85_payout,
    safety_flags,
    wilson_lcb_95,
    wilson_ucb_95,
)

log = logging.getLogger(__name__)

DECISION = "AGUARDAR"
SHADOW_UP = "SHADOW_UP"
SHADOW_DOWN = "SHADOW_DOWN"
SHADOW_ABSTAIN = "SHADOW_ABSTAIN"

DOMAIN_CRYPTO_SPOT = "CRYPTO_SPOT"
DOMAIN_XGLOBAL_OTC = "XGLOBAL_OTC"
DOMAIN_STORE = "TITAN_STORE"

XGLOBAL_ONLY_MODE = True
BINANCE_ENABLED = False

PUBLIC_SPOT_SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT", "BCHUSDT")
_KRAKEN_PAIR = {"BTCUSDT": "XBTUSD", "ETHUSDT": "ETHUSD", "SOLUSDT": "SOLUSD", "XRPUSDT": "XRPUSD", "ADAUSDT": "ADAUSD", "BCHUSDT": "BCHUSD"}
_COINBASE_PRODUCT = {"BTCUSDT": "BTC-USD", "ETHUSDT": "ETH-USD", "SOLUSDT": "SOL-USD", "XRPUSDT": "XRP-USD", "ADAUSDT": "ADA-USD", "BCHUSDT": "BCH-USD"}

INTERVAL = "1m"
INTERVAL_MS = 60_000
MIN_HISTORY = 12
LOOKBACK = 60
ROLLING_WINDOW = 200
ANTI_LOSS_STREAK_GUARD = 3
ANTI_LOSS_COOLDOWN = 2
REPEAT_LOSS_MIN_N = 10
REPEAT_LOSS_MAX_HIT_RATE = 0.42
LOOP_INTERVAL_S = 30.0
FETCH_INTERVAL_S = 60.0
HTTP_TIMEOUT_S = 8.0
INITIAL_BANKROLL = 20.0
STAKE = 1.0


def _interval_to_ms(interval: str) -> int:
    raw = str(interval or "1m").strip().lower()
    if raw.endswith("ms"):
        try:
            return max(1_000, int(raw[:-2]))
        except ValueError:
            return INTERVAL_MS
    units = {"s": 1_000, "m": 60_000, "h": 3_600_000, "d": 86_400_000}
    if raw and raw[-1] in units:
        try:
            return max(1_000, int(raw[:-1]) * units[raw[-1]])
        except ValueError:
            return INTERVAL_MS
    return INTERVAL_MS


def resolve_shadow_db_path(data_dir: str | Path) -> Path:
    override = os.environ.get("TITAN_SHADOW_DB", "").strip()
    if override:
        return Path(override)
    data = Path("/data")
    if data.is_dir() and os.access(data, os.W_OK):
        return data / "shadow_learning.db"
    return Path(data_dir) / "shadow_learning.db"


def public_fetch_enabled() -> bool:
    """Modo X Global ONLY: coleta pública externa (Binance/Kraken/Coinbase) desligada por padrão.

    Somente pode ser habilitada explicitamente fora de pytest com TITAN_SHADOW_PUBLIC_FETCH=1.
    Binance foi removida permanentemente das fontes públicas.
    """
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    if not get_gate().authorize(
        SourceCategory.MARKET_DATA,
        "public_spot",
        "check_enabled",
        "shadow_learning.public_fetch_enabled",
    ).allowed:
        return False
    flag = os.environ.get("TITAN_SHADOW_PUBLIC_FETCH", "").strip().lower()
    if flag in {"1", "on", "true", "yes"}:
        return True
    return False


# ---------------------------------------------------------------------------
# Combustível gratuito: APIs públicas somente leitura de cripto spot
# ---------------------------------------------------------------------------

HttpGet = Callable[[str], Any]


def _default_http_get(url: str) -> Any:
    raw = gated_urllib_get_bytes(
        url,
        category=SourceCategory.MARKET_DATA,
        source="public_spot",
        caller="shadow_learning._default_http_get",
        headers={"User-Agent": "TITAN-shadow-learning/1.0", "Accept": "application/json"},
        timeout=HTTP_TIMEOUT_S,
    )
    return json.loads(raw.decode("utf-8"))


def _f(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


PUBLIC_SPOT_INTERVALS: tuple[str, ...] = ("1m", "5m", "15m")
_KRAKEN_INTERVAL_MIN = {"1m": 1, "5m": 5, "15m": 15}
_COINBASE_GRANULARITY = {"1m": 60, "5m": 300, "15m": 900}


def normalize_public_interval(interval: str | None) -> str:
    raw = str(interval or INTERVAL).strip().lower()
    if raw not in PUBLIC_SPOT_INTERVALS:
        raise ValueError("INTERVAL_NOT_IN_PUBLIC_SPOT_TIMEFRAMES")
    return raw


def _row(
    symbol: str,
    open_s: Any,
    o: Any,
    h: Any,
    l: Any,
    c: Any,
    v: Any,
    source: str,
    interval: str = INTERVAL,
) -> dict[str, Any] | None:
    t = _f(open_s)
    vals = [_f(o), _f(h), _f(l), _f(c)]
    if t is None or any(x is None or x <= 0 for x in vals):
        return None
    op, hi, lo, cl = vals
    if hi < max(op, cl) or lo > min(op, cl):
        return None
    vol = _f(v)
    return {
        "symbol": symbol,
        "domain": DOMAIN_CRYPTO_SPOT,
        "interval": interval,
        "open_time_ms": int(round(t * 1000)),
        "open": op,
        "high": hi,
        "low": lo,
        "close": cl,
        "volume": vol if vol is not None and vol >= 0 else 0.0,
        "source": source,
    }


def _closed_only(rows: list[dict[str, Any]], now_ms: int, interval: str = INTERVAL) -> list[dict[str, Any]]:
    step_ms = _interval_to_ms(interval)
    closed = [r for r in rows if r["open_time_ms"] + step_ms <= now_ms]
    closed.sort(key=lambda r: r["open_time_ms"])
    return closed


def parse_kraken(symbol: str, payload: Any, now_ms: int, interval: str = INTERVAL) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("KRAKEN_ERROR")
    result = payload.get("result") or {}
    rows = [v for k, v in result.items() if k != "last" and isinstance(v, list)]
    if not rows:
        raise ValueError("KRAKEN_EMPTY")
    out = []
    for r in rows[0]:
        if not isinstance(r, list) or len(r) < 7:
            continue
        item = _row(symbol, r[0], r[1], r[2], r[3], r[4], r[6], "KRAKEN_PUBLIC_OHLC", interval)
        if item:
            out.append(item)
    return _closed_only(out, now_ms, interval)


def parse_coinbase(symbol: str, payload: Any, now_ms: int, interval: str = INTERVAL) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ValueError("COINBASE_ERROR")
    out = []
    for r in payload:
        # [time, low, high, open, close, volume]
        if not isinstance(r, list) or len(r) < 6:
            continue
        item = _row(symbol, r[0], r[3], r[2], r[1], r[4], r[5], "COINBASE_PUBLIC_CANDLES", interval)
        if item:
            out.append(item)
    return _closed_only(out, now_ms, interval)


def _public_sources(interval: str) -> tuple[tuple[str, Callable[[str], str], Callable[..., list[dict[str, Any]]]], ...]:
    kraken_iv = _KRAKEN_INTERVAL_MIN[interval]
    coinbase_g = _COINBASE_GRANULARITY[interval]
    # Binance removida permanentemente — operação estrita X Global ONLY.
    return (
        ("kraken", lambda s: "https://api.kraken.com/0/public/OHLC?pair=" + _KRAKEN_PAIR[s] + "&interval=" + str(kraken_iv), parse_kraken),
        ("coinbase", lambda s: "https://api.exchange.coinbase.com/products/" + _COINBASE_PRODUCT[s] + "/candles?granularity=" + str(coinbase_g), parse_coinbase),
    )


PUBLIC_SOURCES = _public_sources(INTERVAL)


def fetch_public_spot_candles(
    symbol: str,
    *,
    http_get: HttpGet | None = None,
    now_ms: int | None = None,
    interval: str = INTERVAL,
) -> tuple[list[dict[str, Any]], str | None, list[dict[str, str]]]:
    """Busca candles fechados reais (1m/5m/15m) sem Binance (desligado por padrão em modo X Global ONLY).

    Descarta estritamente o candle ainda em formação. Cada timeframe é buscado e
    armazenado separadamente; nunca mistura intervalos nem domínios.
    """
    if symbol not in PUBLIC_SPOT_SYMBOLS:
        raise ValueError("SYMBOL_NOT_IN_PUBLIC_SPOT_UNIVERSE")
    interval = normalize_public_interval(interval)
    getter = http_get or _default_http_get
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    errors: list[dict[str, str]] = []
    for name, url_fn, parser in _public_sources(interval):
        try:
            rows = parser(symbol, getter(url_fn(symbol)), now_ms, interval)
            if rows:
                return rows, name, errors
            errors.append({"source": name, "error": "NO_CLOSED_CANDLES"})
        except Exception as exc:  # failover honesto: registra e tenta a próxima fonte
            errors.append({"source": name, "error": type(exc).__name__ + ": " + str(exc)[:120]})
    return [], None, errors


# ---------------------------------------------------------------------------
# Preditor sombra causal (usa somente candles até o candle-base, inclusive)
# ---------------------------------------------------------------------------

LOW_ACCURACY_MIN_N = 20
LOW_ACCURACY_HARD_MIN_N = 30
LOW_ACCURACY_HARD_MAX_HR = 0.46
LOW_ACCURACY_BREAKEVEN_UCB = 1.0 / 1.85
LOW_ACCURACY_WINDOW = 40
LOW_ACCURACY_COOLDOWN_BARS = 30
MR_MIN_CONFIDENCE_MARGIN = 0.06  # >= 0.56 / <= 0.44
NORMAL_BREAKEVEN_HIT_RATE = 1.0 / 1.85  # 54.054% (payout 85%)
NORMAL_PROSPECTIVE_MIN_N = 20
CHAMPION_PROSPECTIVE_TARGET_N = 100


def compute_causal_candle_indicators(candles_slice: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute strictly causal candle indicators up to and including candles_slice[-1]."""
    if not candles_slice:
        return {
            "rsi": None,
            "bb_z": None,
            "wick_ratio": None,
            "upper_wick_ratio": None,
            "lower_wick_ratio": None,
            "streak": 0,
            "body_ratio": None,
        }
    closes = [float(c["close"]) for c in candles_slice]
    last = candles_slice[-1]
    o = float(last.get("open", last["close"]))
    h = float(last.get("high", last["close"]))
    l = float(last.get("low", last["close"]))
    c = float(last["close"])
    rng = h - l
    body = abs(c - o)
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l
    if rng > 1e-12:
        upper_wick_ratio = round(upper_wick / rng, 4)
        lower_wick_ratio = round(lower_wick / rng, 4)
        wick_ratio = round((upper_wick + lower_wick) / rng, 4)
        body_ratio = round(body / rng, 4)
    else:
        upper_wick_ratio = 0.0
        lower_wick_ratio = 0.0
        wick_ratio = 0.0
        body_ratio = 0.0

    streak = 0
    last_dir = 1 if c > o else (-1 if c < o else 0)
    if last_dir != 0:
        for bar in reversed(candles_slice):
            bo = float(bar.get("open", bar["close"]))
            bc = float(bar["close"])
            bd = 1 if bc > bo else (-1 if bc < bo else 0)
            if bd == last_dir:
                streak += last_dir
            else:
                break

    rsi: float | None = None
    if len(closes) >= 2:
        rets = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
        rsi_rets = rets[-14:]
        gains = sum(r for r in rsi_rets if r > 0.0) / max(1, len(rsi_rets))
        losses = sum(-r for r in rsi_rets if r < 0.0) / max(1, len(rsi_rets))
        if losses <= 0.0 and gains <= 0.0:
            rsi = 50.0
        elif losses <= 0.0:
            rsi = 100.0
        else:
            rsi = round(100.0 - (100.0 / (1.0 + gains / losses)), 2)

    win20 = closes[-20:]
    mu20 = sum(win20) / max(1, len(win20))
    var20 = sum((x - mu20) ** 2 for x in win20) / max(1, len(win20))
    sd20 = math.sqrt(var20)
    bb_z = round((closes[-1] - mu20) / sd20, 4) if sd20 > 1e-12 else 0.0

    return {
        "rsi": rsi,
        "bb_z": bb_z,
        "wick_ratio": wick_ratio,
        "upper_wick_ratio": upper_wick_ratio,
        "lower_wick_ratio": lower_wick_ratio,
        "streak": streak,
        "body_ratio": body_ratio,
    }


def shadow_predict(closes: list[float], interval: str = "1m") -> tuple[str, float]:
    """Retorna (direção sombra, p_up) estritamente causal.

    Em 5m/15m aplica reversão à média causal (RSI-14 + rev5, margem >= 0.06) validada
    em walk-forward OOS cronológico com purge (corrigindo o anti-sinal de momentum em 15m).
    Em 1m mantém a combinação causal padrão de momentum curto + reversão de 5 candles.
    """
    if len(closes) < MIN_HISTORY:
        return SHADOW_ABSTAIN, 0.5
    rets = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    recent = rets[-LOOKBACK:]
    scale = sum(abs(r) for r in recent) / max(1, len(recent))
    if scale <= 0:
        return SHADOW_ABSTAIN, 0.5
    rev5 = -(closes[-1] - closes[-6]) / scale
    norm_itv = normalize_public_interval(interval)
    if norm_itv in ("5m", "15m"):
        rsi_rets = rets[-14:]
        gains = sum(r for r in rsi_rets if r > 0.0) / max(1, len(rsi_rets))
        losses = sum(-r for r in rsi_rets if r < 0.0) / max(1, len(rsi_rets))
        if losses <= 0.0 and gains <= 0.0:
            rsi = 50.0
        elif losses <= 0.0:
            rsi = 100.0
        else:
            rsi = 100.0 - (100.0 / (1.0 + gains / losses))
        score = ((50.0 - rsi) / 18.0) * 0.6 + rev5 * 0.4
        p_up = 1.0 / (1.0 + math.exp(-max(-6.0, min(6.0, score)) / 2.0))
        if abs(p_up - 0.5) < MR_MIN_CONFIDENCE_MARGIN:
            return SHADOW_ABSTAIN, p_up
        return (SHADOW_UP if p_up > 0.5 else SHADOW_DOWN), p_up
    mom3 = sum(rets[-3:]) / scale
    score = 0.6 * mom3 + 0.4 * rev5
    p_up = 1.0 / (1.0 + math.exp(-max(-6.0, min(6.0, score)) / 2.0))
    if abs(p_up - 0.5) < 0.02:
        return SHADOW_ABSTAIN, p_up
    return (SHADOW_UP if p_up > 0.5 else SHADOW_DOWN), p_up


def _direction(prev_close: float, close: float) -> str:
    if close > prev_close:
        return "UP"
    if close < prev_close:
        return "DOWN"
    return "TIE"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS shadow_candles (
  symbol TEXT NOT NULL,
  domain TEXT NOT NULL,
  interval TEXT NOT NULL,
  open_time_ms INTEGER NOT NULL,
  open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL, volume REAL NOT NULL,
  source TEXT NOT NULL,
  fetched_at_ms INTEGER NOT NULL,
  PRIMARY KEY (symbol, domain, interval, open_time_ms)
);
CREATE TABLE IF NOT EXISTS shadow_predictions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  domain TEXT NOT NULL,
  interval TEXT NOT NULL,
  basis_open_time_ms INTEGER NOT NULL,
  target_open_time_ms INTEGER NOT NULL,
  basis_close REAL NOT NULL,
  prediction TEXT NOT NULL,
  raw_prediction TEXT NOT NULL,
  p_up REAL NOT NULL,
  anti_loss_guard INTEGER NOT NULL DEFAULT 0,
  repeat_loss_block INTEGER NOT NULL DEFAULT 0,
  low_accuracy_suppression INTEGER NOT NULL DEFAULT 0,
  prospective_abstain_reason TEXT,
  regime TEXT NOT NULL DEFAULT 'RANGING',
  volatility_bucket TEXT NOT NULL DEFAULT 'MEDIUM',
  created_at_ms INTEGER NOT NULL,
  outcome TEXT,
  target_close REAL,
  hit INTEGER,
  scored_at_ms INTEGER,
  UNIQUE (symbol, domain, interval, target_open_time_ms)
);
CREATE TABLE IF NOT EXISTS shadow_loss_patterns (
  domain TEXT NOT NULL,
  symbol TEXT NOT NULL,
  regime TEXT NOT NULL,
  volatility_bucket TEXT NOT NULL,
  direction TEXT NOT NULL,
  total_n INTEGER NOT NULL DEFAULT 0,
  hits INTEGER NOT NULL DEFAULT 0,
  losses INTEGER NOT NULL DEFAULT 0,
  hit_rate REAL,
  blocked INTEGER NOT NULL DEFAULT 0,
  updated_at_ms INTEGER NOT NULL,
  PRIMARY KEY (domain, symbol, regime, volatility_bucket, direction)
);
CREATE TABLE IF NOT EXISTS shadow_learning_metrics (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  recorded_at_ms INTEGER NOT NULL,
  payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shadow_state (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS operational_decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  domain TEXT NOT NULL,
  interval TEXT NOT NULL,
  basis_open_time_ms INTEGER NOT NULL,
  target_open_time_ms INTEGER NOT NULL,
  basis_close REAL NOT NULL,
  action TEXT NOT NULL,
  created_at_ms INTEGER NOT NULL,
  outcome TEXT,
  result TEXT,
  pnl REAL,
  scored_at_ms INTEGER,
  UNIQUE (symbol, domain, interval, target_open_time_ms)
);
"""


class ShadowLearningEngine:
    def __init__(
        self,
        shadow_db_path: str | Path,
        main_store: Any | None = None,
        *,
        http_get: HttpGet | None = None,
        fetch_enabled: bool | None = None,
    ):
        self.path = Path(shadow_db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.main_store = main_store
        self.http_get = http_get
        self.fetch_enabled = public_fetch_enabled() if fetch_enabled is None else bool(fetch_enabled)
        self.last_xglobal_rest_ms = None
        self.last_discovery_ms = None
        self.method_discovery = None
        self.xglobal_rest_report = None
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SCHEMA)
        ensure_provenance_table(self._conn)
        self._migrate_schema()
        self._conn.commit()
        self.optimizer = ShadowAutoOptimizer(self._conn, self._lock)
        self.online_loss_learner = OnlineLossLearner(self._conn, self._lock)
        self.chart_exhaustion = ChartExhaustionShadowTracker(
            self._conn, self._lock, online_loss_learner=self.online_loss_learner
        )
        self.loop_running = False
        self.loop_iterations = 0
        self.last_cycle_ms: int | None = None
        self.last_cycle_latency_ms: float | None = None
        self.last_error: str | None = None
        self.last_series_errors: list[dict[str, str]] = []
        self.last_fetch_ms: int | None = None
        self.fetch_report: dict[str, Any] = {"enabled": self.fetch_enabled, "symbols": {}}
        # Padrão no startup: Operar = OFF. Não persiste ON entre reinícios (segurança).
        self._set_state("operar_enabled", "0")
        self._ensure_operational_account()

    def _migrate_schema(self) -> None:
        cols = {
            r["name"]
            for r in self._conn.execute("PRAGMA table_info(shadow_predictions)").fetchall()
        }
        if "repeat_loss_block" not in cols:
            self._conn.execute("ALTER TABLE shadow_predictions ADD COLUMN repeat_loss_block INTEGER NOT NULL DEFAULT 0")
        if "regime" not in cols:
            self._conn.execute("ALTER TABLE shadow_predictions ADD COLUMN regime TEXT NOT NULL DEFAULT 'RANGING'")
        if "volatility_bucket" not in cols:
            self._conn.execute("ALTER TABLE shadow_predictions ADD COLUMN volatility_bucket TEXT NOT NULL DEFAULT 'MEDIUM'")
        if "low_accuracy_suppression" not in cols:
            self._conn.execute("ALTER TABLE shadow_predictions ADD COLUMN low_accuracy_suppression INTEGER NOT NULL DEFAULT 0")
        if "prospective_abstain_reason" not in cols:
            self._conn.execute("ALTER TABLE shadow_predictions ADD COLUMN prospective_abstain_reason TEXT")

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self._conn.close()

    def _get_state(self, key: str, default: str | None = None) -> str | None:
        row = self._conn.execute("SELECT value FROM shadow_state WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def _set_state(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO shadow_state (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self._conn.commit()

    def _ensure_operational_account(self) -> None:
        if self._get_state("operational_bankroll") is None:
            for k, v in {
                "operational_bankroll": repr(INITIAL_BANKROLL),
                "operational_wins": "0",
                "operational_losses": "0",
                "operational_ties": "0",
                "operational_pnl": "0.0",
            }.items():
                self._set_state(k, v)

    def operar_enabled(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            return self._get_state("operar_enabled", "0") == "1"

    def set_operar(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                raise RuntimeError("SHADOW_ENGINE_CLOSED")
            self._set_state("operar_enabled", "1" if enabled else "0")
            self._set_state("operar_changed_at_ms", str(int(time.time() * 1000)))
            if not enabled:
                # Pendências operacionais abertas são congeladas (nunca pontuadas depois).
                self._conn.execute(
                    "UPDATE operational_decisions SET outcome='FROZEN_UNSCORED' WHERE outcome IS NULL"
                )
                self._conn.commit()
        return self.status()

    def _closed_market_symbols(self) -> set[str]:
        closed: set[str] = set()
        store = self.main_store
        if store is None:
            return closed
        try:
            with store._lock:
                exists = store._conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='bridge_asset_flags'"
                ).fetchone()
                if exists:
                    for row in store._conn.execute("SELECT symbol FROM bridge_asset_flags WHERE market_closed=1"):
                        closed.add(row["symbol"])
        except Exception:
            log.exception("shadow: falha lendo bridge_asset_flags")
        return closed

    def load_series(self) -> tuple[dict[tuple[str, str, str], list[dict[str, Any]]], list[str]]:
        series: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        closed_syms = self._closed_market_symbols()
        excluded: set[str] = set()
        store = self.main_store
        if store is not None:
            try:
                with store._lock:
                    rows = store._conn.execute(
                        """SELECT symbol, interval, open_time_ms, open, high, low, close, volume
                           FROM candles WHERE complete=1 AND integrity_ok=1
                           ORDER BY symbol, interval, open_time_ms"""
                    ).fetchall()
                for r in rows:
                    sym = r["symbol"]
                    if sym in closed_syms:
                        excluded.add(sym)
                        continue
                    domain = DOMAIN_XGLOBAL_OTC if sym.upper().endswith(".OTC") else DOMAIN_STORE
                    series.setdefault((sym, domain, r["interval"]), []).append(dict(r))
            except Exception:
                log.exception("shadow: falha lendo candles do store principal")
        with self._lock:
            if self._closed:
                return series, sorted(excluded)
            for r in self._conn.execute(
                "SELECT symbol, domain, interval, open_time_ms, open, high, low, close, volume, source FROM shadow_candles ORDER BY symbol, domain, interval, open_time_ms"
            ):
                if "binance" in str(r["source"] or "").lower():
                    continue
                series.setdefault((r["symbol"], r["domain"], r["interval"]), []).append(dict(r))
        return series, sorted(excluded)

    def store_public_candles(self, rows: list[dict[str, Any]], now_ms: int | None = None) -> dict[str, int]:
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        inserted = duplicates = rejected = 0
        with self._lock:
            if self._closed:
                return {"inserted": 0, "duplicates_ignored": 0, "rejected": len(rows)}
            try:
                return self._store_public_candles_tx(rows, now_ms)
            except Exception:
                # Falha (inclusive na proveniência) desfaz candles e proveniência deste banco.
                self._conn.rollback()
                raise

    def _store_public_candles_tx(self, rows: list[dict[str, Any]], now_ms: int) -> dict[str, int]:
        inserted = duplicates = rejected = 0
        if True:
            for r in rows:
                if (
                    r.get("domain") != DOMAIN_CRYPTO_SPOT
                    or str(r.get("symbol", "")).upper().endswith(".OTC")
                    or "binance" in str(r.get("source") or "").lower()
                ):
                    rejected += 1
                    continue
                cur = self._conn.execute(
                    """INSERT OR IGNORE INTO shadow_candles
                       (symbol, domain, interval, open_time_ms, open, high, low, close, volume, source, fetched_at_ms)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (r["symbol"], DOMAIN_CRYPTO_SPOT, r["interval"], r["open_time_ms"], r["open"], r["high"], r["low"], r["close"], r["volume"], r["source"], now_ms),
                )
                if cur.rowcount == 1:
                    record_provenance_in_tx(
                        self._conn,
                        candle_table="shadow_candles",
                        symbol=r["symbol"],
                        domain=DOMAIN_CRYPTO_SPOT,
                        interval=r["interval"],
                        open_time_ms=r["open_time_ms"],
                        source=str(r.get("source") or "public_spot"),
                        received_at_ms=now_ms,
                        authorization_id=str(r.get("authorization_id") or "INTERNAL_LOCAL"),
                        ingest_path="shadow_learning.ingest_public_candles",
                        ingestion_type=IngestionType.TITAN_COLLECTION,
                    )
                    inserted += 1
                else:
                    duplicates += 1
            self._conn.commit()
        return {"inserted": inserted, "duplicates_ignored": duplicates, "rejected": rejected}

    def fetch_fuel(self, now_ms: int | None = None) -> dict[str, Any]:
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        report: dict[str, Any] = {
            "enabled": True,
            "domain": DOMAIN_CRYPTO_SPOT,
            "intervals": list(PUBLIC_SPOT_INTERVALS),
            "symbols": {},
            "fetched_at_ms": now_ms,
        }
        for sym in PUBLIC_SPOT_SYMBOLS:
            per_tf: dict[str, Any] = {}
            for interval in PUBLIC_SPOT_INTERVALS:
                rows, source, errors = fetch_public_spot_candles(
                    sym, http_get=self.http_get, now_ms=now_ms, interval=interval
                )
                rows = [r for r in rows if r.get("interval") == interval and r.get("domain") == DOMAIN_CRYPTO_SPOT]
                stored = self.store_public_candles(rows, now_ms) if rows else {"inserted": 0, "duplicates_ignored": 0, "rejected": 0}
                per_tf[interval] = {"source": source, "closed_candles_received": len(rows), **stored, "errors": errors}
            # Keep the historical 1m summary at symbols[sym] for compatibility,
            # and expose every timeframe under by_interval without mixing them.
            summary = dict(per_tf.get("1m") or {})
            summary["by_interval"] = per_tf
            report["symbols"][sym] = summary
        self.last_fetch_ms = now_ms
        self.fetch_report = report
        return report

    def run_cycle(self, now_ms: int | None = None) -> dict[str, Any]:
        t0 = time.perf_counter()
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        series, excluded = self.load_series()
        series_errors: list[dict[str, str]] = []
        with self._lock:
            if self._closed:
                return {"recorded_at_ms": now_ms, "closed": True}
            operar = self._get_state("operar_enabled", "0") == "1"
            for key, candles in sorted(series.items()):
                try:
                    self._process_series(key, candles, now_ms, operar)
                except Exception as exc:
                    self._conn.rollback()
                    err = {"symbol": key[0], "domain": key[1], "interval": key[2], "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
                    series_errors.append(err)
                    log.exception("shadow: falha isolada na série %s", key)
            metrics = self._compute_metrics(now_ms, len(series), excluded)
            self._conn.execute(
                "INSERT INTO shadow_learning_metrics (recorded_at_ms, payload) VALUES (?,?)",
                (now_ms, json.dumps(metrics, sort_keys=True)),
            )
            self._conn.execute(
                "DELETE FROM shadow_learning_metrics WHERE id NOT IN (SELECT id FROM shadow_learning_metrics ORDER BY id DESC LIMIT 500)"
            )
            self._conn.commit()
        self.last_series_errors = series_errors
        # 24/7 autonomous shadow optimization (runs even when Operar = OFF, strictly off event loop)
        try:
            if not self._closed and LEGACY_SHADOW_OPTIMIZER_RUNTIME:
                self.optimizer.maybe_run_auto_cycle(series, now_ms=now_ms)
        except Exception:
            log.exception("shadow: falha isolada no auto-otimizador")
        self.last_cycle_ms = now_ms
        self.last_cycle_latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return metrics

    def run_optimizer_cycle(
        self,
        *,
        domain: str | None = None,
        max_candidates: int = DEFAULT_MAX_CANDIDATES,
        force: bool = True,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Executa um ciclo limitado do otimizador em sombra (somente sombra, sem tocar banca)."""
        if not LEGACY_SHADOW_OPTIMIZER_RUNTIME:
            series, _ = self.load_series()
            return {
                "ran": False,
                "runtime_enabled": False,
                "reason": "otimizador legado desligado; historico preservado",
                "optimizer": self.optimizer.status(series=series),
            }
        series, _ = self.load_series()
        report = self.optimizer.run_cycle_for_series(
            series,
            domain_filter=domain,
            max_candidates=max_candidates,
            force=force,
            now_ms=now_ms,
        )
        return {
            **report,
            "optimizer": self.optimizer.status(series=series),
        }

    def _anti_loss_active(self, symbol: str, domain: str, interval: str) -> bool:
        rows = self._conn.execute(
            """SELECT hit, target_open_time_ms FROM shadow_predictions
               WHERE symbol=? AND domain=? AND interval=? AND hit IS NOT NULL AND prediction != ?
               ORDER BY target_open_time_ms DESC LIMIT ?""",
            (symbol, domain, interval, SHADOW_ABSTAIN, ANTI_LOSS_STREAK_GUARD),
        ).fetchall()
        if len(rows) < ANTI_LOSS_STREAK_GUARD or any(r["hit"] != 0 for r in rows):
            return False
        last_loss_target = rows[0]["target_open_time_ms"]
        guarded = self._conn.execute(
            """SELECT COUNT(*) AS n FROM shadow_predictions
               WHERE symbol=? AND domain=? AND interval=? AND anti_loss_guard=1 AND basis_open_time_ms >= ?""",
            (symbol, domain, interval, last_loss_target),
        ).fetchone()["n"]
        return guarded < ANTI_LOSS_COOLDOWN

    def _is_low_accuracy_suppressed(self, symbol: str, domain: str, interval: str) -> bool:
        """Suprime série degradada para ABSTAIN quando a taxa recente cai abaixo do patamar estatístico."""
        rows = self._conn.execute(
            """SELECT hit, target_open_time_ms FROM shadow_predictions
               WHERE symbol=? AND domain=? AND interval=? AND hit IS NOT NULL AND prediction != ?
               ORDER BY target_open_time_ms DESC LIMIT ?""",
            (symbol, domain, interval, SHADOW_ABSTAIN, LOW_ACCURACY_WINDOW),
        ).fetchall()
        n = len(rows)
        if n < LOW_ACCURACY_MIN_N:
            return False
        hits = sum(1 for r in rows if int(r["hit"]) == 1)
        hr = hits / n
        ucb = wilson_ucb_95(hits, n)
        degraded = (ucb is not None and ucb < LOW_ACCURACY_BREAKEVEN_UCB) or (
            n >= LOW_ACCURACY_HARD_MIN_N and hr < LOW_ACCURACY_HARD_MAX_HR
        )
        if not degraded:
            return False
        last_scored_target = int(rows[0]["target_open_time_ms"])
        suppressed_since = self._conn.execute(
            """SELECT COUNT(*) AS n FROM shadow_predictions
               WHERE symbol=? AND domain=? AND interval=? AND low_accuracy_suppression=1 AND basis_open_time_ms >= ?""",
            (symbol, domain, interval, last_scored_target),
        ).fetchone()["n"]
        return int(suppressed_since) < LOW_ACCURACY_COOLDOWN_BARS

    def _prospective_normal_abstention_state(self) -> dict[str, Any]:
        """Calcula estado causal ao vivo de abstenção agressiva do Modo Normal (15m e CALL < 54,05%)."""
        def _stats(where_sql: str, params: tuple[Any, ...]) -> dict[str, Any]:
            row = self._conn.execute(
                f"SELECT COUNT(*) AS n, COALESCE(SUM(hit), 0) AS hits FROM shadow_predictions "
                f"WHERE hit IS NOT NULL AND prediction != ? AND {where_sql}",
                (SHADOW_ABSTAIN, *params),
            ).fetchone()
            n = int(row["n"] or 0)
            hits = int(row["hits"] or 0)
            hr = (hits / n) if n > 0 else None
            lcb = wilson_lcb_95(hits, n) if n > 0 else None
            suppressed = bool(n >= NORMAL_PROSPECTIVE_MIN_N and hr is not None and hr < NORMAL_BREAKEVEN_HIT_RATE)
            return {
                "n": n,
                "hits": hits,
                "hit_rate": round(hr, 6) if hr is not None else None,
                "wilson_lcb_95": round(lcb, 6) if lcb is not None else None,
                "breakeven": round(NORMAL_BREAKEVEN_HIT_RATE, 6),
                "min_n": NORMAL_PROSPECTIVE_MIN_N,
                "suppressed": suppressed,
            }

        tf15 = _stats("interval = ?", ("15m",))
        call_dir = _stats("prediction = ?", (SHADOW_UP,))
        return {"timeframe_15m": tf15, "direction_call": call_dir}

    def _prospective_normal_abstain_reason(self, interval: str, raw_prediction: str) -> str | None:
        """Retorna motivo de abstenção agressiva se 15m ou CALL estiverem abaixo do breakeven (54,05%)."""
        if raw_prediction == SHADOW_ABSTAIN:
            return None
        state = self._prospective_normal_abstention_state()
        if interval == "15m" and state["timeframe_15m"]["suppressed"]:
            return "NORMAL_TIMEFRAME_15M_BELOW_BREAKEVEN"
        if raw_prediction == SHADOW_UP and state["direction_call"]["suppressed"]:
            return "NORMAL_DIRECTION_CALL_BELOW_BREAKEVEN"
        return None

    def _is_repeat_loss_pattern_blocked(
        self, domain: str, symbol: str, regime: str, vol_bucket: str, direction: str
    ) -> bool:
        """Verifica se o bucket (domain, symbol, regime, volatility_bucket, direction) está bloqueado.

        Isolamento estrito: chave inclui domain e symbol; nunca transfere entre domínios ou ativos.
        """
        row = self._conn.execute(
            """SELECT blocked FROM shadow_loss_patterns
               WHERE domain=? AND symbol=? AND regime=? AND volatility_bucket=? AND direction=?""",
            (domain, symbol, regime, vol_bucket, direction),
        ).fetchone()
        return bool(row and int(row["blocked"]) == 1)

    def _record_loss_pattern_outcome(
        self,
        *,
        domain: str,
        symbol: str,
        regime: str,
        vol_bucket: str,
        direction: str,
        hit: int,
        now_ms: int,
    ) -> None:
        """Atualiza memória persistente de padrões de perda repetida estritamente por domínio + ativo."""
        if direction not in (SHADOW_UP, SHADOW_DOWN):
            return
        row = self._conn.execute(
            """SELECT total_n, hits, losses FROM shadow_loss_patterns
               WHERE domain=? AND symbol=? AND regime=? AND volatility_bucket=? AND direction=?""",
            (domain, symbol, regime, vol_bucket, direction),
        ).fetchone()
        total_n = (int(row["total_n"]) if row else 0) + 1
        hits = (int(row["hits"]) if row else 0) + (1 if hit == 1 else 0)
        losses = (int(row["losses"]) if row else 0) + (1 if hit == 0 else 0)
        hit_rate = hits / total_n
        blocked = 1 if (total_n >= REPEAT_LOSS_MIN_N and hit_rate < REPEAT_LOSS_MAX_HIT_RATE) else 0
        self._conn.execute(
            """INSERT INTO shadow_loss_patterns
                 (domain, symbol, regime, volatility_bucket, direction, total_n, hits, losses, hit_rate, blocked, updated_at_ms)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(domain, symbol, regime, volatility_bucket, direction) DO UPDATE SET
                 total_n=excluded.total_n,
                 hits=excluded.hits,
                 losses=excluded.losses,
                 hit_rate=excluded.hit_rate,
                 blocked=excluded.blocked,
                 updated_at_ms=excluded.updated_at_ms""",
            (domain, symbol, regime, vol_bucket, direction, total_n, hits, losses, hit_rate, blocked, now_ms),
        )

    def blocked_repeat_loss_patterns(self, domain: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if self._closed:
                return []
            if domain:
                rows = self._conn.execute(
                    """SELECT domain, symbol, regime, volatility_bucket, direction,
                              total_n, hits, losses, hit_rate, blocked, updated_at_ms
                       FROM shadow_loss_patterns
                       WHERE blocked=1 AND domain=?
                       ORDER BY total_n DESC, hit_rate ASC""",
                    (domain,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """SELECT domain, symbol, regime, volatility_bucket, direction,
                              total_n, hits, losses, hit_rate, blocked, updated_at_ms
                       FROM shadow_loss_patterns
                       WHERE blocked=1
                       ORDER BY domain, symbol, total_n DESC, hit_rate ASC"""
                ).fetchall()
        return [dict(r) for r in rows]

    def _process_series(self, key: tuple[str, str, str], candles: list[dict[str, Any]], now_ms: int, operar: bool) -> None:
        symbol, domain, interval = key
        step_ms = _interval_to_ms(interval)
        by_time = {int(c["open_time_ms"]): c for c in candles}
        by_idx = {int(c["open_time_ms"]): i for i, c in enumerate(candles)}
        pending = self._conn.execute(
            "SELECT * FROM shadow_predictions WHERE symbol=? AND domain=? AND interval=? AND outcome IS NULL",
            key,
        ).fetchall()
        for p in pending:
            target = by_time.get(int(p["target_open_time_ms"]))
            if target is None:
                continue
            outcome = _direction(float(p["basis_close"]), float(target["close"]))
            hit = None
            if p["prediction"] != SHADOW_ABSTAIN and outcome != "TIE":
                hit = 1 if ((p["prediction"] == SHADOW_UP) == (outcome == "UP")) else 0
            self._conn.execute(
                "UPDATE shadow_predictions SET outcome=?, target_close=?, hit=?, scored_at_ms=? WHERE id=?",
                (outcome, float(target["close"]), hit, now_ms, p["id"]),
            )
            if hit is not None:
                self._record_loss_pattern_outcome(
                    domain=domain,
                    symbol=symbol,
                    regime=str(p["regime"] or "RANGING"),
                    vol_bucket=str(p["volatility_bucket"] or "MEDIUM"),
                    direction=str(p["prediction"]),
                    hit=hit,
                    now_ms=now_ms,
                )
                self.optimizer.record_live_outcome(
                    domain=domain,
                    symbol=symbol,
                    interval=interval,
                    hit=hit,
                    scored_at_ms=now_ms,
                )
                b_ms = int(p["basis_open_time_ms"])
                fp = extract_causal_fingerprint(
                    candles,
                    symbol=symbol,
                    direction=str(p["prediction"]),
                    basis_idx=by_idx.get(b_ms),
                )
                if ONLINE_LOSS_LEARNER_RUNTIME:
                        self.online_loss_learner.record_closed_trade(
                        source="shadow_prediction",
                        symbol=symbol,
                        domain=domain,
                        interval=interval,
                        direction=str(p["prediction"]),
                        won=(hit == 1),
                        basis_open_time_ms=b_ms,
                        settled_at_ms=now_ms,
                        fingerprint=fp,
                        p_up_raw=float(p["score"]) if ("score" in p.keys() and p["score"] is not None) else None,
                    )
        if operar:
            for d in self._conn.execute(
                "SELECT * FROM operational_decisions WHERE symbol=? AND domain=? AND interval=? AND outcome IS NULL",
                key,
            ).fetchall():
                target = by_time.get(int(d["target_open_time_ms"]))
                if target is None:
                    continue
                outcome = _direction(float(d["basis_close"]), float(target["close"]))
                result, pnl = "AGUARDAR", 0.0
                if d["action"] in ("COMPRA", "VENDA") and outcome != "TIE":
                    won = (d["action"] == "COMPRA") == (outcome == "UP")
                    result, pnl = ("WIN", STAKE) if won else ("LOSS", -STAKE)
                    self._bump_operational(won, pnl)
                elif d["action"] in ("COMPRA", "VENDA"):
                    result = "TIE"
                    self._set_state("operational_ties", str(int(self._get_state("operational_ties", "0")) + 1))
                self._conn.execute(
                    "UPDATE operational_decisions SET outcome=?, result=?, pnl=?, scored_at_ms=? WHERE id=?",
                    (outcome, result, pnl, now_ms, d["id"]),
                )
        if len(candles) < MIN_HISTORY:
            self._conn.commit()
            return
        if not LEGACY_SHADOW_PREDICTOR_RUNTIME:
            self._conn.commit()
            return
        # Backfill causal: para cada candle histórico já seguido de outro fechado,
        # registra a previsão sombra feita só com dados até o candle-base e pontua.
        existing_targets = {
            int(r["target_open_time_ms"])
            for r in self._conn.execute(
                "SELECT target_open_time_ms FROM shadow_predictions WHERE symbol=? AND domain=? AND interval=?",
                key,
            )
        }
        closes_all = [float(c["close"]) for c in candles]
        for i in range(MIN_HISTORY - 1, len(candles) - 1):
            target_t = int(candles[i + 1]["open_time_ms"])
            if target_t in existing_targets:
                continue
            window_closes = closes_all[max(0, i - LOOKBACK) : i + 1]
            raw, p_up = shadow_predict(window_closes, interval=interval)
            regime, vol_bucket = classify_causal_context(window_closes)
            guard, repeat_block, low_acc_block, emitted = 0, 0, 0, raw
            abstain_reason: str | None = None
            if raw != SHADOW_ABSTAIN:
                prospective_reason = self._prospective_normal_abstain_reason(interval, raw)
                if prospective_reason is not None:
                    guard, low_acc_block, emitted, abstain_reason = 1, 1, SHADOW_ABSTAIN, prospective_reason
                elif self._is_low_accuracy_suppressed(symbol, domain, interval):
                    guard, low_acc_block, emitted = 1, 1, SHADOW_ABSTAIN
                elif self._is_repeat_loss_pattern_blocked(domain, symbol, regime, vol_bucket, raw):
                    guard, repeat_block, emitted = 1, 1, SHADOW_ABSTAIN
                elif self._anti_loss_active(symbol, domain, interval):
                    guard, emitted = 1, SHADOW_ABSTAIN
            basis_close = closes_all[i]
            outcome = _direction(basis_close, closes_all[i + 1])
            hit = None
            if emitted != SHADOW_ABSTAIN and outcome != "TIE":
                hit = 1 if ((emitted == SHADOW_UP) == (outcome == "UP")) else 0
            self._conn.execute(
                """INSERT OR IGNORE INTO shadow_predictions (symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                   basis_close, prediction, raw_prediction, p_up, anti_loss_guard, repeat_loss_block, low_accuracy_suppression,
                   prospective_abstain_reason, regime, volatility_bucket, created_at_ms, outcome, target_close, hit, scored_at_ms)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    symbol, domain, interval, int(candles[i]["open_time_ms"]), target_t, basis_close,
                    emitted, raw, p_up, guard, repeat_block, low_acc_block, abstain_reason, regime, vol_bucket,
                    now_ms, outcome, closes_all[i + 1], hit, now_ms,
                ),
            )
            if hit is not None:
                self._record_loss_pattern_outcome(
                    domain=domain,
                    symbol=symbol,
                    regime=regime,
                    vol_bucket=vol_bucket,
                    direction=emitted,
                    hit=hit,
                    now_ms=now_ms,
                )
        last = candles[-1]
        basis_t = int(last["open_time_ms"])
        target_t = basis_t + step_ms
        closes = [float(c["close"]) for c in candles[-(LOOKBACK + 1):]]
        raw, p_up = shadow_predict(closes, interval=interval)
        regime, vol_bucket = classify_causal_context(closes)
        exists = self._conn.execute(
            "SELECT prediction FROM shadow_predictions WHERE symbol=? AND domain=? AND interval=? AND target_open_time_ms=?",
            (symbol, domain, interval, target_t),
        ).fetchone()
        emitted = raw
        if exists is None:
            guard = 0
            repeat_block = 0
            low_acc_block = 0
            abstain_reason_live: str | None = None
            if raw != SHADOW_ABSTAIN:
                prospective_reason = self._prospective_normal_abstain_reason(interval, raw)
                if prospective_reason is not None:
                    guard, low_acc_block, emitted, abstain_reason_live = 1, 1, SHADOW_ABSTAIN, prospective_reason
                elif self._is_low_accuracy_suppressed(symbol, domain, interval):
                    guard, low_acc_block, emitted = 1, 1, SHADOW_ABSTAIN
                elif self._is_repeat_loss_pattern_blocked(domain, symbol, regime, vol_bucket, raw):
                    guard, repeat_block, emitted = 1, 1, SHADOW_ABSTAIN
                elif self._anti_loss_active(symbol, domain, interval):
                    guard, emitted = 1, SHADOW_ABSTAIN
            self._conn.execute(
                """INSERT INTO shadow_predictions (symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                   basis_close, prediction, raw_prediction, p_up, anti_loss_guard, repeat_loss_block, low_accuracy_suppression,
                   prospective_abstain_reason, regime, volatility_bucket, created_at_ms)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    symbol, domain, interval, basis_t, target_t, float(last["close"]),
                    emitted, raw, p_up, guard, repeat_block, low_acc_block, abstain_reason_live, regime, vol_bucket, now_ms,
                ),
            )
        else:
            emitted = exists["prediction"]
        if operar:
            op_exists = self._conn.execute(
                "SELECT 1 FROM operational_decisions WHERE symbol=? AND domain=? AND interval=? AND target_open_time_ms=?",
                (symbol, domain, interval, target_t),
            ).fetchone()
            if not op_exists:
                action = "COMPRA" if emitted == SHADOW_UP else "VENDA" if emitted == SHADOW_DOWN else "AGUARDAR"
                self._conn.execute(
                    """INSERT INTO operational_decisions (symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                       basis_close, action, created_at_ms) VALUES (?,?,?,?,?,?,?,?)""",
                    (symbol, domain, interval, basis_t, target_t, float(last["close"]), action, now_ms),
                )
        if CHART_EXHAUSTION_RUNTIME:
                self.chart_exhaustion.process_series(
                symbol=symbol,
                domain=domain,
                interval=interval,
                candles=candles,
                now_ms=now_ms,
                step_ms=step_ms,
            )
        self._conn.commit()

    def _bump_operational(self, won: bool, pnl: float) -> None:
        field = "operational_wins" if won else "operational_losses"
        self._set_state(field, str(int(self._get_state(field, "0")) + 1))
        self._set_state("operational_pnl", repr(float(self._get_state("operational_pnl", "0")) + pnl))
        self._set_state("operational_bankroll", repr(float(self._get_state("operational_bankroll", repr(INITIAL_BANKROLL))) + pnl))

    def _compute_metrics(self, now_ms: int, series_count: int, excluded: list[str]) -> dict[str, Any]:
        rows = self._conn.execute(
            """SELECT symbol, domain, interval, p_up, prediction, raw_prediction, outcome, hit,
                      anti_loss_guard, repeat_loss_block
               FROM shadow_predictions
               WHERE outcome IS NOT NULL ORDER BY target_open_time_ms, id"""
        ).fetchall()
        scored = [r for r in rows if r["hit"] is not None]
        directional = [r for r in scored if r["prediction"] != SHADOW_ABSTAIN]
        hits = sum(int(r["hit"]) for r in directional)
        rolling = directional[-ROLLING_WINDOW:]
        rolling_hits = sum(int(r["hit"]) for r in rolling)
        calib = [r for r in rows if r["raw_prediction"] != SHADOW_ABSTAIN and r["outcome"] in ("UP", "DOWN")]
        brier = None
        ece = None
        if calib:
            brier = sum((float(r["p_up"]) - (1.0 if r["outcome"] == "UP" else 0.0)) ** 2 for r in calib) / len(calib)
            bins: dict[int, list[tuple[float, float]]] = {}
            for r in calib:
                p = float(r["p_up"])
                bins.setdefault(min(9, int(p * 10)), []).append((p, 1.0 if r["outcome"] == "UP" else 0.0))
            ece = sum(abs(sum(p for p, _ in b) / len(b) - sum(y for _, y in b) / len(b)) * len(b) for b in bins.values()) / len(calib)
        streak = max_streak = 0
        for r in directional:
            streak = streak + 1 if r["hit"] == 0 else 0
            max_streak = max(max_streak, streak)

        by_domain: dict[str, dict[str, int]] = {}
        for r in directional:
            d = by_domain.setdefault(r["domain"], {"scored": 0, "hits": 0})
            d["scored"] += 1
            d["hits"] += int(r["hit"])

        # Per-asset metrics across ALL real assets (no cap!)
        by_asset_acc: dict[str, dict[str, Any]] = {}
        for r in rows:
            akey = f"{r['domain']}:{r['symbol']}:{r['interval']}"
            st = by_asset_acc.setdefault(
                akey,
                {
                    "symbol": r["symbol"],
                    "domain": r["domain"],
                    "interval": r["interval"],
                    "total_predictions": 0,
                    "scored": 0,
                    "hits": 0,
                    "losses": 0,
                    "abstains": 0,
                    "anti_loss_triggers": 0,
                    "repeat_loss_blocks": 0,
                    "current_loss_streak": 0,
                    "max_loss_streak": 0,
                    "_calib": [],
                },
            )
            st["total_predictions"] += 1
            if r["prediction"] == SHADOW_ABSTAIN:
                st["abstains"] += 1
            if int(r["anti_loss_guard"] or 0) == 1:
                st["anti_loss_triggers"] += 1
            if int(r["repeat_loss_block"] or 0) == 1:
                st["repeat_loss_blocks"] += 1
            if r["raw_prediction"] != SHADOW_ABSTAIN and r["outcome"] in ("UP", "DOWN"):
                st["_calib"].append((float(r["p_up"]), 1.0 if r["outcome"] == "UP" else 0.0))
            if r["hit"] is not None and r["prediction"] != SHADOW_ABSTAIN:
                st["scored"] += 1
                if int(r["hit"]) == 1:
                    st["hits"] += 1
                    st["current_loss_streak"] = 0
                else:
                    st["losses"] += 1
                    st["current_loss_streak"] += 1
                    if st["current_loss_streak"] > st["max_loss_streak"]:
                        st["max_loss_streak"] = st["current_loss_streak"]

        by_asset: dict[str, dict[str, Any]] = {}
        for akey, st in sorted(by_asset_acc.items()):
            cal = st.pop("_calib")
            a_brier = None
            a_ece = None
            if cal:
                a_brier = sum((p - y) ** 2 for p, y in cal) / len(cal)
                abins: dict[int, list[tuple[float, float]]] = {}
                for p, y in cal:
                    abins.setdefault(min(9, int(p * 10)), []).append((p, y))
                a_ece = sum(abs(sum(p for p, _ in b) / len(b) - sum(y for _, y in b) / len(b)) * len(b) for b in abins.values()) / len(cal)
            st["hit_rate"] = (st["hits"] / st["scored"]) if st["scored"] > 0 else None
            st["brier_score"] = a_brier
            st["ece"] = a_ece
            by_asset[akey] = st

        total_preds = self._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions").fetchone()["n"]
        abstains = self._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions WHERE prediction=?", (SHADOW_ABSTAIN,)).fetchone()["n"]
        guard_count = self._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions WHERE anti_loss_guard=1").fetchone()["n"]
        repeat_block_count = self._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions WHERE repeat_loss_block=1").fetchone()["n"]
        blocked_patterns = self.blocked_repeat_loss_patterns()
        opportunities: list[str] = []
        if directional and hits / len(directional) < 0.5:
            opportunities.append("Hit-rate sombra direcional abaixo de 50%: revisar momentum/reversão e testar filtros de regime (somente sombra).")
        if ece is not None and ece > 0.1:
            opportunities.append("ECE acima de 0.10: calibração de probabilidade precisa de ajuste (somente sombra).")
        if max_streak >= ANTI_LOSS_STREAK_GUARD:
            opportunities.append("Sequência de perdas sombra >= 3: estudar o contexto anterior às sequências para reforçar a guarda anti-loss.")
        if blocked_patterns:
            opportunities.append(
                f"{len(blocked_patterns)} padrão(ões) de perda repetida bloqueados em sombra (n>={REPEAT_LOSS_MIN_N}, hit_rate<{int(REPEAT_LOSS_MAX_HIT_RATE*100)}%)."
            )
        return {
            "recorded_at_ms": now_ms,
            "series_evaluated": series_count,
            "assets_evaluated": len(by_asset),
            "market_closed_excluded": excluded,
            "shadow_predictions_total": total_preds,
            "shadow_abstain_total": abstains,
            "shadow_scored_directional": len(directional),
            "shadow_hits": hits,
            "shadow_hit_rate": (hits / len(directional)) if directional else None,
            "shadow_rolling_window": len(rolling),
            "shadow_rolling_hit_rate": (rolling_hits / len(rolling)) if rolling else None,
            "brier_score": brier,
            "ece": ece,
            "calibration_samples": len(calib),
            "anti_loss_current_streak": streak,
            "anti_loss_max_streak": max_streak,
            "anti_loss_guard_activations": guard_count,
            "repeat_loss_block_activations": repeat_block_count,
            "blocked_repeat_loss_patterns_count": len(blocked_patterns),
            "by_domain": by_domain,
            "by_asset": by_asset,
            "improvement_opportunities": opportunities,
        }

    def direction_breakdown(self) -> dict[str, Any]:
        """Scored shadow directional results split by CALL (SHADOW_UP) vs PUT (SHADOW_DOWN).

        Read-only aggregate over real scored shadow predictions, overall and per
        domain:interval. Never mixes domains.
        """
        with self._lock:
            if self._closed:
                rows = []
            else:
                rows = self._conn.execute(
                    """SELECT domain, interval, prediction,
                              SUM(CASE WHEN hit=1 THEN 1 ELSE 0 END) AS hits,
                              SUM(CASE WHEN hit=0 THEN 1 ELSE 0 END) AS losses,
                              COUNT(*) AS total
                       FROM shadow_predictions
                       WHERE outcome IS NOT NULL AND hit IS NOT NULL AND prediction IN (?, ?)
                       GROUP BY domain, interval, prediction""",
                    (SHADOW_UP, SHADOW_DOWN),
                ).fetchall()

        def _empty() -> dict[str, int]:
            return {"hits": 0, "losses": 0, "total": 0}

        def _finish(acc: dict[str, int]) -> dict[str, Any]:
            total = int(acc["total"])
            hits = int(acc["hits"])
            hr = (hits / total) if total > 0 else None
            return {
                "hits": hits,
                "losses": int(acc["losses"]),
                "total": total,
                "hit_rate": hr,
                "wilson_lcb_95": wilson_lcb_95(hits, total) if total > 0 else None,
                "ev_at_85_payout": ev_at_85_payout(hr),
            }

        label = {SHADOW_UP: "CALL", SHADOW_DOWN: "PUT"}
        overall = {"CALL": _empty(), "PUT": _empty()}
        by_tf: dict[str, dict[str, dict[str, int]]] = {}
        by_dom: dict[str, dict[str, dict[str, int]]] = {}
        for r in rows:
            side = label[str(r["prediction"])]
            vals = {"hits": int(r["hits"] or 0), "losses": int(r["losses"] or 0), "total": int(r["total"] or 0)}
            tf_key = f"{r['domain']}:{r['interval']}"
            slot_tf = by_tf.setdefault(tf_key, {"CALL": _empty(), "PUT": _empty()})[side]
            slot_dom = by_dom.setdefault(str(r["domain"]), {"CALL": _empty(), "PUT": _empty()})[side]
            for k, v in vals.items():
                overall[side][k] += v
                slot_tf[k] += v
                slot_dom[k] += v
        return {
            "CALL": {**_finish(overall["CALL"]), "prediction": SHADOW_UP, "action": "COMPRA"},
            "PUT": {**_finish(overall["PUT"]), "prediction": SHADOW_DOWN, "action": "VENDA"},
            "by_timeframe": {
                k: {side: _finish(v[side]) for side in ("CALL", "PUT")}
                for k, v in sorted(by_tf.items(), key=lambda kv: (kv[0].split(":")[0], _interval_to_ms(kv[0].split(":")[1]), kv[0]))
            },
            "by_domain": {
                k: {side: _finish(v[side]) for side in ("CALL", "PUT")}
                for k, v in sorted(by_dom.items())
            },
            "mapping": {"CALL": SHADOW_UP, "PUT": SHADOW_DOWN},
            "shadow_only": True,
        }

    def latest_metrics(self) -> dict[str, Any] | None:
        with self._lock:
            if self._closed:
                return None
            row = self._conn.execute("SELECT payload FROM shadow_learning_metrics ORDER BY id DESC LIMIT 1").fetchone()
        return json.loads(row["payload"]) if row else None

    def operational_snapshot(self) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                return {
                    "operational_bankroll": INITIAL_BANKROLL,
                    "operational_wins": 0,
                    "operational_losses": 0,
                    "operational_ties": 0,
                    "operational_pnl": 0.0,
                }
            return {
                "operational_bankroll": float(self._get_state("operational_bankroll", repr(INITIAL_BANKROLL))),
                "operational_wins": int(self._get_state("operational_wins", "0")),
                "operational_losses": int(self._get_state("operational_losses", "0")),
                "operational_ties": int(self._get_state("operational_ties", "0")),
                "operational_pnl": float(self._get_state("operational_pnl", "0.0")),
            }

    def recent_predictions(
        self,
        *,
        limit: int = 100,
        symbol: str | None = None,
        interval: str | None = None,
        direction: str | None = None,
    ) -> dict[str, Any]:
        """Retorna histórico recente candle a candle de previsões sombra com indicadores estritamente causais."""
        clamped_limit = max(1, min(500, int(limit)))
        clauses: list[str] = []
        params: list[Any] = []
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol.strip().upper())
        if interval:
            clauses.append("interval = ?")
            params.append(normalize_public_interval(interval))
        if direction:
            d_norm = direction.strip().upper()
            dir_map = {
                "CALL": SHADOW_UP,
                "COMPRA": SHADOW_UP,
                "UP": SHADOW_UP,
                SHADOW_UP: SHADOW_UP,
                "PUT": SHADOW_DOWN,
                "VENDA": SHADOW_DOWN,
                "DOWN": SHADOW_DOWN,
                SHADOW_DOWN: SHADOW_DOWN,
                "ABSTAIN": SHADOW_ABSTAIN,
                SHADOW_ABSTAIN: SHADOW_ABSTAIN,
            }
            mapped = dir_map.get(d_norm, d_norm)
            clauses.append("prediction = ?")
            params.append(mapped)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT id, symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                           basis_close, target_close, prediction, raw_prediction, p_up,
                           anti_loss_guard, repeat_loss_block, low_accuracy_suppression,
                           regime, volatility_bucket, outcome, hit, scored_at_ms
                    FROM shadow_predictions
                    {where_sql}
                    ORDER BY basis_open_time_ms DESC, id DESC
                    LIMIT ?""",
                (*params, clamped_limit),
            ).fetchall()
            series_keys = {(str(r["symbol"]), str(r["domain"]), str(r["interval"])) for r in rows}
            candles_by_key: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
            for sk in series_keys:
                c_rows = self._conn.execute(
                    """SELECT open_time_ms, open, high, low, close, volume
                       FROM shadow_candles
                       WHERE symbol=? AND domain=? AND interval=?
                       ORDER BY open_time_ms ASC""",
                    sk,
                ).fetchall()
                candles_by_key[sk] = [dict(cr) for cr in c_rows]
            missing_keys = [sk for sk in series_keys if not candles_by_key.get(sk)]
            if missing_keys and self.main_store is not None:
                loaded, _ = self.load_series()
                for sk in missing_keys:
                    if sk in loaded:
                        candles_by_key[sk] = loaded[sk]

        items: list[dict[str, Any]] = []
        for r in rows:
            pred = str(r["prediction"])
            if pred == SHADOW_UP:
                dir_label = "CALL"
            elif pred == SHADOW_DOWN:
                dir_label = "PUT"
            else:
                dir_label = "ABSTAIN"

            raw_outcome = r["outcome"]
            hit_val = r["hit"]
            if pred == SHADOW_ABSTAIN:
                outcome_label = "ABSTAIN"
            elif raw_outcome is None:
                outcome_label = "PENDING"
            elif raw_outcome == "TIE":
                outcome_label = "TIE"
            elif hit_val == 1:
                outcome_label = "WIN"
            elif hit_val == 0:
                outcome_label = "LOSS"
            else:
                outcome_label = str(raw_outcome)

            p_up = float(r["p_up"])
            confidence = round(max(p_up, 1.0 - p_up), 6)
            basis_ms = int(r["basis_open_time_ms"])
            sk = (str(r["symbol"]), str(r["domain"]), str(r["interval"]))
            series_candles = candles_by_key.get(sk, [])
            causal_slice = [c for c in series_candles if int(c["open_time_ms"]) <= basis_ms][-25:]
            indicators = compute_causal_candle_indicators(causal_slice)

            items.append(
                {
                    "id": int(r["id"]),
                    "symbol": str(r["symbol"]),
                    "domain": str(r["domain"]),
                    "interval": str(r["interval"]),
                    "open_time_ms": basis_ms,
                    "target_open_time_ms": int(r["target_open_time_ms"]),
                    "basis_close": float(r["basis_close"]),
                    "target_close": float(r["target_close"]) if r["target_close"] is not None else None,
                    "direction": dir_label,
                    "prediction": pred,
                    "raw_prediction": str(r["raw_prediction"]),
                    "outcome": outcome_label,
                    "raw_outcome": raw_outcome,
                    "hit": hit_val,
                    "confidence": confidence,
                    "p_up": round(p_up, 6),
                    "regime": str(r["regime"] or "RANGING"),
                    "volatility_bucket": str(r["volatility_bucket"] or "MEDIUM"),
                    "anti_loss_guard": bool(r["anti_loss_guard"]),
                    "repeat_loss_block": bool(r["repeat_loss_block"]),
                    "low_accuracy_suppression": bool(r["low_accuracy_suppression"]),
                    "rsi": indicators["rsi"],
                    "bb_z": indicators["bb_z"],
                    "wick_ratio": indicators["wick_ratio"],
                    "upper_wick_ratio": indicators["upper_wick_ratio"],
                    "lower_wick_ratio": indicators["lower_wick_ratio"],
                    "streak": indicators["streak"],
                    "body_ratio": indicators["body_ratio"],
                    "scored_at_ms": r["scored_at_ms"],
                }
            )
        return {
            "shadow_only": True,
            "DECISION": DECISION,
            "REAL_ORDERS": REAL_ORDERS,
            "synthetic_data": False,
            "limit": clamped_limit,
            "count": len(items),
            "filters": {
                "symbol": symbol.strip().upper() if symbol else None,
                "interval": normalize_public_interval(interval) if interval else None,
                "direction": direction.strip().upper() if direction else None,
            },
            "predictions": items,
        }

    def _normal_prospective_abstention_report(self, opt_status: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            state = self._prospective_normal_abstention_state()
            reason_counts = {
                str(r["prospective_abstain_reason"]): int(r["n"])
                for r in self._conn.execute(
                    "SELECT prospective_abstain_reason, COUNT(*) AS n FROM shadow_predictions "
                    "WHERE prospective_abstain_reason IS NOT NULL GROUP BY prospective_abstain_reason"
                )
            }
        # Acompanhamento transparente dos campeões ao vivo até >= 100 trades prospectivos
        champions_watch: list[dict[str, Any]] = []
        raw_champs = opt_status.get("champions") or []
        if isinstance(raw_champs, dict):
            iter_champs = [{"key": k, **(v if isinstance(v, dict) else {})} for k, v in raw_champs.items()]
        else:
            iter_champs = [c for c in raw_champs if isinstance(c, dict)]
        for c in iter_champs:
            prosp = c.get("prospective") if isinstance(c.get("prospective"), dict) else {}
            n = int(prosp.get("scored") or prosp.get("n") or c.get("prospective_n") or 0)
            hits = int(prosp.get("hits") or c.get("prospective_hits") or 0)
            hr = prosp.get("hit_rate")
            if hr is None and n > 0:
                hr = round(hits / n, 6)
            champions_watch.append({
                "key": c.get("key") or c.get("scope") or c.get("symbol") or c.get("interval"),
                "symbol": c.get("symbol"),
                "interval": c.get("interval"),
                "prospective_n": n,
                "prospective_hits": hits,
                "prospective_hit_rate": hr,
                "target_n": CHAMPION_PROSPECTIVE_TARGET_N,
                "remaining_to_target_n": max(0, CHAMPION_PROSPECTIVE_TARGET_N - n),
                "ready_for_statistical_verdict": n >= CHAMPION_PROSPECTIVE_TARGET_N,
            })
        return {
            "breakeven_hit_rate": round(NORMAL_BREAKEVEN_HIT_RATE, 6),
            "min_n": NORMAL_PROSPECTIVE_MIN_N,
            "timeframe_15m": state["timeframe_15m"],
            "direction_call": state["direction_call"],
            "suppressed_counts_by_reason": reason_counts,
            "champions_prospective_target_n": CHAMPION_PROSPECTIVE_TARGET_N,
            "champions_prospective_watch": champions_watch,
            "diagnostic_raw_preserved": True,
        }

    def chart_exhaustion_status(self, *, limit_recent: int = 25) -> dict[str, Any]:
        """Status detalhado do challenger causal de exaustão gráfica (1m e 15m, somente sombra)."""
        st = self.chart_exhaustion.status(limit_recent=limit_recent)
        st["runtime_enabled"] = CHART_EXHAUSTION_RUNTIME
        if not CHART_EXHAUSTION_RUNTIME:
            st["runtime_status"] = "DISABLED"
            st["disabled_reason"] = "modos 1m e chart_exhaustion_1m com lucro simulado negativo; historico preservado"
        return st

    def online_loss_learner_status(self, *, limit_recent: int = 20) -> dict[str, Any]:
        """Status somente leitura do motor 24/7 de aprendizado automático de loss em sombra."""
        from .shadow_modes import get_shadow_scoreboard_epoch
        epoch_ms, _ = get_shadow_scoreboard_epoch(self.path)
        st = self.online_loss_learner.status(epoch_ms=epoch_ms, limit_recent=limit_recent)
        st["enabled"] = ONLINE_LOSS_LEARNER_RUNTIME
        st["runtime_enabled"] = ONLINE_LOSS_LEARNER_RUNTIME
        if not ONLINE_LOSS_LEARNER_RUNTIME:
            st["runtime_status"] = "DISABLED"
            st["disabled_reason"] = "resultado ao vivo negativo e sem acompanhamento contrafactual; historico preservado"
        return st

    def status(self) -> dict[str, Any]:
        with self._lock:
            operar = self._get_state("operar_enabled", "0") == "1"
            shadow_candles = self._conn.execute(
                "SELECT domain, COUNT(*) AS n, COUNT(DISTINCT symbol) AS s FROM shadow_candles GROUP BY domain"
            ).fetchall()
            pending = self._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions WHERE outcome IS NULL").fetchone()["n"]
            scored = self._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions WHERE outcome IS NOT NULL").fetchone()["n"]
            op_counts = {
                r["action"]: r["n"]
                for r in self._conn.execute("SELECT action, COUNT(*) AS n FROM operational_decisions GROUP BY action")
            }
            last_op = self._conn.execute("SELECT action FROM operational_decisions ORDER BY id DESC LIMIT 1").fetchone()
            journal = self._conn.execute("PRAGMA journal_mode").fetchone()[0]
        op = self.operational_snapshot()
        series, excluded = self.load_series()
        total_candles = sum(len(v) for v in series.values())
        blocked_patterns = self.blocked_repeat_loss_patterns()
        opt_status = self.optimizer.status(series=series)
        if not operar:
            cycle_state = "IDLE_FROZEN"
        else:
            cycle_state = last_op["action"] if last_op else "AGUARDAR"
        return {
            **safety_flags(),
            "status": "ACTIVE" if total_candles else "WAITING_FOR_REAL_CANDLES",
            "shadow_learning_active": bool(self.loop_running),
            "legacy_predictor_runtime": LEGACY_SHADOW_PREDICTOR_RUNTIME,
            "legacy_optimizer_runtime": LEGACY_SHADOW_OPTIMIZER_RUNTIME,
            "loop_role": "host_feed_and_discovery",
            "shadow_loop_iterations": self.loop_iterations,
            "shadow_last_cycle_ms": self.last_cycle_ms,
            "shadow_last_cycle_latency_ms": self.last_cycle_latency_ms,
            "shadow_last_error": self.last_error,
            "shadow_series_errors": self.last_series_errors,
            "operar_enabled": operar,
            "operational_frozen": not operar,
            "operational_cycle_state": cycle_state,
            "operational_mode": "PAPER_ANALYTICAL_ONLY",
            **op,
            "operational_decisions_by_action": op_counts,
            "real_closed_candles_available": total_candles,
            "all_assets_monitored": len(series),
            "asset_cap": None,
            "series": [
                {"symbol": k[0], "domain": k[1], "interval": k[2], "closed_candles": len(v)} for k, v in sorted(series.items())
            ],
            "market_closed_excluded": excluded,
            "shadow_pending_predictions": pending,
            "shadow_scored_predictions": scored,
            "shadow_metrics": self.latest_metrics(),
            "by_direction": self.direction_breakdown(),
            "blocked_repeat_loss_patterns": blocked_patterns,
            "repeat_loss_policy": {
                "min_n": REPEAT_LOSS_MIN_N,
                "max_hit_rate_to_block": REPEAT_LOSS_MAX_HIT_RATE,
                "bucket_key": ["domain", "symbol", "regime", "volatility_bucket", "direction"],
                "cross_domain_transfer": False,
                "cross_asset_transfer": False,
            },
            "low_accuracy_suppression_policy": {
                "min_n": LOW_ACCURACY_MIN_N,
                "hard_min_n": LOW_ACCURACY_HARD_MIN_N,
                "hard_max_hit_rate": LOW_ACCURACY_HARD_MAX_HR,
                "breakeven_wilson_ucb_95": round(LOW_ACCURACY_BREAKEVEN_UCB, 6),
                "window": LOW_ACCURACY_WINDOW,
                "cooldown_bars": LOW_ACCURACY_COOLDOWN_BARS,
            },
            "normal_prospective_abstention": self._normal_prospective_abstention_report(opt_status),
            "chart_exhaustion_shadow": self.chart_exhaustion.compact_summary(),
            "online_loss_learner": self.online_loss_learner.compact_summary(),
            "optimizer": opt_status,
            "xglobal_only_mode": XGLOBAL_ONLY_MODE,
            "binance_enabled": BINANCE_ENABLED,
            "binance_active_feeds": 0,
            "active_data_source": (
                "XGLOBAL_REST_READONLY"
                if xglobal_rest_feed_enabled() and not self.fetch_enabled
                else "XGLOBAL_BRIDGE_PRIMARY"
            ),
            "xglobal_rest_feed": {
                "enabled": xglobal_rest_feed_enabled(),
                "source": "XGLOBAL_REST_HISTORICAL",
                "domain": "XGLOBAL_OTC",
                "label": "Candles fechados X Global (REST somente leitura)",
                "poll_interval_s": POLL_INTERVAL_S,
                "last_poll_ms": self.last_xglobal_rest_ms,
                "report": self.xglobal_rest_report,
            },
            "public_fuel": {
                "enabled": self.fetch_enabled,
                "binance_enabled": BINANCE_ENABLED,
                "xglobal_only_mode": XGLOBAL_ONLY_MODE,
                "domain": DOMAIN_XGLOBAL_OTC if not self.fetch_enabled else DOMAIN_CRYPTO_SPOT,
                "sources": [s[0] for s in PUBLIC_SOURCES] if self.fetch_enabled else [],
                "intervals": list(PUBLIC_SPOT_INTERVALS),
                "timeframe_isolation": True,
                "last_fetch_ms": self.last_fetch_ms,
                "report": self.fetch_report,
                "stored_by_domain": {r["domain"]: {"candles": r["n"], "symbols": r["s"]} for r in shadow_candles},
                "cost": "R$ 0",
                "api_key_required": False,
            },
            "shadow_db": str(self.path),
            "shadow_db_journal_mode": journal,
            "synthetic_data": False,
            "REAL_ORDERS": REAL_ORDERS,
            "real_orders": REAL_ORDERS,
            "DECISION": DECISION,
            "decision": DECISION,
            "MARTINGALE": MARTINGALE,
            "CLAUDE_USED": False,
        }

    async def loop(self, interval_s: float = LOOP_INTERVAL_S) -> None:
        self.loop_running = True
        try:
            while not self._closed:
                try:
                    now = time.time()
                    if self.fetch_enabled and (
                        self.last_fetch_ms is None or now * 1000 - self.last_fetch_ms >= FETCH_INTERVAL_S * 1000
                    ):
                        await asyncio.to_thread(self.fetch_fuel)
                    if (
                        self.main_store is not None
                        and xglobal_rest_feed_enabled()
                        and (
                            self.last_xglobal_rest_ms is None
                            or now * 1000 - self.last_xglobal_rest_ms >= POLL_INTERVAL_S * 1000
                        )
                    ):
                        self.xglobal_rest_report = await asyncio.to_thread(
                            poll_xglobal_rest_candles_sync, self.main_store
                        )
                        self.last_xglobal_rest_ms = int(now * 1000)
                    discovery = getattr(self, "method_discovery", None)
                    if discovery is not None and discovery_enabled():
                        from .combined_validation_v2 import schedule
                        plan = await asyncio.to_thread(schedule, discovery, int(now * 1000))
                        if plan["action"] == "run":
                            calc_started = int(time.time() * 1000)
                            await asyncio.to_thread(poll_and_score_sync, discovery)
                            from .combined_validation_v2 import after_poll
                            await asyncio.to_thread(after_poll, discovery, plan["boundary_ms"], calc_started)
                            self.last_discovery_ms = int(now * 1000)
                        elif discovery is not None:
                            from .combined_validation_v2 import settle_v2, now_ms as v2_now
                            await asyncio.to_thread(settle_v2, discovery, v2_now())
                    await asyncio.to_thread(self.run_cycle)
                    self.last_error = None
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.last_error = type(exc).__name__ + ": " + str(exc)[:200]
                    log.exception("shadow loop: ciclo falhou")
                self.loop_iterations += 1
                await asyncio.sleep(interval_s)
        finally:
            self.loop_running = False
