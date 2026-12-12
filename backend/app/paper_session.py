"""Nova sessão paper em US$ 20. Liquida só com fechamento real e não apaga o histórico."""

from __future__ import annotations

from .auto_paper import ASSUMED_PAYOUT_LABEL, ASSUMED_PAYOUT_RATE, FIXED_STAKE, UNCERTIFIED_LABEL
from .chart_tools import describe, usefulness
from .protocol import INTERVAL_MS
from .safety import CANDLE_SOURCES

MAX_REPLAY = 40
METHOD = "replay-fechamento-real"


def _real_candles(store, symbol: str, interval: str) -> list[dict]:
    rows = []
    for candle in store.candles(symbol, interval):
        if candle.get("source") not in CANDLE_SOURCES:
            continue
        if not candle.get("complete") or not candle.get("integrity_ok"):
            continue
        rows.append(candle)
    rows.sort(key=lambda item: int(item["open_time_ms"]))
    return rows


def _bar_index(candles: list[dict], decided_at_ms: int, bar_ms: int) -> int | None:
    found = None
    for i, candle in enumerate(candles):
        opened = int(candle["open_time_ms"])
        if opened <= decided_at_ms < opened + bar_ms:
            found = i
    return found


def _result(direction: str, entry: float, exit_close: float) -> str:
    if exit_close == entry:
        return "EMPATE"
    won = (direction == "COMPRA" and exit_close > entry) or (direction == "VENDA" and exit_close < entry)
    return "WIN" if won else "LOSS"


def start_session(hub, now_ms: int) -> dict:
    store = hub.store
    archived = store.archive_and_open_session(int(now_ms))
    session_id = archived["session_id"]
    known = store.learning_samples()
    stats = usefulness(known)
    seen = {sample["trade_key"] for sample in known}
    created = []
    balance = 20.0
    for decision in store.all_decisions():
        if len(created) >= MAX_REPLAY:
            break
        direction = decision.get("signal")
        if direction not in ("COMPRA", "VENDA"):
            continue
        interval = decision.get("interval") or "1m"
        if interval not in INTERVAL_MS:
            continue
        horizon = int(decision.get("horizon") or 1)
        candles = _real_candles(store, decision["symbol"], interval)
        index = _bar_index(candles, int(decision["decided_at_ms"]), INTERVAL_MS[interval])
        if index is None or index + horizon >= len(candles):
            continue
        entry = float(candles[index]["close"])
        exit_close = float(candles[index + horizon]["close"])
        if entry <= 0 or exit_close <= 0:
            continue
        result = _result(direction, entry, exit_close)
        opened = int(candles[index]["open_time_ms"])
        key = f"{decision['symbol']}|{opened}|{direction}|{result}"
        window = [
            {"open": float(item["open"]), "high": float(item["high"]), "low": float(item["low"]), "close": float(item["close"]), "volume": float(item.get("volume") or 0)}
            for item in candles[: index + 1]
        ]
        expiry = f"{interval}:{horizon}"
        ctx = describe(window, symbol=decision["symbol"], expiry=expiry, method=METHOD, direction=direction, stats=stats)
        pnl = 0.0 if result == "EMPATE" else (FIXED_STAKE * ASSUMED_PAYOUT_RATE if result == "WIN" else -FIXED_STAKE)
        if key in seen:
            continue
        balance = round(balance + pnl, 2)
        trade_id = store.add_auto_trade(
            {
                "symbol": decision["symbol"],
                "direction": direction,
                "stake": FIXED_STAKE,
                "label": UNCERTIFIED_LABEL,
                "certified": False,
                "payout_source": "SUPOSTO_NAO_AUTENTICADO",
                "payout_rate": ASSUMED_PAYOUT_RATE,
                "payout_label": ASSUMED_PAYOUT_LABEL,
                "result": result,
                "pnl": pnl,
                "balance_after": balance,
                "opened_at_ms": opened,
                "closed_at_ms": int(candles[index + horizon]["open_time_ms"]),
                "horizon": horizon,
                "entry_close": entry,
                "interval": interval,
                "signal_source": "SIMULACAO",
                "session_id": session_id,
            }
        )
        store.settle_auto_trade(trade_id, result, pnl, balance, int(candles[index + horizon]["open_time_ms"]), exit_close)
        reason = ctx["pattern"]
        if result == "LOSS" and ctx["tools_used"]:
            reason = f"{ctx['pattern']} · atribuída a {', '.join(ctx['tools_used'])}"
        sample = {
            "trade_key": key,
            "session_id": session_id,
            "recorded_at_ms": int(candles[index + horizon]["open_time_ms"]),
            "symbol": decision["symbol"],
            "expiry": expiry,
            "method": METHOD,
            "direction": direction,
            "result": result,
            "regime": ctx["regime"],
            "pattern": ctx["pattern"],
            "context_key": ctx["context_key"],
            "reason": reason,
            "features": {
                "regime": ctx["regime"],
                "pattern": ctx["pattern"],
                "tools_used": ctx["tools_used"],
                "tools": ctx["tools"],
                "n": len(window),
                "close": entry,
            },
            "entry_close": entry,
            "exit_close": exit_close,
        }
        if store.add_learning_sample(sample):
            seen.add(key)
            created.append(sample)
    account = store.auto_account()
    account["balance"] = balance
    account["peak"] = max(20.0, balance)
    account["wins"] = sum(1 for item in created if item["result"] == "WIN")
    account["losses"] = sum(1 for item in created if item["result"] == "LOSS")
    account["ties"] = sum(1 for item in created if item["result"] == "EMPATE")
    account["stake"] = FIXED_STAKE
    store.save_auto_account(account)
    hub.evolution.invalidate_holds()
    wins = account["wins"]
    losses = account["losses"]
    if created:
        note = "Sessão nova em US$ 20. Cada operação foi liquidada no fechamento real. O histórico anterior ficou arquivado."
    else:
        note = "Sessão nova em US$ 20. Sem fechamento real novo para liquidar. Nada foi apagado."
    return {
        "ok": True,
        "deleted": False,
        "session_id": session_id,
        "archived_session_id": archived["archived_session_id"],
        "balance": balance,
        "trades": len(created),
        "wins": wins,
        "losses": losses,
        "samples_learned": len(store.learning_samples()),
        "note": note,
    }
