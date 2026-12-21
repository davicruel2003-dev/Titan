"""Monitor Antes vs. Depois dos Filtros (Meta-Labeling + Cert Lock + Anti-Loss).

Persiste observações reais (ENTERED) e observações sombra de sinais vetados
(VETOED_META / VETOED_CERT — impacto ZERO na banca) na tabela filter_observations do SQLite,
liquidando o desfecho hipotético no vencimento com o preço real de fechamento da XGlobal.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from .auto_paper import ASSUMED_PAYOUT_LABEL, ASSUMED_PAYOUT_RATE, FIXED_STAKE
from .meta_labeling import HOLDOUT, STATISTICAL_SEAL, governance_snapshot
from .chart_tools import tool_attribution_report
from .protocol import INTERVAL_MS
from .bucket_quarantine import bucket_quarantine_snapshot


def record_filter_observation(
    store,
    *,
    decided_at_ms: int,
    symbol: str,
    timeframe: str,
    direction: str,
    stage: str,
    veto_reason: str | None,
    meta_label_score: float | None,
    mtf_score: float | None,
    regime_state: str | None,
    cert_positive: bool | None,
    cert_expectancy: float | None,
    entry_close: float,
    horizon: int = 1,
    trade_id: int | None = None,
) -> int | None:
    """Registra uma observação de entrada ou sombra vetada (sem duplicar no mesmo candle)."""
    if direction not in ("COMPRA", "VENDA"):
        return None
    bar_ms = INTERVAL_MS.get(timeframe, 60_000)
    bucket_ms = int(decided_at_ms) - (int(decided_at_ms) % bar_ms)
    due_at_ms = int(decided_at_ms) + max(1, int(horizon)) * bar_ms
    return store.add_filter_observation(
        {
            "decided_at_ms": int(decided_at_ms),
            "bucket_ms": bucket_ms,
            "symbol": symbol,
            "timeframe": timeframe,
            "direction": direction,
            "stage": stage,
            "veto_reason": veto_reason,
            "meta_label_score": meta_label_score,
            "mtf_score": mtf_score,
            "regime_state": regime_state,
            "cert_positive": None if cert_positive is None else (1 if cert_positive else 0),
            "cert_expectancy": cert_expectancy,
            "entry_close": float(entry_close),
            "horizon": max(1, int(horizon)),
            "due_at_ms": due_at_ms,
            "trade_id": trade_id,
        }
    )


def settle_due_filter_observations(
    store,
    *,
    symbol: str,
    now_ms: int,
    timeframe: str | None = None,
    payout_rate: float = ASSUMED_PAYOUT_RATE,
) -> int:
    """Liquida cada sombra no primeiro candle completo do seu próprio timeframe após o vencimento.

    Não reutiliza o preço atual de 1m para observações de 5m/15m. Se não houver
    candle completo dentro da tolerância de uma barra após o vencimento, mantém
    a observação pendente em vez de fabricar um resultado com preço atrasado.
    """
    from .safety import CANDLE_SOURCES

    pending = store.open_filter_observations(symbol=symbol)
    settled_count = 0
    candle_cache: dict[str, list[dict]] = {}
    for obs in pending:
        interval = str(obs.get("timeframe") or "1m")
        if timeframe and interval != timeframe:
            continue
        bar_ms = INTERVAL_MS.get(interval)
        if bar_ms is None:
            continue
        if interval not in candle_cache:
            candle_cache[interval] = [
                row for row in store.candles(symbol, interval)
                if row.get("source") in CANDLE_SOURCES
                and bool(row.get("complete"))
                and bool(row.get("integrity_ok"))
            ]
        due_at = int(obs["due_at_ms"])
        decision_at = int(obs["decided_at_ms"])
        candidate = next(
            (
                row for row in candle_cache[interval]
                if int(row["open_time_ms"]) >= decision_at - bar_ms
                and due_at <= int(row["open_time_ms"]) + bar_ms <= due_at + bar_ms
                and int(row["open_time_ms"]) + bar_ms <= int(now_ms)
            ),
            None,
        )
        if candidate is None:
            continue
        entry = float(obs["entry_close"])
        exit_val = float(candidate["close"])
        if exit_val == entry:
            result = "EMPATE"
            pnl = 0.0
        else:
            won = (obs["direction"] == "COMPRA" and exit_val > entry) or (
                obs["direction"] == "VENDA" and exit_val < entry
            )
            result = "WIN" if won else "LOSS"
            pnl = FIXED_STAKE * float(payout_rate) if won else -FIXED_STAKE
        store.settle_filter_observation(
            int(obs["id"]),
            result=result,
            hypothetical_pnl=pnl,
            settled_at_ms=int(now_ms),
            exit_close=exit_val,
        )
        settled_count += 1
    return settled_count


def _metrics(rows: list[dict]) -> dict[str, Any]:
    settled = [r for r in rows if r.get("result") in ("WIN", "LOSS", "EMPATE")]
    wins = sum(1 for r in settled if r["result"] == "WIN")
    losses = sum(1 for r in settled if r["result"] == "LOSS")
    ties = sum(1 for r in settled if r["result"] == "EMPATE")
    total = len(settled)
    pnl = sum(float(r.get("hypothetical_pnl") or 0.0) for r in settled)
    win_rate = (wins / total) if total > 0 else None
    expectancy = (pnl / total) if total > 0 else None
    return {
        "trades": total,
        "pending": len(rows) - total,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "win_rate": None if win_rate is None else round(win_rate, 4),
        "pnl": round(pnl, 4),
        "expectancy": None if expectancy is None else round(expectancy, 4),
    }


def _delta(before: dict[str, Any], after: dict[str, Any], vetoed: dict[str, Any]) -> dict[str, Any]:
    pnl_diff = round(float(after["pnl"]) - float(before["pnl"]), 4)
    exp_diff = (
        round(float(after["expectancy"]) - float(before["expectancy"]), 4)
        if after["expectancy"] is not None and before["expectancy"] is not None
        else None
    )
    wr_diff = (
        round(float(after["win_rate"]) - float(before["win_rate"]), 4)
        if after["win_rate"] is not None and before["win_rate"] is not None
        else None
    )
    return {
        "pnl_diff": pnl_diff,
        "expectancy_diff": exp_diff,
        "win_rate_diff": wr_diff,
        "trades_filtered_out": int(vetoed["trades"]) + int(vetoed["pending"]),
        "losses_avoided": int(vetoed["losses"]),
        "wins_missed": int(vetoed["wins"]),
        "vetoed_shadow_pnl": float(vetoed["pnl"]),
    }


def _verdict(before: dict[str, Any], after: dict[str, Any], vetoed: dict[str, Any]) -> str:
    if before["trades"] < 5 or (after["trades"] == 0 and vetoed["trades"] < 5):
        return "AGUARDANDO_AMOSTRA"
    if after["expectancy"] is not None and before["expectancy"] is not None:
        if after["expectancy"] > before["expectancy"] + 1e-6:
            return "MELHORA_OBSERVADA"
        if after["expectancy"] < before["expectancy"] - 1e-6:
            return "PIORA_OBSERVADA"
        return "EMPATE_OBSERVADO"
    if vetoed["pnl"] < 0:
        return "MELHORA_OBSERVADA"
    if vetoed["pnl"] > 0:
        return "PIORA_OBSERVADA"
    return "EMPATE_OBSERVADO"


def _group_report(rows: list[dict]) -> dict[str, Any]:
    directional = [r for r in rows if r.get("stage") in ("ENTERED", "VETOED_META", "VETOED_CERT", "VETOED_SNIPER", "VETOED_BUCKET")]
    entered = [r for r in directional if r.get("stage") == "ENTERED"]
    vetoed = [r for r in directional if r.get("stage") in ("VETOED_META", "VETOED_CERT", "VETOED_SNIPER", "VETOED_BUCKET")]
    before_m = _metrics(directional)
    after_m = _metrics(entered)
    vetoed_m = _metrics(vetoed)
    return {
        "before_filters": before_m,
        "after_filters": after_m,
        "vetoed_shadow": vetoed_m,
        "delta": _delta(before_m, after_m, vetoed_m),
        "verdict": _verdict(before_m, after_m, vetoed_m),
    }



def _loss_audit_samples(store) -> list[dict]:
    """Une replay histórico a perdas PAPER liquidadas e suas decisões/trilhas."""
    samples = store.learning_samples()
    sample_trade_ids = set()
    sample_fingerprints = set()
    for sample in samples:
        features = sample.get("features") or {}
        if isinstance(features, str):
            try:
                features = json.loads(features)
            except json.JSONDecodeError:
                features = {}
        trade_id = sample.get("trade_id") or features.get("trade_id")
        if trade_id is not None:
            sample_trade_ids.add(int(trade_id))
        sample_fingerprints.add((
            str(sample.get("symbol")),
            str(sample.get("expiry")),
            str(sample.get("direction")),
            int(sample.get("recorded_at_ms") or 0),
            sample.get("entry_close"),
            sample.get("exit_close"),
            sample.get("session_id"),
        ))
    decisions = store.auto_decisions()
    entries = {
        int(row["trade_id"]): row
        for row in decisions
        if row.get("action") == "ENTER" and row.get("trade_id") is not None
    }
    traces = {}
    for row in store.recent_traces(limit=100_000):
        traces.setdefault(
            (str(row.get("symbol")), int(row.get("decided_at_ms") or 0)),
            {"reason": row.get("reason"), "trace": row.get("trace") or {}},
        )
    for trade in store.settled_auto_trades():
        if trade.get("result") != "LOSS" or trade.get("signal_source") == "SIMULACAO":
            continue
        trade_id = int(trade["id"])
        interval = str(trade.get("interval") or "1m")
        horizon = max(1, int(trade.get("horizon") or 1))
        trade_fingerprint = (
            str(trade.get("symbol")),
            f"{interval}:{horizon}",
            str(trade.get("direction")),
            int(trade.get("closed_at_ms") or 0),
            trade.get("entry_close"),
            trade.get("exit_close"),
            trade.get("session_id"),
        )
        if trade_id in sample_trade_ids or trade_fingerprint in sample_fingerprints:
            continue
        decision = entries.get(trade_id) or {}
        decision_at = int(decision.get("decided_at_ms") or trade.get("opened_at_ms") or 0)
        trace_row = traces.get((str(trade.get("symbol")), decision_at), {})
        trace = trace_row.get("trace") or {}
        samples.append({
            "trade_id": trade_id,
            "source": "paper_auto",
            "recorded_at_ms": int(trade.get("closed_at_ms") or 0),
            "symbol": trade["symbol"],
            "expiry": f"{interval}:{horizon}",
            "method": str(trade.get("signal_source") or "paper_auto"),
            "direction": trade.get("direction"),
            "result": "LOSS",
            "regime": trace.get("regime") or "desconhecido",
            "pattern": trace.get("pattern") or "desconhecido",
            "context_key": None,
            "reason": decision.get("reason") or trace_row.get("reason") or trade.get("label") or "motivo não registrado",
            "entry_close": trade.get("entry_close"),
            "exit_close": trade.get("exit_close"),
            "features": {
                "source": "paper_auto",
                "trade_id": trade_id,
                "tools": [],
                "tools_used": [],
                "decision_trace": trace,
                "probabilities": {
                    "p_up_1m": decision.get("p_up_1m"),
                    "p_up_5m": decision.get("p_up_5m"),
                    "p_up_15m": decision.get("p_up_15m"),
                    "p_up_30m": decision.get("p_up_30m"),
                },
            },
        })
    return samples


def build_loss_audit_page(store, *, limit: int = 100, offset: int = 0) -> dict:
    report = tool_attribution_report(_loss_audit_samples(store), loss_limit=limit, loss_offset=offset)
    return {
        "total": report["loss_audit_total"],
        "limit": limit,
        "offset": offset,
        "rows": report["loss_audit"],
        "causality": report["causality"],
    }

def build_filter_monitor_report(
    store,
    *,
    certification_status: dict[str, Any] | None = None,
    meta_labeling_snapshot: dict[str, Any] | None = None,
    market_closed_symbols: list[str] | None = None,
) -> dict[str, Any]:
    """Monta o relatório completo Antes vs. Depois por ativo e por timeframe."""
    rows = store.filter_observations(limit=2000)
    overall = _group_report(rows)
    audit_samples = _loss_audit_samples(store)
    attribution = tool_attribution_report(audit_samples)

    by_asset_rows: dict[str, list[dict]] = defaultdict(list)
    by_tf_rows: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_asset_rows[str(row["symbol"])].append(row)
        by_tf_rows[str(row["timeframe"])].append(row)

    by_asset = {sym: _group_report(items) for sym, items in sorted(by_asset_rows.items())}
    by_timeframe = {tf: _group_report(items) for tf, items in sorted(by_tf_rows.items())}

    mc_rows = [r for r in rows if r.get("stage") == "VETOED_MARKET_CLOSED"]
    vol_rows = [r for r in rows if "VOL_SPREAD_STRETCHED" in str(r.get("veto_reason") or "")]
    late_rows = [r for r in rows if "IMPULSE_LATE_CHASE" in str(r.get("veto_reason") or "")]
    sniper_rows = [r for r in rows if r.get("stage") == "VETOED_SNIPER"]
    return {
        "statistical_seal": STATISTICAL_SEAL,
        "payout_seal": ASSUMED_PAYOUT_LABEL,
        "holdout": HOLDOUT,
        "governance": governance_snapshot(),
        "summary": overall,
        "before_filters": overall["before_filters"],
        "after_filters": overall["after_filters"],
        "vetoed_shadow": overall["vetoed_shadow"],
        "delta": overall["delta"],
        "verdict": overall["verdict"],
        "by_asset": by_asset,
        "by_timeframe": by_timeframe,
        "certification_status": certification_status or {},
        "meta_labeling_snapshot": meta_labeling_snapshot or {},
        "market_closed_blocks": {
            "count": len(mc_rows),
            "currently_closed_symbols": sorted(set(market_closed_symbols or [])),
        },
        "recent_observations": rows[:30],
        "tool_attribution": attribution["by_tool"],
        "loss_audit": attribution["loss_audit"],
        "loss_attribution_coverage": {
            "samples_with_directional_tool_signals": attribution["samples_with_directional_tool_signals"],
            "legacy_or_unscored_samples": attribution["legacy_or_unscored_samples"],
            "total_loss_records": attribution["loss_audit_total"],
            "causality": attribution["causality"],
        },
        "volatility_spread_blocks": {
            "count": len(vol_rows),
            "shadow": _metrics(vol_rows),
            "losses_avoided": int(_metrics(vol_rows)["losses"]),
        },
        "impulse_late_chase_blocks": {
            "count": len(late_rows),
            "shadow": _metrics(late_rows),
            "losses_avoided": int(_metrics(late_rows)["losses"]),
        },
        "bucket_quarantine": bucket_quarantine_snapshot(store, 0),
        "sniper_blocks": {
            "count": len(sniper_rows),
            "shadow": _metrics(sniper_rows),
            "losses_avoided": int(_metrics(sniper_rows)["losses"]),
        },
    }
