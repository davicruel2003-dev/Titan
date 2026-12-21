"""Monitor Antes vs. Depois dos Filtros (Meta-Labeling + Cert Lock + Anti-Loss).

Persiste observações reais (ENTERED) e observações sombra de sinais vetados
(VETOED_META / VETOED_CERT — impacto ZERO na banca) na tabela filter_observations do SQLite,
liquidando o desfecho hipotético no vencimento com o preço real de fechamento da XGlobal.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .auto_paper import ASSUMED_PAYOUT_LABEL, ASSUMED_PAYOUT_RATE, FIXED_STAKE
from .meta_labeling import HOLDOUT, STATISTICAL_SEAL, governance_snapshot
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
    exit_close: float | None = None,
    payout_rate: float = ASSUMED_PAYOUT_RATE,
) -> int:
    """Liquida somente com candle M1 íntegro no vencimento nominal exato.

    exit_close é mantido apenas para compatibilidade com chamadas antigas e é
    deliberadamente ignorado: preço avulso, intrabar ou posterior nunca liquida.
    """
    del exit_close
    pending = store.open_filter_observations(symbol=symbol)
    settled_count = 0
    for obs in pending:
        try:
            obs_timeframe = str(obs.get("timeframe") or "")
            interval_ms = INTERVAL_MS.get(obs_timeframe)
            if interval_ms is None or (timeframe and obs_timeframe != timeframe):
                continue
            due_at_ms = int(obs["due_at_ms"])
            if int(now_ms) < due_at_ms:
                continue
            entry_candle = store.candle_close_at(symbol, int(obs["decided_at_ms"]))
            if entry_candle is None:
                continue
            entry = float(obs["entry_close"])
            if abs(float(entry_candle["close"]) - entry) > max(1e-12, abs(entry) * 1e-10):
                continue
            exit_candle = store.candle_close_at(symbol, due_at_ms)
            if exit_candle is None:
                continue
            exit_val = float(exit_candle["close"])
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
                settled_at_ms=due_at_ms,
                exit_close=exit_val,
            )
            settled_count += 1
        except Exception as exc:
            try:
                store.audit(
                    "filter_observation_settlement_error",
                    {
                        "symbol": symbol,
                        "observation_id": obs.get("id"),
                        "error": type(exc).__name__,
                        "at_ms": int(now_ms),
                    },
                )
            except Exception:
                # A falha da auditoria não pode interromper as observações restantes.
                pass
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


def build_filter_monitor_report(
    store,
    *,
    certification_status: dict[str, Any] | None = None,
    meta_labeling_snapshot: dict[str, Any] | None = None,
    market_closed_symbols: list[str] | None = None,
) -> dict[str, Any]:
    """Monta o relatório completo Antes vs. Depois por ativo e por timeframe."""
    rows = store.filter_observations(limit=None)
    overall = _group_report(rows)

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
        "history": {"observations_analyzed": len(rows), "truncated": False, "limit": None},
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
