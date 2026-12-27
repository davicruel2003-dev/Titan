"""Otimização de consenso e abstenção sem votação artificial — Ciclo 68 (TITAN VISION AI).

Combina critérios verificáveis e não redundantes:
- Probabilidade calibrada (p_up, p_down, p_tie) e expectativa líquida (net_ev)
- Qualidade dos dados e sincronização (candles_valid, sync_guard_ok, feed_delay_ms)
- Contexto multitemporal causal (mtf_confluence_score)
- Regime de mercado e volatilidade (regime_label, vol_instability_prob)
- Incerteza (entropia normalizada)

Inclui detector explícito de colapso de cobertura (COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK)
para impedir aprovação por WR artificialmente alto em amostras minúsculas.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .probabilistic_forecast import compute_net_ev, normalized_entropy_3
from .stats import wilson_interval

MIN_USEFUL_COVERAGE = 0.02
MIN_USEFUL_SAMPLE = 50


def evaluate_principled_consensus(
    *,
    p_up: float,
    p_down: float,
    p_tie: float = 0.0,
    candles_valid: bool = True,
    sync_guard_ok: bool = True,
    feed_delay_ms: float = 0.0,
    max_feed_delay_ms: float = 15_000.0,
    mtf_confluence_score: float | None = None,
    regime_label: str = "UNKNOWN",
    vol_instability_prob: float | None = None,
    p_insufficient_move: float | None = None,
    payout: float = 0.80,
    cost_rate: float = 0.0,
    min_net_ev: float = 0.0,
    max_uncertainty: float = 0.92,
    max_vol_instability: float = 0.75,
    max_p_insufficient_move: float = 0.65,
    min_mtf_alignment: float = -0.25,
) -> dict[str, Any]:
    """Avaliação determinística e fail-closed de consenso sem votação artificial."""
    vetoes: list[str] = []

    if not candles_valid:
        vetoes.append("INVALID_CANDLES")
    if not sync_guard_ok:
        vetoes.append("SYNC_GUARD_BLOCK")
    if not math.isfinite(feed_delay_ms) or feed_delay_ms < 0.0 or feed_delay_ms > max_feed_delay_ms:
        vetoes.append("FEED_DELAY_EXCEEDED")

    if not (math.isfinite(p_up) and math.isfinite(p_down) and math.isfinite(p_tie)):
        vetoes.append("NON_FINITE_PROBABILITIES")
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "vetoes": vetoes,
            "net_ev": None,
            "uncertainty": 1.0,
        }

    s = float(p_up) + float(p_down) + float(p_tie)
    if s <= 0.0 or p_up < 0.0 or p_down < 0.0 or p_tie < 0.0:
        vetoes.append("INVALID_SIMPLEX")
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "vetoes": vetoes,
            "net_ev": None,
            "uncertainty": 1.0,
        }

    pu, pd, pt = float(p_up) / s, float(p_down) / s, float(p_tie) / s
    unc = normalized_entropy_3(pu, pd, pt)
    ev_c = compute_net_ev(pu, pd, pt, "COMPRA", payout=payout, cost_rate=cost_rate)
    ev_v = compute_net_ev(pu, pd, pt, "VENDA", payout=payout, cost_rate=cost_rate)

    if ev_c >= ev_v:
        cand_dir = "COMPRA"
        cand_ev = ev_c
    else:
        cand_dir = "VENDA"
        cand_ev = ev_v

    if cand_ev <= float(min_net_ev):
        vetoes.append("NON_POSITIVE_NET_EV")
    if unc > float(max_uncertainty):
        vetoes.append("HIGH_UNCERTAINTY")
    if str(regime_label).upper() in {"CHOP", "CHAOTIC", "HIGH_VOL_CHOP", "INVALID"}:
        vetoes.append("UNFAVORABLE_REGIME")
    if vol_instability_prob is not None and math.isfinite(vol_instability_prob) and float(vol_instability_prob) > float(max_vol_instability):
        vetoes.append("VOLATILITY_INSTABILITY_VETO")
    if p_insufficient_move is not None and math.isfinite(p_insufficient_move) and float(p_insufficient_move) > float(max_p_insufficient_move):
        vetoes.append("INSUFFICIENT_MOVE_RISK")
    if mtf_confluence_score is not None and math.isfinite(mtf_confluence_score):
        signed_mtf = float(mtf_confluence_score) if cand_dir == "COMPRA" else -float(mtf_confluence_score)
        if signed_mtf < float(min_mtf_alignment):
            vetoes.append("MTF_DIVERGENCE_VETO")

    allow = len(vetoes) == 0
    return {
        "decision": cand_dir if allow else "AGUARDAR",
        "allow": allow,
        "vetoes": vetoes,
        "net_ev": round(cand_ev, 6),
        "uncertainty": round(unc, 6),
        "p_up": round(pu, 6),
        "p_down": round(pd, 6),
        "p_tie": round(pt, 6),
    }


def evaluate_coverage_tradeoff(
    p_up: np.ndarray,
    y_true: np.ndarray,
    *,
    thresholds: tuple[float, ...] = (0.50, 0.52, 0.54, 0.5556, 0.57, 0.60),
    payout: float = 0.80,
    cost_rate: float = 0.0,
) -> list[dict[str, Any]]:
    """Mede conjuntamente cobertura, assertividade, IC 95% Wilson, EV líquido e colapso de cobertura."""
    p = np.asarray(p_up, dtype=float)
    y = np.asarray(y_true, dtype=int)
    ok = np.isfinite(p) & ((y == 0) | (y == 1))
    p = p[ok]
    y = y[ok]
    n_total = len(p)
    rows: list[dict[str, Any]] = []
    for tau in thresholds:
        mask = (p >= tau) | (p <= (1.0 - tau))
        n_sel = int(np.sum(mask))
        cov = float(n_sel / n_total) if n_total > 0 else 0.0
        if n_sel == 0:
            rows.append({
                "threshold": tau,
                "n_total": n_total,
                "n_signals": 0,
                "coverage": 0.0,
                "win_rate": None,
                "wilson_low": None,
                "wilson_high": None,
                "ev80": None,
                "coverage_collapse_flag": True,
                "warning": "COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK",
            })
            continue
        preds = (p[mask] >= 0.5).astype(int)
        wins = int(np.sum(preds == y[mask]))
        wr = float(wins / n_sel)
        lo, hi = wilson_interval(wins, n_sel)
        ev = wr * payout - (1.0 - wr) - cost_rate
        collapse = (cov < MIN_USEFUL_COVERAGE) or (n_sel < MIN_USEFUL_SAMPLE)
        rows.append({
            "threshold": tau,
            "n_total": n_total,
            "n_signals": n_sel,
            "coverage": round(cov, 6),
            "win_rate": round(wr, 6),
            "wilson_low": round(float(lo), 6),
            "wilson_high": round(float(hi), 6),
            "ev80": round(float(ev), 6),
            "coverage_collapse_flag": collapse,
            "warning": "COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK" if collapse else None,
        })
    return rows
