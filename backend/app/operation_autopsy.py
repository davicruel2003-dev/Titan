"""Analisador operação a operação das simulações sombra em 5m, 15m e 30m.

Somente leitura, estritamente causal, custo zero.
DECISION=AGUARDAR, REAL_ORDERS=0.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .shadow_learning import shadow_predict
from .shadow_optimizer import classify_causal_context

BR_TZ = ZoneInfo("America/Sao_Paulo")
SUPPORTED_TIMEFRAMES = ("5m", "15m", "30m")
PAYOUT_85 = 0.85
MIN_CHAMPION_ACCURACY = 0.59


def _hour_brt(ts_ms: int) -> int:
    return datetime.fromtimestamp(ts_ms / 1000.0, BR_TZ).hour


def _session(hour: int) -> str:
    if hour < 6:
        return "madrugada_0_5"
    if hour < 12:
        return "manha_6_11"
    if hour < 18:
        return "tarde_12_17"
    return "noite_18_23"


def _loss_cause(direction: str, regime: str | None, vol: str | None, rsi: float | None, bb: float | None) -> str:
    if direction == "PUT" and rsi is not None and rsi < 50:
        return "PUT_SEM_ESTICAMENTO_RSI_ABAIXO_50"
    if direction == "CALL" and rsi is not None and rsi > 50:
        return "CALL_SEM_ESTICAMENTO_RSI_ACIMA_50"
    if direction == "PUT" and bb is not None and bb < 0:
        return "PUT_ABAIXO_DA_MEDIA"
    if regime == "LOW_VOL_CHOP":
        return "MERCADO_LATERAL_BAIXA_VOL"
    if regime == "HIGH_VOL_EXTREME":
        return "VOLATILIDADE_EXTREMA"
    if vol == "LOW":
        return "VOLATILIDADE_BAIXA"
    if direction == "PUT" and regime == "TREND_DOWN":
        return "PUT_CONTRA_OU_TARDE_NA_QUEDA"
    if direction == "CALL" and regime == "TREND_UP":
        return "CALL_TARDE_NA_ALTA"
    return "REVERSAO_NAO_CONFIRMOU"


def _connect_ro(path: str | Path) -> sqlite3.Connection | None:
    db = Path(path)
    if not db.is_file():
        return None
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=3.0)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _load_prediction_trades(
    conn: sqlite3.Connection,
    *,
    interval: str,
    symbol: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    if not _table_exists(conn, "shadow_predictions"):
        return []
    cols = _columns(conn, "shadow_predictions")
    clauses = ["interval = ?", "prediction IN ('SHADOW_UP', 'SHADOW_DOWN')", "hit IS NOT NULL"]
    params: list[Any] = [interval]
    if symbol:
        clauses.append("symbol = ?")
        params.append(symbol.upper())
    extra = []
    for c in ("regime", "volatility_bucket", "rsi", "bb_z", "p_up"):
        if c in cols:
            extra.append(c)
    sql = f"""
        SELECT symbol, interval, basis_open_time_ms, prediction, hit, outcome
               {',' if extra else ''} {', '.join(extra)}
        FROM shadow_predictions
        WHERE {' AND '.join(clauses)}
        ORDER BY basis_open_time_ms ASC, id ASC
    """
    rows = conn.execute(sql, params).fetchall()
    if limit > 0 and len(rows) > limit:
        rows = rows[-limit:]
    trades: list[dict[str, Any]] = []
    for r in rows:
        pred = str(r["prediction"])
        direction = "CALL" if pred == "SHADOW_UP" else "PUT"
        hit = int(r["hit"])
        ts = int(r["basis_open_time_ms"])
        rsi = float(r["rsi"]) if "rsi" in r.keys() and r["rsi"] is not None else None
        bb = float(r["bb_z"]) if "bb_z" in r.keys() and r["bb_z"] is not None else None
        regime = str(r["regime"]) if "regime" in r.keys() and r["regime"] is not None else None
        vol = str(r["volatility_bucket"]) if "volatility_bucket" in r.keys() and r["volatility_bucket"] is not None else None
        trades.append(
            {
                "entry_time_ms": ts,
                "symbol": str(r["symbol"]),
                "timeframe": interval,
                "direction": direction,
                "outcome": "WIN" if hit == 1 else "LOSS",
                "hit": hit,
                "regime": regime,
                "volatility_bucket": vol,
                "rsi": rsi,
                "bb_z": bb,
                "source": "shadow_predictions",
            }
        )
    return trades


def _load_5m_candles(conn: sqlite3.Connection, symbol: str | None) -> dict[str, list[tuple[int, float, float, float, float]]]:
    if not _table_exists(conn, "shadow_candles"):
        return {}
    clauses = ["interval = '5m'"]
    params: list[Any] = []
    if symbol:
        clauses.append("symbol = ?")
        params.append(symbol.upper())
    rows = conn.execute(
        f"""SELECT symbol, open_time_ms, open, high, low, close
            FROM shadow_candles
            WHERE {' AND '.join(clauses)}
            ORDER BY symbol, open_time_ms ASC""",
        params,
    ).fetchall()
    out: dict[str, list[tuple[int, float, float, float, float]]] = defaultdict(list)
    for r in rows:
        out[str(r["symbol"])].append(
            (int(r["open_time_ms"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]))
        )
    return out


def _resample_30m(bars: list[tuple[int, float, float, float, float]]) -> list[tuple[int, float, float, float, float]]:
    step = 30 * 60_000
    grouped: dict[int, list[tuple[int, float, float, float, float]]] = defaultdict(list)
    for b in bars:
        grouped[b[0] // step].append(b)
    out = []
    for key in sorted(grouped):
        chunk = grouped[key]
        if len(chunk) != 6:
            continue
        chunk = sorted(chunk, key=lambda x: x[0])
        out.append((chunk[0][0], chunk[0][1], max(x[2] for x in chunk), min(x[3] for x in chunk), chunk[-1][4]))
    return out


def _simulate_30m(conn: sqlite3.Connection, symbol: str | None, limit: int) -> list[dict[str, Any]]:
    series = _load_5m_candles(conn, symbol)
    trades: list[dict[str, Any]] = []
    for sym, bars in series.items():
        bars30 = _resample_30m(bars)
        closes = [b[4] for b in bars30]
        for i in range(11, len(bars30) - 1):
            window = closes[max(0, i - 60) : i + 1]
            pred, p_up = shadow_predict(window, interval="15m")
            if pred not in ("SHADOW_UP", "SHADOW_DOWN"):
                continue
            basis = closes[i]
            nxt = closes[i + 1]
            if nxt == basis:
                continue
            direction = "CALL" if pred == "SHADOW_UP" else "PUT"
            won = (direction == "CALL" and nxt > basis) or (direction == "PUT" and nxt < basis)
            regime, vol = classify_causal_context(window)
            trades.append(
                {
                    "entry_time_ms": int(bars30[i][0]),
                    "symbol": sym,
                    "timeframe": "30m",
                    "direction": direction,
                    "outcome": "WIN" if won else "LOSS",
                    "hit": 1 if won else 0,
                    "regime": regime,
                    "volatility_bucket": vol,
                    "rsi": None,
                    "bb_z": None,
                    "p_up": round(float(p_up), 6),
                    "source": "simulated_from_5m_resample_30m",
                }
            )
    trades.sort(key=lambda t: (t["entry_time_ms"], t["symbol"]))
    if limit > 0 and len(trades) > limit:
        trades = trades[-limit:]
    return trades


def _annotate(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    loss_run = 0
    out = []
    for t in trades:
        hour = _hour_brt(int(t["entry_time_ms"]))
        item = dict(t)
        item["hour_brt"] = hour
        item["session"] = _session(hour)
        item["loss_streak_before"] = loss_run
        if item["hit"] == 1:
            item["loss_cause"] = None
            loss_run = 0
        else:
            item["loss_cause"] = _loss_cause(
                item["direction"],
                item.get("regime"),
                item.get("volatility_bucket"),
                item.get("rsi"),
                item.get("bb_z"),
            )
            loss_run += 1
        item["loss_streak_after"] = loss_run
        out.append(item)
    return out


def _group(trades: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    buckets: dict[str, list[int]] = defaultdict(list)
    for t in trades:
        buckets[str(t.get(key))].append(int(t["hit"]))
    rows = []
    for name, hits in buckets.items():
        n = len(hits)
        w = sum(hits)
        rows.append(
            {
                "key": name,
                "n": n,
                "wins": w,
                "losses": n - w,
                "hit_rate": round(w / n, 6) if n else None,
            }
        )
    rows.sort(key=lambda r: (-(r["hit_rate"] or 0), -r["n"], r["key"]))
    return rows


def _max_loss_streak(trades: list[dict[str, Any]]) -> int:
    m = c = 0
    for t in trades:
        if t["hit"] == 0:
            c += 1
            m = max(m, c)
        else:
            c = 0
    return m


def summarize_operations(trades: list[dict[str, Any]]) -> dict[str, Any]:
    annotated = _annotate(trades)
    n = len(annotated)
    wins = sum(int(t["hit"]) for t in annotated)
    losses = n - wins
    causes: dict[str, int] = defaultdict(int)
    for t in annotated:
        if t["outcome"] == "LOSS" and t.get("loss_cause"):
            causes[str(t["loss_cause"])] += 1
    top_causes = sorted(causes.items(), key=lambda kv: (-kv[1], kv[0]))
    hr = (wins / n) if n else None
    return {
        "n": n,
        "wins": wins,
        "losses": losses,
        "hit_rate": round(hr, 6) if hr is not None else None,
        "simulated_profit_usd_1x": round(wins * PAYOUT_85 - losses, 4),
        "max_loss_streak": _max_loss_streak(annotated),
        "below_59_pct_floor": bool(hr is not None and hr + 1e-12 < MIN_CHAMPION_ACCURACY),
        "by_direction": _group(annotated, "direction"),
        "by_session": _group(annotated, "session"),
        "by_hour_brt": _group(annotated, "hour_brt"),
        "by_volatility": _group(annotated, "volatility_bucket"),
        "by_regime": _group(annotated, "regime"),
        "by_loss_streak_before": _group(annotated, "loss_streak_before"),
        "top_loss_causes": [{"cause": c, "losses": k} for c, k in top_causes[:8]],
        "operations": annotated,
    }


def build_operation_autopsy(
    shadow_db_path: str | Path | None,
    *,
    timeframe: str | None = None,
    symbol: str | None = None,
    limit: int = 300,
) -> dict[str, Any]:
    tf = (timeframe or "").strip().lower() or None
    if tf is not None and tf not in SUPPORTED_TIMEFRAMES:
        return {
            "ok": False,
            "error": "UNSUPPORTED_TIMEFRAME",
            "supported_timeframes": list(SUPPORTED_TIMEFRAMES),
            "decision": "AGUARDAR",
            "DECISION": "AGUARDAR",
            "real_orders": 0,
            "REAL_ORDERS": 0,
        }
    frames = [tf] if tf else list(SUPPORTED_TIMEFRAMES)
    limit = max(1, min(2000, int(limit)))
    sym = symbol.strip().upper() if symbol else None
    payload: dict[str, Any] = {
        "ok": True,
        "read_only": True,
        "shadow_only": True,
        "strictly_causal": True,
        "cost_brl": 0,
        "decision": "AGUARDAR",
        "DECISION": "AGUARDAR",
        "real_orders": 0,
        "REAL_ORDERS": 0,
        "martingale": "1.0x_HARD_BLOCKED",
        "min_champion_accuracy": MIN_CHAMPION_ACCURACY,
        "symbol": sym,
        "timeframes": {},
    }
    conn = _connect_ro(shadow_db_path) if shadow_db_path else None
    try:
        for frame in frames:
            if conn is None:
                trades: list[dict[str, Any]] = []
            elif frame == "30m":
                trades = _simulate_30m(conn, sym, limit)
            else:
                trades = _load_prediction_trades(conn, interval=frame, symbol=sym, limit=limit)
            payload["timeframes"][frame] = summarize_operations(trades)
    finally:
        if conn is not None:
            conn.close()
    return payload
