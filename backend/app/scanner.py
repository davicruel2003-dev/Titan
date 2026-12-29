"""Varredura paper dos 10 ativos. Não altera o sinal público e não retreina nada."""

from __future__ import annotations

import math
from pathlib import Path
import time

from .auto_paper import (
    ASSUMED_PAYOUT_LABEL,
    ASSUMED_PAYOUT_RATE,
    FIXED_STAKE,
    PORTFOLIO_MODE_SNIPER,
    SNIPER_EXPIRIES,
    UNCERTIFIED_LABEL,
)
from .chart_tools import usefulness
from .candles import has_live_contiguous_tail, has_xglobal_observed_contiguous_tail
from .xglobal_rest_feed import rest_feed_fresh
from .decision_protocol import run_protocol
from .desk import wilson_lower
from .filter_monitor import record_filter_observation, settle_due_filter_observations
from .online_loss_learner import consult_online_loss_veto_readonly, extract_causal_fingerprint
from .shadow_learning import resolve_shadow_db_path
from .meta_labeling import (
    STATISTICAL_SEAL,
    evaluate_certification_lock,
    evaluate_meta_label,
    evaluate_sniper_gate,
    select_sniper_expiry,
)
from .probability import expected_value
from .safety import ASSETS, REAL_ORDERS

PAUSE_LOSSES = 3
SNIPER_PAUSE_LOSSES = 1
PAUSE_MS = 15 * 60 * 1000
STALE_MS = 5_000
EXPIRIES = ("1m", "5m", "15m", "30m")
FEED_REASON = "feed atrasado"
PAUSE_REASON = "pausa após 3 perdas seguidas"
SNIPER_PAUSE_REASON = "SNIPER: pausa imediata após 1 loss (15 min)"
TREND_REASON = "tendência indefinida"
PROB_REASON = "probabilidade abaixo do limite"
PRICE_REASON = "sem preço real"


def _finite_probability(value) -> float | None:
    """Aceita somente probabilidades numéricas finitas no intervalo fechado [0, 1]."""
    if value is None or isinstance(value, bool):
        return None
    try:
        probability = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
        return None
    return probability


def _finite_threshold(value) -> float | None:
    """Limiar inválido não pode ser convertido em autorização implícita."""
    if value is None or isinstance(value, bool):
        return None
    try:
        threshold = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(threshold) or not 0.5 < threshold <= 1.0:
        return None
    return threshold


def _pnl(trades: list[dict], symbol: str) -> float | None:
    rows = [trade for trade in trades if trade.get("symbol") == symbol and trade.get("result") and trade.get("pnl") is not None]
    if not rows:
        return None
    return sum(float(trade.get("pnl") or 0) for trade in rows)


def _ema_last(values: list[float], length: int) -> float | None:
    if len(values) < length:
        return None
    alpha = 2.0 / (length + 1.0)
    acc = float(values[0])
    for value in values[1:]:
        acc = alpha * float(value) + (1.0 - alpha) * acc
    return acc


def trend_sign(closes: list[float]) -> int:
    ema9 = _ema_last(closes, 9)
    ema21 = _ema_last(closes, 21)
    if ema9 is None or ema21 is None or not closes:
        return 0
    last = float(closes[-1])
    if ema9 > ema21 and last > ema21:
        return 1
    if ema9 < ema21 and last < ema21:
        return -1
    return 0


def trend_alignment(closes_by_interval: dict[str, list[float]]) -> str:
    signs = []
    for interval in ("1m", "5m", "15m"):
        sign = trend_sign(closes_by_interval.get(interval) or [])
        if sign:
            signs.append(sign)
    if len(signs) < 2:
        return "FLAT"
    if all(sign > 0 for sign in signs):
        return "UP"
    if all(sign < 0 for sign in signs):
        return "DOWN"
    return "FLAT"


def pause_until(trades: list[dict], symbol: str, now_ms: int, pause_losses: int = PAUSE_LOSSES) -> int | None:
    settled = [
        trade for trade in trades
        if trade.get("symbol") == symbol and trade.get("result") in ("WIN", "LOSS", "EMPATE") and trade.get("closed_at_ms")
    ]
    settled.sort(key=lambda trade: (int(trade["closed_at_ms"]), int(trade.get("id") or 0)))
    streak = 0
    latest_loss = None
    for trade in reversed(settled):
        if trade["result"] != "LOSS":
            break
        streak += 1
        if latest_loss is None:
            latest_loss = int(trade["closed_at_ms"])
    limit = max(1, int(pause_losses))
    if streak >= limit and latest_loss is not None:
        until = latest_loss + PAUSE_MS
        if now_ms < until:
            return until
    return None


def _best_expiry(probs: dict[str, float | None], side: str) -> tuple[str | None, float | None]:
    best_interval = None
    best_ev = None
    for interval in EXPIRIES:
        p_up = probs.get(interval)
        if p_up is None:
            continue
        p_side = float(p_up) if side == "COMPRA" else 1.0 - float(p_up)
        ev = expected_value(p_side, ASSUMED_PAYOUT_RATE)
        if best_ev is None or ev > best_ev:
            best_interval = interval
            best_ev = ev
    return best_interval, best_ev



def _candle_dicts(frames: list) -> list[dict]:
    out = []
    for c in frames or []:
        if isinstance(c, dict):
            out.append(c)
            continue
        out.append({
            "open_time_ms": int(getattr(c, "open_time_ms", 0) or 0),
            "open": float(getattr(c, "open", 0.0) or 0.0),
            "high": float(getattr(c, "high", 0.0) or 0.0),
            "low": float(getattr(c, "low", 0.0) or 0.0),
            "close": float(getattr(c, "close", 0.0) or 0.0),
            "volume": float(getattr(c, "volume", 0.0) or 0.0),
        })
    return out


def consult_sniper_online_loss(hub, symbol: str, direction: str | None, frames: list) -> dict:
    """Consulta causal e somente leitura do OnlineLossLearner para o Sniper."""
    from .shadow_learning import ONLINE_LOSS_LEARNER_RUNTIME
    if not ONLINE_LOSS_LEARNER_RUNTIME:
        # Learner removido do runtime: não bloquear o Sniper por indisponibilidade.
        return {"consulted": True, "vetoed": False, "reason": "ONLINE_LOSS_LEARNER_DISABLED", "disabled": True}
    if direction not in ("COMPRA", "VENDA", "CALL", "PUT"):
        return {"consulted": True, "vetoed": False, "reason": None, "skipped": "NO_DIRECTION"}
    norm = "CALL" if direction in ("COMPRA", "CALL") else "PUT"
    store_path = getattr(getattr(hub, "store", None), "path", None)
    if store_path is None:
        return {"consulted": False, "vetoed": None, "reason": "ONLINE_LOSS_LEARNER_UNAVAILABLE"}
    db = resolve_shadow_db_path(Path(store_path).parent)
    fp = extract_causal_fingerprint(_candle_dicts(frames), symbol=symbol, direction=norm)
    return consult_online_loss_veto_readonly(db, fp)


class Scanner:
    def __init__(self) -> None:
        self.last: dict | None = None
        self._last_ms = 0
        self._signature: dict[str, tuple] = {}
        self._settled_logged: set[int] = set()

    def view(self) -> dict:
        if self.last is not None:
            return self.last
        return {
            "global_state": "ESPERANDO",
            "enabled": False,
            "stake": FIXED_STAKE,
            "pause_after_losses": PAUSE_LOSSES,
            "pause_ms": PAUSE_MS,
            "payout_label": ASSUMED_PAYOUT_LABEL,
            "payout_autenticado": "NÃO AUTENTICADO",
            "real_orders": REAL_ORDERS,
            "paper_only": True,
            "ranked": [],
            "cadence_s": 12,
            "note": "Com Operar ligado, a varredura segue a cada 12s com a página fechada e a cada 3s com ela aberta. O sinal público não é forçado.",
        }

    def _shadow_win_rates(self, hub) -> dict:
        """Taxa de acerto real (forward, já liquidada) por ativo nas observações do monitor."""
        stats: dict = {}
        try:
            rows = hub.store.filter_observations(limit=2000)
        except Exception:
            return {}
        for r in rows:
            if r.get("result") not in ("WIN", "LOSS"):
                continue
            w, n = stats.get(r["symbol"], (0, 0))
            stats[r["symbol"]] = (w + (1 if r["result"] == "WIN" else 0), n + 1)
        return {k: (w / n if n >= 5 else None) for k, (w, n) in stats.items()}

    def _quarantined_buckets(self, hub, now_ms: int) -> set:
        try:
            from .bucket_quarantine import bucket_quarantine_snapshot

            snap = bucket_quarantine_snapshot(hub.store, now_ms)
            return {b["bucket"] for b in snap.get("active_buckets") or []}
        except Exception:
            return set()

    @staticmethod
    def _rank_key(item: dict, shadow_wr: dict, quarantined: set, is_sniper: bool) -> tuple:
        """Camadas: aberto e liberado antes de vetado/quarentena/EV<=0; fechado por último.

        Só ordena a lista exibida/escolha do topo; não altera nenhum gate de entrada.
        """
        symbol = item["symbol"]
        decision = item.get("decision") or {}
        meta = item.get("meta_gate") or {}
        cert = item.get("cert_lock") or {}
        verdict = decision.get("verdict")
        p_up = (item.get("probs") or {}).get("1m")
        side = verdict if verdict in ("COMPRA", "VENDA") else ("COMPRA" if (p_up or 0.5) >= 0.5 else "VENDA")
        expiry = decision.get("expiry") or ("5m" if is_sniper else "1m")
        vetoed = meta.get("meta_decision") == "VETO"
        if cert and cert.get("certified_positive") is False:
            vetoed = True
        if f"{symbol}:{expiry}:{side}" in quarantined:
            vetoed = True
        reason = str(decision.get("reason") or "")
        if "quarentena" in reason.lower():
            vetoed = True
        ev = item.get("ev")
        negative_ev = ev is None or float(ev) <= 0
        if item.get("market_closed"):
            tier = 3
        elif vetoed:
            tier = 2
        elif negative_ev:
            tier = 1
        else:
            tier = 0
        wr = shadow_wr.get(symbol)
        mtf = (meta.get("mtf_confluence") or {}).get("mtf_score")
        return (tier, -(wr if wr is not None else -1.0), -(mtf if mtf is not None else -1.0))

    def scan(self, hub, now_ms: int, force: bool = False) -> dict:
        if not force and self._last_ms and 0 <= int(now_ms) - self._last_ms < 1000:
            return self.view()
        if getattr(hub, "evolution", None) is not None:
            hub.evolution.ensure_consensus_shadow()
        if hasattr(hub, "refresh_market_closed_if_stale"):
            try:
                hub.refresh_market_closed_if_stale()
            except Exception:
                pass
        enabled = bool(hub.auto.store.auto_enabled())
        trades = hub.auto.store.settled_auto_trades()
        open_symbols = {trade["symbol"] for trade in hub.auto.store.open_auto_trades()}
        self._log_new_settlements(hub, trades)
        hub._tool_stats = usefulness(hub.store.learning_samples())
        loss_context: dict[str, str] = {}
        for sample in hub.store.learning_samples():
            if sample.get("result") == "LOSS" and sample.get("context_key"):
                loss_context[sample["symbol"]] = sample["context_key"]
        hub._loss_context = loss_context
        panels = {interval: hub.probability_panel(interval) for interval in EXPIRIES}
        portfolio_mode = hub.auto.portfolio_mode()
        is_sniper = portfolio_mode == PORTFOLIO_MODE_SNIPER
        max_allowed = hub.auto.max_assets_allowed()
        evaluated = [
            self._evaluate_one(hub, symbol, now_ms, enabled, panels, trades, symbol in open_symbols, max_allowed, is_sniper=is_sniper)
            for symbol in ASSETS
        ]
        shadow_wr = self._shadow_win_rates(hub)
        quarantined_buckets = self._quarantined_buckets(hub, int(now_ms))
        evaluated.sort(
            key=lambda item: self._rank_key(item, shadow_wr, quarantined_buckets, is_sniper)
            + (
                -(item["rank_prob"] if item["rank_prob"] is not None else -1.0),
                -(item["confidence"] if item["confidence"] is not None else -1.0),
                -(item["ev"] if item["ev"] is not None else -999.0),
                item["symbol"],
            )
        )
        top_open_symbol = next((it["symbol"] for it in evaluated if not it["market_closed"]), None)
        ranked = []
        meta_snapshot = {}
        cert_snapshot = {}
        sniper_selected_expiry = None
        for item in evaluated:
            is_top_asset = (item["symbol"] == top_open_symbol)
            row = self._finalize_one(hub, item, now_ms, enabled, is_sniper=is_sniper, is_top_asset=is_top_asset)
            ranked.append(row)
            sym = row["symbol"]
            if is_sniper and is_top_asset:
                sniper_selected_expiry = row.get("sniper_selected_expiry")
            meta_snapshot[sym] = {
                "meta_decision": row.get("meta_decision"),
                "meta_label_score": row.get("meta_label_score"),
                "mtf_confluence": row.get("mtf_confluence"),
                "regime_state": row.get("regime_state"),
                "reason": row.get("meta_reason"),
                "volatility_filter": row.get("volatility_filter"),
                "impulse_timing": row.get("impulse_timing"),
                "statistical_seal": STATISTICAL_SEAL,
            }
            if row.get("cert_lock") is not None:
                exp_tf = row.get("best_expiry") or ("5m" if is_sniper else "1m")
                cert_snapshot[f"{sym}:{exp_tf}"] = row["cert_lock"]
        hub.auto.update_filter_snapshots(
            meta_snapshot=meta_snapshot,
            cert_snapshot=cert_snapshot,
            sniper_selected_expiry=sniper_selected_expiry if is_sniper else None,
            sniper_focus_symbol=top_open_symbol if is_sniper else None,
        )
        for index, row in enumerate(ranked, start=1):
            row["rank"] = index
        opened = any(row["state"] == "OPERANDO" for row in ranked)
        paused = ranked and all(row["state"] == "PAUSADO" for row in ranked)
        if not enabled or not opened:
            global_state = "PAUSADO" if paused else "ESPERANDO"
        else:
            global_state = "OPERANDO"
        if enabled and not opened and not paused:
            global_state = "ESPERANDO"
        auto_snapshot = hub.auto.state()
        self.last = {
            "global_state": global_state,
            "enabled": enabled,
            "portfolio_mode": auto_snapshot["portfolio_mode"],
            "portfolio_mode_label": auto_snapshot["portfolio_mode_label"],
            "max_assets_allowed": auto_snapshot["max_assets_allowed"],
            "sniper_selected_expiry": auto_snapshot.get("sniper_selected_expiry"),
            "sniper_focus_symbol": auto_snapshot.get("sniper_focus_symbol"),
            "sniper_expiries": list(SNIPER_EXPIRIES),
            "bankroll_asset_cap": auto_snapshot["bankroll_asset_cap"],
            "active_assets_count": auto_snapshot["active_assets_count"],
            "stake": FIXED_STAKE,
            "pause_after_losses": PAUSE_LOSSES,
            "pause_ms": PAUSE_MS,
            "payout_label": ASSUMED_PAYOUT_LABEL,
            "payout_autenticado": "NÃO AUTENTICADO",
            "real_orders": REAL_ORDERS,
            "paper_only": True,
            "ranked": ranked,
            "cadence_s": hub.scan_cadence_s(int(now_ms)) if hasattr(hub, "scan_cadence_s") else 3,
            "note": "Paper de US$ 1. Cadência atual: %ss. Com a página fechada fica em 12s; aberta, 3s. Sinal público não é forçado. Payout suposto de 80%% não está autenticado."
            % (hub.scan_cadence_s(int(now_ms)) if hasattr(hub, "scan_cadence_s") else 3),
            "scanned_at_ms": int(now_ms),
            "model_version": hub.evolution.active_version()["version"] if getattr(hub, "evolution", None) else None,
        }
        evo = getattr(hub, "evolution", None)
        if evo is not None:
            try:
                evo.tick(hub, int(now_ms))
            except Exception:
                pass
        self._last_ms = int(now_ms)
        return self.last

    def _log_new_settlements(self, hub, trades: list[dict]) -> None:
        known = {int(row["trade_id"]) for row in hub.auto.store.auto_decisions() if row.get("action") == "SETTLE" and row.get("trade_id")}
        self._settled_logged.update(known)
        for trade in trades:
            trade_id = int(trade["id"])
            if trade_id in self._settled_logged:
                continue
            self._settled_logged.add(trade_id)
            hub.auto.store.add_auto_decision(
                {
                    "decided_at_ms": int(trade.get("closed_at_ms") or time.time() * 1000),
                    "symbol": trade["symbol"],
                    "chosen_expiry": trade.get("interval"),
                    "action": "SETTLE",
                    "direction": trade.get("direction"),
                    "reason": trade.get("label") or UNCERTIFIED_LABEL,
                    "entry_close": trade.get("entry_close"),
                    "result": trade.get("result"),
                    "trade_id": trade_id,
                }
            )

    def _evaluate_one(
        self,
        hub,
        symbol: str,
        now_ms: int,
        enabled: bool,
        panels: dict,
        trades: list[dict],
        has_open: bool,
        max_open: int,
        is_sniper: bool = False,
    ) -> dict:
        probs: dict[str, float | None] = {}
        threshold = 0.55
        market_closed = False
        for interval, panel in panels.items():
            found = next((row for row in panel.get("rows") or [] if row.get("symbol") == symbol), {})
            if found.get("marketClosed") or found.get("market_closed"):
                market_closed = True
            raw = found.get("p_up")
            probs[interval] = _finite_probability(raw)
            if interval == "1m" and found.get("threshold") is not None:
                candidate_threshold = _finite_threshold(found["threshold"])
                if candidate_threshold is None:
                    # Um limiar malformado não pode liberar uma entrada por fallback.
                    probs["1m"] = None
                else:
                    threshold = candidate_threshold
        closed_set = getattr(hub, "market_closed_symbols", None) or set()
        if symbol in closed_set:
            market_closed = True
        closes = {}
        frames_by_tf = {}
        price = None
        for interval in ("1m", "5m", "15m", "30m"):
            frames = hub._frames(symbol, interval)
            frames_by_tf[interval] = frames
            if interval in ("1m", "5m", "15m"):
                closes[interval] = [float(candle.close) for candle in frames]
            if interval == "1m" and frames:
                price = float(frames[-1].close)
        forming = hub.builders[symbol].snapshot_forming() if symbol in hub.builders else None
        # Entradas usam o último M1 fechado e íntegro; candle em formação é contexto, não preço de entrada.
        if price is not None:
            settle_due_filter_observations(
                hub.store,
                symbol=symbol,
                exit_candles=frames_by_tf.get("1m") or [],
                now_ms=int(now_ms),
            )
        latest_m1 = (frames_by_tf.get("1m") or [])[-1] if frames_by_tf.get("1m") else None
        latest_close_at_ms = (
            int(latest_m1.open_time_ms) + 60_000 if latest_m1 is not None else None
        )
        candle_age_ms = (
            int(now_ms) - latest_close_at_ms if latest_close_at_ms is not None else None
        )
        # A cauda M1 recente não basta: os timeframes usados no consenso também
        # precisam ser contínuos e integralmente LIVE_WS, sem histórico/mistura.
        live_mtf_ok = all(
            has_live_contiguous_tail(frames_by_tf.get(tf) or [], tf, 21)
            for tf in ("1m", "5m", "15m")
        )
        rest_mtf_ok = all(
            has_xglobal_observed_contiguous_tail(frames_by_tf.get(tf) or [], tf, 21)
            for tf in ("1m", "5m", "15m")
        )
        live_candle_ok = bool(
            latest_m1 is not None
            and latest_m1.source == "LIVE_WS"
            and latest_m1.complete
            and latest_m1.integrity_ok
            and candle_age_ms is not None
            and -5_000 <= candle_age_ms <= 120_000
            and live_mtf_ok
        )
        rest_candle_ok = bool(
            latest_m1 is not None
            and latest_m1.source in ("LIVE_WS", "REST_HISTORICAL")
            and latest_m1.complete
            and latest_m1.integrity_ok
            and candle_age_ms is not None
            and -5_000 <= candle_age_ms <= 120_000
            and rest_mtf_ok
            and str(symbol).upper().endswith(".OTC")
        )
        ws_fresh = (
            symbol in hub.last_rx
            and int(now_ms) - int(hub.last_rx[symbol]) <= STALE_MS
            and live_candle_ok
        )
        rest_fresh = rest_feed_fresh(symbol, int(now_ms)) and rest_candle_ok
        fresh = ws_fresh or rest_fresh
        paused = pause_until(trades, symbol, int(now_ms), pause_losses=SNIPER_PAUSE_LOSSES if is_sniper else PAUSE_LOSSES)
        evo = getattr(hub, "evolution", None)
        row1 = next((item for item in (panels.get("1m") or {}).get("rows") or [] if item.get("symbol") == symbol), {})
        tool_rows = [
            {"open": candle.open, "high": candle.high, "low": candle.low, "close": candle.close, "volume": candle.volume}
            for candle in (hub._frames(symbol, "1m")[-80:])
        ]
        decision = run_protocol({
            "symbol": symbol,
            "rows": tool_rows,
            "stats": getattr(hub, "_tool_stats", None) or {},
            "wilson_lb": wilson_lower(row1),
            "p_up": probs.get("1m"),
            "threshold": threshold,
            "probs": probs,
            "enabled": enabled,
            # Calcular sinais em modo sombra não autoriza PAPER:
            # _finalize_one mantém toda abertura condicionada a enabled.
            "observation_only": not enabled,
            "fresh": fresh,
            "price": price,
            "now_ms": int(now_ms),
            "settled": trades,
            "open_trades": hub.auto.store.open_auto_trades(),
            "balance": float(hub.auto.store.auto_account().get("balance") or 0),
            "max_open": max_open,
            "market_closed": market_closed,
            "unlocked_paper": bool(enabled),
            "blocked_keys": evo.blocked_keys() if evo is not None else set(),
            "loss_context_key": (getattr(hub, "_loss_context", {}) or {}).get(symbol),
        })
        if not hasattr(hub, "_tool_context"):
            hub._tool_context = {}
        hub._tool_context[symbol] = {"context_key": decision["trace"].get("context_key")}
        p_up_1m = probs.get("1m")
        rank_prob = None if p_up_1m is None else max(float(p_up_1m), 1.0 - float(p_up_1m))
        consensus = decision.get("consensus")
        confidence = None if rank_prob is None else abs(rank_prob - 0.5) * 2.0 * float(consensus or 0.0)
        candidate_dir = decision["verdict"] if decision["verdict"] in ("COMPRA", "VENDA") else None
        sniper_expiry_eval = None
        if is_sniper:
            sniper_expiry_eval = select_sniper_expiry(
                symbol=symbol,
                direction=candidate_dir,
                frames_by_tf=frames_by_tf,
                probs=probs,
            )
            chosen_exp = sniper_expiry_eval.get("selected_expiry") or "5m"
            primary_meta_tf = chosen_exp if len(frames_by_tf.get(chosen_exp) or []) >= 25 else "1m"
            meta_prob = probs.get(chosen_exp) if probs.get(chosen_exp) is not None else p_up_1m
            cert_lock = sniper_expiry_eval.get("selected_cert_lock")
        else:
            chosen_exp = decision.get("expiry") or "1m"
            primary_meta_tf = chosen_exp if chosen_exp in frames_by_tf else "1m"
            meta_prob = p_up_1m
            cert_frames = frames_by_tf.get(chosen_exp) or hub._frames(symbol, chosen_exp) or frames_by_tf.get("1m") or []
            cert_lock = evaluate_certification_lock(
                symbol=symbol,
                timeframe=chosen_exp,
                frames=cert_frames,
            )
        meta_gate = evaluate_meta_label(
            symbol=symbol,
            direction=candidate_dir,
            frames_by_tf=frames_by_tf,
            primary_interval=primary_meta_tf,
            settled_trades=trades,
            now_ms=int(now_ms),
            primary_prob=meta_prob,
            consensus=consensus,
            forming=forming if isinstance(forming, dict) else None,
        )
        return {
            "symbol": symbol,
            "probs": probs,
            "threshold": threshold,
            "price": price,
            "fresh": fresh,
            "live_candle_ok": live_candle_ok,
            "entry_time_ms": latest_close_at_ms,
            "live_candle_source": latest_m1.source if latest_m1 is not None else "MISSING",
            "paused": paused,
            "has_open": has_open,
            "market_closed": bool(market_closed),
            "trades": trades,
            "decision": decision,
            "rank_prob": rank_prob,
            "confidence": confidence,
            "ev": decision["trace"].get("expectancy"),
            "meta_gate": meta_gate,
            "cert_lock": cert_lock,
            "frames_by_tf": frames_by_tf,
            "sniper_expiry_eval": sniper_expiry_eval,
        }

    def _finalize_one(
        self,
        hub,
        item: dict,
        now_ms: int,
        enabled: bool,
        is_sniper: bool = False,
        is_top_asset: bool = False,
    ) -> dict:
        symbol = item["symbol"]
        probs = item["probs"]
        threshold = item["threshold"]
        price = item["price"]
        fresh = item["fresh"]
        paused = item["paused"]
        has_open = item["has_open"]
        market_closed = bool(item["market_closed"])
        trades = item["trades"]
        decision = item["decision"]
        meta_gate = item["meta_gate"]
        cert_lock = item["cert_lock"]
        direction = decision["verdict"] if decision["verdict"] in ("COMPRA", "VENDA") else None
        reason = decision["reason"]
        expiry = decision["expiry"]
        sniper_gate = None
        sniper_selected_expiry = None
        if is_sniper:
            learner = consult_sniper_online_loss(
                hub,
                symbol,
                direction,
                (item.get("frames_by_tf") or {}).get("1m") or [],
            )
            sniper_gate = evaluate_sniper_gate(
                symbol=symbol,
                direction=direction,
                frames_by_tf=item.get("frames_by_tf") or {},
                probs=probs,
                consensus=decision.get("consensus"),
                meta_gate=meta_gate,
                sniper_expiry_eval=item.get("sniper_expiry_eval"),
                is_top_asset=is_top_asset,
                market_closed=market_closed,
                online_loss_vetoed=bool(learner.get("vetoed")) if learner.get("consulted") else None,
                online_loss_consulted=bool(learner.get("consulted")),
            )
            if isinstance(sniper_gate, dict):
                sniper_gate["online_loss_consult"] = {
                    "consulted": bool(learner.get("consulted")),
                    "vetoed": learner.get("vetoed"),
                    "reason": learner.get("reason"),
                }
            sniper_selected_expiry = sniper_gate.get("selected_expiry")
            expiry = sniper_selected_expiry
        ev = decision["trace"].get("expectancy")
        pause_info = decision["pause"]
        resume_note = pause_info["reason"] if pause_info.get("resumed") and paused is None else None
        trace = decision["trace"]
        risk_stage = next((s.get("detail") for s in (trace.get("stages") or []) if s.get("id") == "g"), None)
        state = "ESPERANDO"
        if market_closed:
            state = "FECHADO"
            reason = "mercado fechado"
            direction = None
        elif has_open:
            state = "OPERANDO"
            reason = reason or "paper de US$ 1 aberto"
        elif paused is not None:
            state = "PAUSADO"
            reason = SNIPER_PAUSE_REASON if is_sniper else PAUSE_REASON
            direction = None
        elif pause_info.get("paused") and risk_stage != "stop diário 3%":
            state = "PAUSADO"
            reason = pause_info["reason"]
            direction = None
        action = "SKIP"
        trade_id = None
        if not enabled and direction and price is not None and fresh and item.get("live_candle_ok"):
            # Sinal prospectivo observado com Operar desligado. Nunca cria trade,
            # nunca altera saldo e é separado dos ENTERED/vetos no relatório.
            record_filter_observation(
                hub.store,
                decided_at_ms=int(item.get("entry_time_ms") or now_ms),
                symbol=symbol,
                timeframe=expiry or "1m",
                direction=direction,
                stage="OBSERVATION_ONLY",
                veto_reason="modo de operação desligado; somente observação",
                meta_label_score=meta_gate.get("meta_label_score"),
                mtf_score=(meta_gate.get("mtf_confluence") or {}).get("mtf_score"),
                regime_state=meta_gate.get("regime_state"),
                cert_positive=cert_lock.get("certified_positive"),
                cert_expectancy=cert_lock.get("backtest_expectancy"),
                entry_close=price,
                horizon=1,
                trade_id=None,
            )
            reason = "observação sombra; Operar desligado"
        if enabled and market_closed and price is not None:
            record_filter_observation(
                hub.store,
                decided_at_ms=int(now_ms),
                symbol=symbol,
                timeframe=expiry or "1m",
                direction="COMPRA" if (probs.get("1m") or 0.5) >= 0.5 else "VENDA",
                stage="VETOED_MARKET_CLOSED",
                veto_reason="mercado fechado (trava hard TITAN)",
                meta_label_score=meta_gate.get("meta_label_score"),
                mtf_score=(meta_gate.get("mtf_confluence") or {}).get("mtf_score"),
                regime_state=meta_gate.get("regime_state"),
                cert_positive=cert_lock.get("certified_positive"),
                cert_expectancy=cert_lock.get("backtest_expectancy"),
                entry_close=price,
                horizon=1,
                trade_id=None,
            )
        if enabled and direction and state not in ("OPERANDO", "PAUSADO", "FECHADO") and price is not None and fresh:
            cand_dir = direction
            open_interval = (sniper_selected_expiry or "5m") if is_sniper else (expiry or "1m")
            opened = hub.auto._maybe_open(
                symbol=symbol,
                certified_signal="AGUARDAR",
                certified=False,
                suggestion=cand_dir,
                fresh=True,
                entry_close=price,
                now_ms=int(now_ms),
                entry_time_ms=item.get("entry_time_ms"),
                interval=open_interval,
                horizon=1,
                complete=bool(item.get("live_candle_ok")),
                integrity_ok=bool(item.get("live_candle_ok")),
                has_live_probability=True,
                market_closed=market_closed,
                source=str(item.get("live_candle_source") or "MISSING"),
                meta_gate=meta_gate,
                cert_lock=cert_lock,
                sniper_gate=sniper_gate,
            )
            if opened.get("opened"):
                state = "OPERANDO"
                action = "ENTER"
                trade_id = opened.get("trade_id")
                reason = f"{UNCERTIFIED_LABEL} · {cand_dir} · {expiry}"
                record_filter_observation(
                    hub.store,
                    decided_at_ms=int(now_ms),
                    symbol=symbol,
                    timeframe=expiry or "1m",
                    direction=cand_dir,
                    stage="ENTERED",
                    veto_reason=None,
                    meta_label_score=meta_gate.get("meta_label_score"),
                    mtf_score=(meta_gate.get("mtf_confluence") or {}).get("mtf_score"),
                    regime_state=meta_gate.get("regime_state"),
                    cert_positive=cert_lock.get("certified_positive"),
                    cert_expectancy=cert_lock.get("backtest_expectancy"),
                    entry_close=price,
                    horizon=1,
                    trade_id=trade_id,
                )
            else:
                reason = opened.get("reason") or reason
                veto_stage = opened.get("veto_stage")
                if veto_stage in ("VETOED_META", "VETOED_CERT", "VETOED_SNIPER", "VETOED_BUCKET"):
                    record_filter_observation(
                        hub.store,
                        decided_at_ms=int(now_ms),
                        symbol=symbol,
                        timeframe=open_interval,
                        direction=cand_dir,
                        stage=veto_stage,
                        veto_reason=reason,
                        meta_label_score=meta_gate.get("meta_label_score"),
                        mtf_score=(meta_gate.get("mtf_confluence") or {}).get("mtf_score"),
                        regime_state=meta_gate.get("regime_state"),
                        cert_positive=cert_lock.get("certified_positive"),
                        cert_expectancy=cert_lock.get("backtest_expectancy"),
                        entry_close=price,
                        horizon=1,
                        trade_id=None,
                    )
                direction = None
        if resume_note and state != "PAUSADO":
            self._remember(hub, symbol, int(now_ms), probs, expiry, "SKIP", None, resume_note, None, None)
        self._remember(
            hub,
            symbol,
            int(now_ms),
            probs,
            expiry if action == "ENTER" else None,
            action,
            direction if action == "ENTER" else None,
            reason,
            price if action == "ENTER" else None,
            trade_id,
            trace,
        )
        p_up_1m = probs.get("1m")
        return {
            "symbol": symbol,
            "state": state,
            "reason": reason,
            "marketClosed": bool(market_closed),
            "market_closed": bool(market_closed),
            "meta_label_score": meta_gate.get("meta_label_score"),
            "mtf_confluence": meta_gate.get("mtf_confluence"),
            "regime_state": meta_gate.get("regime_state"),
            "meta_decision": meta_gate.get("meta_decision"),
            "meta_reason": meta_gate.get("reason"),
            "cert_lock": cert_lock,
            "volatility_filter": meta_gate.get("volatility_filter"),
            "impulse_timing": meta_gate.get("impulse_timing"),
            "sniper_gate": sniper_gate,
            "sniper_selected_expiry": sniper_selected_expiry,
            "statistical_seal": STATISTICAL_SEAL,
            "p_up": p_up_1m,
            "p_down": None if p_up_1m is None else 1.0 - float(p_up_1m),
            "probability": item["rank_prob"],
            "confidence": item["confidence"],
            "p_up_by_expiry": probs,
            "best_expiry": expiry,
            "estimated_ev": ev,
            "direction": direction if state == "OPERANDO" else None,
            "verdict": direction or "AGUARDAR",
            "threshold": threshold,
            "stake": FIXED_STAKE,
            "votes": decision["votes"],
            "consensus": decision["consensus"],
            "agreeing": decision["agreeing"],
            "trace": trace,
            "expectancy": trace.get("expectancy"),
            "pattern": trace.get("pattern") or (trace.get("stages") or [{}])[0].get("pattern"),
            "session_pnl": _pnl(trades, symbol),
            "pause": pause_info,
        }

    def _decide(self, probs, threshold, closes, price, fresh, paused, enabled):
        side_for_ev = "COMPRA" if (probs.get("1m") or 0) >= 0.5 else "VENDA"
        expiry, ev = _best_expiry(probs, side_for_ev)
        if not enabled:
            return None, "Operar desligado", expiry, ev
        if paused is not None:
            return None, PAUSE_REASON, expiry, ev
        if not fresh:
            return None, FEED_REASON, expiry, ev
        if price is None:
            return None, PRICE_REASON, expiry, ev
        alignment = trend_alignment(closes)
        p_up = probs.get("1m")
        if p_up is None:
            return None, PROB_REASON, expiry, ev
        p_down = 1.0 - float(p_up)
        if alignment == "UP" and float(p_up) >= threshold:
            expiry, ev = _best_expiry(probs, "COMPRA")
            return "COMPRA", "", expiry, ev
        if alignment == "DOWN" and p_down >= threshold:
            expiry, ev = _best_expiry(probs, "VENDA")
            return "VENDA", "", expiry, ev
        if alignment == "FLAT":
            return None, TREND_REASON, expiry, ev
        return None, PROB_REASON, expiry, ev

    def _remember(self, hub, symbol, now_ms, probs, expiry, action, direction, reason, entry, trade_id, trace=None) -> None:
        signature = (action, direction, reason, expiry)
        if self._signature.get(symbol) == signature and action != "ENTER":
            return
        self._signature[symbol] = signature
        hub.auto.store.add_auto_decision(
            {
                "decided_at_ms": now_ms,
                "symbol": symbol,
                "p_up_1m": probs.get("1m"),
                "p_up_5m": probs.get("5m"),
                "p_up_15m": probs.get("15m"),
                "p_up_30m": probs.get("30m"),
                "chosen_expiry": expiry,
                "action": action,
                "direction": direction,
                "reason": reason,
                "entry_close": entry,
                "result": None,
                "trade_id": trade_id,
            }
        )
        if trace is not None:
            hub.store.add_trace({"decided_at_ms": now_ms, "symbol": symbol, "verdict": direction or "AGUARDAR", "reason": reason or "", "trace": trace})
