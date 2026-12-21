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


def _exit_index(candles: list[dict], start_index: int, due_at_ms: int, bar_ms: int) -> int | None:
    """Primeiro candle fechado após o vencimento, com no máximo uma barra de atraso."""
    for i in range(max(0, start_index), len(candles)):
        close_at = int(candles[i]["open_time_ms"]) + bar_ms
        if int(due_at_ms) <= close_at <= int(due_at_ms) + bar_ms:
            return i
    return None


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
    trace_lookup = {}
    for trace_row in store.recent_traces(limit=100_000):
        trace_lookup.setdefault(
            (str(trace_row.get("symbol")), int(trace_row.get("decided_at_ms") or 0)),
            {"reason": trace_row.get("reason"), "trace": trace_row.get("trace") or {}},
        )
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
        horizon = max(1, int(decision.get("horizon") or 1))
        bar_ms = INTERVAL_MS[interval]
        candles = _real_candles(store, decision["symbol"], interval)
        decided_at = int(decision["decided_at_ms"])
        index = _bar_index(candles, decided_at, bar_ms)
        if index is None:
            continue
        # O preço de entrada precisa ter sido observado no instante da decisão.
        # Nunca usar o fechamento da vela que ainda estava formando.
        entry_value = decision.get("close_at_decision")
        if entry_value is None or float(entry_value) <= 0:
            continue
        due_at = decided_at + horizon * bar_ms
        exit_index = _exit_index(candles, index, due_at, bar_ms)
        if exit_index is None:
            continue
        exit_close_at = int(candles[exit_index]["open_time_ms"]) + bar_ms
        if exit_close_at > int(now_ms):
            continue
        entry = float(entry_value)
        exit_close = float(candles[exit_index]["close"])
        if exit_close <= 0:
            continue
        result = _result(direction, entry, exit_close)
        opened = decided_at
        legacy_key = f"{decision['symbol']}|{int(candles[index]['open_time_ms'])}|{direction}|{result}"
        decision_id = decision.get("id")
        key = f"decision:{decision_id}|{decision['symbol']}|{interval}|{horizon}"
        if key in seen or legacy_key in seen:
            continue
        # Só candles já fechados no instante da decisão entram no contexto.
        window = [
            {
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"]),
                "volume": float(item.get("volume") or 0),
            }
            for item in candles[: index + 1]
            if int(item["open_time_ms"]) + bar_ms <= decided_at
        ]
        expiry = f"{interval}:{horizon}"
        # Só resultados já conhecidos antes desta decisão podem influenciar a seleção.
        prior_samples = [sample for sample in known if int(sample.get("recorded_at_ms") or 0) < decided_at]
        stats = usefulness(prior_samples)
        ctx = describe(window, symbol=decision["symbol"], expiry=expiry, method=METHOD, direction=direction, stats=stats)
        trace_row = trace_lookup.get((str(decision["symbol"]), decided_at), {})
        decision_trace = trace_row.get("trace") or {}
        decision_reason = trace_row.get("reason") or ""
        pnl = 0.0 if result == "EMPATE" else (FIXED_STAKE * ASSUMED_PAYOUT_RATE if result == "WIN" else -FIXED_STAKE)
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
                "closed_at_ms": exit_close_at,
                "horizon": horizon,
                "entry_close": entry,
                "interval": interval,
                "signal_source": "SIMULACAO",
                "session_id": session_id,
            }
        )
        store.settle_auto_trade(trade_id, result, pnl, balance, exit_close_at, exit_close)
        reason = ctx["pattern"]
        if decision_reason:
            reason = f"{reason} · decisão: {decision_reason}"
        if result == "LOSS" and ctx["tools_used"]:
            reason = f"{reason} · ferramentas alinhadas: {', '.join(ctx['tools_used'])} (associação, não causalidade)"
        sample = {
            "trade_key": key,
            "session_id": session_id,
            "recorded_at_ms": exit_close_at,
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
                "decision_id": decision_id,
                "trade_id": trade_id,
                "source": "replay_historico",
                "decision_trace": decision_trace,
                "probabilities": {"p_up": decision.get("p_up"), "p_down": decision.get("p_down")},
                "decision_reason": decision_reason,
                "regime": ctx["regime"],
                "pattern": ctx["pattern"],
                "tools_used": ctx["tools_used"],
                "tools": ctx["tools"],
                "n": len(window),
                "close_at_decision": entry,
                "exit_close": exit_close,
                "due_at_ms": due_at,
                "exit_close_at_ms": exit_close_at,
            },
            "entry_close": entry,
            "exit_close": exit_close,
        }
        if store.add_learning_sample(sample):
            seen.add(key)
            known.append(sample)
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
