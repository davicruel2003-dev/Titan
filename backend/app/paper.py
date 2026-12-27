"""Simulador PAPER. Nenhuma ordem real."""

from __future__ import annotations

from .planner import build_plan, correlated_block, hypothetical_ev, stake_for
from .protocol import PROTOCOL
from .safety import LIVE_EXECUTION, MISSION_1000_UNLOCKED, MissionLocked, PAYOUT_LABEL


def mission_1000_status() -> dict:
    if MISSION_1000_UNLOCKED:
        raise MissionLocked("o código não pode ligar a etapa de US$ 1.000 sozinho")
    return {
        "goal": float(PROTOCOL["goal_stage4"]),
        "unlocked": False,
        "live_execution": LIVE_EXECUTION,
        "reason": "Objetivo financeiro, não resultado garantido. Bloqueado até comprovação e autorização humana.",
    }


class PaperEngine:
    def __init__(self, store):
        self.store = store
        self.store.ensure_account()

    def state(self, approved: list[str], suspended: list[dict], correlations: dict, hit_rate: float | None) -> dict:
        account = self.store.account()
        plan = build_plan(
            balance=account["balance"],
            previous_stake=account["stake"],
            last_was_loss=bool(account["last_was_loss"]),
            approved=approved,
            suspended=suspended,
            correlations=correlations,
            day_pnl=account["day_pnl"],
            peak=account["peak"],
            hypothetical_payout=account["hypothetical_payout"],
            observed_hit_rate=hit_rate,
        )
        return {
            "account": account,
            "plan": plan,
            "trades": self.store.trades(80),
            "open_trades": self.store.open_trades(),
            "payout_autenticado": PAYOUT_LABEL,
            "mission_1000": mission_1000_status(),
            "start_balance": float(PROTOCOL["start_balance"]),
            "goal_120": float(PROTOCOL["goal_stage1"]),
        }

    def set_hypothetical_payout(self, percent: float | None) -> dict:
        account = self.store.account()
        expected_account = dict(account)
        if percent is None:
            account["hypothetical_payout"] = None
        else:
            if percent <= 0 or percent > 200:
                raise ValueError("payout hipotético deve estar entre 0 e 200 por cento de lucro")
            account["hypothetical_payout"] = float(percent) / 100.0
        self.store.set_paper_account_atomic(
            account,
            "hypothetical_payout",
            {"payout_profit_fraction": account["hypothetical_payout"], "label": "HIPOTÉTICO — NÃO AUTENTICADO"},
            expected_account=expected_account,
        )
        return hypothetical_ev(None, account["hypothetical_payout"], account["stake"])

    def try_open(
        self,
        *,
        decision_id: int | None,
        symbol: str,
        direction: str,
        approved: bool,
        now_ms: int,
        horizon: int,
        entry_close: float,
        open_symbols: list[str],
        correlations: dict,
        day_key: str,
    ) -> dict:
        if direction not in ("COMPRA", "VENDA"):
            return {"opened": False, "reason": "AGUARDAR não abre operação"}
        if not approved:
            return {"opened": False, "reason": "ativo sem vantagem comprovada — suspenso da operação"}
        account = self.store.account()
        expected_account = dict(account)
        if account["status"] != "ATIVA":
            return {"opened": False, "reason": f"conta em {account['status']} — sem novas entradas"}
        if account["day_key"] != day_key:
            account["day_key"] = day_key
            account["day_pnl"] = 0.0
        stake, note = stake_for(account["balance"], account["stake"], bool(account["last_was_loss"]))
        plan = build_plan(
            account["balance"], account["stake"], bool(account["last_was_loss"]),
            [symbol] if approved else [], [], correlations, account["day_pnl"], account["peak"],
            account["hypothetical_payout"], None,
        )
        if plan["halted"]:
            return {"opened": False, "reason": "; ".join(plan["halted"])}
        if stake <= 0:
            return {"opened": False, "reason": note}
        if account["exposure"] + stake > plan["exposure_cap"] + 1e-9:
            return {"opened": False, "reason": "exposição total no limite"}
        if len(self.store.open_trades()) >= plan["max_positions"]:
            return {"opened": False, "reason": "limite de posições do capital disponível"}
        block = correlated_block(symbol, open_symbols, correlations, float(PROTOCOL["correlation_block"]))
        if block:
            return {"opened": False, "reason": block}
        payout = account["hypothetical_payout"]
        source = "HIPOTETICO" if payout is not None else "BLOQUEADO_SEM_PAYOUT"
        account["exposure"] = float(account["exposure"]) + stake
        account["stake"] = stake
        account["reserved"] = account["balance"] * float(PROTOCOL["reserve_fraction"])
        trade_id = self.store.open_paper_trade_atomic(
            {
                "decision_id": decision_id,
                "symbol": symbol,
                "direction": direction,
                "stake": stake,
                "payout_source": source,
                "payout_rate": payout,
                "result": None,
                "pnl": None,
                "balance_after": None,
                "opened_at_ms": now_ms,
                "closed_at_ms": None,
                "horizon": horizon,
                "entry_close": entry_close,
            },
            account,
            {"trade_id": None, "symbol": symbol, "direction": direction, "stake": stake, "payout_source": source},
            expected_account=expected_account,
        )
        return {"opened": True, "trade_id": trade_id, "stake": stake, "payout_source": source}

    def settle(self, trade: dict, exit_close: float, now_ms: int, day_key: str) -> dict:
        account = self.store.account()
        expected_account = dict(account)
        if account["day_key"] != day_key:
            account["day_key"] = day_key
            account["day_pnl"] = 0.0
        entry = float(trade["entry_close"])
        if exit_close == entry:
            result = "EMPATE"
            pnl = 0.0
        else:
            up = exit_close > entry
            won = (trade["direction"] == "COMPRA" and up) or (trade["direction"] == "VENDA" and not up)
            if trade["payout_source"] != "HIPOTETICO" or trade["payout_rate"] is None:
                result = "WIN_DIRECAO" if won else "LOSS_DIRECAO"
                pnl = None
            elif won:
                result = "WIN"
                pnl = float(trade["stake"]) * float(trade["payout_rate"])
            else:
                result = "LOSS"
                pnl = -float(trade["stake"])
        if pnl is not None:
            account["balance"] = float(account["balance"]) + pnl
            account["day_pnl"] = float(account["day_pnl"]) + pnl
        account["peak"] = max(float(account["peak"]), float(account["balance"]))
        account["exposure"] = max(0.0, float(account["exposure"]) - float(trade["stake"]))
        account["reserved"] = float(account["balance"]) * float(PROTOCOL["reserve_fraction"])
        if result in ("WIN", "WIN_DIRECAO"):
            account["wins"] = int(account["wins"]) + 1
            account["consecutive_losses"] = 0
            account["last_was_loss"] = 0
        elif result == "EMPATE":
            account["ties"] = int(account["ties"]) + 1
            account["last_was_loss"] = 0
        else:
            account["losses"] = int(account["losses"]) + 1
            account["consecutive_losses"] = int(account["consecutive_losses"]) + 1
            account["last_was_loss"] = 1
            if account["consecutive_losses"] >= int(PROTOCOL["max_consecutive_losses_halt"]):
                account["status"] = "PAUSA_SEQUENCIA"
        if float(account["peak"]) > 0 and (float(account["peak"]) - float(account["balance"])) / float(account["peak"]) >= float(PROTOCOL["max_drawdown"]):
            account["status"] = "PAUSA_DRAWDOWN"
        if float(account["balance"]) >= float(PROTOCOL["goal_stage1"]) and account["status"] == "ATIVA":
            account["status"] = "META_120_ATINGIDA"
        self.store.settle_paper_trade_atomic(
            int(trade["id"]), result, pnl, float(account["balance"]), now_ms, account,
            {"trade_id": int(trade["id"]), "result": result, "pnl": pnl, "hypothetical": trade["payout_source"] == "HIPOTETICO"},
            expected_account=expected_account,
        )
        return {"result": result, "pnl": pnl, "balance": account["balance"], "note": "PnL monetário só existe com payout hipotético marcado."}
