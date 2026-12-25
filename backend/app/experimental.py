"""Ledger paper experimental. Não altera o saldo do paper certificado."""

from __future__ import annotations

from .probability import EXPERIMENTAL_START, STAKE_FRACTION_OF_START
from .safety import MartingaleBlocked

FIXED_STAKE = EXPERIMENTAL_START * STAKE_FRACTION_OF_START



def is_exact_due_candle(trade: dict, candle) -> bool:
    """Aceita somente candle M1 íntegro cujo fechamento coincide com o vencimento."""
    interval_ms = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000}
    bar_ms = interval_ms.get(str(trade.get("interval")))
    if bar_ms is None or getattr(candle, "interval", None) != "1m":
        return False
    if str(trade.get("symbol") or "") != str(getattr(candle, "symbol", "")):
        return False
    if str(getattr(candle, "source", "")).strip().upper() != "LIVE_WS":
        return False
    if not getattr(candle, "complete", False) or not getattr(candle, "integrity_ok", False):
        return False
    try:
        opened = int(trade["opened_at_ms"])
        horizon = int(trade["horizon"])
        candle_open = int(candle.open_time_ms)
        received_at = int(candle.received_at_ms)
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        return False
    if horizon <= 0 or opened < 0 or candle_open < 0:
        return False
    close_at_ms = candle_open + 60_000
    received_lag_ms = received_at - close_at_ms
    # Mesma janela de frescor exigida pelo ledger PAPER: tolera pequeno
    # adiantamento do relógio, mas rejeita feed excessivamente atrasado.
    if not -5_000 <= received_lag_ms <= 120_000:
        return False
    due_at_ms = opened + horizon * bar_ms
    return close_at_ms == due_at_ms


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
        expected_account = dict(account)
        if account["stake"] > FIXED_STAKE + 1e-9:
            raise MartingaleBlocked("stake experimental acima do valor fixo")
        if abs(float(account["stake"]) - FIXED_STAKE) > 1e-6:
            account["stake"] = FIXED_STAKE
        if float(account["balance"]) < FIXED_STAKE:
            account["status"] = "PAUSA_CAPITAL"
            self.store.set_experimental_account_atomic(
                account,
                "experimental_capital_pause",
                {"reason": "saldo experimental abaixo da stake fixa", "balance": account["balance"], "required_stake": FIXED_STAKE},
                expected_account=expected_account,
            )
            return {"opened": False, "reason": "saldo experimental abaixo da stake fixa"}
        if any(trade["symbol"] == symbol for trade in self.store.open_experimental()):
            return {"opened": False, "reason": "já existe sugestão aberta neste ativo"}
        paper_before = self.store.account()["balance"]
        trade_id = self.store.open_experimental_trade_atomic(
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
            },
            account,
            {"trade_id": None, "symbol": symbol, "direction": direction, "stake": FIXED_STAKE},
            expected_account=expected_account,
        )
        if abs(self.store.account()["balance"] - paper_before) > 1e-9:
            raise RuntimeError("ledger experimental alterou o paper certificado")
        return {"opened": True, "trade_id": trade_id, "stake": FIXED_STAKE}

    def settle(self, trade: dict, exit_close: float, now_ms: int) -> dict:
        account = self.store.experimental_account()
        expected_account = dict(account)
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
        self.store.settle_experimental_trade_atomic(
            int(trade["id"]), result, pnl, float(account["balance"]), now_ms, account,
            {"trade_id": int(trade["id"]), "result": result, "pnl": pnl},
            expected_account=expected_account,
        )
        if abs(self.store.account()["balance"] - paper_before) > 1e-9:
            raise RuntimeError("liquidação experimental alterou o paper certificado")
        return {"result": result, "pnl": pnl, "balance": account["balance"]}
