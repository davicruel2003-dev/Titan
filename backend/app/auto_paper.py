"""PAPER automático. Stake fixa, sem ordem real, sem payout autenticado."""

from __future__ import annotations

from .protocol import INTERVAL_MS
from .safety import (
    ASSETS,
    CANDLE_SOURCES,
    LIVE_EXECUTION,
    MARTINGALE,
    PAYOUT_LABEL,
    REAL_ORDERS,
    assert_no_stake_increase_after_loss,
)

FIXED_STAKE = 1.0
START_BALANCE = 20.0
GOAL_120 = 120.0
ASSUMED_PAYOUT_RATE = 0.80
ASSUMED_PAYOUT_LABEL = "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO"
UNCERTIFIED_LABEL = "TESTE — NÃO CERTIFICADO"
CERTIFIED_LABEL = "SINAL CERTIFICADO"
DIRECTIONAL = frozenset({"COMPRA", "VENDA"})


def _side(value: str | None) -> str:
    text = str(value or "AGUARDAR").strip().upper()
    if text in ("HOLD", "ABSTÉM", "ABSTEM"):
        return "AGUARDAR"
    return text


def choose_direction(certified_signal: str | None, certified: bool, suggestion: str | None) -> tuple[str, str, bool, str]:
    """Return direction, label, certified flag, and source. AGUARDAR never becomes a side."""
    signal = _side(certified_signal)
    lean = _side(suggestion)
    if certified and signal in DIRECTIONAL:
        return signal, CERTIFIED_LABEL, True, "certified"
    if lean in DIRECTIONAL:
        return lean, UNCERTIFIED_LABEL, False, "suggestion"
    return "AGUARDAR", "", False, "none"


class AutoPaper:
    def __init__(self, store):
        self.store = store
        self.store.ensure_auto()

    def set_enabled(self, enabled: bool) -> dict:
        self.store.set_auto_enabled(bool(enabled))
        self.store.audit(
            "auto_mode",
            {
                "enabled": bool(enabled),
                "status": "ON" if enabled else "OFF",
                "paper_only": True,
                "live_execution": LIVE_EXECUTION,
                "real_orders": REAL_ORDERS,
            },
        )
        return self.state()

    def state(self) -> dict:
        enabled = self.store.auto_enabled()
        account = self.store.auto_account()
        return {
            "enabled": enabled,
            "status": "ON" if enabled else "OFF",
            "account": account,
            "open_trades": self.store.open_auto_trades(),
            "trades": self.store.auto_trades(80),
            "stake": FIXED_STAKE,
            "start_balance": START_BALANCE,
            "goal_120": GOAL_120,
            "goal_1000_locked": True,
            "mission_1000_unlocked": False,
            "payout_autenticado": PAYOUT_LABEL,
            "assumed_payout_label": ASSUMED_PAYOUT_LABEL,
            "assumed_payout_profit_fraction": ASSUMED_PAYOUT_RATE,
            "martingale": MARTINGALE,
            "paper_only": True,
            "real_orders": REAL_ORDERS,
            "live_execution": LIVE_EXECUTION,
            "note": "PAPER automático nos 10 ativos. Stake fixa de US$ 1. O payout de 80% é suposto e não autenticado. A meta de US$ 1.000 continua bloqueada.",
        }

    def on_candle(
        self,
        *,
        symbol: str,
        certified_signal: str | None,
        certified: bool,
        suggestion: str | None,
        fresh: bool,
        source: str,
        entry_close: float | None,
        now_ms: int,
        interval: str = "1m",
        horizon: int = 1,
        complete: bool = True,
        has_live_probability: bool = True,
    ) -> dict:
        settled = self._settle_due(symbol, entry_close, now_ms, interval)
        opened = self._maybe_open(
            symbol=symbol,
            certified_signal=certified_signal,
            certified=certified,
            suggestion=suggestion if has_live_probability or certified else "AGUARDAR",
            fresh=fresh,
            source=source,
            entry_close=entry_close,
            now_ms=now_ms,
            interval=interval,
            horizon=horizon,
            complete=complete,
            has_live_probability=has_live_probability,
        )
        return {"settled": settled, "opened": opened}

    def _maybe_open(
        self,
        *,
        symbol: str,
        certified_signal: str | None,
        certified: bool,
        suggestion: str | None,
        fresh: bool,
        source: str,
        entry_close: float | None,
        now_ms: int,
        interval: str,
        horizon: int,
        complete: bool,
        has_live_probability: bool,
    ) -> dict:
        if not self.store.auto_enabled():
            return {"opened": False, "reason": "modo automático desligado"}
        if symbol not in ASSETS:
            return {"opened": False, "reason": "ativo fora da lista"}
        if not fresh or not complete or source not in CANDLE_SOURCES or entry_close is None:
            self.store.audit("auto_skip", {"symbol": symbol, "reason": "dados atrasados ou indisponíveis", "source": source})
            return {"opened": False, "reason": "dados atrasados ou indisponíveis"}
        if not certified and not has_live_probability:
            self.store.audit("auto_skip", {"symbol": symbol, "reason": "sem probabilidade ao vivo"})
            return {"opened": False, "reason": "sem probabilidade ao vivo"}
        direction, label, is_certified, origin = choose_direction(certified_signal, certified, suggestion)
        if direction not in DIRECTIONAL:
            self.store.audit(
                "auto_skip",
                {
                    "symbol": symbol,
                    "reason": "AGUARDAR",
                    "certified_signal": _side(certified_signal),
                    "suggestion": _side(suggestion),
                },
            )
            return {"opened": False, "reason": "AGUARDAR não abre operação"}
        account = self.store.auto_account()
        previous = float(account["stake"])
        stake = assert_no_stake_increase_after_loss(previous if previous > 0 else FIXED_STAKE, FIXED_STAKE, False)
        if abs(stake - FIXED_STAKE) > 1e-9:
            return {"opened": False, "reason": "stake fora do valor fixo"}
        account["stake"] = FIXED_STAKE
        if float(account["balance"]) + 1e-9 < FIXED_STAKE:
            account["status"] = "PAUSA_CAPITAL"
            self.store.save_auto_account(account)
            return {"opened": False, "reason": "saldo paper abaixo da stake fixa"}
        if any(trade["symbol"] == symbol for trade in self.store.open_auto_trades()):
            return {"opened": False, "reason": "já existe paper aberto neste ativo"}
        paper_before = float(self.store.account()["balance"])
        experimental_before = float(self.store.experimental_account()["balance"])
        trade_id = self.store.add_auto_trade(
            {
                "symbol": symbol,
                "direction": direction,
                "stake": FIXED_STAKE,
                "label": label,
                "certified": is_certified,
                "payout_source": "SUPOSTO_NAO_AUTENTICADO",
                "payout_rate": ASSUMED_PAYOUT_RATE,
                "payout_label": ASSUMED_PAYOUT_LABEL,
                "opened_at_ms": now_ms,
                "horizon": int(horizon) if int(horizon) > 0 else 1,
                "entry_close": float(entry_close),
                "interval": interval,
                "signal_source": origin,
            }
        )
        account["stake"] = FIXED_STAKE
        self.store.save_auto_account(account)
        if abs(float(self.store.account()["balance"]) - paper_before) > 1e-9:
            raise RuntimeError("paper automático alterou o saldo do paper certificado")
        if abs(float(self.store.experimental_account()["balance"]) - experimental_before) > 1e-9:
            raise RuntimeError("paper automático alterou o ledger experimental")
        self.store.audit(
            "auto_open",
            {
                "trade_id": trade_id,
                "symbol": symbol,
                "direction": direction,
                "stake": FIXED_STAKE,
                "label": label,
                "certified": is_certified,
                "paper_only": True,
                "real_orders": REAL_ORDERS,
                "payout_label": ASSUMED_PAYOUT_LABEL,
                "payout_autenticado": PAYOUT_LABEL,
            },
        )
        return {"opened": True, "trade_id": trade_id, "label": label, "stake": FIXED_STAKE, "direction": direction}

    def _settle_due(self, symbol: str, exit_close: float | None, now_ms: int, interval: str) -> list[dict]:
        if exit_close is None:
            return []
        bar = INTERVAL_MS.get(interval, 60_000)
        done = []
        for trade in self.store.open_auto_trades():
            if trade["symbol"] != symbol:
                continue
            trade_bar = INTERVAL_MS.get(trade.get("interval") or interval, bar)
            due = int(trade["opened_at_ms"]) + int(trade["horizon"]) * trade_bar
            if now_ms < due:
                continue
            done.append(self._settle_one(trade, float(exit_close), now_ms))
        return done

    def _settle_one(self, trade: dict, exit_close: float, now_ms: int) -> dict:
        account = self.store.auto_account()
        previous_stake = float(account["stake"])
        entry = float(trade["entry_close"])
        stake = FIXED_STAKE
        if abs(float(trade["stake"]) - FIXED_STAKE) > 1e-6:
            raise RuntimeError("stake do paper automático não é a stake fixa")
        if exit_close == entry:
            result, pnl, was_loss = "EMPATE", 0.0, False
        else:
            won = (trade["direction"] == "COMPRA" and exit_close > entry) or (trade["direction"] == "VENDA" and exit_close < entry)
            if won:
                result, pnl, was_loss = "WIN", stake * ASSUMED_PAYOUT_RATE, False
            else:
                result, pnl, was_loss = "LOSS", -stake, True
        next_stake = assert_no_stake_increase_after_loss(previous_stake if previous_stake > 0 else FIXED_STAKE, FIXED_STAKE, was_loss)
        if abs(next_stake - FIXED_STAKE) > 1e-9:
            raise RuntimeError("martingale recusado no paper automático")
        account["balance"] = float(account["balance"]) + pnl
        account["peak"] = max(float(account["peak"]), float(account["balance"]))
        account["stake"] = FIXED_STAKE
        if result == "WIN":
            account["wins"] = int(account["wins"]) + 1
        elif result == "LOSS":
            account["losses"] = int(account["losses"]) + 1
        else:
            account["ties"] = int(account["ties"]) + 1
        if float(account["balance"]) + 1e-9 < FIXED_STAKE:
            account["status"] = "PAUSA_CAPITAL"
        elif account["status"] == "PAUSA_CAPITAL" and float(account["balance"]) + 1e-9 >= FIXED_STAKE:
            account["status"] = "ATIVA"
        self.store.save_auto_account(account)
        self.store.settle_auto_trade(int(trade["id"]), result, pnl, float(account["balance"]), now_ms, float(exit_close))
        self.store.audit(
            "auto_settle",
            {
                "trade_id": trade["id"],
                "symbol": trade["symbol"],
                "result": result,
                "pnl": pnl,
                "stake": FIXED_STAKE,
                "label": trade["label"],
                "payout_label": ASSUMED_PAYOUT_LABEL,
                "payout_autenticado": PAYOUT_LABEL,
                "paper_only": True,
            },
        )
        return {
            "trade_id": trade["id"],
            "result": result,
            "pnl": pnl,
            "balance": account["balance"],
            "label": trade["label"],
            "payout_label": ASSUMED_PAYOUT_LABEL,
        }
