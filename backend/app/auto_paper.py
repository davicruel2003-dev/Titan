"""PAPER automático. Stake fixa, sem ordem real, sem payout autenticado."""

from __future__ import annotations

import math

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
PORTFOLIO_MODE_SNIPER = "SNIPER"
PORTFOLIO_MODE_3 = "3_ATIVOS"
PORTFOLIO_MODE_10 = "10_ATIVOS"
PORTFOLIO_MODES = (PORTFOLIO_MODE_SNIPER, PORTFOLIO_MODE_3, PORTFOLIO_MODE_10)
SNIPER_EXPIRIES = ("5m", "15m", "30m")
DEFAULT_PORTFOLIO_MODE = PORTFOLIO_MODE_10
STRICT_CAP_MULTIPLIER = 5


def bankroll_asset_cap(balance: float, min_stake: float = FIXED_STAKE) -> int:
    """Calcula o máximo de ativos simultâneos permitido pela banca sob strict_cap (5x stake por ativo), teto 10."""
    bal = max(0.0, float(balance))
    stake = max(FIXED_STAKE, float(min_stake))
    affordable = int(bal // stake)
    if affordable <= 0:
        return 0
    strict_slots = max(1, min(10, int(bal // (stake * STRICT_CAP_MULTIPLIER))))
    return min(10, affordable, strict_slots)


def max_assets_for_mode(portfolio_mode: str, balance: float, min_stake: float = FIXED_STAKE) -> int:
    mode = str(portfolio_mode or DEFAULT_PORTFOLIO_MODE).strip().upper()
    cap = bankroll_asset_cap(balance, min_stake=min_stake)
    if mode == PORTFOLIO_MODE_SNIPER:
        return min(1, cap)
    if mode == PORTFOLIO_MODE_3:
        return min(3, cap)
    return cap


def portfolio_mode_label(portfolio_mode: str) -> str:
    mode = str(portfolio_mode or DEFAULT_PORTFOLIO_MODE).strip().upper()
    if mode == PORTFOLIO_MODE_SNIPER:
        return "SNIPER (1 tiro cirúrgico · 5m/15m/30m)"
    if mode == PORTFOLIO_MODE_3:
        return "3 ativos (fixo)"
    return "10 ativos (conforme banca)"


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
        self._market_closed_provider = None
        self._latest_meta: dict = {}
        self._latest_cert: dict = {}
        self._sniper_selected_expiry: str | None = None
        self._sniper_focus_symbol: str | None = None

    def set_market_closed_provider(self, provider) -> None:
        self._market_closed_provider = provider

    def is_market_closed(self, symbol: str, market_closed: bool = False) -> bool:
        if market_closed:
            return True
        if self._market_closed_provider is not None:
            try:
                return bool(self._market_closed_provider(symbol))
            except Exception:
                return False
        return False

    def update_filter_snapshots(
        self,
        meta_snapshot: dict | None = None,
        cert_snapshot: dict | None = None,
        sniper_selected_expiry: str | None = None,
        sniper_focus_symbol: str | None = None,
    ) -> None:
        if meta_snapshot is not None:
            self._latest_meta = dict(meta_snapshot)
        if cert_snapshot is not None:
            self._latest_cert = dict(cert_snapshot)
        if sniper_selected_expiry is not None or sniper_focus_symbol is not None:
            self._sniper_selected_expiry = sniper_selected_expiry
            self._sniper_focus_symbol = sniper_focus_symbol

    def portfolio_mode(self) -> str:
        return self.store.auto_portfolio_mode()

    def set_portfolio_mode(self, mode: str) -> dict:
        normalized = str(mode or "").strip().upper()
        if normalized not in PORTFOLIO_MODES:
            raise ValueError("portfolio_mode inválido; use 'SNIPER', '3_ATIVOS' ou '10_ATIVOS'")
        self.store.set_auto_portfolio_mode(normalized)
        account = self.store.auto_account()
        self.store.audit(
            "auto_portfolio_mode",
            {
                "portfolio_mode": normalized,
                "max_assets_allowed": max_assets_for_mode(normalized, float(account["balance"]), FIXED_STAKE),
                "paper_only": True,
                "real_orders": REAL_ORDERS,
            },
        )
        return self.state()

    def max_assets_allowed(self, balance: float | None = None) -> int:
        bal = float(self.store.auto_account()["balance"]) if balance is None else float(balance)
        return max_assets_for_mode(self.portfolio_mode(), bal, FIXED_STAKE)

    def set_enabled(self, enabled: bool) -> dict:
        flag = bool(enabled)
        self.store.set_auto_enabled(flag)
        canceled = []
        if not flag:
            canceled = self.store.cancel_open_auto_trades()
            if canceled:
                self.store.audit(
                    "auto_cancel_on_off",
                    {
                        "canceled_count": len(canceled),
                        "canceled_ids": [int(t["id"]) for t in canceled],
                        "symbols": [t["symbol"] for t in canceled],
                        "paper_only": True,
                    },
                )
        self.store.audit(
            "auto_mode",
            {
                "enabled": flag,
                "status": "ON" if flag else "OFF",
                "portfolio_mode": self.portfolio_mode(),
                "canceled_open_trades": len(canceled),
                "paper_only": True,
                "live_execution": LIVE_EXECUTION,
                "real_orders": REAL_ORDERS,
            },
        )
        return self.state()

    def state(self) -> dict:
        enabled = self.store.auto_enabled()
        account = self.store.auto_account()
        mode = self.portfolio_mode()
        balance = float(account["balance"])
        b_cap = bankroll_asset_cap(balance, FIXED_STAKE)
        m_allowed = max_assets_for_mode(mode, balance, FIXED_STAKE)
        open_trades = self.store.open_auto_trades()
        return {
            "enabled": enabled,
            "status": "ON" if enabled else "OFF",
            "portfolio_mode": mode,
            "portfolio_mode_label": portfolio_mode_label(mode),
            "max_assets_allowed": m_allowed,
            "bankroll_asset_cap": b_cap,
            "active_assets_count": len(open_trades),
            "strict_cap_multiplier": STRICT_CAP_MULTIPLIER,
            "min_stake": FIXED_STAKE,
            "unlocked_paper_mode": True,
            "account": account,
            "open_trades": open_trades,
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
            "statistical_seal": "INCONCLUSIVO — NÃO CERTIFICADO",
            "meta_labeling": self._latest_meta,
            "certification_lock": self._latest_cert,
            "sniper_selected_expiry": self._sniper_selected_expiry,
            "sniper_focus_symbol": self._sniper_focus_symbol,
            "sniper_expiries": list(SNIPER_EXPIRIES),
            "note": f"PAPER automático ({portfolio_mode_label(mode)}, teto atual {m_allowed} ativo(s)). Stake fixa de US$ 1. O payout de 80% é suposto e não autenticado. A meta de US$ 1.000 continua bloqueada.",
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
        market_closed: bool = False,
        meta_gate: dict | None = None,
        cert_lock: dict | None = None,
        sniper_gate: dict | None = None,
    ) -> dict:
        if not self.store.auto_enabled():
            return {"settled": [], "opened": {"opened": False, "reason": "modo automático desligado"}}
        settled = self._settle_due(symbol, now_ms, interval)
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
            market_closed=market_closed,
            meta_gate=meta_gate,
            cert_lock=cert_lock,
            sniper_gate=sniper_gate,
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
        market_closed: bool = False,
        meta_gate: dict | None = None,
        cert_lock: dict | None = None,
        sniper_gate: dict | None = None,
        require_exact_entry: bool = False,
    ) -> dict:
        if not self.store.auto_enabled():
            return {"opened": False, "reason": "modo automático desligado"}
        if symbol not in ASSETS:
            return {"opened": False, "reason": "ativo fora da lista"}
        if self.is_market_closed(symbol, market_closed):
            self.store.audit(
                "auto_skip",
                {
                    "symbol": symbol,
                    "reason": "mercado fechado (trava hard TITAN)",
                    "market_closed": True,
                },
            )
            return {"opened": False, "reason": "mercado fechado (trava hard TITAN)", "market_closed": True}
        if meta_gate is not None and meta_gate.get("meta_decision") != "ENTER":
            veto_msg = str(meta_gate.get("reason") or "META_VETO: reprovado no meta-labeling")
            self.store.audit(
                "auto_skip",
                {
                    "symbol": symbol,
                    "reason": veto_msg,
                    "veto_stage": "VETOED_META",
                    "meta_label_score": meta_gate.get("meta_label_score"),
                    "regime_state": meta_gate.get("regime_state"),
                },
            )
            return {"opened": False, "reason": veto_msg, "veto_stage": "VETOED_META", "meta_gate": meta_gate}
        if cert_lock is not None and not bool(cert_lock.get("certified_positive")):
            veto_msg = str(
                cert_lock.get("veto_reason")
                or f"CERT_LOCK: expectativa não positiva em {symbol} {interval}"
            )
            self.store.audit(
                "auto_skip",
                {
                    "symbol": symbol,
                    "reason": veto_msg,
                    "veto_stage": "VETOED_CERT",
                    "backtest_expectancy": cert_lock.get("backtest_expectancy"),
                    "backtest_samples": cert_lock.get("backtest_samples"),
                },
            )
            return {"opened": False, "reason": veto_msg, "veto_stage": "VETOED_CERT", "cert_lock": cert_lock}
        bq_direction, _bq_label, _bq_cert, _bq_origin = choose_direction(certified_signal, certified, suggestion)
        if bq_direction in DIRECTIONAL:
            from .bucket_quarantine import bucket_quarantine_gate

            bq = bucket_quarantine_gate(self.store, symbol, interval, bq_direction, int(now_ms))
            if bq.get("quarantined"):
                veto_msg = str(bq.get("reason") or "BUCKET_QUARANTINE: bucket em quarentena móvel")
                self.store.audit(
                    "auto_skip",
                    {
                        "symbol": symbol,
                        "reason": veto_msg,
                        "veto_stage": "VETOED_BUCKET",
                        "bucket": bq.get("bucket"),
                    },
                )
                return {
                    "opened": False,
                    "reason": veto_msg,
                    "veto_stage": "VETOED_BUCKET",
                    "bucket_quarantine": bq,
                }
        if self.portfolio_mode() == PORTFOLIO_MODE_SNIPER:
            if interval not in SNIPER_EXPIRIES:
                veto_msg = f"SNIPER_WAIT: prazo '{interval}' bloqueado no Modo SNIPER (use apenas 5m, 15m ou 30m)"
                self.store.audit(
                    "auto_skip",
                    {
                        "symbol": symbol,
                        "reason": veto_msg,
                        "veto_stage": "VETOED_SNIPER",
                        "interval": interval,
                    },
                )
                return {"opened": False, "reason": veto_msg, "veto_stage": "VETOED_SNIPER"}
            if sniper_gate is not None and sniper_gate.get("sniper_decision") != "ENTER":
                veto_msg = str(sniper_gate.get("reason") or "SNIPER_WAIT: setup fora do padrão cirúrgico")
                self.store.audit(
                    "auto_skip",
                    {
                        "symbol": symbol,
                        "reason": veto_msg,
                        "veto_stage": "VETOED_SNIPER",
                        "selected_expiry": sniper_gate.get("selected_expiry"),
                    },
                )
                return {"opened": False, "reason": veto_msg, "veto_stage": "VETOED_SNIPER", "sniper_gate": sniper_gate}
        if not fresh or not complete or source not in CANDLE_SOURCES or entry_close is None:
            self.store.audit("auto_skip", {"symbol": symbol, "reason": "dados atrasados ou indisponíveis", "source": source})
            return {"opened": False, "reason": "dados atrasados ou indisponíveis"}
        if require_exact_entry:
            entry_close_at_ms = int(now_ms)
            entry_candle = (
                self.store.candle_close_at(symbol, entry_close_at_ms)
                if entry_close_at_ms > 0 and entry_close_at_ms % 60_000 == 0
                else None
            )
            if entry_candle is None or not math.isclose(
                float(entry_candle["close"]), float(entry_close), rel_tol=1e-10, abs_tol=1e-12
            ):
                self.store.audit("auto_skip", {
                    "symbol": symbol,
                    "reason": "candle M1 fechado de entrada ausente ou preço divergente",
                    "entry_close_at_ms": entry_close_at_ms,
                    "paper_only": True,
                })
                return {"opened": False, "reason": "candle M1 fechado de entrada ausente ou preço divergente"}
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
        open_trades = self.store.open_auto_trades()
        if any(trade["symbol"] == symbol for trade in open_trades):
            return {"opened": False, "reason": "já existe paper aberto neste ativo"}
        cap = max_assets_for_mode(self.portfolio_mode(), float(account["balance"]), FIXED_STAKE)
        if len(open_trades) >= cap:
            self.store.audit(
                "auto_skip",
                {
                    "symbol": symbol,
                    "reason": "limite da carteira atingido",
                    "portfolio_mode": self.portfolio_mode(),
                    "max_assets_allowed": cap,
                    "active_assets_count": len(open_trades),
                },
            )
            return {"opened": False, "reason": f"limite da carteira ({cap} ativos) atingido"}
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
                "feed_fresh": bool(fresh),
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

    def _settle_due(self, symbol: str, now_ms: int, interval: str) -> list[dict]:
        """Liquida somente com candles M1 íntegros nos timestamps exatos de entrada e vencimento."""
        if not self.store.auto_enabled():
            return []
        done = []
        for trade in self.store.open_auto_trades():
            if trade["symbol"] != symbol:
                continue
            trade_interval = str(trade.get("interval") or interval)
            trade_bar = INTERVAL_MS.get(trade_interval)
            horizon = int(trade.get("horizon") or 0)
            entry_at_ms = int(trade.get("opened_at_ms") or 0)
            if trade_bar is None or horizon <= 0 or entry_at_ms <= 0:
                self.store.audit("auto_settlement_pending_invalid_schedule", {
                    "trade_id": int(trade["id"]), "symbol": symbol,
                    "interval": trade_interval, "horizon": horizon,
                })
                continue
            if entry_at_ms % 60_000 != 0:
                self.store.audit("auto_settlement_pending_unanchored_entry", {
                    "trade_id": int(trade["id"]), "symbol": symbol,
                    "opened_at_ms": entry_at_ms,
                })
                continue
            due_at_ms = entry_at_ms + horizon * trade_bar
            if int(now_ms) < due_at_ms:
                continue
            entry_candle = self.store.candle_close_at(symbol, entry_at_ms)
            if entry_candle is None or not math.isclose(
                float(entry_candle["close"]), float(trade["entry_close"]), rel_tol=1e-10, abs_tol=1e-12
            ):
                self.store.audit("auto_settlement_pending_entry_candle_missing", {
                    "trade_id": int(trade["id"]), "symbol": symbol,
                    "entry_close_at_ms": entry_at_ms,
                })
                continue
            exit_candle = self.store.candle_close_at(symbol, due_at_ms)
            if exit_candle is None:
                self.store.audit("auto_settlement_pending_expiry_candle_missing", {
                    "trade_id": int(trade["id"]), "symbol": symbol,
                    "due_at_ms": due_at_ms,
                })
                continue
            exit_close = float(exit_candle["close"])
            if not math.isfinite(exit_close) or exit_close <= 0.0:
                self.store.audit("auto_settlement_pending_invalid_expiry_price", {
                    "trade_id": int(trade["id"]), "symbol": symbol,
                    "due_at_ms": due_at_ms,
                })
                continue
            done.append(self._settle_one(trade, exit_close, due_at_ms))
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
