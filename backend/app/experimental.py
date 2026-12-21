"""Ledger paper experimental. Não altera o saldo do paper certificado."""

from __future__ import annotations

from .probability import EXPERIMENTAL_START, STAKE_FRACTION_OF_START
from .safety import MartingaleBlocked

FIXED_STAKE = EXPERIMENTAL_START * STAKE_FRACTION_OF_START


class ExperimentalLedger:
    def __init__(self, store):
        self.store = store
        self.store.ensure_experimental()

    def state(self) -> dict:
        account = self.store.experimental_account()
        return {
            "name": "Paper experimental (não certificado)",
            "account": account,
            "trades": self.store.experimental_trades(),
            "open_trades": self.store.open_experimental(),
            "stake": FIXED_STAKE,
            "start": EXPERIMENTAL_START,
            "payout_label": "HIPOTÉTICO — NÃO AUTENTICADO",
            "note": "Sugestões não certificadas. Não move o paper do sinal certificado e não usa Kelly nem martingale.",
        }

    def try_open(self, *, symbol: str, direction: str, now_ms: int, horizon: int, entry_close: float, interval: str, payout_profit_fraction: float | None, manual: bool = False) -> dict:
        if direction not in ("COMPRA", "VENDA"):
            return {"opened": False, "reason": "AGUARDAR não abre o ledger experimental"}
        if not manual and (payout_profit_fraction is None or payout_profit_fraction <= 0):
            return {"opened": False, "reason": "sem payout hipotético — ledger experimental não liquida dinheiro"}
        account = self.store.experimental_account()
        if account["stake"] > FIXED_STAKE + 1e-9:
            raise MartingaleBlocked("stake experimental acima do valor fixo")
        if abs(float(account["stake"]) - FIXED_STAKE) > 1e-6:
            account["stake"] = FIXED_STAKE
        if float(account["balance"]) < FIXED_STAKE:
            account["status"] = "PAUSA_CAPITAL"
            self.store.save_experimental_account(account)
            return {"opened": False, "reason": "saldo experimental abaixo da stake fixa"}
        if any(trade["symbol"] == symbol for trade in self.store.open_experimental()):
            return {"opened": False, "reason": "já existe sugestão aberta neste ativo"}
        paper_before = self.store.account()["balance"]
        trade_id = self.store.add_experimental_trade(
            {
                "symbol": symbol,
                "direction": direction,
                "stake": FIXED_STAKE,
                "payout_source": "MANUAL" if manual else "HIPOTETICO",
                "payout_rate": payout_profit_fraction,
                "opened_at_ms": now_ms,
                "horizon": horizon,
                "entry_close": entry_close,
                "interval": interval,
            }
        )
        if abs(self.store.account()["balance"] - paper_before) > 1e-9:
            raise RuntimeError("ledger experimental alterou o paper certificado")
        self.store.audit("experimental_open", {"trade_id": trade_id, "symbol": symbol, "direction": direction, "stake": FIXED_STAKE})
        return {"opened": True, "trade_id": trade_id, "stake": FIXED_STAKE}

    def settle_due_candle(self, candle) -> list[dict]:
        """Liquida somente com candle M1 exato do vencimento e entrada confirmada."""
        from .protocol import INTERVAL_MS

        if (
            getattr(candle, "interval", None) != "1m"
            or not getattr(candle, "complete", False)
            or not getattr(candle, "integrity_ok", False)
        ):
            return []
        candle_close_at_ms = int(candle.open_time_ms) + INTERVAL_MS["1m"]
        settled = []
        for trade in self.store.open_experimental():
            if trade["symbol"] != candle.symbol:
                continue
            interval_ms = INTERVAL_MS.get(str(trade.get("interval") or ""))
            horizon = int(trade.get("horizon") or 0)
            if interval_ms is None or horizon <= 0:
                continue
            recorded_opened_at_ms = int(trade["opened_at_ms"])
            entry_close_at_ms = (recorded_opened_at_ms // INTERVAL_MS["1m"]) * INTERVAL_MS["1m"]
            if recorded_opened_at_ms - entry_close_at_ms >= INTERVAL_MS["1m"]:
                continue
            entry_candle = self.store.candle_close_at(candle.symbol, entry_close_at_ms)
            if entry_candle is None or abs(float(entry_candle["close"]) - float(trade["entry_close"])) > max(
                1e-12, abs(float(trade["entry_close"])) * 1e-10
            ):
                continue
            due_at_ms = entry_close_at_ms + horizon * interval_ms
            if candle_close_at_ms != due_at_ms:
                continue
            settled.append(self.settle(trade, float(candle.close), due_at_ms))
        return settled

    def settle(self, trade: dict, exit_close: float, now_ms: int) -> dict:
        account = self.store.experimental_account()
        if float(account["stake"]) > FIXED_STAKE + 1e-9:
            raise MartingaleBlocked("stake experimental subiu")
        entry = float(trade["entry_close"])
        paper_before = self.store.account()["balance"]
        rate = trade.get("payout_rate")
        if exit_close == entry:
            result, pnl = "EMPATE", 0.0
        else:
            won = (trade["direction"] == "COMPRA" and exit_close > entry) or (trade["direction"] == "VENDA" and exit_close < entry)
            if rate is None:
                result = "WIN" if won else "LOSS"
                pnl = 0.0
            elif won:
                result = "WIN"
                pnl = FIXED_STAKE * float(rate)
            else:
                result = "LOSS"
                pnl = -FIXED_STAKE
        account["balance"] = float(account["balance"]) + pnl
        account["stake"] = FIXED_STAKE
        if result == "WIN":
            account["wins"] = int(account["wins"]) + 1
        elif result == "LOSS":
            account["losses"] = int(account["losses"]) + 1
        else:
            account["ties"] = int(account["ties"]) + 1
        if account["balance"] < FIXED_STAKE:
            account["status"] = "PAUSA_CAPITAL"
        self.store.save_experimental_account(account)
        self.store.settle_experimental(int(trade["id"]), result, pnl, float(account["balance"]), now_ms)
        if abs(self.store.account()["balance"] - paper_before) > 1e-9:
            raise RuntimeError("liquidação experimental alterou o paper certificado")
        return {"result": result, "pnl": pnl, "balance": account["balance"]}
