"""Frente U — Auditoria de Oportunidades Economicamente Viáveis, Horizonte Adaptativo e Eficiência de Custos.

Módulo estritamente de pesquisa, auditoria econômica e verificação causal para o TITAN VISION AI.
Não cria novos indicadores, não cria recomendações operacionais ou ordens, não habilita influência
preditiva de R1-R5, não altera o contrato operacional e preserva integralmente todas as travas.

DECISION = AGUARDAR.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from app.front_t_incremental_predictive_audit import (
    BASELINE_FEATURE_NAMES,
    BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
    DEV_CUTOFF_MS,
    SUPPORTED_DOMAINS,
    apply_bh_fdr_and_bonferroni,
    assemble_matrix,
    extract_all_causal_features,
    load_pre_cutoff_futures_datasets,
    moving_block_bootstrap_ci,
    purged_walk_forward_oos_predictions,
    verify_zero_future_leakage,
)

# ---------------------------------------------------------------------------
# Travas inegociáveis da Frente U
# ---------------------------------------------------------------------------
FRONT_U_LOCK_STATE: dict[str, Any] = {
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_COLLECTION_ENABLED": False,
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "predictive_influence_authorized": False,
    "can_override_operational_contract": False,
    "can_change_decision_from_aguardar": False,
    "DECISION": "AGUARDAR",
}

HORIZONS_MINUTES: tuple[tuple[str, int], ...] = (
    ("M1", 1),
    ("M2", 2),
    ("M3", 3),
    ("M5", 5),
    ("M10", 10),
    ("M15", 15),
    ("M30", 30),
    ("H1", 60),
)

DELAYS_BARS: tuple[int, ...] = (0, 1, 2)

# Pares pré-registrados de barreiras (alvo_bps, stop_bps) — definidos ANTES da avaliação
PREREGISTERED_BARRIERS: tuple[dict[str, Any], ...] = (
    {"id": "SYM_15_15", "tp_bps": 15.0, "sl_bps": 15.0, "ratio": 1.0, "kind": "SYMMETRIC_REFERENCE"},
    {"id": "ASYM_15_10", "tp_bps": 15.0, "sl_bps": 10.0, "ratio": 1.5, "kind": "ASYMMETRIC"},
    {"id": "ASYM_20_10", "tp_bps": 20.0, "sl_bps": 10.0, "ratio": 2.0, "kind": "ASYMMETRIC"},
    {"id": "ASYM_30_15", "tp_bps": 30.0, "sl_bps": 15.0, "ratio": 2.0, "kind": "ASYMMETRIC"},
    {"id": "ASYM_50_25", "tp_bps": 50.0, "sl_bps": 25.0, "ratio": 2.0, "kind": "ASYMMETRIC"},
)

BARRIER_HORIZONS: tuple[tuple[str, int], ...] = (
    ("M5", 5),
    ("M10", 10),
    ("M15", 15),
    ("M30", 30),
    ("H1", 60),
)

BINANCE_FUTURES_TAKER_ENTRY_BPS = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS / 2.0  # 4.0 bps
BINANCE_FUTURES_TAKER_EXIT_BPS = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS / 2.0   # 4.0 bps
BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS = 10.0  # 5.0 + 5.0 bps (VIP0 atualizada)


# ---------------------------------------------------------------------------
# Seção 4: Especificação rigorosa de custos por domínio (KNOWN / ESTIMATED / UNKNOWN)
# ---------------------------------------------------------------------------
def build_domain_cost_model_catalog() -> dict[str, dict[str, Any]]:
    """Separa explicitamente custos conhecidos, estimados e desconhecidos por domínio.

    Regra inegociável: custo desconhecido NUNCA é tratado como zero.
    """
    return {
        "CRYPTO_FUTURES": {
            "domain": "CRYPTO_FUTURES",
            "venue_reference": "Binance USD-M Futures (Public Data Vision pré-holdout 2024-01 / 2024-03)",
            "components": {
                "entry_fee_bps": {
                    "value": BINANCE_FUTURES_TAKER_ENTRY_BPS,
                    "classification": "KNOWN",
                    "note": "Tabela VIP0 taker histórica (0,04% por perna); sensibilidade 0,05% (5,0 bps) também avaliada.",
                },
                "exit_fee_bps": {
                    "value": BINANCE_FUTURES_TAKER_EXIT_BPS,
                    "classification": "KNOWN",
                    "note": "Tabela VIP0 taker histórica (0,04% por perna); roundtrip = 8,0 bps (sensibilidade = 10,0 bps).",
                },
                "spread_l1_bps": {
                    "value": "OBSERVED_PER_BAR_BOOKTICKER",
                    "classification": "KNOWN",
                    "note": "Spread L1 real observado barra a barra via Binance bookTicker pré-holdout.",
                },
                "slippage_bps": {
                    "value": None,
                    "classification": "UNKNOWN",
                    "note": "Sem profundidade L2+ nem recibos reais de preenchimento; NUNCA tratado como zero.",
                },
                "observable_bar_delay_cost": {
                    "value": "MEASURED_D0_D1_D2",
                    "classification": "KNOWN",
                    "note": "Atraso de 0, 1 e 2 barras M1 medido diretamente nos preços de fechamento reais.",
                },
                "sub_bar_latency_ms_cost": {
                    "value": None,
                    "classification": "UNKNOWN",
                    "note": "Latência de rede/matching sub-minuto não observada em barras M1.",
                },
                "funding_rate_bps": {
                    "value": None,
                    "classification": "ESTIMATED",
                    "note": "Aplicável apenas se posição cruzar janela de 8h (horizontes <= H1 são intradia; não assumido zero se cruzar 00/08/16 UTC).",
                },
            },
            "known_cost_floor_formula": "entry_fee_bps (4.0) + exit_fee_bps (4.0) + spread_l1_bps (real)",
            "total_cost_completeness": "PARTIALLY_KNOWN",
            "can_declare_full_economic_viability_without_slippage": False,
        },
        "CRYPTO_SPOT": {
            "domain": "CRYPTO_SPOT",
            "components": {
                "entry_fee_bps": {"value": 10.0, "classification": "KNOWN", "note": "VIP0 spot taker padrão (0,10%)."},
                "exit_fee_bps": {"value": 10.0, "classification": "KNOWN", "note": "VIP0 spot taker padrão (0,10%)."},
                "spread_l1_bps": {"value": None, "classification": "UNKNOWN", "note": "Sem bookTicker L1 pré-cutoff acoplado."},
                "slippage_bps": {"value": None, "classification": "UNKNOWN", "note": "Sem L2+ nem fills reais."},
                "latency_cost": {"value": None, "classification": "UNKNOWN", "note": "Sem telemetria de execução real."},
            },
            "total_cost_completeness": "DATA_BLOCKED",
            "can_declare_full_economic_viability_without_slippage": False,
        },
        "FX_SPOT": {
            "domain": "FX_SPOT",
            "components": {
                "entry_fee_bps": {"value": None, "classification": "UNKNOWN", "note": "Comissão/markup depende da contraparte."},
                "exit_fee_bps": {"value": None, "classification": "UNKNOWN", "note": "Comissão/markup depende da contraparte."},
                "spread_l1_bps": {"value": None, "classification": "UNKNOWN", "note": "Sem histórico real L1 pré-cutoff."},
                "slippage_bps": {"value": None, "classification": "UNKNOWN", "note": "Sem dados de execução real."},
                "swap_rollover_bps": {"value": None, "classification": "UNKNOWN", "note": "Não observável sem broker."},
            },
            "total_cost_completeness": "DATA_BLOCKED",
            "can_declare_full_economic_viability_without_slippage": False,
        },
        "CONVENTIONAL_OTHER": {
            "domain": "CONVENTIONAL_OTHER",
            "components": {
                "entry_fee_bps": {"value": None, "classification": "UNKNOWN", "note": "Sem tabela de bolsa/corretora vinculada."},
                "exit_fee_bps": {"value": None, "classification": "UNKNOWN", "note": "Sem tabela de bolsa/corretora vinculada."},
                "spread_l1_bps": {"value": None, "classification": "UNKNOWN", "note": "Sem book L1 real pré-cutoff."},
                "slippage_bps": {"value": None, "classification": "UNKNOWN", "note": "Sem profundidade L2+."},
                "taxes_and_emoluments": {"value": None, "classification": "UNKNOWN", "note": "Não disponíveis."},
            },
            "total_cost_completeness": "DATA_BLOCKED",
            "can_declare_full_economic_viability_without_slippage": False,
        },
        "XGLOBAL_OTC": {
            "domain": "XGLOBAL_OTC",
            "components": {
                "entry_fee_bps": {"value": None, "classification": "UNKNOWN", "note": "Dependência XGlobal desabilitada (XGLOBAL_DEPENDENCY_ENABLED=False)."},
                "exit_fee_bps": {"value": None, "classification": "UNKNOWN", "note": "Payout/spread OTC real não auditado em OHLCV sincronizado."},
                "spread_l1_bps": {"value": None, "classification": "UNKNOWN", "note": "Sem book L1 independente."},
                "slippage_bps": {"value": None, "classification": "UNKNOWN", "note": "Sem execução real."},
            },
            "total_cost_completeness": "DATA_BLOCKED",
            "can_declare_full_economic_viability_without_slippage": False,
        },
    }


# ---------------------------------------------------------------------------
# Seção 9: Métricas descritivas futuras (documentação apenas, NÃO sinais)
# ---------------------------------------------------------------------------
FUTURE_DESCRIPTIVE_METRICS_CATALOG: list[dict[str, Any]] = [
    {
        "metric_id": "known_cost_floor_bps",
        "label": "Piso de Custo Conhecido (bps)",
        "description": "Soma da taxa taker conhecida (entrada + saída) com o spread L1 observado.",
        "operational_signal": False,
        "can_trigger_order": False,
    },
    {
        "metric_id": "cost_completeness_status",
        "label": "Completude de Custos",
        "description": "Badge explícito (COMPLETE / PARTIALLY_KNOWN / DATA_BLOCKED) indicando presença de custos UNKNOWN (como slippage).",
        "operational_signal": False,
        "can_trigger_order": False,
    },
    {
        "metric_id": "historical_move_to_cost_ratio",
        "label": "Razão Magnitude Histórica / Custo Conhecido",
        "description": "Relação entre mediana de |retorno| no horizonte e o piso de custo conhecido (descritivo de volatilidade, não direcional).",
        "operational_signal": False,
        "can_trigger_order": False,
    },
    {
        "metric_id": "historical_mfe_mae_envelope",
        "label": "Envelope Histórico MFE / MAE (bps)",
        "description": "Percentis históricos de excursão favorável e adversa por horizonte para contexto de risco.",
        "operational_signal": False,
        "can_trigger_order": False,
    },
    {
        "metric_id": "horizon_sample_adequacy",
        "label": "Adequação Amostral do Horizonte",
        "description": "Contagem de janelas não-sobrepostas disponíveis no histórico pré-holdout para o horizonte selecionado.",
        "operational_signal": False,
        "can_trigger_order": False,
    },
]


# ---------------------------------------------------------------------------
# Auxiliares estatísticos
# ---------------------------------------------------------------------------
def _safe_skew_kurtosis(arr: np.ndarray) -> tuple[float, float]:
    a = arr[np.isfinite(arr)]
    if len(a) < 4:
        return 0.0, 0.0
    mu = float(np.mean(a))
    sd = float(np.std(a))
    if sd <= 1e-12:
        return 0.0, 0.0
    z = (a - mu) / sd
    skew = float(np.mean(z ** 3))
    kurt = float(np.mean(z ** 4) - 3.0)
    return round(skew, 4), round(kurt, 4)


def _safe_autocorr_lag1(arr: np.ndarray) -> float:
    a = arr[np.isfinite(arr)]
    if len(a) < 10:
        return 0.0
    x = a[:-1]
    y = a[1:]
    sx = float(np.std(x))
    sy = float(np.std(y))
    if sx <= 1e-12 or sy <= 1e-12:
        return 0.0
    return round(float(np.corrcoef(x, y)[0, 1]), 4)


# ---------------------------------------------------------------------------
# Seção 3: Análise de Magnitude, MFE, MAE e Distribuição por Horizonte
# ---------------------------------------------------------------------------
def compute_horizon_magnitude_and_excursion(
    data: dict[str, np.ndarray],
    horizon_bars: int,
    *,
    delay: int = 0,
    signal_side: np.ndarray | None = None,
    valid_mask: np.ndarray | None = None,
) -> dict[str, Any]:
    """Calcula magnitude, distribuição de retornos, MFE, MAE e tempo até o movimento."""
    c = np.asarray(data["c"], dtype=np.float64)
    h = np.asarray(data["h"], dtype=np.float64)
    l = np.asarray(data["l"], dtype=np.float64)
    sp = np.asarray(data["spread_bps"], dtype=np.float64)
    n = len(c)

    max_t = n - delay - horizon_bars
    if max_t < 20:
        return {
            "status": "INSUFFICIENT_EVIDENCE",
            "n_samples": 0,
            "n_non_overlapping": 0,
        }

    idx = np.arange(max_t, dtype=np.int64)
    if valid_mask is not None:
        idx = idx[valid_mask[:max_t]]

    if len(idx) < 20:
        return {
            "status": "INSUFFICIENT_EVIDENCE",
            "n_samples": int(len(idx)),
            "n_non_overlapping": int(len(idx) // max(1, horizon_bars)),
        }

    entry_idx = idx + delay
    exit_idx = entry_idx + horizon_bars
    entry_p = c[entry_idx]
    exit_p = c[exit_idx]
    known_cost = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS + np.clip(sp[entry_idx], 0.0, 100.0)
    known_cost_10 = BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS + np.clip(sp[entry_idx], 0.0, 100.0)

    abs_move_price = np.abs(exit_p - entry_p)
    pct_move = abs_move_price / np.maximum(entry_p, 1e-12) * 100.0
    signed_ret_bps = (exit_p - entry_p) / np.maximum(entry_p, 1e-12) * 10_000.0
    abs_ret_bps = np.abs(signed_ret_bps)

    non_ov_idx = np.arange(0, max_t, horizon_bars, dtype=np.int64)
    non_ov_entry = c[non_ov_idx + delay]
    non_ov_exit = c[non_ov_idx + delay + horizon_bars]
    non_ov_ret = (non_ov_exit - non_ov_entry) / np.maximum(non_ov_entry, 1e-12) * 10_000.0
    non_ov_abs = np.abs(non_ov_ret)

    m = len(idx)
    up_exc = np.zeros(m, dtype=np.float64)
    dn_exc = np.zeros(m, dtype=np.float64)
    bars_to_up = np.zeros(m, dtype=np.float64)
    bars_to_dn = np.zeros(m, dtype=np.float64)

    for j in range(m):
        e = int(entry_idx[j])
        ep = entry_p[j]
        win_h = h[e + 1 : e + horizon_bars + 1]
        win_l = l[e + 1 : e + horizon_bars + 1]
        hi_k = int(np.argmax(win_h))
        lo_k = int(np.argmin(win_l))
        up_exc[j] = max(0.0, (win_h[hi_k] - ep) / max(ep, 1e-12) * 10_000.0)
        dn_exc[j] = max(0.0, (ep - win_l[lo_k]) / max(ep, 1e-12) * 10_000.0)
        bars_to_up[j] = float(hi_k + 1)
        bars_to_dn[j] = float(lo_k + 1)

    skew, kurt = _safe_skew_kurtosis(signed_ret_bps)

    out: dict[str, Any] = {
        "status": "EVALUATED",
        "n_samples": int(m),
        "n_non_overlapping": int(len(non_ov_idx)),
        "sample_adequacy": "ADEQUATE" if len(non_ov_idx) >= 60 else "LIMITED_NON_OVERLAPPING_SAMPLE",
        "abs_move_price_mean": round(float(np.mean(abs_move_price)), 6),
        "abs_move_pct_mean": round(float(np.mean(pct_move)), 4),
        "abs_move_bps": {
            "mean": round(float(np.mean(abs_ret_bps)), 4),
            "median": round(float(np.median(abs_ret_bps)), 4),
            "p75": round(float(np.percentile(abs_ret_bps, 75)), 4),
            "p90": round(float(np.percentile(abs_ret_bps, 90)), 4),
            "p95": round(float(np.percentile(abs_ret_bps, 95)), 4),
            "std": round(float(np.std(abs_ret_bps)), 4),
        },
        "return_distribution_bps": {
            "mean": round(float(np.mean(signed_ret_bps)), 4),
            "std": round(float(np.std(signed_ret_bps)), 4),
            "skew": skew,
            "excess_kurtosis": kurt,
            "p05": round(float(np.percentile(signed_ret_bps, 5)), 4),
            "p25": round(float(np.percentile(signed_ret_bps, 25)), 4),
            "p50": round(float(np.percentile(signed_ret_bps, 50)), 4),
            "p75": round(float(np.percentile(signed_ret_bps, 75)), 4),
            "p95": round(float(np.percentile(signed_ret_bps, 95)), 4),
            "frac_abs_gt_known_cost_8bps": round(float(np.mean(abs_ret_bps > known_cost)), 4),
            "frac_abs_gt_known_cost_10bps": round(float(np.mean(abs_ret_bps > known_cost_10)), 4),
        },
        "known_cost_floor_bps": {
            "mean": round(float(np.mean(known_cost)), 4),
            "median": round(float(np.median(known_cost)), 4),
            "spread_l1_mean": round(float(np.mean(sp[entry_idx])), 4),
            "spread_l1_p95": round(float(np.percentile(sp[entry_idx], 95)), 4),
            "taker_roundtrip_bps": BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
            "slippage_status": "UNKNOWN",
        },
        "unconditional_excursion_bps": {
            "up_mean": round(float(np.mean(up_exc)), 4),
            "up_median": round(float(np.median(up_exc)), 4),
            "down_mean": round(float(np.mean(dn_exc)), 4),
            "down_median": round(float(np.median(dn_exc)), 4),
        },
        "temporal_persistence_non_overlapping": {
            "autocorr_signed_ret_lag1": _safe_autocorr_lag1(non_ov_ret),
            "autocorr_abs_ret_lag1": _safe_autocorr_lag1(non_ov_abs),
        },
    }

    if signal_side is not None:
        side = np.asarray(signal_side[idx], dtype=np.float64)
        fav_move = side * signed_ret_bps
        net_8 = fav_move - known_cost
        net_10 = fav_move - known_cost_10
        mfe = np.where(side >= 0.0, up_exc, dn_exc)
        mae = np.where(side >= 0.0, dn_exc, up_exc)
        bars_mfe = np.where(side >= 0.0, bars_to_up, bars_to_dn)
        bars_mae = np.where(side >= 0.0, bars_to_dn, bars_to_up)

        bl = max(20, 2 * horizon_bars)
        boot_8 = moving_block_bootstrap_ci(net_8, block_len=bl, n_boot=1000)
        boot_10 = moving_block_bootstrap_ci(net_10, block_len=bl, n_boot=1000)
        boot_gross = moving_block_bootstrap_ci(fav_move, block_len=bl, n_boot=1000)

        out["signal_conditioned"] = {
            "n_oos": int(m),
            "gross_wr": round(float(np.mean(fav_move > 0.0)), 4),
            "net_wr_8bps": round(float(np.mean(net_8 > 0.0)), 4),
            "favorable_move_mean_bps": round(float(np.mean(fav_move[fav_move > 0.0])) if np.any(fav_move > 0.0) else 0.0, 4),
            "adverse_move_mean_bps": round(float(np.mean(-fav_move[fav_move < 0.0])) if np.any(fav_move < 0.0) else 0.0, 4),
            "gross_ev_bps": boot_gross["mean"],
            "gross_ev_lcb_95": boot_gross["lcb_95"],
            "net_ev_bps": boot_8["mean"],
            "net_ev_lcb_95": boot_8["lcb_95"],
            "net_ev_ucb_95": boot_8["ucb_95"],
            "net_ev_p_value": boot_8["p_value"],
            "net_ev_10bps_sensitivity": boot_10["mean"],
            "net_ev_10bps_lcb_95": boot_10["lcb_95"],
            "mfe_bps": {
                "mean": round(float(np.mean(mfe)), 4),
                "median": round(float(np.median(mfe)), 4),
                "p75": round(float(np.percentile(mfe, 75)), 4),
                "p90": round(float(np.percentile(mfe, 90)), 4),
            },
            "mae_bps": {
                "mean": round(float(np.mean(mae)), 4),
                "median": round(float(np.median(mae)), 4),
                "p75": round(float(np.percentile(mae, 75)), 4),
                "p90": round(float(np.percentile(mae, 90)), 4),
            },
            "mfe_to_mae_ratio_median": round(float(np.median(mfe) / max(np.median(mae), 1e-6)), 4),
            "bars_to_mfe_median": round(float(np.median(bars_mfe)), 2),
            "bars_to_mfe_mean": round(float(np.mean(bars_mfe)), 2),
            "bars_to_mae_median": round(float(np.median(bars_mae)), 2),
            "frac_mfe_gt_known_cost": round(float(np.mean(mfe > known_cost)), 4),
        }

    return out


# ---------------------------------------------------------------------------
# Seção 5: Oportunidades Assimétricas (Triple-Barrier Causal Conservador)
# ---------------------------------------------------------------------------
def evaluate_asymmetric_barrier_oos(
    data: dict[str, np.ndarray],
    signal_side: np.ndarray,
    valid_mask: np.ndarray,
    *,
    horizon_bars: int,
    tp_bps: float,
    sl_bps: float,
    delay: int = 0,
) -> dict[str, Any]:
    """Avalia barreira assimétrica TP/SL até o horizonte h com regra intra-barra conservadora."""
    c = np.asarray(data["c"], dtype=np.float64)
    h = np.asarray(data["h"], dtype=np.float64)
    l = np.asarray(data["l"], dtype=np.float64)
    sp = np.asarray(data["spread_bps"], dtype=np.float64)
    n = len(c)

    max_t = n - delay - horizon_bars
    if max_t < 20:
        return {"status": "INSUFFICIENT_EVIDENCE", "n_oos": 0}

    idx = np.arange(max_t, dtype=np.int64)
    idx = idx[valid_mask[:max_t]]
    m = len(idx)
    if m < 20:
        return {"status": "INSUFFICIENT_EVIDENCE", "n_oos": int(m)}

    gross_pnl = np.zeros(m, dtype=np.float64)
    net_pnl = np.zeros(m, dtype=np.float64)
    bars_to_hit = np.zeros(m, dtype=np.float64)
    hit_tp = 0
    hit_sl = 0
    hit_timeout = 0

    for j in range(m):
        t = int(idx[j])
        e = t + delay
        ep = c[e]
        side = float(signal_side[t])
        cost = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS + float(np.clip(sp[e], 0.0, 100.0))

        resolved = False
        for k in range(1, horizon_bars + 1):
            hi_k = h[e + k]
            lo_k = l[e + k]
            if side >= 0.0:
                fav_k = (hi_k - ep) / max(ep, 1e-12) * 10_000.0
                adv_k = (ep - lo_k) / max(ep, 1e-12) * 10_000.0
            else:
                fav_k = (ep - lo_k) / max(ep, 1e-12) * 10_000.0
                adv_k = (hi_k - ep) / max(ep, 1e-12) * 10_000.0

            if adv_k >= sl_bps:
                gross_pnl[j] = -sl_bps
                net_pnl[j] = -sl_bps - cost
                bars_to_hit[j] = float(k)
                hit_sl += 1
                resolved = True
                break
            if fav_k >= tp_bps:
                gross_pnl[j] = tp_bps
                net_pnl[j] = tp_bps - cost
                bars_to_hit[j] = float(k)
                hit_tp += 1
                resolved = True
                break

        if not resolved:
            ret_h = side * (c[e + horizon_bars] - ep) / max(ep, 1e-12) * 10_000.0
            gross_pnl[j] = ret_h
            net_pnl[j] = ret_h - cost
            bars_to_hit[j] = float(horizon_bars)
            hit_timeout += 1

    bl = max(20, 2 * horizon_bars)
    boot = moving_block_bootstrap_ci(net_pnl, block_len=bl, n_boot=1000)
    decided = hit_tp + hit_sl
    p_tp_before_sl = float(hit_tp / decided) if decided > 0 else 0.0

    return {
        "status": "EVALUATED",
        "n_oos": int(m),
        "tp_bps": tp_bps,
        "sl_bps": sl_bps,
        "hit_tp": int(hit_tp),
        "hit_sl": int(hit_sl),
        "hit_timeout": int(hit_timeout),
        "p_hit_tp_before_sl": round(p_tp_before_sl, 4),
        "p_hit_tp_total": round(float(hit_tp / m), 4),
        "p_hit_sl_total": round(float(hit_sl / m), 4),
        "p_timeout": round(float(hit_timeout / m), 4),
        "median_bars_to_resolution": round(float(np.median(bars_to_hit)), 2),
        "gross_ev_bps": round(float(np.mean(gross_pnl)), 4),
        "net_ev_bps": boot["mean"],
        "net_ev_lcb_95": boot["lcb_95"],
        "net_ev_ucb_95": boot["ucb_95"],
        "net_ev_p_value": boot["p_value"],
    }


# ---------------------------------------------------------------------------
# Seção 6: Condições e Regimes Existentes (sem novos indicadores)
# ---------------------------------------------------------------------------
def build_existing_regime_masks(feats: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Constrói máscaras causais usando exclusivamente features já existentes na Frente T."""
    eff = np.asarray(feats["reg_trend_efficiency_20"], dtype=np.float64)
    vol_code = np.asarray(feats["r4_regime_vol_code"], dtype=np.float64)
    sp_z = np.asarray(feats["dq_spread_z20"], dtype=np.float64)
    gap = np.asarray(feats["dq_gap_flag"], dtype=np.float64) == 1.0

    chop = np.isfinite(eff) & (eff < 0.25)
    trend = np.isfinite(eff) & (eff >= 0.35)
    high_vol = vol_code == 1.0
    low_vol = vol_code == -1.0
    wide_sp = np.isfinite(sp_z) & (sp_z > 1.0)
    tight_sp = np.isfinite(sp_z) & (sp_z <= 0.0)

    n = len(chop)
    regime_shift = np.zeros(n, dtype=bool)
    if n > 1:
        regime_shift[1:] = (chop[1:] != chop[:-1]) | (vol_code[1:] != vol_code[:-1])

    persistence = np.zeros(n, dtype=bool)
    if n > 2:
        persistence[2:] = trend[2:] & trend[1:-1] & trend[:-2]

    return {
        "R_CHOP": chop,
        "R_TREND": trend,
        "R_HIGH_VOL": high_vol,
        "R_LOW_VOL": low_vol,
        "R_WIDE_SPREAD": wide_sp,
        "R_TIGHT_SPREAD": tight_sp,
        "R_REGIME_SHIFT": regime_shift,
        "R_PERSISTENCE": persistence,
        "R_DATA_DISCONTINUITY": gap,
        "INT_TREND_AND_TIGHT_SPREAD": trend & tight_sp,
        "INT_HIGH_VOL_AND_TIGHT_SPREAD": high_vol & tight_sp,
    }


# ---------------------------------------------------------------------------
# Seção 7: Teste de Perturbação Futura (Zero Leakage)
# ---------------------------------------------------------------------------
def verify_front_u_zero_future_leakage(
    data: dict[str, np.ndarray],
    *,
    horizon_bars: int = 15,
    expected_step_ms: int = 60_000,
) -> dict[str, Any]:
    """Verifica MAX_ABS_DIFF = 0.0 nas features causais e nos regimes quando o futuro é adulterado."""
    base_check = verify_zero_future_leakage(data, expected_step_ms=expected_step_ms)
    n = len(data["c"])
    t_cut = n // 2
    feats_orig = extract_all_causal_features(
        data["t"], data["close_ts"], data["o"], data["h"], data["l"], data["c"], data["v"],
        data.get("spread_bps"), expected_step_ms=expected_step_ms,
    )
    pert = {k: np.array(v, copy=True) for k, v in data.items()}
    pert["c"][t_cut + 1 :] *= 1.45
    pert["h"][t_cut + 1 :] *= 1.65
    pert["l"][t_cut + 1 :] *= 0.55
    pert["v"][t_cut + 1 :] *= 4.0
    if "spread_bps" in pert:
        pert["spread_bps"][t_cut + 1 :] += 25.0

    feats_pert = extract_all_causal_features(
        pert["t"], pert["close_ts"], pert["o"], pert["h"], pert["l"], pert["c"], pert["v"],
        pert.get("spread_bps"), expected_step_ms=expected_step_ms,
    )
    reg_orig = build_existing_regime_masks(feats_orig)
    reg_pert = build_existing_regime_masks(feats_pert)

    max_reg_diff = 0.0
    for k in reg_orig:
        diff = float(np.max(np.abs(reg_orig[k][: t_cut + 1].astype(float) - reg_pert[k][: t_cut + 1].astype(float))))
        if diff > max_reg_diff:
            max_reg_diff = diff

    max_abs = max(float(base_check["max_abs_diff"]), max_reg_diff)
    return {
        "passed": bool(base_check["zero_leakage"] and max_reg_diff == 0.0),
        "max_abs_diff": max_abs,
        "feature_max_abs_diff": float(base_check["max_abs_diff"]),
        "regime_max_abs_diff": max_reg_diff,
        "t_cut": int(t_cut),
        "horizon_checked": int(horizon_bars),
    }


# ---------------------------------------------------------------------------
# Executor Completo da Auditoria Frente U (Reproduzível)
# ---------------------------------------------------------------------------
def run_full_front_u_audit(
    *,
    output_json_path: str | None = "/workspace/gb120-front-u-audit/results.json",
) -> dict[str, Any]:
    """Executa integralmente a auditoria econômica e de horizontes da Frente U."""
    datasets = load_pre_cutoff_futures_datasets()
    cost_models = build_domain_cost_model_catalog()

    leakage_checks: list[dict[str, Any]] = []
    for ds in datasets:
        chk = verify_front_u_zero_future_leakage(ds["data"], horizon_bars=15, expected_step_ms=60_000)
        chk["domain"] = ds["domain"]
        chk["symbol"] = ds["symbol"]
        chk["period"] = ds["period"]
        leakage_checks.append(chk)

    horizon_rows: list[dict[str, Any]] = []
    barrier_rows: list[dict[str, Any]] = []
    regime_rows: list[dict[str, Any]] = []

    for ds in datasets:
        data = ds["data"]
        c = data["c"]
        sp = data["spread_bps"]
        n = len(c)

        feats = extract_all_causal_features(
            data["t"], data["close_ts"], data["o"], data["h"], data["l"], c, data["v"],
            sp, expected_step_ms=60_000,
        )
        Xb = assemble_matrix(feats, BASELINE_FEATURE_NAMES)
        regime_masks = build_existing_regime_masks(feats)

        for h_name, h_bars in HORIZONS_MINUTES:
            purge = max(3, h_bars)
            embargo = max(5, h_bars)

            for delay in DELAYS_BARS:
                shift_end = delay + h_bars
                y_ret = np.full(n, np.nan, dtype=np.float64)
                if n > shift_end:
                    entry_p = c[delay : n - h_bars]
                    exit_p = c[shift_end:]
                    y_ret[: n - shift_end] = (exit_p - entry_p) / np.maximum(entry_p, 1e-12) * 10_000.0

                preds, oos_mask = purged_walk_forward_oos_predictions(
                    Xb, y_ret, n_folds=5, purge=purge, embargo=embargo, l2_reg=10.0,
                )
                valid_oos = oos_mask & np.isfinite(preds) & np.isfinite(y_ret)
                sig_side = np.where(preds >= 0.0, 1.0, -1.0)

                uncond = compute_horizon_magnitude_and_excursion(data, h_bars, delay=delay)
                cond = compute_horizon_magnitude_and_excursion(
                    data, h_bars, delay=delay, signal_side=sig_side, valid_mask=valid_oos,
                )

                sc = cond.get("signal_conditioned", {})
                horizon_rows.append(
                    {
                        "hypothesis_id": f"HOR_{ds['symbol']}_{ds['period']}_{h_name}_d{delay}",
                        "hypothesis_family": "HORIZON_DIRECTIONAL",
                        "domain": ds["domain"],
                        "symbol": ds["symbol"],
                        "period": ds["period"],
                        "horizon": h_name,
                        "horizon_minutes": h_bars,
                        "delay": delay,
                        "status": cond.get("status", "INSUFFICIENT_EVIDENCE"),
                        "n_samples_uncond": uncond.get("n_samples", 0),
                        "n_non_overlapping": uncond.get("n_non_overlapping", 0),
                        "sample_adequacy": uncond.get("sample_adequacy", "INSUFFICIENT"),
                        "abs_move_price_mean": uncond.get("abs_move_price_mean", 0.0),
                        "abs_move_pct_mean": uncond.get("abs_move_pct_mean", 0.0),
                        "abs_move_bps": uncond.get("abs_move_bps", {}),
                        "return_distribution_bps": uncond.get("return_distribution_bps", {}),
                        "known_cost_floor_bps": uncond.get("known_cost_floor_bps", {}),
                        "temporal_persistence_non_overlapping": uncond.get("temporal_persistence_non_overlapping", {}),
                        "signal_conditioned": sc,
                        "n_oos": sc.get("n_oos", 0),
                        "net_ev_bps": sc.get("net_ev_bps", 0.0),
                        "net_ev_lcb_95": sc.get("net_ev_lcb_95", -999.0),
                        "net_ev_p_value": sc.get("net_ev_p_value", 1.0),
                    }
                )

                if h_name in ("M5", "M10", "M15", "M30", "H1"):
                    for bar_spec in PREREGISTERED_BARRIERS:
                        bres = evaluate_asymmetric_barrier_oos(
                            data, sig_side, valid_oos,
                            horizon_bars=h_bars,
                            tp_bps=bar_spec["tp_bps"],
                            sl_bps=bar_spec["sl_bps"],
                            delay=delay,
                        )
                        barrier_rows.append(
                            {
                                "hypothesis_id": f"BAR_{bar_spec['id']}_{ds['symbol']}_{ds['period']}_{h_name}_d{delay}",
                                "hypothesis_family": "ASYMMETRIC_BARRIER",
                                "barrier_id": bar_spec["id"],
                                "barrier_kind": bar_spec["kind"],
                                "domain": ds["domain"],
                                "symbol": ds["symbol"],
                                "period": ds["period"],
                                "horizon": h_name,
                                "horizon_minutes": h_bars,
                                "delay": delay,
                                **bres,
                            }
                        )

                if h_name in ("M1", "M5", "M15", "M30", "H1") and delay in (0, 1):
                    cost_arr = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS + np.clip(sp, 0.0, 100.0)
                    for reg_name, rmask in regime_masks.items():
                        sub_ok = valid_oos & rmask
                        if delay > 0:
                            sub_ok[n - delay :] = False
                        n_sub = int(np.sum(sub_ok))
                        if n_sub < 30:
                            regime_rows.append(
                                {
                                    "hypothesis_id": f"REG_{reg_name}_{ds['symbol']}_{ds['period']}_{h_name}_d{delay}",
                                    "hypothesis_family": "REGIME_CONDITION",
                                    "regime": reg_name,
                                    "domain": ds["domain"],
                                    "symbol": ds["symbol"],
                                    "period": ds["period"],
                                    "horizon": h_name,
                                    "horizon_minutes": h_bars,
                                    "delay": delay,
                                    "status": "NO_OBSERVATIONS" if n_sub == 0 else "INSUFFICIENT_EVIDENCE",
                                    "n_oos": n_sub,
                                    "coverage": round(float(n_sub / max(1, int(np.sum(valid_oos)))), 4),
                                    "net_ev_bps": 0.0,
                                    "net_ev_lcb_95": -999.0,
                                    "net_ev_p_value": 1.0,
                                }
                            )
                            continue

                        idx_sub = np.where(sub_ok)[0]
                        net_sub = sig_side[idx_sub] * y_ret[idx_sub] - cost_arr[idx_sub + delay]
                        gross_sub = sig_side[idx_sub] * y_ret[idx_sub]
                        boot_sub = moving_block_bootstrap_ci(
                            net_sub, block_len=max(10, min(2 * h_bars, n_sub // 4)), n_boot=1000,
                        )
                        regime_rows.append(
                            {
                                "hypothesis_id": f"REG_{reg_name}_{ds['symbol']}_{ds['period']}_{h_name}_d{delay}",
                                "hypothesis_family": "REGIME_CONDITION",
                                "regime": reg_name,
                                "domain": ds["domain"],
                                "symbol": ds["symbol"],
                                "period": ds["period"],
                                "horizon": h_name,
                                "horizon_minutes": h_bars,
                                "delay": delay,
                                "status": "EVALUATED",
                                "n_oos": n_sub,
                                "coverage": round(float(n_sub / max(1, int(np.sum(valid_oos)))), 4),
                                "gross_wr": round(float(np.mean(gross_sub > 0.0)), 4),
                                "gross_ev_bps": round(float(np.mean(gross_sub)), 4),
                                "net_ev_bps": boot_sub["mean"],
                                "net_ev_lcb_95": boot_sub["lcb_95"],
                                "net_ev_ucb_95": boot_sub["ucb_95"],
                                "net_ev_p_value": boot_sub["p_value"],
                            }
                        )

    all_eval_rows: list[dict[str, Any]] = [
        r for r in (horizon_rows + barrier_rows + regime_rows) if r.get("status") == "EVALUATED"
    ]
    p_vals = [float(r.get("net_ev_p_value", 1.0)) for r in all_eval_rows]
    bh_flags, bonf_flags = apply_bh_fdr_and_bonferroni(p_vals, alpha=0.05)

    for row, bh, bonf in zip(all_eval_rows, bh_flags, bonf_flags):
        row["bh_fdr_pass"] = bool(bh)
        row["bonferroni_pass"] = bool(bonf)
        row["ev_lcb_95_gt_0"] = bool(float(row.get("net_ev_lcb_95", -999.0)) > 0.0)

    horizon_summary: list[dict[str, Any]] = []
    for h_name, h_bars in HORIZONS_MINUTES:
        sub = [r for r in horizon_rows if r["horizon"] == h_name and r["status"] == "EVALUATED"]
        sub_d0 = [r for r in sub if r["delay"] == 0]
        sub_d1 = [r for r in sub if r["delay"] == 1]
        sub_d2 = [r for r in sub if r["delay"] == 2]

        def _mean(xs: list[float]) -> float:
            return round(float(np.mean(xs)), 4) if xs else 0.0

        stable_assets = []
        for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
            c01 = [r for r in sub_d1 if r["symbol"] == sym and r["period"] == "2024-01" and r["ev_lcb_95_gt_0"]]
            c03 = [r for r in sub_d1 if r["symbol"] == sym and r["period"] == "2024-03" and r["ev_lcb_95_gt_0"]]
            if c01 and c03:
                stable_assets.append(sym)

        bh_cnt = sum(1 for r in sub if r.get("bh_fdr_pass"))
        bonf_cnt = sum(1 for r in sub if r.get("bonferroni_pass"))
        lcb_cnt = sum(1 for r in sub if r.get("ev_lcb_95_gt_0"))

        horizon_summary.append(
            {
                "horizon": h_name,
                "horizon_minutes": h_bars,
                "cells_evaluated": len(sub),
                "min_non_overlapping_samples": min((r["n_non_overlapping"] for r in sub_d0), default=0),
                "max_non_overlapping_samples": max((r["n_non_overlapping"] for r in sub_d0), default=0),
                "abs_move_bps_median_avg": _mean([r["abs_move_bps"]["median"] for r in sub_d0]),
                "abs_move_bps_mean_avg": _mean([r["abs_move_bps"]["mean"] for r in sub_d0]),
                "abs_move_bps_p90_avg": _mean([r["abs_move_bps"]["p90"] for r in sub_d0]),
                "frac_abs_gt_known_cost_8bps": _mean([r["return_distribution_bps"]["frac_abs_gt_known_cost_8bps"] for r in sub_d0]),
                "known_cost_floor_mean_bps": _mean([r["known_cost_floor_bps"]["mean"] for r in sub_d0]),
                "mfe_median_bps_d0": _mean([r["signal_conditioned"]["mfe_bps"]["median"] for r in sub_d0]),
                "mae_median_bps_d0": _mean([r["signal_conditioned"]["mae_bps"]["median"] for r in sub_d0]),
                "bars_to_mfe_median_d0": _mean([r["signal_conditioned"]["bars_to_mfe_median"] for r in sub_d0]),
                "autocorr_signed_ret_lag1": _mean([r["temporal_persistence_non_overlapping"]["autocorr_signed_ret_lag1"] for r in sub_d0]),
                "autocorr_abs_ret_lag1": _mean([r["temporal_persistence_non_overlapping"]["autocorr_abs_ret_lag1"] for r in sub_d0]),
                "gross_wr_d0": _mean([r["signal_conditioned"]["gross_wr"] for r in sub_d0]),
                "net_ev_bps_d0": _mean([r["net_ev_bps"] for r in sub_d0]),
                "net_ev_bps_d1": _mean([r["net_ev_bps"] for r in sub_d1]),
                "net_ev_bps_d2": _mean([r["net_ev_bps"] for r in sub_d2]),
                "max_net_ev_lcb_95": round(max((r["net_ev_lcb_95"] for r in sub), default=-999.0), 4),
                "cells_lcb_gt_0": lcb_cnt,
                "cells_bh_fdr_pass": bh_cnt,
                "cells_bonferroni_pass": bonf_cnt,
                "stable_both_periods_d1_assets": stable_assets,
                "verdict": "REJECTED" if (len(stable_assets) == 0 or bonf_cnt == 0) else "CANDIDATE_PENDING_SLIPPAGE",
            }
        )

    barrier_summary: list[dict[str, Any]] = []
    for bar_spec in PREREGISTERED_BARRIERS:
        bid = bar_spec["id"]
        sub = [r for r in barrier_rows if r["barrier_id"] == bid and r.get("status") == "EVALUATED"]
        sub_d0 = [r for r in sub if r["delay"] == 0]
        sub_d1 = [r for r in sub if r["delay"] == 1]
        sub_d2 = [r for r in sub if r["delay"] == 2]

        stable_pairs = []
        for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
            for h_name, _ in BARRIER_HORIZONS:
                c01 = [r for r in sub_d1 if r["symbol"] == sym and r["horizon"] == h_name and r["period"] == "2024-01" and r.get("ev_lcb_95_gt_0")]
                c03 = [r for r in sub_d1 if r["symbol"] == sym and r["horizon"] == h_name and r["period"] == "2024-03" and r.get("ev_lcb_95_gt_0")]
                if c01 and c03:
                    stable_pairs.append(f"{sym}_{h_name}")

        barrier_summary.append(
            {
                "barrier_id": bid,
                "tp_bps": bar_spec["tp_bps"],
                "sl_bps": bar_spec["sl_bps"],
                "ratio": bar_spec["ratio"],
                "cells_evaluated": len(sub),
                "p_hit_tp_before_sl_d0": round(float(np.mean([r["p_hit_tp_before_sl"] for r in sub_d0])), 4) if sub_d0 else 0.0,
                "p_timeout_d0": round(float(np.mean([r["p_timeout"] for r in sub_d0])), 4) if sub_d0 else 0.0,
                "net_ev_bps_d0": round(float(np.mean([r["net_ev_bps"] for r in sub_d0])), 4) if sub_d0 else 0.0,
                "net_ev_bps_d1": round(float(np.mean([r["net_ev_bps"] for r in sub_d1])), 4) if sub_d1 else 0.0,
                "net_ev_bps_d2": round(float(np.mean([r["net_ev_bps"] for r in sub_d2])), 4) if sub_d2 else 0.0,
                "max_net_ev_lcb_95": round(max((r["net_ev_lcb_95"] for r in sub), default=-999.0), 4),
                "cells_lcb_gt_0": sum(1 for r in sub if r.get("ev_lcb_95_gt_0")),
                "cells_bh_fdr_pass": sum(1 for r in sub if r.get("bh_fdr_pass")),
                "cells_bonferroni_pass": sum(1 for r in sub if r.get("bonferroni_pass")),
                "stable_both_periods_d1": stable_pairs,
                "verdict": "REJECTED" if len(stable_pairs) == 0 else "CANDIDATE_PENDING_SLIPPAGE",
            }
        )

    regime_summary: list[dict[str, Any]] = []
    all_reg_names = sorted({r["regime"] for r in regime_rows})
    for reg_name in all_reg_names:
        sub = [r for r in regime_rows if r["regime"] == reg_name and r.get("status") == "EVALUATED"]
        sub_all = [r for r in regime_rows if r["regime"] == reg_name]
        sub_d0 = [r for r in sub if r["delay"] == 0]
        sub_d1 = [r for r in sub if r["delay"] == 1]

        stable_pairs = []
        for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
            for h_name in ("M1", "M5", "M15", "M30", "H1"):
                c01 = [r for r in sub_d1 if r["symbol"] == sym and r["horizon"] == h_name and r["period"] == "2024-01" and r.get("ev_lcb_95_gt_0")]
                c03 = [r for r in sub_d1 if r["symbol"] == sym and r["horizon"] == h_name and r["period"] == "2024-03" and r.get("ev_lcb_95_gt_0")]
                if c01 and c03:
                    stable_pairs.append(f"{sym}_{h_name}")

        regime_summary.append(
            {
                "regime": reg_name,
                "cells_total": len(sub_all),
                "cells_evaluated": len(sub),
                "mean_coverage": round(float(np.mean([r["coverage"] for r in sub])), 4) if sub else 0.0,
                "net_ev_bps_d0": round(float(np.mean([r["net_ev_bps"] for r in sub_d0])), 4) if sub_d0 else 0.0,
                "net_ev_bps_d1": round(float(np.mean([r["net_ev_bps"] for r in sub_d1])), 4) if sub_d1 else 0.0,
                "max_net_ev_lcb_95": round(max((r["net_ev_lcb_95"] for r in sub), default=-999.0), 4),
                "cells_lcb_gt_0": sum(1 for r in sub if r.get("ev_lcb_95_gt_0")),
                "cells_bh_fdr_pass": sum(1 for r in sub if r.get("bh_fdr_pass")),
                "cells_bonferroni_pass": sum(1 for r in sub if r.get("bonferroni_pass")),
                "stable_both_periods_d1": stable_pairs,
                "verdict": "NO_OBSERVATIONS" if len(sub) == 0 else ("REJECTED" if len(stable_pairs) == 0 else "CANDIDATE_PENDING_SLIPPAGE"),
            }
        )

    total_hypotheses_tested = len(all_eval_rows)
    total_lcb_gt_0 = sum(1 for r in all_eval_rows if r.get("ev_lcb_95_gt_0"))
    total_bh_pass = sum(1 for r in all_eval_rows if r.get("bh_fdr_pass"))
    total_bonf_pass = sum(1 for r in all_eval_rows if r.get("bonferroni_pass"))

    approved_families: list[dict[str, Any]] = []
    rejected_families: list[dict[str, Any]] = []

    for item in horizon_summary:
        rec = {
            "family": "HORIZON",
            "id": item["horizon"],
            "verdict": item["verdict"],
            "net_ev_bps_d0": item["net_ev_bps_d0"],
            "net_ev_bps_d1": item["net_ev_bps_d1"],
            "net_ev_bps_d2": item["net_ev_bps_d2"],
            "max_net_ev_lcb_95": item["max_net_ev_lcb_95"],
            "cells_bh_fdr_pass": item["cells_bh_fdr_pass"],
            "cells_bonferroni_pass": item["cells_bonferroni_pass"],
            "stable_both_periods_d1": item["stable_both_periods_d1_assets"],
        }
        (approved_families if item["verdict"] != "REJECTED" else rejected_families).append(rec)

    for item in barrier_summary:
        rec = {
            "family": "ASYMMETRIC_BARRIER",
            "id": item["barrier_id"],
            "verdict": item["verdict"],
            "net_ev_bps_d0": item["net_ev_bps_d0"],
            "net_ev_bps_d1": item["net_ev_bps_d1"],
            "net_ev_bps_d2": item["net_ev_bps_d2"],
            "max_net_ev_lcb_95": item["max_net_ev_lcb_95"],
            "cells_bh_fdr_pass": item["cells_bh_fdr_pass"],
            "cells_bonferroni_pass": item["cells_bonferroni_pass"],
            "stable_both_periods_d1": item["stable_both_periods_d1"],
        }
        (approved_families if item["verdict"] != "REJECTED" else rejected_families).append(rec)

    for item in regime_summary:
        rec = {
            "family": "REGIME_CONDITION",
            "id": item["regime"],
            "verdict": item["verdict"],
            "net_ev_bps_d0": item["net_ev_bps_d0"],
            "net_ev_bps_d1": item["net_ev_bps_d1"],
            "max_net_ev_lcb_95": item["max_net_ev_lcb_95"],
            "cells_bh_fdr_pass": item["cells_bh_fdr_pass"],
            "cells_bonferroni_pass": item["cells_bonferroni_pass"],
            "stable_both_periods_d1": item["stable_both_periods_d1"],
        }
        (approved_families if item["verdict"] not in ("REJECTED", "NO_OBSERVATIONS") else rejected_families).append(rec)

    domain_status: dict[str, dict[str, Any]] = {
        "CRYPTO_FUTURES": {
            "status": "INSUFFICIENT_EVIDENCE_NO_NET_EDGE",
            "datasets_used": len(datasets),
            "total_m1_bars": sum(ds["n_bars_m1"] for ds in datasets),
            "assets": sorted({ds["symbol"] for ds in datasets}),
            "periods": sorted({ds["period"] for ds in datasets}),
            "horizons_evaluated": [h for h, _ in HORIZONS_MINUTES],
            "cost_completeness": "PARTIALLY_KNOWN",
            "unknown_costs": ["slippage_bps", "sub_bar_latency_ms_cost"],
            "economically_viable_opportunities_found": 0 if len(approved_families) == 0 else len(approved_families),
            "decision": "AGUARDAR",
        },
        "CRYPTO_SPOT": {
            "status": "DATA_BLOCKED",
            "reason": "Sem bookTicker L1 real pré-holdout nem slippage L2+ mensurável; custos bloqueados.",
            "decision": "AGUARDAR",
        },
        "FX_SPOT": {
            "status": "DATA_BLOCKED",
            "reason": "Sem histórico real L1 pré-holdout nem tabela de custos/comissões de contraparte.",
            "decision": "AGUARDAR",
        },
        "CONVENTIONAL_OTHER": {
            "status": "DATA_BLOCKED",
            "reason": "Sem feed L1 real pré-holdout nem tabela de custos/emolumentos.",
            "decision": "AGUARDAR",
        },
        "XGLOBAL_OTC": {
            "status": "DATA_BLOCKED",
            "reason": "XGLOBAL_DEPENDENCY_ENABLED=False; sem OHLCV sincronizado nem custos/payouts auditáveis.",
            "decision": "AGUARDAR",
        },
    }

    by_asset_horizon: list[dict[str, Any]] = []
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
        for h_name, h_bars in HORIZONS_MINUTES:
            sub0 = [r for r in horizon_rows if r["symbol"] == sym and r["horizon"] == h_name and r["delay"] == 0 and r["status"] == "EVALUATED"]
            sub1 = [r for r in horizon_rows if r["symbol"] == sym and r["horizon"] == h_name and r["delay"] == 1 and r["status"] == "EVALUATED"]
            sub2 = [r for r in horizon_rows if r["symbol"] == sym and r["horizon"] == h_name and r["delay"] == 2 and r["status"] == "EVALUATED"]
            by_asset_horizon.append(
                {
                    "domain": "CRYPTO_FUTURES",
                    "symbol": sym,
                    "horizon": h_name,
                    "horizon_minutes": h_bars,
                    "abs_move_median_bps": round(float(np.mean([r["abs_move_bps"]["median"] for r in sub0])), 4) if sub0 else 0.0,
                    "mfe_median_bps_d0": round(float(np.mean([r["signal_conditioned"]["mfe_bps"]["median"] for r in sub0])), 4) if sub0 else 0.0,
                    "mae_median_bps_d0": round(float(np.mean([r["signal_conditioned"]["mae_bps"]["median"] for r in sub0])), 4) if sub0 else 0.0,
                    "net_ev_bps_d0": round(float(np.mean([r["net_ev_bps"] for r in sub0])), 4) if sub0 else 0.0,
                    "net_ev_bps_d1": round(float(np.mean([r["net_ev_bps"] for r in sub1])), 4) if sub1 else 0.0,
                    "net_ev_bps_d2": round(float(np.mean([r["net_ev_bps"] for r in sub2])), 4) if sub2 else 0.0,
                    "max_lcb_95": round(max((r["net_ev_lcb_95"] for r in (sub0 + sub1 + sub2)), default=-999.0), 4),
                }
            )

    result: dict[str, Any] = {
        "audit": "FRONT_U_ECONOMIC_OPPORTUNITY_HORIZON_AUDIT",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "locks": FRONT_U_LOCK_STATE,
        "decision": "AGUARDAR",
        "dev_cutoff_ms": DEV_CUTOFF_MS,
        "supported_domains": list(SUPPORTED_DOMAINS),
        "cost_models": cost_models,
        "future_descriptive_metrics_catalog": FUTURE_DESCRIPTIVE_METRICS_CATALOG,
        "future_perturbation_checks": {
            "total": len(leakage_checks),
            "passed": sum(1 for c in leakage_checks if c["passed"]),
            "max_abs_diff": max((c["max_abs_diff"] for c in leakage_checks), default=0.0),
            "details": leakage_checks,
        },
        "horizon_summary": horizon_summary,
        "by_asset_horizon": by_asset_horizon,
        "barrier_summary": barrier_summary,
        "regime_summary": regime_summary,
        "domain_status": domain_status,
        "hypothesis_registry": {
            "total_evaluated_cells": total_hypotheses_tested,
            "cells_ev_lcb_95_gt_0": total_lcb_gt_0,
            "cells_bh_fdr_pass": total_bh_pass,
            "cells_bonferroni_pass": total_bonf_pass,
            "total_families": len(approved_families) + len(rejected_families),
            "approved_families_count": len(approved_families),
            "rejected_families_count": len(rejected_families),
            "approved_families": approved_families,
            "rejected_families": rejected_families,
        },
        "horizon_rows": horizon_rows,
        "barrier_rows": barrier_rows,
        "regime_rows": regime_rows,
    }

    if output_json_path is not None:
        out_p = Path(output_json_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    return result


if __name__ == "__main__":
    summary = run_full_front_u_audit()
    print(
        json.dumps(
            {
                "decision": summary["decision"],
                "leakage_passed": f"{summary['future_perturbation_checks']['passed']}/{summary['future_perturbation_checks']['total']}",
                "max_abs_diff": summary["future_perturbation_checks"]["max_abs_diff"],
                "hypothesis_registry": {
                    k: summary["hypothesis_registry"][k]
                    for k in (
                        "total_evaluated_cells",
                        "cells_ev_lcb_95_gt_0",
                        "cells_bh_fdr_pass",
                        "cells_bonferroni_pass",
                        "total_families",
                        "approved_families_count",
                        "rejected_families_count",
                    )
                },
            },
            indent=2,
        )
    )
