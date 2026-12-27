"""Módulo de Auditoria Forense de Dados, Metodologia e Autópsia de Erros (Ciclos 24 a 26 — TITAN VISION AI).

Princípios obrigatórios:
- Funções 100% puras e sem efeitos colaterais: NENHUM dado histórico é alterado silenciosamente.
- Separação estrita entre fatos objetivamente comprovados (`proven_facts`) e hipóteses (`hypotheses`).
- `causality_proven=False` e `is_real_execution=False` preservados em todas as autópsias.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np

ERROR_AUTOPSY_CATEGORIES: tuple[str, ...] = (
    "DIRECAO_INCORRETA",
    "ENTRADA_ATRASADA",
    "EXPIRACAO_INCORRETA",
    "CANDLE_INCONSISTENTE",
    "FALSO_ROMPIMENTO",
    "REVERSAO",
    "MERCADO_LATERAL",
    "REGIME_MAL_CLASSIFICADO",
    "PROBABILIDADE_EXCESSIVAMENTE_CONFIANTE",
    "FEED_ATRASADO",
    "FALHA_DE_INTEGRACAO",
    "ERRO_DE_CLASSIFICACAO_DO_RESULTADO",
)

ENGINEERING_FIXABLE_SET: frozenset[str] = frozenset({
    "ENTRADA_ATRASADA",
    "EXPIRACAO_INCORRETA",
    "CANDLE_INCONSISTENTE",
    "FEED_ATRASADO",
    "FALHA_DE_INTEGRACAO",
    "ERRO_DE_CLASSIFICACAO_DO_RESULTADO",
})

PREDICTIVE_LIMITATION_SET: frozenset[str] = frozenset({
    "DIRECAO_INCORRETA",
    "FALSO_ROMPIMENTO",
    "REVERSAO",
    "MERCADO_LATERAL",
    "REGIME_MAL_CLASSIFICADO",
    "PROBABILIDADE_EXCESSIVAMENTE_CONFIANTE",
})

_TIMEFRAME_MS: dict[str, int] = {
    "1m": 60_000,
    "m1": 60_000,
    "5m": 300_000,
    "m5": 300_000,
    "15m": 900_000,
    "m15": 900_000,
}


def _safe_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        x = float(val)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _safe_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float) and math.isfinite(val) and val.is_integer():
        return int(val)
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return int(s)
        except ValueError:
            return None
    return None


def _timeframe_to_ms(tf: Any) -> int | None:
    if not isinstance(tf, str):
        return None
    return _TIMEFRAME_MS.get(tf.strip().lower())


def audit_candle_series_forensics(
    open_time_ms: Sequence[int] | np.ndarray,
    o: Sequence[float] | np.ndarray,
    h: Sequence[float] | np.ndarray,
    l: Sequence[float] | np.ndarray,
    c: Sequence[float] | np.ndarray,
    v: Sequence[float] | np.ndarray | None = None,
    *,
    bar_ms: int = 60_000,
    m1_open_time_ms: Sequence[int] | np.ndarray | None = None,
    symbol: str | None = None,
) -> dict[str, Any]:
    """Audita integridade forense de candles M1/M5/M15 sem alterar nenhum dado de entrada."""
    if bar_ms <= 0:
        raise ValueError("bar_ms must be > 0")

    ts = np.asarray(open_time_ms, dtype=np.int64)
    oa = np.asarray(o, dtype=np.float64)
    ha = np.asarray(h, dtype=np.float64)
    la = np.asarray(l, dtype=np.float64)
    ca = np.asarray(c, dtype=np.float64)
    n = len(ts)
    if not (len(oa) == len(ha) == len(la) == len(ca) == n):
        raise ValueError("OHLC and timestamp arrays must have identical lengths")

    va = np.asarray(v, dtype=np.float64) if v is not None else None
    if va is not None and len(va) != n:
        raise ValueError("Volume array must have identical length to OHLC")

    if n == 0:
        return {
            "symbol": symbol,
            "bar_ms": int(bar_ms),
            "total_bars": 0,
            "duplicate_timestamps": 0,
            "out_of_order_timestamps": 0,
            "utc_misaligned_timestamps": 0,
            "gap_count": 0,
            "missing_bars_total": 0,
            "max_gap_bars": 0,
            "gap_samples": [],
            "non_finite_price_bars": 0,
            "non_positive_price_bars": 0,
            "invalid_ohlc_geometry_bars": 0,
            "zero_range_flat_bars": 0,
            "invalid_volume_bars": 0,
            "first_open_time_ms": None,
            "last_open_time_ms": None,
            "expected_contiguous_bars": 0,
            "completeness_ratio": 0.0,
            "htf_aggregation_audit": None,
            "inconsistencies_found": True,
            "original_data_modified": False,
        }

    diffs = np.diff(ts)
    duplicate_timestamps = int(np.sum(diffs == 0))
    out_of_order_timestamps = int(np.sum(diffs < 0))
    utc_misaligned_timestamps = int(np.sum((ts % bar_ms) != 0))

    gap_idx = np.where(diffs > bar_ms)[0]
    gap_count = int(len(gap_idx))
    missing_bars_list = [int(diffs[i] // bar_ms) - 1 for i in gap_idx]
    missing_bars_total = int(sum(max(0, m) for m in missing_bars_list))
    max_gap_bars = int(max(missing_bars_list)) if missing_bars_list else 0
    gap_samples = [
        {
            "prev_open_time_ms": int(ts[i]),
            "next_open_time_ms": int(ts[i + 1]),
            "missing_bars": int(diffs[i] // bar_ms) - 1,
            "delta_ms": int(diffs[i]),
        }
        for i in gap_idx[:10]
    ]

    finite_mask = np.isfinite(oa) & np.isfinite(ha) & np.isfinite(la) & np.isfinite(ca)
    non_finite_price_bars = int(np.sum(~finite_mask))

    pos_mask = finite_mask & (oa > 0.0) & (ha > 0.0) & (la > 0.0) & (ca > 0.0)
    non_positive_price_bars = int(np.sum(finite_mask & ~pos_mask))

    max_oc = np.maximum(oa, ca)
    min_oc = np.minimum(oa, ca)
    geom_bad = finite_mask & ((ha < max_oc - 1e-12) | (la > min_oc + 1e-12) | (ha < la - 1e-12))
    invalid_ohlc_geometry_bars = int(np.sum(geom_bad))

    zero_range_flat_bars = int(np.sum(finite_mask & (np.abs(ha - la) <= 1e-12)))

    invalid_volume_bars = 0
    if va is not None:
        invalid_volume_bars = int(np.sum((~np.isfinite(va)) | (va < 0.0)))

    first_ts = int(ts[0])
    last_ts = int(ts[-1])
    expected_contiguous_bars = (
        int((last_ts - first_ts) // bar_ms) + 1 if last_ts >= first_ts else n
    )
    completeness_ratio = float(n / expected_contiguous_bars) if expected_contiguous_bars > 0 else 0.0

    htf_audit: dict[str, Any] | None = None
    if m1_open_time_ms is not None and bar_ms > 60_000 and bar_ms % 60_000 == 0:
        m1_ts = np.asarray(m1_open_time_ms, dtype=np.int64)
        expected_m1 = int(bar_ms // 60_000)
        m1_buckets = (m1_ts // bar_ms) * bar_ms
        unique_buckets, counts = np.unique(m1_buckets, return_counts=True)
        count_map = {int(b): int(cnt) for b, cnt in zip(unique_buckets, counts)}

        complete_htf = 0
        incomplete_htf = 0
        overfull_htf = 0
        incomplete_samples: list[dict[str, Any]] = []
        for b_ts in ts:
            b_int = int(b_ts)
            cnt = count_map.get(b_int, 0)
            if cnt == expected_m1:
                complete_htf += 1
            elif cnt < expected_m1:
                incomplete_htf += 1
                if len(incomplete_samples) < 10:
                    incomplete_samples.append({
                        "htf_open_time_ms": b_int,
                        "m1_bars_present": cnt,
                        "expected_m1_bars": expected_m1,
                        "missing_m1_bars": expected_m1 - cnt,
                    })
            else:
                overfull_htf += 1
        htf_audit = {
            "expected_m1_per_bar": expected_m1,
            "complete_htf_bars": complete_htf,
            "incomplete_htf_bars": incomplete_htf,
            "overfull_htf_bars": overfull_htf,
            "incomplete_ratio": float(incomplete_htf / n) if n > 0 else 0.0,
            "incomplete_samples": incomplete_samples,
        }

    inconsistencies_found = any([
        duplicate_timestamps > 0,
        out_of_order_timestamps > 0,
        utc_misaligned_timestamps > 0,
        gap_count > 0,
        non_finite_price_bars > 0,
        non_positive_price_bars > 0,
        invalid_ohlc_geometry_bars > 0,
        invalid_volume_bars > 0,
        bool(htf_audit and (htf_audit["incomplete_htf_bars"] > 0 or htf_audit["overfull_htf_bars"] > 0)),
    ])

    return {
        "symbol": symbol,
        "bar_ms": int(bar_ms),
        "total_bars": int(n),
        "duplicate_timestamps": duplicate_timestamps,
        "out_of_order_timestamps": out_of_order_timestamps,
        "utc_misaligned_timestamps": utc_misaligned_timestamps,
        "gap_count": gap_count,
        "missing_bars_total": missing_bars_total,
        "max_gap_bars": max_gap_bars,
        "gap_samples": gap_samples,
        "non_finite_price_bars": non_finite_price_bars,
        "non_positive_price_bars": non_positive_price_bars,
        "invalid_ohlc_geometry_bars": invalid_ohlc_geometry_bars,
        "zero_range_flat_bars": zero_range_flat_bars,
        "invalid_volume_bars": invalid_volume_bars,
        "first_open_time_ms": first_ts,
        "last_open_time_ms": last_ts,
        "expected_contiguous_bars": expected_contiguous_bars,
        "completeness_ratio": round(completeness_ratio, 6),
        "htf_aggregation_audit": htf_audit,
        "inconsistencies_found": inconsistencies_found,
        "original_data_modified": False,
    }


def _recompute_binary_outcome(direction: str, entry_close: float, exit_close: float) -> str | None:
    d = direction.strip().upper()
    if d in ("COMPRA", "CALL", "BUY", "UP"):
        if exit_close > entry_close:
            return "WIN"
        if exit_close < entry_close:
            return "LOSS"
        return "TIE"
    if d in ("VENDA", "PUT", "SELL", "DOWN"):
        if exit_close < entry_close:
            return "WIN"
        if exit_close > entry_close:
            return "LOSS"
        return "TIE"
    return None


def verify_label_causality_and_settlement(
    records: Sequence[Mapping[str, Any]],
    *,
    payout: float = 0.80,
    max_entry_offset_ms: int = 5_000,
    max_settlement_delay_ms: int = 60_000,
) -> dict[str, Any]:
    """Audita correspondência decisão->entrada->expiração e recomputa WIN/LOSS/TIE sem mutar registros."""
    total = len(records)
    counts = {
        "WIN": 0,
        "LOSS": 0,
        "TIE": 0,
        "OTHER_OR_UNSETTLED": 0,
    }
    label_mismatches = 0
    pnl_mismatches = 0
    early_settlements = 0
    expiry_horizon_mismatches = 0
    mid_candle_entries = 0
    delayed_settlements = 0
    invalid_price_records = 0
    forecast_vs_observed_losses = 0
    anomalies: list[dict[str, Any]] = []

    for idx, rec in enumerate(records):
        rec_id = rec.get("id", idx)
        direction = str(rec.get("direction") or rec.get("signal") or "").strip().upper()
        recorded_result = str(rec.get("result") or rec.get("outcome") or "").strip().upper()
        if recorded_result in ("WIN", "LOSS", "TIE"):
            counts[recorded_result] += 1
        else:
            counts["OTHER_OR_UNSETTLED"] += 1

        entry_close = _safe_float(rec.get("entry_close"))
        exit_close = _safe_float(rec.get("exit_close"))
        hyp_pnl = _safe_float(rec.get("hypothetical_pnl"))
        decided_at = _safe_int(rec.get("decided_at_ms"))
        bucket_ms = _safe_int(rec.get("bucket_ms"))
        due_at = _safe_int(rec.get("due_at_ms"))
        settled_at = _safe_int(rec.get("settled_at_ms"))
        horizon = _safe_int(rec.get("horizon")) or 1
        tf_ms = _timeframe_to_ms(rec.get("timeframe"))

        rec_issues: list[str] = []

        if entry_close is None or entry_close <= 0 or (recorded_result in ("WIN", "LOSS", "TIE") and (exit_close is None or exit_close <= 0)):
            invalid_price_records += 1
            rec_issues.append("INVALID_ENTRY_OR_EXIT_PRICE")

        recomputed: str | None = None
        if entry_close is not None and exit_close is not None and entry_close > 0 and exit_close > 0:
            recomputed = _recompute_binary_outcome(direction, entry_close, exit_close)
            if recomputed is not None and recorded_result in ("WIN", "LOSS", "TIE"):
                if recomputed != recorded_result:
                    label_mismatches += 1
                    rec_issues.append(f"LABEL_MISMATCH:recorded={recorded_result},recomputed={recomputed}")
                expected_pnl = payout if recomputed == "WIN" else (-1.0 if recomputed == "LOSS" else 0.0)
                if hyp_pnl is not None and abs(hyp_pnl - expected_pnl) > 1e-6:
                    pnl_mismatches += 1
                    rec_issues.append(f"PNL_MISMATCH:recorded={hyp_pnl},expected={expected_pnl}")

        if decided_at is not None and bucket_ms is not None:
            entry_offset = decided_at - bucket_ms
            if entry_offset < 0 or (tf_ms is not None and entry_offset > max_entry_offset_ms):
                mid_candle_entries += 1
                rec_issues.append(f"MID_CANDLE_OR_OFFSET_ENTRY:offset_ms={entry_offset}")

        if decided_at is not None and due_at is not None and tf_ms is not None:
            expected_span = tf_ms * horizon
            actual_span = due_at - decided_at
            bucket_due_span = (due_at - bucket_ms) if bucket_ms is not None else None
            # Verifica se due_at corresponde a decided_at + tf*h ou bucket_ms + tf*(h+1)
            matches_decided = abs(actual_span - expected_span) <= 2_000
            matches_bucket = bucket_due_span is not None and abs(bucket_due_span - expected_span) <= 2_000
            if not (matches_decided or matches_bucket):
                expiry_horizon_mismatches += 1
                rec_issues.append(f"EXPIRY_SPAN_MISMATCH:actual_ms={actual_span},expected_ms={expected_span}")

        if due_at is not None and settled_at is not None:
            settle_delta = settled_at - due_at
            if settle_delta < 0:
                early_settlements += 1
                rec_issues.append(f"EARLY_SETTLEMENT:delta_ms={settle_delta}")
            elif settle_delta > max_settlement_delay_ms:
                delayed_settlements += 1
                rec_issues.append(f"DELAYED_SETTLEMENT:delta_ms={settle_delta}")

        if recorded_result == "LOSS":
            forecast_vs_observed_losses += 1

        if rec_issues:
            anomalies.append({
                "id": rec_id,
                "symbol": rec.get("symbol"),
                "timeframe": rec.get("timeframe"),
                "direction": direction,
                "recorded_result": recorded_result,
                "recomputed_result": recomputed,
                "issues": rec_issues,
            })

    return {
        "total_records": total,
        "outcome_counts": counts,
        "label_mismatches": label_mismatches,
        "pnl_mismatches": pnl_mismatches,
        "invalid_price_records": invalid_price_records,
        "mid_candle_entries": mid_candle_entries,
        "expiry_horizon_mismatches": expiry_horizon_mismatches,
        "early_settlements": early_settlements,
        "delayed_settlements": delayed_settlements,
        "forecast_vs_observed_losses": forecast_vs_observed_losses,
        "anomaly_record_count": len(anomalies),
        "anomalies": anomalies,
        "original_records_modified": False,
    }


def compute_exact_breakeven(payout: float = 0.80, cost: float = 0.0) -> dict[str, float]:
    """Calcula o breakeven matemático exato para opções binárias sob payout e custo."""
    p = _safe_float(payout)
    c = _safe_float(cost)
    if p is None or p <= 0.0:
        raise ValueError("payout must be a finite positive float")
    if c is None or c < 0.0:
        raise ValueError("cost must be a finite non-negative float")
    if p - c <= 0.0:
        raise ValueError("net payout (payout - cost) must be > 0")

    # Convenção A (custo cobrado em toda operação: ganho = payout - cost, perda = 1 + cost):
    # EV = WR * (payout - cost) - (1 - WR) * (1 + cost) = WR * (1 + payout) - (1 + cost) = 0
    be_additive = (1.0 + c) / (1.0 + p)
    # Convenção B (custo como redução do payout líquido: ganho = payout - cost, perda = 1):
    # EV = WR * (payout - cost) - (1 - WR) * 1 = 0
    be_haircut = 1.0 / (1.0 + p - c)

    return {
        "payout": float(p),
        "cost": float(c),
        "breakeven_wr_additive_cost": float(be_additive),
        "breakeven_wr_payout_haircut": float(be_haircut),
        "breakeven_pct_additive_cost": round(be_additive * 100.0, 4),
        "breakeven_pct_payout_haircut": round(be_haircut * 100.0, 4),
    }


def compute_effective_sample_size(
    outcomes_binary: Sequence[int | float] | np.ndarray,
    *,
    max_lag: int = 5,
) -> dict[str, Any]:
    """Mede autocorrelação serial (lag 1..max_lag) e tamanho amostral efetivo N_eff (Bartlett/Kish)."""
    arr = np.asarray(outcomes_binary, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    n = int(len(arr))
    if n < 3:
        return {
            "n_raw": n,
            "n_eff": float(n),
            "vif_nonnegative": 1.0,
            "vif_signed": 1.0,
            "acf": {},
        }

    mean = float(np.mean(arr))
    centered = arr - mean
    denom = float(np.dot(centered, centered))
    acf: dict[int, float] = {}
    eff_max_lag = min(int(max_lag), n - 2)
    if denom <= 1e-15:
        for k in range(1, eff_max_lag + 1):
            acf[k] = 0.0
        return {
            "n_raw": n,
            "n_eff": float(n),
            "vif_nonnegative": 1.0,
            "vif_signed": 1.0,
            "acf": acf,
        }

    vif_nonneg = 1.0
    vif_signed = 1.0
    for k in range(1, eff_max_lag + 1):
        r_k = float(np.dot(centered[:-k], centered[k:]) / denom)
        acf[k] = round(r_k, 6)
        weight = 1.0 - (k / n)
        vif_signed += 2.0 * weight * r_k
        if r_k > 0.0:
            vif_nonneg += 2.0 * weight * r_k

    vif_signed = max(0.1, vif_signed)
    n_eff = max(1.0, min(float(n), float(n) / vif_nonneg))
    return {
        "n_raw": n,
        "n_eff": round(n_eff, 2),
        "n_eff_ratio": round(n_eff / n, 6),
        "vif_nonnegative": round(vif_nonneg, 6),
        "vif_signed": round(vif_signed, 6),
        "acf": acf,
    }


def autopsy_prediction_error(
    record: Mapping[str, Any],
    *,
    entry_delay_threshold_ms: int = 5_000,
    feed_delay_threshold_ms: int = 1_500,
    settlement_delay_threshold_ms: int = 15_000,
    overconfidence_threshold: float = 0.60,
) -> dict[str, Any]:
    """Autópsia individual de erro nas 12 categorias do Ciclo 26, separando fatos comprovados de hipóteses."""
    direction = str(record.get("direction") or record.get("signal") or "").strip().upper()
    recorded_result = str(record.get("result") or record.get("outcome") or "").strip().upper()
    entry_close = _safe_float(record.get("entry_close"))
    exit_close = _safe_float(record.get("exit_close"))
    decided_at = _safe_int(record.get("decided_at_ms"))
    bucket_ms = _safe_int(record.get("bucket_ms"))
    due_at = _safe_int(record.get("due_at_ms"))
    settled_at = _safe_int(record.get("settled_at_ms"))
    horizon = _safe_int(record.get("horizon")) or 1
    tf_ms = _timeframe_to_ms(record.get("timeframe"))
    feed_delay_ms = _safe_float(record.get("feed_delay_ms"))

    p_dir = _safe_float(record.get("directional_probability"))
    if p_dir is None:
        p_dir = _safe_float(record.get("meta_label_score"))
    if p_dir is None:
        p_dir = _safe_float(record.get("confidence"))

    regime = str(record.get("regime_state") or record.get("regime") or "").strip().upper()
    stage = str(record.get("stage") or "").strip().upper()

    proven_facts: list[dict[str, Any]] = []
    hypotheses: list[dict[str, Any]] = []
    matched_categories: list[str] = []

    def _add_fact(cat: str, detail: str) -> None:
        if cat not in matched_categories:
            matched_categories.append(cat)
        proven_facts.append({"category": cat, "detail": detail, "evidence_type": "PROVEN_FACT"})

    def _add_hypothesis(cat: str, detail: str) -> None:
        if cat not in matched_categories:
            matched_categories.append(cat)
        hypotheses.append({
            "category": cat,
            "detail": detail,
            "evidence_type": "HYPOTHESIS",
            "causality_proven": False,
        })

    # 1. CANDLE_INCONSISTENTE (Fato comprovado)
    if (
        entry_close is None
        or entry_close <= 0.0
        or exit_close is None
        or exit_close <= 0.0
        or bool(record.get("candle_incomplete"))
        or bool(record.get("invalid_ohlc"))
    ):
        _add_fact(
            "CANDLE_INCONSISTENTE",
            "Preço de entrada/saída ausente, não finito/<=0 ou candle sinalizado como incompleto/inválido.",
        )

    # 2. ERRO_DE_CLASSIFICACAO_DO_RESULTADO & DIRECAO_INCORRETA (Fatos comprovados)
    recomputed: str | None = None
    if entry_close is not None and exit_close is not None and entry_close > 0 and exit_close > 0:
        recomputed = _recompute_binary_outcome(direction, entry_close, exit_close)
        if recomputed is not None and recorded_result in ("WIN", "LOSS", "TIE") and recomputed != recorded_result:
            _add_fact(
                "ERRO_DE_CLASSIFICACAO_DO_RESULTADO",
                f"Resultado gravado={recorded_result} diverge do recomputado={recomputed} (entry={entry_close}, exit={exit_close}).",
            )
        if recomputed == "LOSS" or recorded_result == "LOSS":
            move_pct = (exit_close - entry_close) / entry_close * 100.0
            _add_fact(
                "DIRECAO_INCORRETA",
                f"Direção prevista={direction}, movimento observado={move_pct:+.4f}% ({entry_close} -> {exit_close}).",
            )

    # 3. ENTRADA_ATRASADA (Fato comprovado)
    if decided_at is not None and bucket_ms is not None:
        entry_offset = decided_at - bucket_ms
        if entry_offset > entry_delay_threshold_ms or entry_offset < 0:
            _add_fact(
                "ENTRADA_ATRASADA",
                f"Decisão registrada com deslocamento de {entry_offset} ms em relação à abertura do bucket ({bucket_ms}).",
            )

    # 4. EXPIRACAO_INCORRETA (Fato comprovado)
    if due_at is not None and settled_at is not None and settled_at < due_at:
        _add_fact(
            "EXPIRACAO_INCORRETA",
            f"Liquidação antecipada: settled_at_ms ({settled_at}) < due_at_ms ({due_at}).",
        )
    elif decided_at is not None and due_at is not None and tf_ms is not None:
        expected_span = tf_ms * horizon
        actual_span = due_at - decided_at
        bucket_span = (due_at - bucket_ms) if bucket_ms is not None else None
        if abs(actual_span - expected_span) > 2_000 and (bucket_span is None or abs(bucket_span - expected_span) > 2_000):
            _add_fact(
                "EXPIRACAO_INCORRETA",
                f"Janela de expiração inconsistente: due-decided={actual_span} ms, esperado={expected_span} ms.",
            )

    # 5. FEED_ATRASADO (Fato comprovado)
    if feed_delay_ms is not None and feed_delay_ms > feed_delay_threshold_ms:
        _add_fact(
            "FEED_ATRASADO",
            f"Atraso de feed registrado de {feed_delay_ms:.1f} ms (> {feed_delay_threshold_ms} ms).",
        )
    elif due_at is not None and settled_at is not None and (settled_at - due_at) > settlement_delay_threshold_ms:
        _add_fact(
            "FEED_ATRASADO",
            f"Atraso de liquidação após expiração de {settled_at - due_at} ms (> {settlement_delay_threshold_ms} ms).",
        )

    # 6. FALHA_DE_INTEGRACAO (Fato comprovado)
    approved_flag = record.get("approved")
    should_abstain_flag = record.get("should_abstain")
    if (
        (should_abstain_flag is True and (approved_flag is True or direction in ("COMPRA", "VENDA")))
        or (stage.startswith("VETOED") and approved_flag is True)
        or bool(record.get("integration_error"))
    ):
        _add_fact(
            "FALHA_DE_INTEGRACAO",
            "Contradição entre estágio/abstenção e flag de aprovação ou erro explícito de integração.",
        )

    # 7..12 Hipóteses preditivas / de comportamento de mercado (NUNCA causalidade comprovada)
    if p_dir is not None and p_dir >= overconfidence_threshold and (recorded_result == "LOSS" or recomputed == "LOSS"):
        _add_hypothesis(
            "PROBABILIDADE_EXCESSIVAMENTE_CONFIANTE",
            f"Score/probabilidade={p_dir:.4f} >= {overconfidence_threshold:.2f} em evento LOSS (hipótese de sobreconfiança/descalibração).",
        )

    if bool(record.get("false_breakout_up")) or bool(record.get("false_breakout_down")) or bool(record.get("false_breakout")):
        _add_hypothesis(
            "FALSO_ROMPIMENTO",
            "Sinal ocorreu próximo a padrão de falso rompimento (hipótese não causal).",
        )

    if bool(record.get("reversal_pattern")) or (
        _safe_float(record.get("prev_bar_return")) is not None
        and entry_close is not None
        and exit_close is not None
        and entry_close > 0
        and ((exit_close - entry_close) * float(record["prev_bar_return"]) < 0)
    ):
        _add_hypothesis(
            "REVERSAO",
            "Movimento na expiração inverteu a direção da barra imediatamente anterior (hipótese de reversão).",
        )

    if "SIDEWAYS" in regime or "LATERAL" in regime or "RANGE" in regime or regime == "STABLE":
        _add_hypothesis(
            "MERCADO_LATERAL",
            f"Regime reportado={regime} compatível com ausência de tendência direcional clara (hipótese).",
        )

    mtf_score = _safe_float(record.get("mtf_score"))
    if (
        bool(record.get("regime_mismatch"))
        or (regime in ("STABLE", "TREND_LOW_VOL", "TREND_HIGH_VOL") and mtf_score is not None and mtf_score <= 0.40)
    ):
        _add_hypothesis(
            "REGIME_MAL_CLASSIFICADO",
            f"Possível desalinhamento entre regime={regime} e confluência MTF={mtf_score} (hipótese).",
        )

    eng_cats = [c for c in matched_categories if c in ENGINEERING_FIXABLE_SET]
    pred_cats = [c for c in matched_categories if c in PREDICTIVE_LIMITATION_SET]

    if recorded_result == "WIN" and recomputed == "WIN" and not eng_cats:
        primary = "NOT_AN_ERROR"
    elif eng_cats and pred_cats:
        primary = "MIXED"
    elif eng_cats:
        primary = "ENGINEERING_FIXABLE"
    elif pred_cats:
        primary = "PREDICTIVE_LIMITATION"
    else:
        primary = "UNCLASSIFIED"

    # Separação obrigatória em 4 níveis (Ciclo 35 / Seção 10):
    # fato_comprovado, hipotese, causa_provavel, causa_desconhecida (sem inventar causalidade)
    causa_provavel: list[dict[str, Any]] = []
    causa_desconhecida: list[dict[str, Any]] = []
    if eng_cats:
        for cat in eng_cats:
            causa_provavel.append({
                "category": cat,
                "detail": f"Defeito objetivo de engenharia observado ({cat}) contribuiu potencialmente para o erro.",
                "evidence_type": "PROBABLE_CAUSE",
                "causality_proven": False,
            })
    elif len(hypotheses) >= 2:
        causa_provavel.append({
            "category": hypotheses[0]["category"],
            "detail": f"Confluência de {len(hypotheses)} hipóteses de mercado/calibração sem defeito de engenharia.",
            "evidence_type": "PROBABLE_CAUSE",
            "causality_proven": False,
        })
    elif recorded_result == "LOSS" or recomputed == "LOSS":
        causa_desconhecida.append({
            "category": "CAUSA_DESCONHECIDA",
            "detail": "Nenhuma falha objetiva de engenharia ou padrão estrutural suficiente foi identificado; ruído estocástico não descartável.",
            "evidence_type": "UNKNOWN_CAUSE",
            "causality_proven": False,
        })

    return {
        "id": record.get("id"),
        "symbol": record.get("symbol"),
        "timeframe": record.get("timeframe"),
        "horizon": _safe_int(record.get("horizon")),
        "regime": regime or None,
        "model": record.get("model"),
        "direction": direction,
        "recorded_result": recorded_result,
        "recomputed_result": recomputed,
        "categories": matched_categories,
        "proven_facts": proven_facts,
        "hypotheses": hypotheses,
        "fato_comprovado": proven_facts,
        "hipotese": hypotheses,
        "causa_provavel": causa_provavel,
        "causa_desconhecida": causa_desconhecida,
        "engineering_fixable_categories": eng_cats,
        "predictive_limitation_categories": pred_cats,
        "primary_classification": primary,
        "causality_proven": False,
        "is_real_execution": False,
    }


def summarize_loss_autopsies_by_dimensions(
    autopsies: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Agrupa autópsias individuais de LOSS por ativo, timeframe, horizonte, regime e modelo."""
    dims = ("symbol", "timeframe", "horizon", "regime", "model")
    by_dim: dict[str, dict[str, dict[str, Any]]] = {d: {} for d in dims}
    total_facts = 0
    total_hyp = 0
    total_prob = 0
    total_unk = 0

    for item in autopsies:
        total_facts += len(item.get("fato_comprovado") or item.get("proven_facts") or [])
        total_hyp += len(item.get("hipotese") or item.get("hypotheses") or [])
        total_prob += len(item.get("causa_provavel") or [])
        total_unk += len(item.get("causa_desconhecida") or [])
        cats = list(item.get("categories") or [])
        prim = str(item.get("primary_classification") or "UNCLASSIFIED")
        for d in dims:
            val = item.get(d)
            key = str(val) if val is not None and str(val).strip() != "" else "UNKNOWN"
            bucket = by_dim[d].setdefault(key, {"count": 0, "primary": {}, "categories": {}})
            bucket["count"] += 1
            bucket["primary"][prim] = bucket["primary"].get(prim, 0) + 1
            for c in cats:
                bucket["categories"][c] = bucket["categories"].get(c, 0) + 1

    return {
        "total_autopsies": len(autopsies),
        "evidence_totals": {
            "fato_comprovado": total_facts,
            "hipotese": total_hyp,
            "causa_provavel": total_prob,
            "causa_desconhecida": total_unk,
        },
        "by_dimension": by_dim,
        "causality_proven": False,
        "is_real_execution": False,
    }
