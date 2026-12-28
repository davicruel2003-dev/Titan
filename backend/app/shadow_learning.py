"""Camada A (sombra 24/7) + Camada B (modo operacional Operar ON/OFF), estritamente separadas.

Camada A — Continuous Shadow Prediction & Anti-Loss Learning Engine:
  * roda sempre em segundo plano enquanto o servidor está vivo;
  * lê candles REAIS fechados (store principal, somente leitura, e combustível público
    CRYPTO_SPOT gravado em shadow_candles);
  * emite apenas previsões sombra (SHADOW_UP / SHADOW_DOWN / SHADOW_ABSTAIN), pontua
    contra o próximo candle fechado real e mede hit-rate, Brier, ECE e guarda anti-loss;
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
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .safety import MARTINGALE, REAL_ORDERS

log = logging.getLogger(__name__)

DECISION = "AGUARDAR"
SHADOW_UP = "SHADOW_UP"
SHADOW_DOWN = "SHADOW_DOWN"
SHADOW_ABSTAIN = "SHADOW_ABSTAIN"

DOMAIN_CRYPTO_SPOT = "CRYPTO_SPOT"
DOMAIN_XGLOBAL_OTC = "XGLOBAL_OTC"
DOMAIN_STORE = "TITAN_STORE"

PUBLIC_SPOT_SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT")
_KRAKEN_PAIR = {"BTCUSDT": "XBTUSD", "ETHUSDT": "ETHUSD", "SOLUSDT": "SOLUSD", "XRPUSDT": "XRPUSD", "ADAUSDT": "ADAUSD"}
_COINBASE_PRODUCT = {"BTCUSDT": "BTC-USD", "ETHUSDT": "ETH-USD", "SOLUSDT": "SOL-USD", "XRPUSDT": "XRP-USD", "ADAUSDT": "ADA-USD"}

INTERVAL = "1m"
INTERVAL_MS = 60_000
MIN_HISTORY = 12
LOOKBACK = 60
ROLLING_WINDOW = 200
ANTI_LOSS_STREAK_GUARD = 3
ANTI_LOSS_COOLDOWN = 2
LOOP_INTERVAL_S = 30.0
FETCH_INTERVAL_S = 60.0
HTTP_TIMEOUT_S = 8.0
INITIAL_BANKROLL = 20.0
STAKE = 1.0


def resolve_shadow_db_path(data_dir: str | Path) -> Path:
    override = os.environ.get("TITAN_SHADOW_DB", "").strip()
    if override:
        return Path(override)
    data = Path("/data")
    if data.is_dir() and os.access(data, os.W_OK):
        return data / "shadow_learning.db"
    return Path(data_dir) / "shadow_learning.db"


def public_fetch_enabled() -> bool:
    """Combustível público ligado por padrão; desligado em pytest e por TITAN_SHADOW_PUBLIC_FETCH=0."""
    flag = os.environ.get("TITAN_SHADOW_PUBLIC_FETCH", "").strip().lower()
    if flag in {"0", "off", "false", "no"}:
        return False
    if flag in {"1", "on", "true", "yes"}:
        return True
    return "PYTEST_CURRENT_TEST" not in os.environ


# ---------------------------------------------------------------------------
# Combustível gratuito: APIs públicas somente leitura de cripto spot
# ---------------------------------------------------------------------------

HttpGet = Callable[[str], Any]


def _default_http_get(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "TITAN-shadow-learning/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _f(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _row(symbol: str, open_s: Any, o: Any, h: Any, l: Any, c: Any, v: Any, source: str) -> dict[str, Any] | None:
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
        "interval": INTERVAL,
        "open_time_ms": int(t) * 1000,
        "open": op,
        "high": hi,
        "low": lo,
        "close": cl,
        "volume": vol if vol is not None and vol >= 0 else 0.0,
        "source": source,
    }


def _closed_only(rows: list[dict[str, Any]], now_ms: int) -> list[dict[str, Any]]:
    closed = [r for r in rows if r["open_time_ms"] + INTERVAL_MS <= now_ms]
    closed.sort(key=lambda r: r["open_time_ms"])
    return closed


def parse_kraken(symbol: str, payload: Any, now_ms: int) -> list[dict[str, Any]]:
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
        item = _row(symbol, r[0], r[1], r[2], r[3], r[4], r[6], "KRAKEN_PUBLIC_OHLC")
        if item:
            out.append(item)
    return _closed_only(out, now_ms)


def parse_coinbase(symbol: str, payload: Any, now_ms: int) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ValueError("COINBASE_ERROR")
    out = []
    for r in payload:
        # [time, low, high, open, close, volume]
        if not isinstance(r, list) or len(r) < 6:
            continue
        item = _row(symbol, r[0], r[3], r[2], r[1], r[4], r[5], "COINBASE_PUBLIC_CANDLES")
        if item:
            out.append(item)
    return _closed_only(out, now_ms)


def parse_binance(symbol: str, payload: Any, now_ms: int) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ValueError("BINANCE_ERROR")
    out = []
    for r in payload:
        if not isinstance(r, list) or len(r) < 6:
            continue
        item = _row(symbol, (_f(r[0]) or 0) / 1000.0, r[1], r[2], r[3], r[4], r[5], "BINANCE_PUBLIC_KLINES")
        if item:
            out.append(item)
    return _closed_only(out, now_ms)


PUBLIC_SOURCES: tuple[tuple[str, Callable[[str], str], Callable[[str, Any, int], list[dict[str, Any]]]], ...] = (
    ("kraken", lambda s: "https://api.kraken.com/0/public/OHLC?pair=" + _KRAKEN_PAIR[s] + "&interval=1", parse_kraken),
    ("coinbase", lambda s: "https://api.exchange.coinbase.com/products/" + _COINBASE_PRODUCT[s] + "/candles?granularity=60", parse_coinbase),
    ("binance", lambda s: "https://api.binance.com/api/v3/klines?symbol=" + s + "&interval=1m&limit=200", parse_binance),
)


def fetch_public_spot_candles(
    symbol: str, *, http_get: HttpGet | None = None, now_ms: int | None = None
) -> tuple[list[dict[str, Any]], str | None, list[dict[str, str]]]:
    """Busca candles 1m fechados reais com failover Kraken -> Coinbase -> Binance."""
    if symbol not in PUBLIC_SPOT_SYMBOLS:
        raise ValueError("SYMBOL_NOT_IN_PUBLIC_SPOT_UNIVERSE")
    getter = http_get or _default_http_get
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    errors: list[dict[str, str]] = []
    for name, url_fn, parser in PUBLIC_SOURCES:
        try:
            rows = parser(symbol, getter(url_fn(symbol)), now_ms)
            if rows:
                return rows, name, errors
            errors.append({"source": name, "error": "NO_CLOSED_CANDLES"})
        except Exception as exc:  # failover honesto: registra e tenta a próxima fonte
            errors.append({"source": name, "error": type(exc).__name__ + ": " + str(exc)[:120]})
    return [], None, errors


# ---------------------------------------------------------------------------
# Preditor sombra causal (usa somente candles até o candle-base, inclusive)
# ---------------------------------------------------------------------------

def shadow_predict(closes: list[float]) -> tuple[str, float]:
    """Retorna (direção sombra, p_up). Combina momentum curto e reversão de 5 candles."""
    if len(closes) < MIN_HISTORY:
        return SHADOW_ABSTAIN, 0.5
    rets = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    recent = rets[-LOOKBACK:]
    scale = sum(abs(r) for r in recent) / max(1, len(recent))
    if scale <= 0:
        return SHADOW_ABSTAIN, 0.5
    mom3 = sum(rets[-3:]) / scale
    rev5 = -(closes[-1] - closes[-6]) / scale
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
  created_at_ms INTEGER NOT NULL,
  outcome TEXT,
  target_close REAL,
  hit INTEGER,
  scored_at_ms INTEGER,
  UNIQUE (symbol, domain, interval, target_open_time_ms)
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
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self.loop_running = False
        self.loop_iterations = 0
        self.last_cycle_ms: int | None = None
        self.last_error: str | None = None
        self.last_fetch_ms: int | None = None
        self.fetch_report: dict[str, Any] = {"enabled": self.fetch_enabled, "symbols": {}}
        # Padrão no startup: Operar = OFF. Não persiste ON entre reinícios (segurança).
        self._set_state("operar_enabled", "0")
        self._ensure_operational_account()

    def close(self) -> None:
        with self._lock:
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
            return self._get_state("operar_enabled", "0") == "1"

    def set_operar(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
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
            for r in self._conn.execute(
                "SELECT symbol, domain, interval, open_time_ms, open, high, low, close, volume FROM shadow_candles ORDER BY symbol, domain, interval, open_time_ms"
            ):
                series.setdefault((r["symbol"], r["domain"], r["interval"]), []).append(dict(r))
        return series, sorted(excluded)

    def store_public_candles(self, rows: list[dict[str, Any]], now_ms: int | None = None) -> dict[str, int]:
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        inserted = duplicates = rejected = 0
        with self._lock:
            for r in rows:
                if r.get("domain") != DOMAIN_CRYPTO_SPOT or str(r.get("symbol", "")).upper().endswith(".OTC"):
                    rejected += 1
                    continue
                cur = self._conn.execute(
                    """INSERT OR IGNORE INTO shadow_candles
                       (symbol, domain, interval, open_time_ms, open, high, low, close, volume, source, fetched_at_ms)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (r["symbol"], DOMAIN_CRYPTO_SPOT, r["interval"], r["open_time_ms"], r["open"], r["high"], r["low"], r["close"], r["volume"], r["source"], now_ms),
                )
                if cur.rowcount == 1:
                    inserted += 1
                else:
                    duplicates += 1
            self._conn.commit()
        return {"inserted": inserted, "duplicates_ignored": duplicates, "rejected": rejected}

    def fetch_fuel(self, now_ms: int | None = None) -> dict[str, Any]:
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        report: dict[str, Any] = {"enabled": True, "domain": DOMAIN_CRYPTO_SPOT, "symbols": {}, "fetched_at_ms": now_ms}
        for sym in PUBLIC_SPOT_SYMBOLS:
            rows, source, errors = fetch_public_spot_candles(sym, http_get=self.http_get, now_ms=now_ms)
            stored = self.store_public_candles(rows, now_ms) if rows else {"inserted": 0, "duplicates_ignored": 0, "rejected": 0}
            report["symbols"][sym] = {"source": source, "closed_candles_received": len(rows), **stored, "errors": errors}
        self.last_fetch_ms = now_ms
        self.fetch_report = report
        return report

    def run_cycle(self, now_ms: int | None = None) -> dict[str, Any]:
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        series, excluded = self.load_series()
        with self._lock:
            operar = self._get_state("operar_enabled", "0") == "1"
            for key, candles in sorted(series.items()):
                self._process_series(key, candles, now_ms, operar)
            metrics = self._compute_metrics(now_ms, len(series), excluded)
            self._conn.execute(
                "INSERT INTO shadow_learning_metrics (recorded_at_ms, payload) VALUES (?,?)",
                (now_ms, json.dumps(metrics, sort_keys=True)),
            )
            self._conn.execute(
                "DELETE FROM shadow_learning_metrics WHERE id NOT IN (SELECT id FROM shadow_learning_metrics ORDER BY id DESC LIMIT 500)"
            )
            self._conn.commit()
        self.last_cycle_ms = now_ms
        return metrics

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

    def _process_series(self, key: tuple[str, str, str], candles: list[dict[str, Any]], now_ms: int, operar: bool) -> None:
        symbol, domain, interval = key
        by_time = {int(c["open_time_ms"]): c for c in candles}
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
            raw, p_up = shadow_predict(closes_all[max(0, i - LOOKBACK) : i + 1])
            guard, emitted = 0, raw
            if raw != SHADOW_ABSTAIN and self._anti_loss_active(symbol, domain, interval):
                guard, emitted = 1, SHADOW_ABSTAIN
            basis_close = closes_all[i]
            outcome = _direction(basis_close, closes_all[i + 1])
            hit = None
            if emitted != SHADOW_ABSTAIN and outcome != "TIE":
                hit = 1 if ((emitted == SHADOW_UP) == (outcome == "UP")) else 0
            self._conn.execute(
                """INSERT OR IGNORE INTO shadow_predictions (symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                   basis_close, prediction, raw_prediction, p_up, anti_loss_guard, created_at_ms,
                   outcome, target_close, hit, scored_at_ms)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (symbol, domain, interval, int(candles[i]["open_time_ms"]), target_t, basis_close, emitted, raw, p_up, guard,
                 now_ms, outcome, closes_all[i + 1], hit, now_ms),
            )
        last = candles[-1]
        basis_t = int(last["open_time_ms"])
        target_t = basis_t + INTERVAL_MS
        closes = [float(c["close"]) for c in candles[-(LOOKBACK + 1):]]
        raw, p_up = shadow_predict(closes)
        exists = self._conn.execute(
            "SELECT prediction FROM shadow_predictions WHERE symbol=? AND domain=? AND interval=? AND target_open_time_ms=?",
            (symbol, domain, interval, target_t),
        ).fetchone()
        emitted = raw
        if exists is None:
            guard = 0
            if raw != SHADOW_ABSTAIN and self._anti_loss_active(symbol, domain, interval):
                guard, emitted = 1, SHADOW_ABSTAIN
            self._conn.execute(
                """INSERT INTO shadow_predictions (symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                   basis_close, prediction, raw_prediction, p_up, anti_loss_guard, created_at_ms)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (symbol, domain, interval, basis_t, target_t, float(last["close"]), emitted, raw, p_up, guard, now_ms),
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
        self._conn.commit()

    def _bump_operational(self, won: bool, pnl: float) -> None:
        field = "operational_wins" if won else "operational_losses"
        self._set_state(field, str(int(self._get_state(field, "0")) + 1))
        self._set_state("operational_pnl", repr(float(self._get_state("operational_pnl", "0")) + pnl))
        self._set_state("operational_bankroll", repr(float(self._get_state("operational_bankroll", repr(INITIAL_BANKROLL))) + pnl))

    def _compute_metrics(self, now_ms: int, series_count: int, excluded: list[str]) -> dict[str, Any]:
        rows = self._conn.execute(
            """SELECT p_up, prediction, raw_prediction, outcome, hit, anti_loss_guard, domain FROM shadow_predictions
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
        total_preds = self._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions").fetchone()["n"]
        abstains = self._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions WHERE prediction=?", (SHADOW_ABSTAIN,)).fetchone()["n"]
        guard_count = self._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions WHERE anti_loss_guard=1").fetchone()["n"]
        opportunities: list[str] = []
        if directional and hits / len(directional) < 0.5:
            opportunities.append("Hit-rate sombra direcional abaixo de 50%: revisar momentum/reversão e testar filtros de regime (somente sombra).")
        if ece is not None and ece > 0.1:
            opportunities.append("ECE acima de 0.10: calibração de probabilidade precisa de ajuste (somente sombra).")
        if max_streak >= ANTI_LOSS_STREAK_GUARD:
            opportunities.append("Sequência de perdas sombra >= 3: estudar o contexto anterior às sequências para reforçar a guarda anti-loss.")
        return {
            "recorded_at_ms": now_ms,
            "series_evaluated": series_count,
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
            "by_domain": by_domain,
            "improvement_opportunities": opportunities,
        }

    def latest_metrics(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT payload FROM shadow_learning_metrics ORDER BY id DESC LIMIT 1").fetchone()
        return json.loads(row["payload"]) if row else None

    def operational_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "operational_wins": int(self._get_state("operational_wins", "0")),
                "operational_losses": int(self._get_state("operational_losses", "0")),
                "operational_ties": int(self._get_state("operational_ties", "0")),
                "operational_pnl": float(self._get_state("operational_pnl", "0")),
                "operational_bankroll": float(self._get_state("operational_bankroll", repr(INITIAL_BANKROLL))),
            }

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
        if not operar:
            cycle_state = "IDLE_FROZEN"
        else:
            cycle_state = last_op["action"] if last_op else "AGUARDAR"
        return {
            "status": "ACTIVE" if total_candles else "WAITING_FOR_REAL_CANDLES",
            "shadow_learning_active": bool(self.loop_running),
            "shadow_loop_iterations": self.loop_iterations,
            "shadow_last_cycle_ms": self.last_cycle_ms,
            "shadow_last_error": self.last_error,
            "operar_enabled": operar,
            "operational_frozen": not operar,
            "operational_cycle_state": cycle_state,
            "operational_mode": "PAPER_ANALYTICAL_ONLY",
            **op,
            "operational_decisions_by_action": op_counts,
            "real_closed_candles_available": total_candles,
            "series": [
                {"symbol": k[0], "domain": k[1], "interval": k[2], "closed_candles": len(v)} for k, v in sorted(series.items())
            ],
            "market_closed_excluded": excluded,
            "shadow_pending_predictions": pending,
            "shadow_scored_predictions": scored,
            "shadow_metrics": self.latest_metrics(),
            "public_fuel": {
                "enabled": self.fetch_enabled,
                "domain": DOMAIN_CRYPTO_SPOT,
                "sources": [s[0] for s in PUBLIC_SOURCES],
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
            while True:
                try:
                    now = time.time()
                    if self.fetch_enabled and (
                        self.last_fetch_ms is None or now * 1000 - self.last_fetch_ms >= FETCH_INTERVAL_S * 1000
                    ):
                        await asyncio.to_thread(self.fetch_fuel)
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

