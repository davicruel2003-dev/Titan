"""Replay de resultados reais. Não sorteia caminho nem preenche preço que não existe."""

from __future__ import annotations

from .auto_paper import UNCERTIFIED_LABEL
from .candles import Candle, aggregate
from .probability import HORIZON, break_even, oos_trades
from .safety import ASSETS
from .stats import wilson_interval
from .walkforward import make_folds, split_bounds

START_BALANCE = 20.0
STAKE = 1.0
DEFAULT_PAYOUT = 0.80
NOTE = "Resultados passados não são promessa. Nada aqui é ordem real nem payout autenticado."
_CACHE: dict = {}


def payout_label(fraction: float) -> str:
    percent = fraction * 100.0
    text = str(int(round(percent))) if abs(percent - round(percent)) < 1e-9 else f"{percent:.1f}"
    return f"PAYOUT SUPOSTO {text}% — NÃO AUTENTICADO"


def _outcome(result: str) -> str:
    return {"WIN": "ACERTO", "LOSS": "ERRO", "EMPATE": "EMPATE"}[result]


def _pnl(result: str, payout: float) -> float:
    if result == "WIN":
        return STAKE * payout
    if result == "LOSS":
        return -STAKE
    return 0.0


def _book(trades: list[dict], payout: float, empty: str) -> dict:
    ordered = sorted(trades, key=lambda row: (row["time_ms"], row["symbol"], row["direction"]))
    wins = sum(1 for row in ordered if row["result"] == "WIN")
    losses = sum(1 for row in ordered if row["result"] == "LOSS")
    ties = sum(1 for row in ordered if row["result"] == "EMPATE")
    decided = wins + losses
    interval = wilson_interval(wins, decided) if decided else None
    balance = START_BALANCE
    path = [{"time_ms": None, "balance": START_BALANCE}]
    by_symbol: dict[str, list[dict]] = {}
    for row in ordered:
        balance = round(balance + _pnl(row["result"], payout), 2)
        path.append({"time_ms": row["time_ms"], "balance": balance})
        by_symbol.setdefault(row["symbol"], []).append(row)
    assets = []
    for symbol in list(ASSETS) + [s for s in by_symbol if s not in ASSETS]:
        rows = by_symbol.get(symbol) or []
        if not rows:
            continue
        assets.append({"symbol": symbol, **_stats(rows, payout)})
    return {
        "empty": None if ordered else empty,
        "n": len(ordered),
        "acertos": wins,
        "erros": losses,
        "empates": ties,
        "win_rate": None if decided == 0 else wins / decided,
        "wilson95": None if interval is None else [interval[0], interval[1]],
        "path": path if ordered else [{"time_ms": None, "balance": START_BALANCE}],
        "end_balance": balance if ordered else START_BALANCE,
        "assets": assets,
    }


def _stats(rows: list[dict], payout: float) -> dict:
    wins = sum(1 for row in rows if row["result"] == "WIN")
    losses = sum(1 for row in rows if row["result"] == "LOSS")
    ties = sum(1 for row in rows if row["result"] == "EMPATE")
    decided = wins + losses
    interval = wilson_interval(wins, decided) if decided else None
    balance = START_BALANCE
    path = [START_BALANCE]
    for row in rows:
        balance = round(balance + _pnl(row["result"], payout), 2)
        path.append(balance)
    return {
        "n": len(rows),
        "acertos": wins,
        "erros": losses,
        "empates": ties,
        "win_rate": None if decided == 0 else wins / decided,
        "wilson95": None if interval is None else [interval[0], interval[1]],
        "path": path,
        "end_balance": path[-1],
    }


def _auto_rows(store) -> list[dict]:
    rows = []
    seen = set()
    for trade in store.settled_auto_trades():
        result = trade.get("result")
        if result not in ("WIN", "LOSS", "EMPATE"):
            continue
        identity = (trade["symbol"], int(trade.get("opened_at_ms") or 0), trade.get("direction"), result)
        if identity in seen:
            continue
        seen.add(identity)
        exit_close = trade.get("exit_close")
        rows.append(
            {
                "time_ms": int(trade.get("closed_at_ms") or trade["opened_at_ms"]),
                "symbol": trade["symbol"],
                "direction": trade["direction"],
                "entry": float(trade["entry_close"]),
                "close": None if exit_close is None else float(exit_close),
                "result": result,
                "label": trade["label"] if trade.get("certified") else UNCERTIFIED_LABEL,
                "source": "auto",
            }
        )
    return rows


def _study_line(probabilities: dict) -> str | None:
    assets = (probabilities or {}).get("assets") or {}
    n = 0
    hits = 0
    for row in assets.values():
        if not isinstance(row, dict):
            continue
        walked = ((row.get("1m") or {}).get("walkforward_suggestions") or {})
        n += int(walked.get("n") or 0)
        hits += int(walked.get("hits") or 0)
    if n <= 0:
        return None
    return (
        f"O estudo agregado em 1m soma {n} decisões e {hits} acertos, "
        "sem guardar cada entrada e saída. Esse total não vira um caminho de saldo."
    )


def _as_candles(symbol: str, rows: list[dict], interval: str) -> list[Candle]:
    out = []
    for row in rows:
        out.append(
            Candle(
                symbol=symbol,
                interval=interval,
                open_time_ms=int(row["open_time_ms"]),
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row.get("volume") or 0),
                source=row.get("source") or "REST_HISTORICAL",
                received_at_ms=int(row.get("received_at_ms") or row["open_time_ms"]),
                complete=True,
                integrity_ok=True,
            )
        )
    return out


def _frame(symbol: str, rows: list[dict]) -> tuple[str, list[Candle]] | None:
    if len(rows) < 200:
        return None
    if len(rows) > 2500:
        merged = aggregate(_as_candles(symbol, rows, "1m"), "15m")
        if len(merged) < 200:
            return None
        return "15m", merged
    import numpy as np

    times = np.array([int(row["open_time_ms"]) for row in rows], dtype=np.int64)
    _t0, dev_end, _confirm, _last = split_bounds(times)
    folds, _search = make_folds(int(times[0]), dev_end, "1m")
    if not folds:
        return None
    return "1m", _as_candles(symbol, rows, "1m")


def walkforward_rows(store, probabilities: dict | None = None) -> tuple[list[dict], str | None]:
    import numpy as np

    signature = []
    frames = []
    for symbol in ASSETS:
        rows = [row for row in store.candles(symbol, "1m") if row.get("source") in ("LIVE_WS", "REST_HISTORICAL", None)]
        last = int(rows[-1]["open_time_ms"]) if rows else 0
        signature.append((symbol, len(rows) // 15, last // 900_000 if rows else 0))
        frames.append((symbol, rows))
    key = (id(store), tuple(signature))
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    trades: list[dict] = []
    for symbol, rows in frames:
        framed = _frame(symbol, rows)
        if framed is None:
            continue
        interval, candles = framed
        found = oos_trades(
            np.array([c.open_time_ms for c in candles], dtype=np.int64),
            np.array([c.open for c in candles], dtype=float),
            np.array([c.high for c in candles], dtype=float),
            np.array([c.low for c in candles], dtype=float),
            np.array([c.close for c in candles], dtype=float),
            np.array([c.volume for c in candles], dtype=float),
            interval,
        )
        for row in found:
            row["symbol"] = symbol
            row["label"] = UNCERTIFIED_LABEL
            row["source"] = "walkforward"
            trades.append(row)
    note = None if trades else _study_line(probabilities or {})
    if note is None and not trades:
        note = "Ainda não há decisões walk-forward com entrada e fechamento reais nestes candles."
    packed = (trades, note)
    _CACHE[key] = packed
    return packed


def build_simulation(store, payout: float, probabilities: dict | None = None) -> dict:
    if payout <= 0:
        raise ValueError("payout suposto inválido")
    auto = _auto_rows(store)
    walked, walked_note = walkforward_rows(store, probabilities)
    latest = sorted(auto + walked, key=lambda row: row["time_ms"], reverse=True)[:40]
    public = []
    for row in latest:
        public.append(
            {
                "time_ms": row["time_ms"],
                "symbol": row["symbol"],
                "direction": row["direction"],
                "entry": row["entry"],
                "close": row["close"],
                "outcome": _outcome(row["result"]),
                "label": row["label"],
                "source": row["source"],
            }
        )
    return {
        "payout_profit_fraction": payout,
        "payout_percent": payout * 100.0,
        "payout_label": payout_label(payout),
        "break_even": break_even(payout),
        "stake": STAKE,
        "start_balance": START_BALANCE,
        "note": NOTE,
        "auto": _book(auto, payout, "Ainda não há operações automáticas encerradas em fechamentos reais da XGlobal."),
        "walkforward": _book(
            walked,
            payout,
            walked_note or "Ainda não há decisões walk-forward com entrada e fechamento reais nestes candles.",
        ),
        "latest": public,
    }
