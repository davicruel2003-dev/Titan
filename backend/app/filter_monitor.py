"""Monitor Antes vs. Depois dos Filtros (Meta-Labeling + Cert Lock + Anti-Loss).

Persiste observações reais (ENTERED) e observações sombra de sinais vetados
(VETOED_META / VETOED_CERT — impacto ZERO na banca) na tabela filter_observations do SQLite,
liquidando o desfecho hipotético no vencimento com o preço real de fechamento da XGlobal.
"""

from __future__ import annotations

from collections import defaultdict
import math
from typing import Any

from .auto_paper import ASSUMED_PAYOUT_LABEL, ASSUMED_PAYOUT_RATE, FIXED_STAKE
from .meta_labeling import HOLDOUT, STATISTICAL_SEAL, governance_snapshot
from .protocol import INTERVAL_MS
from .bucket_quarantine import bucket_quarantine_snapshot
from .loss_analyzer import build_individual_loss_audit
from .prospective_observation import (
    HOLDOUT_STATUS,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION_MODE,
    REAL_ORDERS_LIMIT,
    separate_signal_and_execution_buckets,
)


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
    if isinstance(entry_close, bool):
        raise ValueError("preço de entrada da observação não pode ser booleano")
    try:
        entry_value = float(entry_close)
        if not math.isfinite(entry_value) or entry_value <= 0:
            raise ValueError("preço de entrada da observação deve ser finito e positivo")
        if isinstance(decided_at_ms, bool) or int(decided_at_ms) != float(decided_at_ms):
            raise ValueError("timestamp da observação deve ser inteiro")
        if isinstance(horizon, bool) or int(horizon) != float(horizon) or int(horizon) <= 0:
            raise ValueError("horizonte da observação deve ser inteiro positivo")
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("preço, timestamp ou horizonte da observação inválido") from exc
    if timeframe not in INTERVAL_MS:
        raise ValueError(f"timeframe inválido para observação: {timeframe!r}")
    bar_ms = INTERVAL_MS[timeframe]
    decided_at_ms = int(decided_at_ms)
    horizon = int(horizon)
    bucket_ms = decided_at_ms - (decided_at_ms % bar_ms)
    due_at_ms = decided_at_ms + horizon * bar_ms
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
            "entry_close": entry_value,
            "horizon": horizon,
            "due_at_ms": due_at_ms,
            "trade_id": trade_id,
        }
    )


def _validate_m1_live_ws_candle(
    candle: Any,
    symbol: str,
) -> tuple[bool, str | None, int | None, float | None]:
    """Valida as 7 invariantes obrigatórias da Seção 10 para candle M1 LIVE_WS."""
    if getattr(candle, "symbol", None) != symbol:
        return False, "SYMBOL_MISMATCH", None, None
    if getattr(candle, "interval", None) != "1m":
        return False, "INTERVAL_NOT_1M", None, None
    if str(getattr(candle, "source", "")).strip().upper() != "LIVE_WS":
        return False, "SOURCE_NOT_LIVE_WS", None, None
    if not getattr(candle, "complete", False):
        return False, "CANDLE_INCOMPLETE", None, None
    if not getattr(candle, "integrity_ok", False):
        return False, "INTEGRITY_INVALID", None, None

    raw_close = getattr(candle, "close", None)
    raw_open_time = getattr(candle, "open_time_ms", None)
    raw_received_at = getattr(candle, "received_at_ms", None)
    if (
        isinstance(raw_close, bool)
        or isinstance(raw_open_time, bool)
        or isinstance(raw_received_at, bool)
    ):
        return False, "BOOLEAN_NUMERIC_FIELD", None, None
    try:
        open_time_val = int(raw_open_time)
        close_at_ms = open_time_val + 60_000
        received_lag_ms = int(raw_received_at) - close_at_ms
        close_value = float(raw_close)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return False, "TIMESTAMP_OR_PRICE_PARSE_ERROR", None, None

    if open_time_val < 0:
        return False, "NEGATIVE_TIMESTAMP", None, None
    if not math.isfinite(close_value) or close_value <= 0:
        return False, "NON_FINITE_OR_NON_POSITIVE_PRICE", None, None
    if not -5_000 <= received_lag_ms <= 120_000:
        return False, "RECEIVED_LAG_OUT_OF_RANGE", None, None

    # Quando qualquer campo OHLC está presente, exige trio completo e geometria válida.
    raw_open = getattr(candle, "open", None)
    raw_high = getattr(candle, "high", None)
    raw_low = getattr(candle, "low", None)
    if any(v is not None for v in (raw_open, raw_high, raw_low)):
        if any(v is None for v in (raw_open, raw_high, raw_low)):
            return False, "PARTIAL_OHLC_FIELDS", None, None
        if any(isinstance(v, bool) for v in (raw_open, raw_high, raw_low)):
            return False, "BOOLEAN_OHLC_FIELD", None, None
        try:
            o_val, h_val, l_val = float(raw_open), float(raw_high), float(raw_low)
        except (TypeError, ValueError, OverflowError):
            return False, "OHLC_PARSE_ERROR", None, None
        if not all(math.isfinite(v) and v > 0 for v in (o_val, h_val, l_val)):
            return False, "NON_FINITE_OR_NON_POSITIVE_OHLC", None, None
        if h_val < max(o_val, close_value) or l_val > min(o_val, close_value) or h_val < l_val:
            return False, "INTEGRITY_OHLC_BOUNDS_INVALID", None, None

    return True, None, close_at_ms, close_value


def settle_due_filter_observations_detailed(
    store,
    *,
    symbol: str,
    exit_candles: list,
    now_ms: int,
    timeframe: str | None = None,
    payout_rate: float = ASSUMED_PAYOUT_RATE,
) -> dict[str, Any]:
    """Liquida somente no candle M1 LIVE_WS íntegro que fecha no vencimento exato.

    Nunca utiliza candle posterior para preencher resultado ausente. Observações
    sem evidência exata permanecem PENDING com motivo explícito.
    """
    exact_closes: dict[int, float] = {}
    ambiguous_closes: set[int] = set()
    rejected_candles: list[dict[str, Any]] = []

    for candle in exit_candles or []:
        ok, reason, close_at_ms, close_value = _validate_m1_live_ws_candle(candle, symbol)
        if not ok or close_at_ms is None or close_value is None:
            rejected_candles.append({"reason": reason or "INVALID_CANDLE"})
            continue
        if close_at_ms in exact_closes and exact_closes[close_at_ms] != close_value:
            # Duas fontes/cópias discordantes para o mesmo fechamento:
            # não escolher arbitrariamente um preço para pontuar a previsão.
            ambiguous_closes.add(close_at_ms)
            exact_closes.pop(close_at_ms, None)
            rejected_candles.append({"reason": "CONFLICTING_TIMESTAMPS", "close_at_ms": close_at_ms})
            continue
        if close_at_ms not in ambiguous_closes:
            exact_closes[close_at_ms] = close_value

    pending = store.open_filter_observations(symbol=symbol)
    settled_count = 0
    pending_reasons: dict[int, str] = {}
    for obs in pending:
        if timeframe and obs.get("timeframe") != timeframe:
            continue
        obs_id = int(obs["id"])
        due_at_ms = int(obs["due_at_ms"])
        if int(now_ms) < due_at_ms:
            pending_reasons[obs_id] = "NOT_YET_DUE"
            continue
        if due_at_ms in ambiguous_closes:
            pending_reasons[obs_id] = "CONFLICTING_TIMESTAMPS"
            continue
        if due_at_ms not in exact_closes:
            pending_reasons[obs_id] = "MISSING_EXACT_LIVE_WS_CANDLE"
            continue
        direction = str(obs.get("direction") or "").upper()
        if direction not in ("COMPRA", "VENDA"):
            pending_reasons[obs_id] = "INVALID_DIRECTION"
            continue
        raw_entry = obs.get("entry_close")
        if isinstance(raw_entry, bool) or raw_entry is None:
            pending_reasons[obs_id] = "INVALID_ENTRY_CLOSE"
            continue
        try:
            entry = float(raw_entry)
        except (TypeError, ValueError, OverflowError):
            pending_reasons[obs_id] = "INVALID_ENTRY_CLOSE"
            continue
        if not math.isfinite(entry) or entry <= 0:
            pending_reasons[obs_id] = "INVALID_ENTRY_CLOSE"
            continue
        exit_val = exact_closes[due_at_ms]
        if exit_val == entry:
            result = "EMPATE"
            pnl = 0.0
        else:
            won = (obs["direction"] == "COMPRA" and exit_val > entry) or (
                obs["direction"] == "VENDA" and exit_val < entry
            )
            result = "WIN" if won else "LOSS"
            pnl = FIXED_STAKE * float(payout_rate) if won else -FIXED_STAKE
        updated = store.settle_filter_observation(
            obs_id,
            result=result,
            hypothetical_pnl=pnl,
            settled_at_ms=int(now_ms),
            exit_close=exit_val,
        )
        if updated is not False:
            settled_count += 1
        else:
            pending_reasons[obs_id] = "ALREADY_SETTLED_CONCURRENTLY"

    return {
        "settled_count": settled_count,
        "pending_count": len(pending_reasons),
        "pending_reasons": pending_reasons,
        "rejected_candles": rejected_candles,
    }


def settle_due_filter_observations(
    store,
    *,
    symbol: str,
    exit_candles: list,
    now_ms: int,
    timeframe: str | None = None,
    payout_rate: float = ASSUMED_PAYOUT_RATE,
) -> int:
    """Liquida somente no candle M1 LIVE_WS íntegro que fecha no vencimento exato."""
    if not exit_candles:
        return 0
    detail = settle_due_filter_observations_detailed(
        store,
        symbol=symbol,
        exit_candles=exit_candles,
        now_ms=now_ms,
        timeframe=timeframe,
        payout_rate=payout_rate,
    )
    return int(detail["settled_count"])

def _metrics(rows: list[dict]) -> dict[str, Any]:
    settled = [r for r in rows if r.get("result") in ("WIN", "LOSS", "EMPATE")]
    wins = sum(1 for r in settled if r["result"] == "WIN")
    losses = sum(1 for r in settled if r["result"] == "LOSS")
    ties = sum(1 for r in settled if r["result"] == "EMPATE")
    total = len(settled)
    directional_total = wins + losses
    pnl = sum(float(r.get("hypothetical_pnl") or 0.0) for r in settled)
    directional_accuracy = (wins / directional_total) if directional_total > 0 else None
    tie_rate = (ties / total) if total > 0 else None
    expectancy = (pnl / total) if total > 0 else None
    return {
        "trades": total,
        "pending": len(rows) - total,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "directional_trades": directional_total,
        "directional_accuracy": None if directional_accuracy is None else round(directional_accuracy, 4),
        # Compatibilidade: win_rate agora representa acerto direcional, sem empates.
        "win_rate": None if directional_accuracy is None else round(directional_accuracy, 4),
        "tie_rate": None if tie_rate is None else round(tie_rate, 4),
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
    observation_only = [r for r in rows if r.get("stage") == "OBSERVATION_ONLY"]
    before_m = _metrics(directional)
    after_m = _metrics(entered)
    vetoed_m = _metrics(vetoed)
    return {
        "before_filters": before_m,
        "after_filters": after_m,
        "vetoed_shadow": vetoed_m,
        "observation_only": _metrics(observation_only),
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
    sample_limit = 2000
    rows, total_observations = store.filter_observations_with_count(limit=sample_limit)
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
    loss_audits = [
        build_individual_loss_audit(r).to_dict()
        for r in rows
        if str(r.get("result") or r.get("outcome") or "").strip().upper() == "LOSS"
    ]
    prospective_buckets = separate_signal_and_execution_buckets(rows)
    return {
        "statistical_seal": STATISTICAL_SEAL,
        "payout_seal": ASSUMED_PAYOUT_LABEL,
        "holdout": HOLDOUT,
        "governance": governance_snapshot(),
        "summary": overall,
        "observation_history": {
            "total_records": total_observations,
            "sampled_records": len(rows),
            "sample_limit": sample_limit,
            "truncated": total_observations > len(rows),
            "ordering": "newest_first",
        },
        "before_filters": overall["before_filters"],
        "after_filters": overall["after_filters"],
        "vetoed_shadow": overall["vetoed_shadow"],
        "observation_only": overall["observation_only"],
        "observation_metrics": {
            "is_real_execution": False,
            "real_orders": 0,
            "observation_only": overall["observation_only"],
            "vetoed_shadow": overall["vetoed_shadow"],
        },
        "executed_trade_metrics": {
            "is_real_execution": False,
            "real_orders": 0,
            "paper_entered": overall["after_filters"],
        },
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
        "individual_loss_audits": loss_audits,
        "prospective_buckets": prospective_buckets,
        "prospective_readiness": {
            "REAL_ORDERS": REAL_ORDERS_LIMIT,
            "LIVE_EXECUTION": LIVE_EXECUTION_MODE,
            "HOLDOUT": HOLDOUT_STATUS,
            "live_collection_enabled": LIVE_COLLECTION_ENABLED,
        },
    }
