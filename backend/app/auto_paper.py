"""PAPER automático. Stake fixa, sem ordem real, sem payout autenticado."""

from __future__ import annotations

import logging
import math
from numbers import Integral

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

    def _audit_skip(self, payload: dict) -> None:
        """Auditoria de veto é best-effort; a falha nunca pode liberar nem derrubar o bloqueio."""
        try:
            self.store.audit("auto_skip", payload)
        except Exception:
            logging.getLogger(__name__).exception(
                "Falha ao persistir auditoria auto_skip; veto mantido"
            )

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
        account = self.store.auto_account()
        self.store.set_auto_portfolio_mode(
            normalized,
            audit_payload={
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
        self.store.set_auto_enabled_and_cancel(
            flag,
            audit_payload={
                "enabled": flag,
                "status": "ON" if flag else "OFF",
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
        candle_open_time_ms: int | None = None,
        integrity_ok: bool = False,
    ) -> dict:
        if not self.store.auto_enabled():
            return {"settled": [], "opened": {"opened": False, "reason": "modo automático desligado"}}
        settled = self._settle_due(
            symbol,
            entry_close,
            now_ms,
            interval,
            candle_open_time_ms=candle_open_time_ms,
            candle_source=source,
            complete=complete,
            integrity_ok=integrity_ok,
        )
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
            integrity_ok=integrity_ok,
            entry_time_ms=(
                int(candle_open_time_ms) + INTERVAL_MS["1m"]
                if isinstance(candle_open_time_ms, Integral) and not isinstance(candle_open_time_ms, bool)
                else None
            ),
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
        integrity_ok: bool = False,
        entry_time_ms: int | None = None,
    ) -> dict:
        if not self.store.auto_enabled():
            return {"opened": False, "reason": "modo automático desligado"}
        if symbol not in ASSETS:
            return {"opened": False, "reason": "ativo fora da lista"}
        if self.is_market_closed(symbol, market_closed):
            self._audit_skip(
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
            self._audit_skip(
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
            self._audit_skip(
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
                self._audit_skip(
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
                self._audit_skip(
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
                self._audit_skip(
                    "auto_skip",
                    {
                        "symbol": symbol,
                        "reason": veto_msg,
                        "veto_stage": "VETOED_SNIPER",
                        "selected_expiry": sniper_gate.get("selected_expiry"),
                    },
                )
                return {"opened": False, "reason": veto_msg, "veto_stage": "VETOED_SNIPER", "sniper_gate": sniper_gate}
        try:
            valid_entry_price = entry_close is not None and math.isfinite(float(entry_close)) and float(entry_close) > 0
        except (TypeError, ValueError, OverflowError):
            valid_entry_price = False
        entry_timestamp = now_ms if entry_time_ms is None else entry_time_ms
        entry_timestamp_valid = (
            entry_time_ms is None
            or (
                not isinstance(entry_timestamp, bool)
                and isinstance(entry_timestamp, Integral)
                and entry_timestamp >= 0
                and entry_timestamp % INTERVAL_MS["1m"] == 0
            )
        )
        if (
            not fresh
            or not complete
            or not integrity_ok
            or source != "LIVE_WS"
            or not valid_entry_price
            or not entry_timestamp_valid
        ):
            self._audit_skip("auto_skip", {"symbol": symbol, "reason": "dados atrasados ou indisponíveis", "source": source})
            return {"opened": False, "reason": "dados atrasados ou indisponíveis"}
        if not certified and not has_live_probability:
            self._audit_skip("auto_skip", {"symbol": symbol, "reason": "sem probabilidade ao vivo"})
            return {"opened": False, "reason": "sem probabilidade ao vivo"}
        direction, label, is_certified, origin = choose_direction(certified_signal, certified, suggestion)
        if direction not in DIRECTIONAL:
            self._audit_skip(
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
            self._audit_skip(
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
                "opened_at_ms": entry_timestamp,
                "horizon": int(horizon) if int(horizon) > 0 else 1,
                "entry_close": float(entry_close),
                "interval": interval,
                "signal_source": origin,
            },
            max_assets_allowed=cap,
            audit_payload={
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
        if trade_id is None:
            return {"opened": False, "reason": "entrada recusada por revalidação atômica (modo, saldo, ativo ou limite)"}
        if abs(float(self.store.account()["balance"]) - paper_before) > 1e-9:
            raise RuntimeError("paper automático alterou o saldo do paper certificado")
        if abs(float(self.store.experimental_account()["balance"]) - experimental_before) > 1e-9:
            raise RuntimeError("paper automático alterou o ledger experimental")
        return {"opened": True, "trade_id": trade_id, "label": label, "stake": FIXED_STAKE, "direction": direction}

    def _settle_due(
        self,
        symbol: str,
        exit_close: float | None,
        now_ms: int,
        interval: str,
        *,
        candle_open_time_ms: int | None = None,
        candle_source: str = "LIVE_WS",
        complete: bool = True,
        integrity_ok: bool = False,
    ) -> list[dict]:
        """Liquida apenas com o candle M1 íntegro que fecha exatamente no vencimento."""
        if (
            not self.store.auto_enabled()
            or exit_close is None
            or candle_open_time_ms is None
            or candle_source != "LIVE_WS"
            or not complete
            or not integrity_ok
        ):
            return []
        if (
            isinstance(candle_open_time_ms, bool)
            or not isinstance(candle_open_time_ms, Integral)
            or isinstance(now_ms, bool)
            or not isinstance(now_ms, Integral)
            or interval != "1m"
        ):
            return []
        try:
            exit_price = float(exit_close)
            candle_open = int(candle_open_time_ms)
            observed_at = int(now_ms)
        except (TypeError, ValueError, OverflowError):
            return []
        if (
            candle_open < 0
            or candle_open % INTERVAL_MS["1m"] != 0
            or observed_at < 0
            or not math.isfinite(exit_price)
            or exit_price <= 0
        ):
            return []
        candle_close_at_ms = candle_open + INTERVAL_MS["1m"]
        feed_lag_ms = observed_at - candle_close_at_ms
        if feed_lag_ms < -5_000 or feed_lag_ms > 120_000:
            return []
        done = []
        for trade in self.store.open_auto_trades():
            if trade["symbol"] != symbol:
                continue
            trade_interval = str(trade.get("interval") or "1m")
            trade_bar = INTERVAL_MS.get(trade_interval)
            if trade_bar is None:
                continue
            opened_raw = trade.get("opened_at_ms")
            horizon_raw = trade.get("horizon")
            # Registros legados/malformados não podem ser arredondados para
            # um candle anterior: a abertura precisa estar no limite exato
            # do timeframe e o horizonte precisa ser um inteiro positivo.
            if (
                isinstance(opened_raw, bool)
                or not isinstance(opened_raw, Integral)
                or isinstance(horizon_raw, bool)
                or not isinstance(horizon_raw, Integral)
                or opened_raw < 0
                or opened_raw % INTERVAL_MS["1m"] != 0
                or horizon_raw <= 0
            ):
                continue
            # A entrada é o fechamento M1 efetivamente usado pelo scanner.
            # Ela não precisa coincidir com o início do bloco M5/M15:
            # o vencimento é contado a partir desse fechamento real.
            due_at_ms = opened_raw + horizon_raw * trade_bar
            if due_at_ms % INTERVAL_MS["1m"] != 0 or candle_close_at_ms != due_at_ms:
                continue
            settled = self._settle_one(trade, exit_price, candle_close_at_ms)
            if settled is not None:
                done.append(settled)
        return done

    def _settle_one(self, trade: dict, exit_close: float, now_ms: int) -> dict | None:
        if not math.isfinite(float(exit_close)) or float(exit_close) <= 0:
            return None
        account = self.store.auto_account()
        previous_stake = float(account["stake"])
        entry = float(trade["entry_close"])
        was_loss = (trade["direction"] == "COMPRA" and exit_close < entry) or (
            trade["direction"] == "VENDA" and exit_close > entry
        )
        next_stake = assert_no_stake_increase_after_loss(
            previous_stake if previous_stake > 0 else FIXED_STAKE,
            FIXED_STAKE,
            was_loss,
        )
        if abs(next_stake - FIXED_STAKE) > 1e-9:
            raise RuntimeError("martingale recusado no paper automático")
        result = self.store.settle_auto_trade_atomic(
            int(trade["id"]),
            exit_close=float(exit_close),
            closed_at_ms=int(now_ms),
            fixed_stake=FIXED_STAKE,
            payout_rate=ASSUMED_PAYOUT_RATE,
            audit_payload={
                "symbol": trade["symbol"],
                "stake": FIXED_STAKE,
                "label": trade["label"],
                "payout_label": ASSUMED_PAYOUT_LABEL,
                "payout_autenticado": PAYOUT_LABEL,
            },
        )
        if result is None:
            return None
        result["payout_label"] = ASSUMED_PAYOUT_LABEL
        return result
