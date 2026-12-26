"""TITAN VISION AI — Front J: Economic Feasibility Frontier, Predictive Horizons,
Latency Decay & Structural Limits.

100% offline, read-only, strictly independent from XGlobal, zero paid mandatory
dependencies, zero live orders, zero holdout access, zero synthetic data.
Composes cleanly on top of Front B/C/G/H/I engines without duplicating them.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

from .architecture_registry import extract_minimal_causal_features
from .front_b_predictive_intelligence import purged_walk_forward_splits
from .front_c_edge_discovery import _one_sided_pvalue_vs_breakeven
from .front_g_independent_edge_and_loss import (
    PROTECTED_FILES_SHA256,
    verify_protected_files_sha256,
)
from .frontier_signal_investigation import (
    apply_multiple_testing_corrections,
    moving_block_bootstrap_ev_lcb,
)
from .front_h_microstructure_orderflow import (
    BREAKEVEN_WIN_RATE_80,
    DEFAULT_PAYOUT,
    EPS,
    MARKET_CONVENTIONAL_OTHER,
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_FX_SPOT,
    MARKET_XGLOBAL_OTC,
    VALID_MARKETS,
    aggregate_microstructure_m1_to_timeframe,
    compute_microstructure_hypothesis_features,
    evaluate_market_cost_model,
    validate_market_isolation,
)
from .front_i_edge_persistence import (
    CAUSAL_REGIME_CATEGORIES,
    CausalMarketRegimeClassifier,
    audit_fronts_b_to_h_reproducibility,
    evaluate_front_i_loss_engine,
    evaluate_regime_threshold_stability_and_baseline_comparison,
    validate_dataset_chronological_integrity,
    validate_period_separation,
)
from .triple_barrier import causal_entry_volatility

# =====================================================================
# HARD-LOCKED GOVERNANCE CONSTANTS (NON-NEGOTIABLE — SECTION 1)
# =====================================================================

FRONT_J_MODE: str = "OFFLINE_ECONOMIC_FEASIBILITY_AND_HORIZONS_ONLY"
XGLOBAL_DEPENDENCY_ENABLED: bool = False
PAID_MANDATORY_DEPENDENCY: bool = False
REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
HOLDOUT: str = "FROZEN_AND_UNTOUCHED"
SYNTHETIC_DATA: str = "PROHIBITED"
MARTINGALE: str = "1.0x_HARD_BLOCKED"
OPERATIONAL_DECISION: str = "AGUARDAR"

# Strict modality separation (Section 3)
MODALITY_BINARY_DIRECTIONAL: str = "BINARY_DIRECTIONAL"
MODALITY_CONVENTIONAL_EXCHANGE: str = "CONVENTIONAL_EXCHANGE"
VALID_MODALITIES: frozenset[str] = frozenset({
    MODALITY_BINARY_DIRECTIONAL,
    MODALITY_CONVENTIONAL_EXCHANGE,
})

# Exact 5-way hypothesis classification (Section 11)
STATUS_PROMOTION_CANDIDATE: str = "PROMOTION_CANDIDATE"
STATUS_NOT_PROMOTED: str = "NOT_PROMOTED"
STATUS_NEGATIVE_EDGE: str = "NEGATIVE_EDGE"
STATUS_INSUFFICIENT_EVIDENCE: str = "INSUFFICIENT_EVIDENCE"
STATUS_DATA_BLOCKED: str = "DATA_BLOCKED"
VALID_HYPOTHESIS_STATUSES: frozenset[str] = frozenset({
    STATUS_PROMOTION_CANDIDATE,
    STATUS_NOT_PROMOTED,
    STATUS_NEGATIVE_EDGE,
    STATUS_INSUFFICIENT_EVIDENCE,
    STATUS_DATA_BLOCKED,
})

HORIZONS_DEFAULT: tuple[int, ...] = (1, 2, 3, 5, 10)
DELAY_BARS_DEFAULT: tuple[int, ...] = (0, 1, 2, 3)
ABSTENTION_THRESHOLDS_DEFAULT: tuple[float, ...] = (0.50, 0.52, 0.54, 0.56, 0.58, 0.60)
MIN_SAMPLE_FOR_PROMOTION: int = 200
MIN_SAMPLE_FOR_SLICE: int = 50


def guardrails_snapshot(repo_root: str | Path | None = None) -> dict[str, Any]:
    """Return all non-negotiable Front J security guardrails and SHA-256 status."""
    snap: dict[str, Any] = {
        "mode": FRONT_J_MODE,
        "XGLOBAL_DEPENDENCY_ENABLED": XGLOBAL_DEPENDENCY_ENABLED,
        "PAID_MANDATORY_DEPENDENCY": PAID_MANDATORY_DEPENDENCY,
        "REAL_ORDERS": REAL_ORDERS,
        "LIVE_EXECUTION": LIVE_EXECUTION,
        "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
        "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
        "HOLDOUT": HOLDOUT,
        "SYNTHETIC_DATA": SYNTHETIC_DATA,
        "MARTINGALE": MARTINGALE,
        "OPERATIONAL_DECISION": OPERATIONAL_DECISION,
    }
    if repo_root is not None:
        snap["protected_files_sha256"] = verify_protected_files_sha256(repo_root)
    return snap


# =====================================================================
# 1. CONSOLIDATED AUDIT OF FRONTS B-I (SECTION 2)
# =====================================================================

def audit_fronts_b_to_i_consolidated(
    audit_paths: Mapping[str, str | Path] | None = None,
    btc_book_2024_01_bars: Mapping[str, Any] | None = None,
    btc_book_2024_03_bars: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit existing Front B-I artifacts and independently reproduce H5 benchmarks."""
    default_paths: dict[str, Path] = {
        "front_b": Path("/workspace/gb101-front-b-audit/results.json"),
        "front_c": Path("/workspace/gb102-front-c-audit/results.json"),
        "front_d": Path("/workspace/gb103-front-d-audit/results.json"),
        "front_e": Path("/workspace/gb104-front-e-audit/results.json"),
        "front_f": Path("/workspace/gb105-front-f-audit/front_f_audit_results.json"),
        "front_g": Path("/workspace/gb106-front-g-audit/results.json"),
        "front_h": Path("/workspace/gb107-front-h-audit/results.json"),
        "front_i": Path("/workspace/gb108-front-i-audit/results.json"),
    }
    paths = {k: Path(v) for k, v in (audit_paths or default_paths).items()}
    base_b_to_h = audit_fronts_b_to_h_reproducibility(
        audit_paths={k: v for k, v in paths.items() if k != "front_i"},
        btc_book_2024_bars=btc_book_2024_01_bars,
    )

    front_i_entry: dict[str, Any] = {"exists": False, "path": str(paths.get("front_i", ""))}
    front_i_reported_btc_b: dict[str, Any] | None = None
    p_i = paths.get("front_i")
    if p_i is not None and p_i.exists():
        try:
            raw_i = json.loads(p_i.read_text(encoding="utf-8"))
            front_i_entry = {
                "exists": True,
                "path": str(p_i),
                "bytes": p_i.stat().st_size,
                "operational_decision": raw_i.get("operational_decision", "UNKNOWN"),
                "global_multiple_testing": raw_i.get("global_multiple_testing", {}),
                "summary": raw_i.get("summary", {}),
            }
            for ev in raw_i.get("evaluations", []):
                if ev.get("dataset_label") == "CRYPTO_FUTURES:BTCUSDT:PERIOD_B_2024_03" and ev.get("timeframe") == "M1":
                    front_i_reported_btc_b = ev.get("h5_persistence", {}).get("h5_default")
                    break
        except Exception as exc:
            front_i_entry = {"exists": True, "path": str(p_i), "parse_error": str(exc)}

    # Independent reproduction of Period B BTCUSDT H5 (h=1)
    period_b_repro: dict[str, Any] = {"executed": False}
    if btc_book_2024_03_bars is not None and bool(btc_book_2024_03_bars.get("has_book", False)):
        X_h5_b, _, _ = compute_microstructure_hypothesis_features(btc_book_2024_03_bars, "H5_LIQUIDITY_IMBALANCE")
        tgt = build_multi_horizon_targets(btc_book_2024_03_bars, horizon=1)
        wf = _purged_wf_binary_oos(
            X_h5_b,
            tgt["y_dir"],
            embargo=5,
            n_splits=4,
            min_train=200,
            c_reg=1.0,
        )
        n_oos = int(len(wf["oos_y"]))
        wr = float(np.mean((wf["oos_p"] >= 0.5) == (wf["oos_y"] >= 0.5))) if n_oos > 0 else 0.0
        auc = float(roc_auc_score(wf["oos_y"], wf["oos_p"])) if n_oos > 10 and len(np.unique(wf["oos_y"])) > 1 else 0.5
        period_b_repro = {
            "executed": True,
            "n_oos": n_oos,
            "reproduced_wr": round(wr, 6),
            "reproduced_auc": round(auc, 6),
            "front_i_reported_wr": round(float(front_i_reported_btc_b["win_rate"]), 6) if front_i_reported_btc_b else None,
            "front_i_reported_auc": round(float(front_i_reported_btc_b["auc"]), 6) if front_i_reported_btc_b else None,
            "wr_abs_diff": round(abs(wr - float(front_i_reported_btc_b["win_rate"])), 8) if front_i_reported_btc_b else None,
            "exact_reproduction": (
                abs(wr - float(front_i_reported_btc_b["win_rate"])) < 1e-6
                if front_i_reported_btc_b is not None
                else None
            ),
        }

    inventory = dict(base_b_to_h["fronts_inventory"])
    inventory["front_i"] = front_i_entry

    divergences = list(base_b_to_h["contract_and_methodology_divergences"]) + [
        "Front I evaluated 11 real Binance datasets (327.9M events, 453 hypotheses, 0 BH/FDR survivors, 0 promoted); H5 reproduced on BTCUSDT & ETHUSDT M1 across Period A (2024-01) and Period B (2024-03), failed to generalize on SOLUSDT, decayed on M5/M15, and remained net-negative after documented taker fees (-9.53 to -9.91 bps/trade).",
        "Front J extends Front I by separating binary payout breakeven from conventional exchange cost frontiers, evaluating multi-horizon targets (h=1,2,3,5,10) with horizon-aware purging/block-bootstrap, quantifying observed vs simulated execution latency decay, and measuring causal regime persistence/transitions.",
    ]

    data_dependencies = [
        "Binance Public Data Vision historical bookTicker was discontinued after March 2024 (2024-04-01 returns HTTP 404); therefore L1 order-book microstructure (H5, observed spread) is available only in 2024-01 and 2024-03 UM Futures windows, and is DATA_BLOCKED in 2026-12.",
        "Observed fill latency, maker queue position, and real slippage are NOT present in public historical datasets; only exchange bookTicker feed latency (event_time - transaction_time) is observed.",
        "XGlobal OTC historical feed is strictly excluded (XGLOBAL_DEPENDENCY_ENABLED = False); crypto results NEVER prove or imply OTC performance.",
    ]

    return {
        "artifacts": inventory,
        "front_h_h5_reproduction": base_b_to_h["h5_independent_reproduction"],
        "front_i_period_b_reproduction": period_b_repro,
        "divergences": divergences,
        "data_dependencies": data_dependencies,
        "prior_reports_treated_as_new_experiments": False,
    }


# =====================================================================
# 2. ECONOMIC FEASIBILITY FRONTIER (SECTION 3)
# =====================================================================

def validate_modality_separation(
    modality: str,
    *,
    binary_payout: float | None = None,
    exchange_cost_bps: float | None = None,
) -> dict[str, Any]:
    """Enforce strict separation between binary directional payout and exchange cost models."""
    if modality not in VALID_MODALITIES:
        raise ValueError(f"Invalid modality {modality!r}; must be one of {sorted(VALID_MODALITIES)}")
    if modality == MODALITY_CONVENTIONAL_EXCHANGE and binary_payout is not None:
        raise ValueError(
            "MODALITY_VIOLATION: binary_payout must NEVER be used as a substitute for "
            "conventional exchange trading costs."
        )
    if modality == MODALITY_BINARY_DIRECTIONAL and exchange_cost_bps is not None:
        raise ValueError(
            "MODALITY_VIOLATION: exchange_cost_bps belongs to CONVENTIONAL_EXCHANGE, "
            "not BINARY_DIRECTIONAL payout settlement."
        )
    return {
        "valid": True,
        "modality": modality,
        "binary_payout_used": binary_payout is not None,
        "exchange_cost_bps_used": exchange_cost_bps is not None,
    }


def compute_binary_directional_breakeven(
    payout: float = DEFAULT_PAYOUT,
    additional_cost_per_unit: float = 0.0,
) -> dict[str, float]:
    """Exact theoretical breakeven win rate for binary directional contracts.

    Contract hypotheses:
      - Stake per trade = 1.0 unit
      - Gain on WIN = +payout
      - Loss on LOSS = -1.0
      - Additional explicit friction/cost per trade = additional_cost_per_unit >= 0
      - EV(WR) = WR * payout - (1 - WR) * 1.0 - c = WR * (1 + payout) - (1 + c)
      - Breakeven: EV(WR) = 0  =>  WR_be = (1 + c) / (1 + payout)
      - At payout = 0.80, c = 0.0 => WR_be = 1 / 1.8 = 0.555555... (55.56%).
    """
    if payout <= 0.0 or payout > 2.0:
        raise ValueError(f"payout must be in (0, 2], got {payout}")
    if additional_cost_per_unit < 0.0:
        raise ValueError(f"additional_cost_per_unit must be >= 0, got {additional_cost_per_unit}")
    wr_be = (1.0 + additional_cost_per_unit) / (1.0 + payout)
    return {
        "payout": float(payout),
        "additional_cost_per_unit": float(additional_cost_per_unit),
        "win_return": float(payout - additional_cost_per_unit),
        "loss_return": float(-1.0 - additional_cost_per_unit),
        "breakeven_wr": float(wr_be),
        "breakeven_wr_pct": round(100.0 * wr_be, 4),
        "economically_feasible_under_100pct_wr": bool(wr_be < 1.0),
    }


def compute_binary_directional_ev(
    win_rate: float,
    payout: float = DEFAULT_PAYOUT,
    additional_cost_per_unit: float = 0.0,
) -> dict[str, float]:
    """Compute gross and net EV per unit stake for binary directional prediction."""
    if not (0.0 <= win_rate <= 1.0):
        raise ValueError(f"win_rate must be in [0, 1], got {win_rate}")
    be = compute_binary_directional_breakeven(payout=payout, additional_cost_per_unit=additional_cost_per_unit)
    gross_ev = win_rate * payout - (1.0 - win_rate) * 1.0
    net_ev = gross_ev - additional_cost_per_unit
    return {
        "win_rate": float(win_rate),
        "payout": float(payout),
        "additional_cost_per_unit": float(additional_cost_per_unit),
        "gross_ev_per_unit": float(gross_ev),
        "net_ev_per_unit": float(net_ev),
        "breakeven_wr": be["breakeven_wr"],
        "margin_above_breakeven_pp": round(100.0 * (win_rate - be["breakeven_wr"]), 4),
    }


def _min_wr_for_binary_ev_lcb95_positive(
    payout: float,
    additional_cost: float,
    n_trades: int,
    autocorr_inflation: float = 1.0,
    z_95: float = 1.6448536269514722,
) -> float | None:
    """Minimum WR such that one-sided 95% LCB of binary net EV is strictly > 0.

    Uses normal approximation with autocorrelation variance inflation factor >= 1.0:
      EV_net(p) - z_95 * sqrt(autocorr_inflation) * (1 + payout) * sqrt(p*(1-p)/n) > 0
    Solved via bisection on [WR_be, 1.0].
    """
    if n_trades <= 0:
        return None
    be = (1.0 + additional_cost) / (1.0 + payout)
    if be >= 1.0:
        return None

    def lcb(p: float) -> float:
        ev = p * (1.0 + payout) - (1.0 + additional_cost)
        se = math.sqrt(autocorr_inflation) * (1.0 + payout) * math.sqrt(max(p * (1.0 - p), 0.0) / n_trades)
        return ev - z_95 * se

    lo, hi = be, 1.0
    if lcb(hi) <= 0.0:
        return None
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if lcb(mid) > 0.0:
            hi = mid
        else:
            lo = mid
    return float(hi)


def compute_binary_directional_feasibility_frontier(
    payouts: Sequence[float] = (0.70, 0.75, 0.80, 0.85, 0.90),
    additional_costs: Sequence[float] = (0.0, 0.01, 0.02, 0.05),
    sample_sizes: Sequence[int] = (100, 250, 500, 1000, 3000, 10000),
    coverage_levels: Sequence[float] = (1.0, 0.50, 0.25, 0.10, 0.05),
    base_opportunities: int = 3000,
) -> dict[str, Any]:
    """Build complete Section 3.A binary directional economic feasibility frontier."""
    validate_modality_separation(MODALITY_BINARY_DIRECTIONAL, binary_payout=DEFAULT_PAYOUT)
    be_80 = compute_binary_directional_breakeven(payout=0.80, additional_cost_per_unit=0.0)

    breakeven_grid: list[dict[str, Any]] = []
    for p in payouts:
        for c in additional_costs:
            row = compute_binary_directional_breakeven(payout=float(p), additional_cost_per_unit=float(c))
            breakeven_grid.append(row)

    sample_frontier_80: list[dict[str, Any]] = []
    for n in sample_sizes:
        wr_iid = _min_wr_for_binary_ev_lcb95_positive(0.80, 0.0, int(n), autocorr_inflation=1.0)
        wr_blk = _min_wr_for_binary_ev_lcb95_positive(0.80, 0.0, int(n), autocorr_inflation=2.0)
        sample_frontier_80.append({
            "n_trades": int(n),
            "payout": 0.80,
            "additional_cost": 0.0,
            "breakeven_wr": round(be_80["breakeven_wr"], 6),
            "min_wr_for_lcb95_gt_0_iid": round(wr_iid, 6) if wr_iid is not None else None,
            "min_wr_for_lcb95_gt_0_autocorr_2x": round(wr_blk, 6) if wr_blk is not None else None,
            "required_margin_over_be_pp_iid": round(100.0 * (wr_iid - be_80["breakeven_wr"]), 3) if wr_iid is not None else None,
            "required_margin_over_be_pp_autocorr_2x": round(100.0 * (wr_blk - be_80["breakeven_wr"]), 3) if wr_blk is not None else None,
        })

    coverage_tradeoff_80: list[dict[str, Any]] = []
    for cov in coverage_levels:
        n_eff = max(1, int(round(base_opportunities * float(cov))))
        wr_req = _min_wr_for_binary_ev_lcb95_positive(0.80, 0.0, n_eff, autocorr_inflation=1.5)
        coverage_tradeoff_80.append({
            "base_opportunities": int(base_opportunities),
            "coverage": float(cov),
            "abstention_rate": round(1.0 - float(cov), 4),
            "effective_trades": int(n_eff),
            "min_wr_for_lcb95_gt_0": round(wr_req, 6) if wr_req is not None else None,
            "required_margin_over_5556_pp": round(100.0 * (wr_req - be_80["breakeven_wr"]), 3) if wr_req is not None else None,
        })

    return {
        "modality": MODALITY_BINARY_DIRECTIONAL,
        "hypotheses": {
            "stake_per_trade": 1.0,
            "win_payoff": "+payout",
            "loss_payoff": "-1.0",
            "ties": "excluded_or_zero_refund",
            "reference_payout_80_breakeven": round(be_80["breakeven_wr"], 6),
            "reference_payout_80_breakeven_pct": 55.56,
            "note": "Reference 80% payout applies ONLY to binary directional contracts; NEVER used as a proxy for conventional exchange costs.",
        },
        "reference_80_breakeven": be_80,
        "breakeven_grid": breakeven_grid,
        "sample_size_lcb95_frontier_payout_80": sample_frontier_80,
        "coverage_abstention_tradeoff_payout_80": coverage_tradeoff_80,
    }


def compute_conventional_exchange_feasibility_frontier(
    mean_abs_return_bps: float,
    std_return_bps: float,
    *,
    market: str = MARKET_CRYPTO_FUTURES,
    observed_spread_bps: float | None = None,
    has_known_costs: bool = True,
    cost_tiers_rt_bps: Sequence[float] = (0.0, 2.0, 4.0, 5.0, 10.0, 15.0, 20.0),
    slippage_grid_bps: Sequence[float] = (0.0, 0.5, 1.0, 2.0),
    latency_cost_grid_bps: Sequence[float] = (0.0, 0.5, 1.0, 2.0),
    n_trades_ref: int = 2000,
) -> dict[str, Any]:
    """Build Section 3.B conventional exchange feasibility frontier.

    Strictly separates gross return, fees, spread, slippage, latency, net return, and EV_LCB_95.
    Never uses binary 80% payout. Never declares viability when essential costs are unknown.
    """
    validate_modality_separation(MODALITY_CONVENTIONAL_EXCHANGE, exchange_cost_bps=float(cost_tiers_rt_bps[0]))
    if market not in VALID_MARKETS:
        raise ValueError(f"Unknown market {market!r}")
    if mean_abs_return_bps <= 0.0:
        raise ValueError(f"mean_abs_return_bps must be > 0, got {mean_abs_return_bps}")

    documented_fee_rt = 10.0 if market == MARKET_CRYPTO_FUTURES else (20.0 if market == MARKET_CRYPTO_SPOT else None)
    effective_spread = float(observed_spread_bps) if (has_known_costs and observed_spread_bps is not None) else None
    cost_status = (
        "DOCUMENTED_FEE_AND_OBSERVED_SPREAD_FLOOR"
        if (has_known_costs and documented_fee_rt is not None and effective_spread is not None)
        else "INCONCLUSIVE_UNKNOWN_COSTS"
    )

    tiers: list[dict[str, Any]] = []
    # Under symmetric directional returns with E[|r|] = mean_abs_return_bps:
    # Gross E[r_dir] = (2 * WR - 1) * E[|r|]  =>  WR_be = 0.5 + cost_bps / (2 * E[|r|])
    # Under Gaussian r with IC = corr(signal, r): E[r_dir] ~ IC * sqrt(2/pi) * std(r)
    sqrt_2_over_pi = math.sqrt(2.0 / math.pi)
    z_95 = 1.6448536269514722
    se_mean_bps = float(std_return_bps) / math.sqrt(max(1, n_trades_ref))

    for cost_rt in cost_tiers_rt_bps:
        c = float(cost_rt)
        wr_be = 0.5 + c / (2.0 * mean_abs_return_bps)
        wr_lcb95 = 0.5 + (c + z_95 * se_mean_bps) / (2.0 * mean_abs_return_bps)
        ic_be = c / max(sqrt_2_over_pi * std_return_bps, EPS)
        is_documented = documented_fee_rt is not None and abs(c - documented_fee_rt) < 1e-9
        tiers.append({
            "total_round_trip_cost_bps": c,
            "cost_tier_provenance": (
                "DOCUMENTED_PUBLIC_VIP0_TAKER_FEE" if is_documented else "COST_SIMULATION_NOT_OBSERVED"
            ),
            "min_gross_edge_bps_breakeven": round(c, 4),
            "min_gross_edge_bps_lcb95_gt_0": round(c + z_95 * se_mean_bps, 4),
            "min_directional_wr_breakeven": round(wr_be, 6) if wr_be <= 1.0 else None,
            "min_directional_wr_lcb95_gt_0": round(wr_lcb95, 6) if wr_lcb95 <= 1.0 else None,
            "economically_possible_under_100pct_wr": bool(wr_be < 1.0),
            "min_ic_breakeven": round(ic_be, 6) if ic_be <= 1.0 else None,
        })

    # Friction decomposition matrix (documented fee + observed spread + simulated slippage + simulated latency)
    friction_scenarios: list[dict[str, Any]] = []
    if documented_fee_rt is not None:
        base_spread = effective_spread if effective_spread is not None else 0.0
        for slip in slippage_grid_bps:
            for lat in latency_cost_grid_bps:
                total = documented_fee_rt + base_spread + float(slip) + float(lat)
                friction_scenarios.append({
                    "fee_rt_bps": documented_fee_rt,
                    "observed_spread_bps": effective_spread,
                    "simulated_slippage_bps": float(slip),
                    "simulated_latency_cost_bps": float(lat),
                    "total_cost_bps": round(total, 4) if effective_spread is not None else None,
                    "min_wr_breakeven": (
                        round(0.5 + total / (2.0 * mean_abs_return_bps), 6)
                        if (effective_spread is not None and (0.5 + total / (2.0 * mean_abs_return_bps)) <= 1.0)
                        else None
                    ),
                    "status": (
                        "SIMULATED_SLIPPAGE_AND_LATENCY_ON_DOCUMENTED_FLOOR"
                        if effective_spread is not None
                        else "INCONCLUSIVE_UNKNOWN_COSTS"
                    ),
                })

    return {
        "modality": MODALITY_CONVENTIONAL_EXCHANGE,
        "market": market,
        "mean_abs_return_bps": round(float(mean_abs_return_bps), 4),
        "std_return_bps": round(float(std_return_bps), 4),
        "n_trades_ref": int(n_trades_ref),
        "documented_fee_rt_bps": documented_fee_rt,
        "observed_spread_bps": round(effective_spread, 4) if effective_spread is not None else None,
        "cost_status": cost_status,
        "viability_declarable": bool(cost_status != "INCONCLUSIVE_UNKNOWN_COSTS"),
        "binary_payout_used_as_proxy": False,
        "cost_tiers": tiers,
        "friction_scenarios": friction_scenarios,
    }


# =====================================================================
# 3. MULTI-HORIZON TARGETS & ANTI-LEAKAGE (SECTION 4)
# =====================================================================

def build_multi_horizon_targets(
    bars: Mapping[str, Any],
    horizon: int = 1,
    barrier_k: float = 1.0,
    tb_k: float = 1.5,
) -> dict[str, Any]:
    """Build strictly documented multi-horizon targets for horizon h >= 1 bars.

    Target definitions at decision time t (bar close_ts[t]):
      - fut_ret[t]     = (c[t + h] - c[t]) / c[t]        for t < n - h, else NaN
      - fut_log_ret[t] = log(c[t + h] / c[t])            for t < n - h, else NaN
      - y_dir[t]       = 1.0 if c[t+h] > c[t], 0.0 if c[t+h] < c[t], NaN on tie or tail
      - mfe_long_bps[t]= 10000 * (max(h[t+1..t+h]) - c[t]) / c[t]
      - mae_long_bps[t]= 10000 * (c[t] - min(l[t+1..t+h])) / c[t]
      - fp_label[t]    = first-passage (+k*sigma vs -k*sigma within t+1..t+h)
      - tb_label[t], tb_ret[t] = Triple Barrier (+tb_k*sigma, -tb_k*sigma, vertical at t+h)
    """
    h_int = int(horizon)
    if h_int < 1:
        raise ValueError(f"horizon must be >= 1, got {horizon}")

    c = np.asarray(bars["c"], dtype=np.float64)
    o = np.asarray(bars["o"], dtype=np.float64)
    hi = np.asarray(bars["h"], dtype=np.float64)
    lo = np.asarray(bars["l"], dtype=np.float64)
    t_arr = np.asarray(bars["t"], dtype=np.int64)
    n = len(c)

    fut_ret = np.full(n, np.nan, dtype=np.float64)
    fut_log_ret = np.full(n, np.nan, dtype=np.float64)
    y_dir = np.full(n, np.nan, dtype=np.float64)
    mfe_long_bps = np.full(n, np.nan, dtype=np.float64)
    mae_long_bps = np.full(n, np.nan, dtype=np.float64)
    fp_label = np.full(n, np.nan, dtype=np.float64)
    tb_label = np.full(n, np.nan, dtype=np.float64)
    tb_ret = np.full(n, np.nan, dtype=np.float64)

    if n > h_int:
        entry = c[:-h_int]
        exit_c = c[h_int:]
        valid_entry = entry > 0.0
        r = np.where(valid_entry, (exit_c - entry) / np.maximum(entry, EPS), np.nan)
        lr = np.where(valid_entry & (exit_c > 0.0), np.log(np.maximum(exit_c, EPS) / np.maximum(entry, EPS)), np.nan)
        fut_ret[:-h_int] = r
        fut_log_ret[:-h_int] = lr
        y_dir[:-h_int] = np.where(r > 0.0, 1.0, np.where(r < 0.0, 0.0, np.nan))

        bar_ms = int(np.median(np.diff(t_arr))) if len(t_arr) > 1 else 60_000
        sigma = np.maximum(
            np.nan_to_num(
                causal_entry_volatility(t_arr, o, hi, lo, c, bar_ms=max(bar_ms, 60_000), window=20, min_periods=5),
                nan=0.0005,
            ),
            0.0005,
        )

        # Vectorized rolling max(hi) and min(lo) over forward window [i+1 .. i+h]
        for i in range(n - h_int):
            e = float(c[i])
            if e <= 0.0:
                continue
            hi_w = hi[i + 1 : i + 1 + h_int]
            lo_w = lo[i + 1 : i + 1 + h_int]
            mfe_long_bps[i] = 10_000.0 * (float(np.max(hi_w)) - e) / e
            mae_long_bps[i] = 10_000.0 * (e - float(np.min(lo_w))) / e

            sig = float(sigma[i]) * math.sqrt(float(h_int))
            up_fp = e * (1.0 + barrier_k * sig)
            dn_fp = e * (1.0 - barrier_k * sig)
            for s in range(h_int):
                hs = float(hi_w[s])
                ls = float(lo_w[s])
                if hs >= up_fp and ls <= dn_fp:
                    break
                if hs >= up_fp:
                    fp_label[i] = 1.0
                    break
                if ls <= dn_fp:
                    fp_label[i] = 0.0
                    break

            up_tb = e * (1.0 + tb_k * sig)
            dn_tb = e * (1.0 - tb_k * sig)
            hit = False
            for s in range(h_int):
                hs = float(hi_w[s])
                ls = float(lo_w[s])
                if hs >= up_tb and ls <= dn_tb:
                    hit = True
                    break
                if hs >= up_tb:
                    tb_label[i] = 1.0
                    tb_ret[i] = (up_tb - e) / e
                    hit = True
                    break
                if ls <= dn_tb:
                    tb_label[i] = 0.0
                    tb_ret[i] = (dn_tb - e) / e
                    hit = True
                    break
            if not hit:
                r_end = (float(c[i + h_int]) - e) / e
                tb_ret[i] = r_end
                if r_end > 0.0:
                    tb_label[i] = 1.0
                elif r_end < 0.0:
                    tb_label[i] = 0.0

    return {
        "horizon_bars": h_int,
        "target_definition": f"r_{{t,{h_int}}} = (C_{{t+{h_int}}} - C_t) / C_t; causal entry at close_ts[t], exit at close_ts[t+{h_int}]",
        "embargo_required_bars": max(5, h_int),
        "bootstrap_block_size": max(20, 2 * h_int),
        "fut_ret": fut_ret,
        "fut_log_ret": fut_log_ret,
        "y_dir": y_dir,
        "mfe_long_bps": mfe_long_bps,
        "mae_long_bps": mae_long_bps,
        "fp_label": fp_label,
        "tb_label": tb_label,
        "tb_ret": tb_ret,
    }


def _purged_wf_binary_oos(
    X: np.ndarray,
    y: np.ndarray,
    *,
    embargo: int = 5,
    n_splits: int = 5,
    min_train: int = 400,
    c_reg: float = 1.0,
) -> dict[str, Any]:
    """Chronological Purged Walk-Forward logistic regression with horizon-aware embargo."""
    n = len(y)
    splits = purged_walk_forward_splits(n, n_folds=n_splits, embargo_bars=max(5, int(embargo)), min_train_bars=min_train)
    oos_idx_l: list[np.ndarray] = []
    oos_p_l: list[np.ndarray] = []
    oos_y_l: list[np.ndarray] = []
    for tr, te in splits:
        tr_m = np.isfinite(y[tr]) & np.all(np.isfinite(X[tr]), axis=1)
        te_m = np.isfinite(y[te]) & np.all(np.isfinite(X[te]), axis=1)
        tr_i = tr[tr_m]
        te_i = te[te_m]
        if len(tr_i) < 50 or len(te_i) < 10 or len(np.unique(y[tr_i])) < 2:
            continue
        sc = StandardScaler()
        Xtr = sc.fit_transform(X[tr_i])
        Xte = sc.transform(X[te_i])
        clf = LogisticRegression(max_iter=500, random_state=42) if abs(float(c_reg) - 1.0) < 1e-12 else LogisticRegression(C=float(c_reg), max_iter=500, random_state=42)
        clf.fit(Xtr, y[tr_i].astype(int))
        p = np.clip(clf.predict_proba(Xte)[:, 1], 1e-6, 1.0 - 1e-6)
        oos_idx_l.append(te_i)
        oos_p_l.append(p)
        oos_y_l.append(y[te_i])

    if not oos_idx_l:
        return {
            "oos_idx": np.array([], dtype=np.int64),
            "oos_p": np.array([], dtype=np.float64),
            "oos_y": np.array([], dtype=np.float64),
            "splits": splits,
        }
    return {
        "oos_idx": np.concatenate(oos_idx_l),
        "oos_p": np.concatenate(oos_p_l),
        "oos_y": np.concatenate(oos_y_l),
        "splits": splits,
    }


def _purged_wf_continuous_oos(
    X: np.ndarray,
    y_cont: np.ndarray,
    *,
    embargo: int = 5,
    n_splits: int = 5,
    min_train: int = 400,
    alpha: float = 10.0,
) -> dict[str, Any]:
    """Chronological Purged Walk-Forward Ridge regression for continuous h-bar returns."""
    n = len(y_cont)
    splits = purged_walk_forward_splits(n, n_folds=n_splits, embargo_bars=max(5, int(embargo)), min_train_bars=min_train)
    oos_idx_l: list[np.ndarray] = []
    oos_pred_l: list[np.ndarray] = []
    oos_y_l: list[np.ndarray] = []
    for tr, te in splits:
        tr_m = np.isfinite(y_cont[tr]) & np.all(np.isfinite(X[tr]), axis=1)
        te_m = np.isfinite(y_cont[te]) & np.all(np.isfinite(X[te]), axis=1)
        tr_i = tr[tr_m]
        te_i = te[te_m]
        if len(tr_i) < 50 or len(te_i) < 10:
            continue
        sc = StandardScaler()
        Xtr = sc.fit_transform(X[tr_i])
        Xte = sc.transform(X[te_i])
        reg = Ridge(alpha=float(alpha))
        reg.fit(Xtr, y_cont[tr_i])
        oos_idx_l.append(te_i)
        oos_pred_l.append(reg.predict(Xte))
        oos_y_l.append(y_cont[te_i])

    if not oos_idx_l:
        return {
            "oos_idx": np.array([], dtype=np.int64),
            "oos_pred": np.array([], dtype=np.float64),
            "oos_y": np.array([], dtype=np.float64),
        }
    return {
        "oos_idx": np.concatenate(oos_idx_l),
        "oos_pred": np.concatenate(oos_pred_l),
        "oos_y": np.concatenate(oos_y_l),
    }


def _block_bootstrap_mean_lcb95(
    series: np.ndarray,
    block_size: int = 20,
    n_boot: int = 400,
    seed: int = 42,
) -> tuple[float, float]:
    """Moving Block Bootstrap 95% CI (lower, upper) for mean of a continuous series (e.g. net bps)."""
    arr = np.asarray(series, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n < 5:
        return (float("nan"), float("nan"))
    b = max(1, min(int(block_size), n))
    rng = np.random.default_rng(seed)
    n_blocks = int(math.ceil(n / b))
    max_start = max(1, n - b + 1)
    means = np.empty(n_boot, dtype=np.float64)
    for k in range(n_boot):
        starts = rng.integers(0, max_start, size=n_blocks)
        idx = np.concatenate([np.arange(s, s + b) for s in starts])[:n]
        means[k] = float(np.mean(arr[idx]))
    lo, hi = np.percentile(means, [2.5, 97.5])
    return (float(lo), float(hi))


def verify_multi_horizon_anti_leakage(
    bars: Mapping[str, Any],
    horizon: int = 5,
    cutoff_fraction: float = 0.60,
) -> dict[str, Any]:
    """Verify zero future leakage in features AND zero label overlap across purged folds."""
    n = len(bars["c"])
    cut = max(80, min(n - max(20, horizon + 5), int(n * cutoff_fraction)))

    # 1. Future perturbation test on causal features
    h_ids = ("H4_AGGRESSIVE_TRADE_FLOW", "H5_LIQUIDITY_IMBALANCE") if bool(bars.get("has_book", False)) else ("H4_AGGRESSIVE_TRADE_FLOW",)
    feats_orig = {hid: compute_microstructure_hypothesis_features(bars, hid)[0] for hid in h_ids}
    ohlcv_orig = extract_minimal_causal_features(
        np.asarray(bars["o"], dtype=np.float64),
        np.asarray(bars["h"], dtype=np.float64),
        np.asarray(bars["l"], dtype=np.float64),
        np.asarray(bars["c"], dtype=np.float64),
    )

    perturbed: dict[str, Any] = dict(bars)
    for key in ("o", "h", "l", "c", "v", "buy_vol", "sell_vol", "trade_count", "bid", "ask", "bid_qty", "ask_qty", "spread_bps", "mean_liq_imb", "ofi_book"):
        if key in bars:
            arr = np.array(bars[key], dtype=np.float64, copy=True)
            arr[cut + 1 :] = arr[cut + 1 :] * 3.7 + 123.45
            perturbed[key] = arr

    feats_pert = {hid: compute_microstructure_hypothesis_features(perturbed, hid)[0] for hid in h_ids}
    ohlcv_pert = extract_minimal_causal_features(
        np.asarray(perturbed["o"], dtype=np.float64),
        np.asarray(perturbed["h"], dtype=np.float64),
        np.asarray(perturbed["l"], dtype=np.float64),
        np.asarray(perturbed["c"], dtype=np.float64),
    )

    max_diff = float(np.nanmax(np.abs(ohlcv_orig[: cut + 1] - ohlcv_pert[: cut + 1])))
    for k, v in feats_orig.items():
        if isinstance(v, np.ndarray) and k in feats_pert:
            d = np.abs(np.nan_to_num(v[: cut + 1]) - np.nan_to_num(feats_pert[k][: cut + 1]))
            max_diff = max(max_diff, float(np.max(d)) if d.size > 0 else 0.0)

    # 2. Verify purged walk-forward fold separation: max(tr) + horizon < min(te)
    embargo = max(5, int(horizon))
    splits = purged_walk_forward_splits(n, n_folds=4, embargo_bars=embargo, min_train_bars=min(200, max(60, n // 4)))
    fold_overlap_violations = 0
    min_gap_bars: int | None = None
    for tr, te in splits:
        if len(tr) == 0 or len(te) == 0:
            continue
        gap = int(te[0] - tr[-1])
        min_gap_bars = gap if min_gap_bars is None else min(min_gap_bars, gap)
        if int(tr[-1]) + int(horizon) >= int(te[0]):
            fold_overlap_violations += 1

    return {
        "horizon_bars": int(horizon),
        "embargo_bars": int(embargo),
        "cutoff_index": int(cut),
        "feature_future_perturbation_max_abs_diff": max_diff,
        "fold_overlap_violations": int(fold_overlap_violations),
        "min_train_to_test_gap_bars": min_gap_bars,
        "passed": bool(max_diff == 0.0 and fold_overlap_violations == 0),
    }


def verify_decision_time_causality(
    event_timestamps_ms: Sequence[int] | np.ndarray,
    bar_close_ts_ms: int,
) -> dict[str, Any]:
    """Verify no event with timestamp > bar_close_ts_ms is used in a decision at bar_close_ts_ms."""
    ts = np.asarray(event_timestamps_ms, dtype=np.int64)
    future_count = int(np.sum(ts > int(bar_close_ts_ms)))
    return {
        "bar_close_ts_ms": int(bar_close_ts_ms),
        "n_events": int(len(ts)),
        "future_events_detected": future_count,
        "causal_valid": bool(future_count == 0),
    }


# =====================================================================
# 4. SIGNAL DECAY & LATENCY SENSITIVITY (SECTION 5)
# =====================================================================

def evaluate_latency_and_signal_decay(
    bars: Mapping[str, Any],
    X: np.ndarray,
    *,
    horizon: int = 1,
    delay_bars: Sequence[int] = DELAY_BARS_DEFAULT,
    market: str = MARKET_CRYPTO_FUTURES,
    c_reg: float = 1.0,
) -> dict[str, Any]:
    """Quantify observed feed latency separately from simulated execution delay decay."""
    quality = dict(bars.get("quality", {}))
    has_book = bool(bars.get("has_book", False))

    observed_feed_latency: dict[str, Any] = {
        "provenance": "OBSERVED_FEED_LATENCY_FROM_EXCHANGE_TIMESTAMPS" if has_book else "UNKNOWN_NO_PUBLIC_HISTORICAL_BOOK",
        "book_latency_ms_p50": quality.get("book_latency_ms_p50"),
        "book_latency_ms_p95": quality.get("book_latency_ms_p95"),
        "book_latency_ms_p99": quality.get("book_latency_ms_p99"),
        "book_latency_ms_max": quality.get("book_latency_ms_max"),
        "book_delayed_excluded": quality.get("book_delayed_excluded", 0),
        "execution_fill_latency_observed": False,
        "note": "Only exchange bookTicker feed latency (event_time - transaction_time) is observed. Order submission, matching, and fill latency are NOT observed in public data.",
    }

    c = np.asarray(bars["c"], dtype=np.float64)
    n = len(c)
    h_int = int(horizon)
    fee_rt = 10.0 if market == MARKET_CRYPTO_FUTURES else (20.0 if market == MARKET_CRYPTO_SPOT else None)
    obs_spread = float(np.nanmedian(np.asarray(bars["spread_bps"], dtype=np.float64))) if has_book else None
    has_known_costs = bool(has_book and fee_rt is not None and obs_spread is not None and math.isfinite(obs_spread))
    cost_floor = float(fee_rt + obs_spread) if has_known_costs and fee_rt is not None and obs_spread is not None else None

    # Train signal once at delay=0 (causal at bar t), then evaluate entry at c[t + d], exit at c[t + d + h]
    tgt0 = build_multi_horizon_targets(bars, horizon=h_int)
    embargo = max(5, h_int + max(int(d) for d in delay_bars))
    wf = _purged_wf_binary_oos(X, tgt0["y_dir"], embargo=embargo, n_splits=4, min_train=min(200, max(60, n // 4)), c_reg=c_reg)
    oos_idx = wf["oos_idx"]
    oos_p = wf["oos_p"]

    rows: list[dict[str, Any]] = []
    base_wr: float | None = None
    base_gross: float | None = None
    base_net: float | None = None

    for d in delay_bars:
        d_int = int(d)
        valid = oos_idx + d_int + h_int < n
        idx_d = oos_idx[valid]
        p_d = oos_p[valid]
        if len(idx_d) < 20:
            rows.append({
                "delay_bars": d_int,
                "delay_provenance": "SIMULATED_EXECUTION_DELAY_NOT_OBSERVED_FILL" if d_int > 0 else "ZERO_BAR_CLOSE_REFERENCE",
                "n_oos": int(len(idx_d)),
                "status": STATUS_INSUFFICIENT_EVIDENCE,
            })
            continue

        entry_c = c[idx_d + d_int]
        exit_c = c[idx_d + d_int + h_int]
        r_d = (exit_c - entry_c) / np.maximum(entry_c, EPS)
        y_d = np.where(r_d > 0.0, 1.0, np.where(r_d < 0.0, 0.0, np.nan))
        m_nz = np.isfinite(y_d)
        p_v = p_d[m_nz]
        y_v = y_d[m_nz]
        r_v = r_d[m_nz]
        pred_dir = np.where(p_v >= 0.5, 1.0, -1.0)
        wr = float(np.mean((p_v >= 0.5) == (y_v >= 0.5))) if len(y_v) > 0 else 0.0
        auc = float(roc_auc_score(y_v, p_v)) if len(y_v) > 10 and len(np.unique(y_v)) > 1 else 0.5
        gross_bps_arr = 10_000.0 * pred_dir * r_v
        gross_mean = float(np.mean(gross_bps_arr))
        net_mean = float(gross_mean - cost_floor) if cost_floor is not None else None
        blk = max(20, 2 * h_int)
        net_lcb95 = (
            _block_bootstrap_mean_lcb95(gross_bps_arr - cost_floor, block_size=blk)[0]
            if cost_floor is not None
            else None
        )
        ev_lcb95_bin = float(
            moving_block_bootstrap_ev_lcb(
                (p_v >= 0.5) == (y_v >= 0.5),
                payout=DEFAULT_PAYOUT,
                block_size=blk,
                n_boot=300,
            )["ev_lcb"]
        )

        if d_int == 0:
            base_wr = wr
            base_gross = gross_mean
            base_net = net_mean

        rows.append({
            "delay_bars": d_int,
            "delay_provenance": "SIMULATED_EXECUTION_DELAY_NOT_OBSERVED_FILL" if d_int > 0 else "ZERO_BAR_CLOSE_REFERENCE",
            "n_oos": int(len(y_v)),
            "win_rate": round(wr, 6),
            "auc": round(auc, 6),
            "gross_mean_bps": round(gross_mean, 4),
            "net_mean_bps": round(net_mean, 4) if net_mean is not None else None,
            "net_bps_lcb_95": round(net_lcb95, 4) if net_lcb95 is not None else None,
            "ev_lcb_95_binary_ref": round(ev_lcb95_bin, 6),
            "delta_wr_vs_d0": round(wr - base_wr, 6) if base_wr is not None else 0.0,
            "delta_gross_bps_vs_d0": round(gross_mean - base_gross, 4) if base_gross is not None else 0.0,
            "delta_net_bps_vs_d0": round(net_mean - base_net, 4) if (net_mean is not None and base_net is not None) else None,
            "cost_status": "DOCUMENTED_FEE_AND_OBSERVED_SPREAD_FLOOR" if has_known_costs else "INCONCLUSIVE_UNKNOWN_COSTS",
        })

    return {
        "horizon_bars": h_int,
        "observed_feed_latency": observed_feed_latency,
        "simulated_delay_decay": rows,
    }


# =====================================================================
# 5. ECONOMICALLY JUSTIFIED ABSTENTION & COVERAGE (SECTION 7)
# =====================================================================

def evaluate_economic_abstention(
    oos_p: np.ndarray,
    oos_y: np.ndarray,
    oos_ret_h: np.ndarray,
    *,
    thresholds: Sequence[float] = ABSTENTION_THRESHOLDS_DEFAULT,
    cost_floor_bps: float | None = None,
    block_size: int = 20,
) -> dict[str, Any]:
    """Evaluate selective abstention vs un-gated reference across confidence thresholds."""
    n_total = int(len(oos_y))
    if n_total == 0:
        return {"n_total": 0, "thresholds": [], "abstention_improves_net_ev": False}

    conf = np.maximum(oos_p, 1.0 - oos_p)
    pred_dir = np.where(oos_p >= 0.5, 1.0, -1.0)
    is_win = (oos_p >= 0.5) == (oos_y >= 0.5)
    is_loss = ~is_win
    total_wins = max(1, int(np.sum(is_win)))
    total_losses = max(1, int(np.sum(is_loss)))
    gross_bps_all = 10_000.0 * pred_dir * oos_ret_h

    rows: list[dict[str, Any]] = []
    ref_net_bps: float | None = None
    best_viable_improvement = False

    for thr in thresholds:
        t = float(thr)
        kept = conf >= t
        n_kept = int(np.sum(kept))
        n_disc = n_total - n_kept
        cov = n_kept / n_total
        abs_rate = 1.0 - cov
        win_blk = int(np.sum((~kept) & is_win))
        loss_av = int(np.sum((~kept) & is_loss))
        false_blk_rate = win_blk / total_wins
        loss_av_rate = loss_av / total_losses

        if n_kept == 0:
            rows.append({
                "threshold": round(t, 4),
                "n_signals_kept": 0,
                "n_signals_discarded": int(n_disc),
                "coverage": 0.0,
                "abstention_rate": 1.0,
                "win_blocked": int(win_blk),
                "loss_avoided": int(loss_av),
                "false_block_rate": round(false_blk_rate, 6),
                "loss_avoid_rate": round(loss_av_rate, 6),
                "win_rate": None,
                "gross_ev_bps": None,
                "net_ev_bps": None,
                "net_bps_lcb_95": None,
                "ev_lcb_95_binary_ref": None,
                "sample_status": "ALL_AGUARDAR_NOT_A_WINNING_STRATEGY",
            })
            continue

        wr = float(np.mean(is_win[kept]))
        gross_m = float(np.mean(gross_bps_all[kept]))
        net_m = float(gross_m - cost_floor_bps) if cost_floor_bps is not None else None
        net_lcb = (
            _block_bootstrap_mean_lcb95(gross_bps_all[kept] - cost_floor_bps, block_size=min(block_size, max(5, n_kept // 4)))[0]
            if (cost_floor_bps is not None and n_kept >= 20)
            else None
        )
        ev_lcb_bin = (
            float(
                moving_block_bootstrap_ev_lcb(
                    is_win[kept],
                    payout=DEFAULT_PAYOUT,
                    block_size=min(block_size, max(5, n_kept // 4)),
                    n_boot=300,
                )["ev_lcb"]
            )
            if n_kept >= 20
            else None
        )
        status = "SUFFICIENT" if n_kept >= MIN_SAMPLE_FOR_SLICE else STATUS_INSUFFICIENT_EVIDENCE
        if abs(t - 0.50) < 1e-9:
            ref_net_bps = net_m
        elif (
            status == "SUFFICIENT"
            and net_m is not None
            and net_lcb is not None
            and net_lcb > 0.0
            and ref_net_bps is not None
            and net_m > ref_net_bps
        ):
            best_viable_improvement = True

        rows.append({
            "threshold": round(t, 4),
            "n_signals_kept": int(n_kept),
            "n_signals_discarded": int(n_disc),
            "coverage": round(cov, 6),
            "abstention_rate": round(abs_rate, 6),
            "win_blocked": int(win_blk),
            "loss_avoided": int(loss_av),
            "false_block_rate": round(false_blk_rate, 6),
            "loss_avoid_rate": round(loss_av_rate, 6),
            "win_rate": round(wr, 6),
            "gross_ev_bps": round(gross_m, 4),
            "net_ev_bps": round(net_m, 4) if net_m is not None else None,
            "net_bps_lcb_95": round(net_lcb, 4) if net_lcb is not None else None,
            "ev_lcb_95_binary_ref": round(ev_lcb_bin, 6) if ev_lcb_bin is not None else None,
            "sample_status": status,
        })

    return {
        "n_total": n_total,
        "thresholds": rows,
        "abstention_produces_positive_net_lcb95": bool(best_viable_improvement),
        "all_aguardar_treated_as_winning": False,
    }


# =====================================================================
# 6. REGIME PERSISTENCE, TRANSITIONS & GENERALIZATION (SECTION 8)
# =====================================================================

def evaluate_regime_persistence_and_transitions(
    bars: Mapping[str, Any],
    oos_idx: np.ndarray,
    oos_p: np.ndarray,
    oos_y: np.ndarray,
    oos_ret_h: np.ndarray,
    *,
    cost_floor_bps: float | None = None,
    block_size: int = 20,
) -> dict[str, Any]:
    """Reuse Front I CausalMarketRegimeClassifier to measure persistence, transitions, and OOS performance."""
    clf = CausalMarketRegimeClassifier()
    reg_out = clf.classify(bars)
    primary = list(reg_out["primary_regimes"])
    n = len(primary)

    # 1. Frequency, persistence (mean run length) and transition matrix
    cats = list(CAUSAL_REGIME_CATEGORIES)
    cat_to_i = {c: i for i, c in enumerate(cats)}
    trans_counts = np.zeros((len(cats), len(cats)), dtype=np.int64)
    run_lengths: dict[str, list[int]] = {c: [] for c in cats}

    if n > 0:
        cur = primary[0]
        cur_len = 1
        for i in range(1, n):
            nxt = primary[i]
            if cur in cat_to_i and nxt in cat_to_i:
                trans_counts[cat_to_i[cur], cat_to_i[nxt]] += 1
            if nxt == cur:
                cur_len += 1
            else:
                if cur in run_lengths:
                    run_lengths[cur].append(cur_len)
                cur = nxt
                cur_len = 1
        if cur in run_lengths:
            run_lengths[cur].append(cur_len)

    row_sums = np.maximum(trans_counts.sum(axis=1, keepdims=True), 1)
    trans_probs = trans_counts / row_sums

    # 2. OOS performance by primary regime
    pred_dir = np.where(oos_p >= 0.5, 1.0, -1.0)
    is_win = (oos_p >= 0.5) == (oos_y >= 0.5)
    gross_bps_all = 10_000.0 * pred_dir * oos_ret_h
    oos_prim = np.array([primary[int(i)] for i in oos_idx], dtype=object)

    per_regime: dict[str, Any] = {}
    for ci, cat in enumerate(cats):
        cnt_all = int(sum(1 for p in primary if p == cat))
        freq = cnt_all / max(1, n)
        runs = run_lengths[cat]
        mean_run = float(np.mean(runs)) if runs else 0.0
        self_trans = float(trans_probs[ci, ci]) if trans_counts[ci].sum() > 0 else 0.0

        m = oos_prim == cat
        n_reg = int(np.sum(m))
        if n_reg < MIN_SAMPLE_FOR_SLICE:
            per_regime[cat] = {
                "bar_count": cnt_all,
                "frequency": round(freq, 6),
                "mean_run_length_bars": round(mean_run, 3),
                "self_transition_prob": round(self_trans, 6),
                "n_oos": n_reg,
                "status": STATUS_INSUFFICIENT_EVIDENCE,
                "win_rate": round(float(np.mean(is_win[m])), 6) if n_reg > 0 else None,
                "gross_ev_bps": round(float(np.mean(gross_bps_all[m])), 4) if n_reg > 0 else None,
                "net_ev_bps": round(float(np.mean(gross_bps_all[m]) - cost_floor_bps), 4) if (n_reg > 0 and cost_floor_bps is not None) else None,
                "ev_lcb_95_binary_ref": None,
                "net_bps_lcb_95": None,
            }
        else:
            wr = float(np.mean(is_win[m]))
            gm = float(np.mean(gross_bps_all[m]))
            nm = float(gm - cost_floor_bps) if cost_floor_bps is not None else None
            nlcb = (
                _block_bootstrap_mean_lcb95(gross_bps_all[m] - cost_floor_bps, block_size=min(block_size, max(5, n_reg // 4)))[0]
                if cost_floor_bps is not None
                else None
            )
            blcb = float(
                moving_block_bootstrap_ev_lcb(
                    is_win[m],
                    payout=DEFAULT_PAYOUT,
                    block_size=min(block_size, max(5, n_reg // 4)),
                    n_boot=300,
                )["ev_lcb"]
            )
            per_regime[cat] = {
                "bar_count": cnt_all,
                "frequency": round(freq, 6),
                "mean_run_length_bars": round(mean_run, 3),
                "self_transition_prob": round(self_trans, 6),
                "n_oos": n_reg,
                "status": "EVALUATED",
                "win_rate": round(wr, 6),
                "gross_ev_bps": round(gm, 4),
                "net_ev_bps": round(nm, 4) if nm is not None else None,
                "ev_lcb_95_binary_ref": round(blcb, 6),
                "net_bps_lcb_95": round(nlcb, 4) if nlcb is not None else None,
            }

    # Top non-self transitions
    top_transitions: list[dict[str, Any]] = []
    for i, c_from in enumerate(cats):
        for j, c_to in enumerate(cats):
            if i != j and trans_counts[i, j] > 0:
                top_transitions.append({
                    "from": c_from,
                    "to": c_to,
                    "count": int(trans_counts[i, j]),
                    "prob": round(float(trans_probs[i, j]), 6),
                })
    top_transitions.sort(key=lambda r: r["count"], reverse=True)

    thresh_stab = evaluate_regime_threshold_stability_and_baseline_comparison(bars)

    return {
        "new_regimes_invented": False,
        "otc_generalization_claimed": False,
        "per_regime": per_regime,
        "top_transitions": top_transitions[:12],
        "threshold_sensitivity_15pct": {
            "minus_15pct_agreement": thresh_stab["threshold_minus_15pct_agreement"],
            "plus_15pct_agreement": thresh_stab["threshold_plus_15pct_agreement"],
        },
        "regime_out": reg_out,
    }


# =====================================================================
# 7. LOSS ENGINE WITH HORIZONS & COSTS (SECTION 9)
# =====================================================================

def evaluate_loss_engine_with_costs(
    bars: Mapping[str, Any],
    oos_idx: np.ndarray,
    oos_p: np.ndarray,
    oos_y: np.ndarray,
    oos_ret_h: np.ndarray,
    regime_out: Mapping[str, Any],
    *,
    cost_floor_bps: float | None = None,
) -> dict[str, Any]:
    """Re-evaluate the 10 existing causal LOSS factors incorporating horizon returns & costs."""
    base = evaluate_front_i_loss_engine(bars, oos_idx, oos_p, oos_y, regime_out)
    n_oos = int(len(oos_y))
    if n_oos == 0:
        return {"n_oos": 0, "factors": {}, "any_factor_economically_justified": False, "correlation_not_proven_cause": True}

    pred_dir = np.where(oos_p >= 0.5, 1.0, -1.0)
    gross_all = 10_000.0 * pred_dir * oos_ret_h
    net_all_mean = float(np.mean(gross_all) - cost_floor_bps) if cost_floor_bps is not None else None

    # Enrich each factor with explicit economic impact & strict correlation disclaimer
    enriched: dict[str, Any] = {}
    any_justified = False
    for fid, fdata in base.get("factors", {}).items():
        row = dict(fdata)
        row["correlation_not_proven_cause"] = True
        diff = row.get("loss_recall_minus_false_block_risk")
        # Require at least +3 pp net advantage of loss_recall over false_block_risk to justify a filter
        justified = bool(row.get("status") == "EVALUATED" and diff is not None and float(diff) >= 0.03)
        row["economically_justified_filter"] = justified
        if justified:
            any_justified = True
        enriched[fid] = row

    return {
        "n_oos": n_oos,
        "unfiltered_gross_mean_bps": round(float(np.mean(gross_all)), 4),
        "unfiltered_net_mean_bps": round(net_all_mean, 4) if net_all_mean is not None else None,
        "factors": enriched,
        "any_factor_economically_justified": bool(any_justified),
        "correlation_not_proven_cause": True,
    }


# =====================================================================
# 8. STRICT 5-WAY HYPOTHESIS CLASSIFICATION (SECTION 11)
# =====================================================================

def classify_front_j_hypothesis(
    *,
    data_blocked: bool,
    n_oos: int,
    ev_lcb_95_net: float | None,
    net_ev_mean: float | None,
    has_oos_evidence: bool,
    survives_multiple_testing: bool,
    anti_leakage_passed: bool,
    incremental_over_baseline: bool,
    independently_reproduced: bool,
    stability_passed: bool,
    costs_known: bool,
    min_sample: int = MIN_SAMPLE_FOR_PROMOTION,
) -> dict[str, Any]:
    """Classify a hypothesis into EXACTLY ONE of the 5 Section 11 verdicts."""
    if data_blocked:
        return {
            "classification": STATUS_DATA_BLOCKED,
            "failed_conditions": ["data_blocked_public_source_unavailable"],
            "live_execution_enabled": False,
        }
    if n_oos < min_sample or not has_oos_evidence:
        return {
            "classification": STATUS_INSUFFICIENT_EVIDENCE,
            "failed_conditions": [f"n_oos={n_oos}<{min_sample}" if n_oos < min_sample else "no_oos_evidence"],
            "live_execution_enabled": False,
        }

    failed: list[str] = []
    if not costs_known or ev_lcb_95_net is None or net_ev_mean is None:
        failed.append("costs_unknown_or_incomplete")
    elif ev_lcb_95_net <= 0.0:
        failed.append(f"ev_lcb_95_net={ev_lcb_95_net:.6f}<=0")
    if not survives_multiple_testing:
        failed.append("failed_multiple_testing_correction")
    if not anti_leakage_passed:
        failed.append("failed_anti_leakage")
    if not incremental_over_baseline:
        failed.append("no_proven_increment_over_baseline")
    if not independently_reproduced:
        failed.append("not_independently_reproduced")
    if not stability_passed:
        failed.append("failed_stability_requirement")

    if not failed:
        verdict = STATUS_PROMOTION_CANDIDATE
    elif costs_known and net_ev_mean is not None and net_ev_mean < 0.0:
        verdict = STATUS_NEGATIVE_EDGE
    else:
        verdict = STATUS_NOT_PROMOTED

    return {
        "classification": verdict,
        "failed_conditions": failed,
        "live_execution_enabled": False,
    }


# =====================================================================
# 9. FULL MULTI-HORIZON & FEASIBILITY EVALUATION PIPELINE
# =====================================================================

def _build_preregistered_model_features(bars: Mapping[str, Any]) -> dict[str, np.ndarray | None]:
    """Fixed pre-registered model feature matrices (Section 6 — no dozens of tweaks)."""
    ohlcv = extract_minimal_causal_features(
        np.asarray(bars["o"], dtype=np.float64),
        np.asarray(bars["h"], dtype=np.float64),
        np.asarray(bars["l"], dtype=np.float64),
        np.asarray(bars["c"], dtype=np.float64),
    )
    X_h4, _, _ = compute_microstructure_hypothesis_features(bars, "H4_AGGRESSIVE_TRADE_FLOW")
    has_book = bool(bars.get("has_book", False))

    c = np.asarray(bars["c"], dtype=np.float64)
    ret1 = np.zeros(len(c), dtype=np.float64)
    if len(c) > 1:
        ret1[1:] = (c[1:] - c[:-1]) / np.maximum(c[:-1], EPS)
    if has_book:
        liq = np.nan_to_num(np.asarray(bars["mean_liq_imb"], dtype=np.float64), nan=0.0)
        simple_ref = np.column_stack([ret1, liq])
        h5, _, _ = compute_microstructure_hypothesis_features(bars, "H5_LIQUIDITY_IMBALANCE")
        comb = np.hstack([ohlcv, h5])
    else:
        bv = np.asarray(bars["buy_vol"], dtype=np.float64)
        sv = np.asarray(bars["sell_vol"], dtype=np.float64)
        ofi = (bv - sv) / np.maximum(bv + sv, EPS)
        simple_ref = np.column_stack([ret1, ofi])
        h5 = None
        comb = None

    return {
        "OHLCV_BASELINE": ohlcv,
        "H4_AGGRESSIVE_TRADE_FLOW": X_h4,
        "H5_LIQUIDITY_IMBALANCE": h5,
        "SIMPLE_REF_MODEL": simple_ref,
        "COMBINED_OHLCV_PLUS_H5": comb,
    }


def evaluate_dataset_horizons_and_feasibility(
    bars: Mapping[str, Any],
    *,
    timeframe: str = "M1",
    horizons: Sequence[int] = HORIZONS_DEFAULT,
    run_full_diagnostics: bool = True,
) -> dict[str, Any]:
    """Evaluate a single (market, symbol, period, timeframe) dataset across horizons."""
    market = str(bars["market"])
    symbol = str(bars["symbol"])
    period_id = str(bars.get("period_id", "UNKNOWN"))
    has_book = bool(bars.get("has_book", False))
    dataset_label = f"{market}:{symbol}:{period_id}:{timeframe}"
    n = len(bars["c"])

    validate_market_isolation(market, market)
    chrono = validate_dataset_chronological_integrity(bars)

    fee_rt = 10.0 if market == MARKET_CRYPTO_FUTURES else (20.0 if market == MARKET_CRYPTO_SPOT else None)
    obs_spread = float(np.nanmedian(np.asarray(bars["spread_bps"], dtype=np.float64))) if has_book else None
    has_known_costs = bool(has_book and fee_rt is not None and obs_spread is not None and math.isfinite(obs_spread))
    cost_floor = float(fee_rt + obs_spread) if (has_known_costs and fee_rt is not None and obs_spread is not None) else None

    models = _build_preregistered_model_features(bars)
    horizon_results: dict[str, Any] = {}
    hypothesis_records: list[dict[str, Any]] = []

    # Anti-leakage check on max horizon evaluated
    max_h = max(int(h) for h in horizons)
    anti_leak = verify_multi_horizon_anti_leakage(bars, horizon=max_h) if n >= 120 else {
        "horizon_bars": max_h, "passed": False, "reason": "dataset_too_short"
    }

    for h in horizons:
        h_int = int(h)
        tgt = build_multi_horizon_targets(bars, horizon=h_int)
        embargo = max(5, h_int)
        blk = max(20, 2 * h_int)
        fut_ret_h = tgt["fut_ret"]
        valid_r = fut_ret_h[np.isfinite(fut_ret_h)]
        mean_abs_bps = float(np.mean(np.abs(valid_r)) * 10_000.0) if len(valid_r) > 0 else 0.0
        std_bps = float(np.std(valid_r) * 10_000.0) if len(valid_r) > 0 else 0.0

        exchange_frontier = (
            compute_conventional_exchange_feasibility_frontier(
                mean_abs_return_bps=max(mean_abs_bps, 0.01),
                std_return_bps=max(std_bps, 0.01),
                market=market,
                observed_spread_bps=obs_spread,
                has_known_costs=has_known_costs,
                n_trades_ref=max(50, len(valid_r)),
            )
            if len(valid_r) >= 30
            else {"status": STATUS_INSUFFICIENT_EVIDENCE}
        )

        # Evaluate each pre-registered model on this horizon
        model_evals: dict[str, Any] = {}
        ohlcv_wr: float | None = None
        h5_wf_cache: dict[str, Any] | None = None
        primary_wf_cache: dict[str, Any] | None = None

        for m_name, X_m in models.items():
            hyp_id = f"{dataset_label}:H{h_int}:{m_name}"
            if X_m is None:
                model_evals[m_name] = {
                    "status": STATUS_DATA_BLOCKED,
                    "reason": "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK",
                }
                hypothesis_records.append({
                    "hypothesis_id": hyp_id,
                    "dataset_label": dataset_label,
                    "market": market,
                    "symbol": symbol,
                    "period_id": period_id,
                    "timeframe": timeframe,
                    "horizon_bars": h_int,
                    "model": m_name,
                    "data_blocked": True,
                    "n_oos": 0,
                    "p_value": 1.0,
                    "win_rate": None,
                    "gross_ev_bps": None,
                    "net_ev_bps": None,
                    "ev_lcb_95_net_bps": None,
                    "ev_lcb_95_binary_ref": None,
                    "costs_known": False,
                    "anti_leakage_passed": bool(anti_leak.get("passed", False)),
                    "incremental_over_baseline": False,
                })
                continue

            min_tr = min(200, max(60, n // 4))
            wf = _purged_wf_binary_oos(X_m, tgt["y_dir"], embargo=embargo, n_splits=4, min_train=min_tr, c_reg=1.0)
            oos_idx = wf["oos_idx"]
            oos_p = wf["oos_p"]
            oos_y = wf["oos_y"]
            n_oos = int(len(oos_y))

            if m_name == "H5_LIQUIDITY_IMBALANCE":
                h5_wf_cache = wf
            if m_name == "OHLCV_BASELINE":
                primary_wf_cache = wf

            if n_oos < 30:
                model_evals[m_name] = {"n_oos": n_oos, "status": STATUS_INSUFFICIENT_EVIDENCE}
                hypothesis_records.append({
                    "hypothesis_id": hyp_id,
                    "dataset_label": dataset_label,
                    "market": market,
                    "symbol": symbol,
                    "period_id": period_id,
                    "timeframe": timeframe,
                    "horizon_bars": h_int,
                    "model": m_name,
                    "data_blocked": False,
                    "n_oos": n_oos,
                    "p_value": 1.0,
                    "win_rate": None,
                    "gross_ev_bps": None,
                    "net_ev_bps": None,
                    "ev_lcb_95_net_bps": None,
                    "ev_lcb_95_binary_ref": None,
                    "costs_known": has_known_costs,
                    "anti_leakage_passed": bool(anti_leak.get("passed", False)),
                    "incremental_over_baseline": False,
                })
                continue

            is_win = (oos_p >= 0.5) == (oos_y >= 0.5)
            pred_dir = np.where(oos_p >= 0.5, 1.0, -1.0)
            wr = float(np.mean(is_win))
            auc = float(roc_auc_score(oos_y, oos_p)) if len(np.unique(oos_y)) > 1 else 0.5
            r_oos = fut_ret_h[oos_idx]
            gross_bps_arr = 10_000.0 * pred_dir * r_oos
            gross_mean = float(np.mean(gross_bps_arr))
            net_mean = float(gross_mean - cost_floor) if cost_floor is not None else None
            net_lcb95, net_ucb95 = (
                _block_bootstrap_mean_lcb95(gross_bps_arr - cost_floor, block_size=blk, n_boot=300)
                if cost_floor is not None
                else (None, None)
            )
            ev_bin_boot = moving_block_bootstrap_ev_lcb(is_win, payout=DEFAULT_PAYOUT, block_size=blk, n_boot=300)
            ev_lcb_bin = float(ev_bin_boot["ev_lcb"])
            ev_mean_bin = float(ev_bin_boot["ev"])
            p_val = float(_one_sided_pvalue_vs_breakeven(int(np.sum(is_win)), n_oos, BREAKEVEN_WIN_RATE_80))

            # Non-overlapping subsample check (every h-th bar)
            non_ov_mask = np.zeros(n_oos, dtype=bool)
            last_t = -10**9
            for ki, idx_val in enumerate(oos_idx):
                if int(idx_val) >= last_t + h_int:
                    non_ov_mask[ki] = True
                    last_t = int(idx_val)
            non_ov_n = int(np.sum(non_ov_mask))
            non_ov_wr = float(np.mean(is_win[non_ov_mask])) if non_ov_n >= 10 else None
            non_ov_gross_bps = float(np.mean(gross_bps_arr[non_ov_mask])) if non_ov_n >= 10 else None

            # Continuous Ridge OOS + MFE/MAE + First-Passage + Triple Barrier (for H5 & OHLCV)
            cont_metrics: dict[str, Any] | None = None
            if m_name in ("OHLCV_BASELINE", "H5_LIQUIDITY_IMBALANCE"):
                wf_c = _purged_wf_continuous_oos(X_m, tgt["fut_log_ret"], embargo=embargo, n_splits=4, min_train=min_tr)
                if len(wf_c["oos_y"]) >= 30:
                    yp = wf_c["oos_pred"]
                    yt = wf_c["oos_y"]
                    ss_res = float(np.sum((yt - yp) ** 2))
                    ss_tot = float(np.sum((yt - np.mean(yt)) ** 2))
                    r2 = 1.0 - ss_res / max(ss_tot, EPS)
                    ic = float(np.corrcoef(yp, yt)[0, 1]) if (np.std(yp) > EPS and np.std(yt) > EPS) else 0.0
                    # Directional MFE / MAE
                    mfe_l = tgt["mfe_long_bps"][oos_idx]
                    mae_l = tgt["mae_long_bps"][oos_idx]
                    dir_mfe = float(np.nanmean(np.where(pred_dir > 0, mfe_l, mae_l)))
                    dir_mae = float(np.nanmean(np.where(pred_dir > 0, mae_l, mfe_l)))
                    # First-passage & Triple Barrier OOS WR
                    wf_fp = _purged_wf_binary_oos(X_m, tgt["fp_label"], embargo=embargo, n_splits=4, min_train=min_tr)
                    fp_wr = float(np.mean((wf_fp["oos_p"] >= 0.5) == (wf_fp["oos_y"] >= 0.5))) if len(wf_fp["oos_y"]) >= 30 else None
                    wf_tb = _purged_wf_binary_oos(X_m, tgt["tb_label"], embargo=embargo, n_splits=4, min_train=min_tr)
                    tb_wr = float(np.mean((wf_tb["oos_p"] >= 0.5) == (wf_tb["oos_y"] >= 0.5))) if len(wf_tb["oos_y"]) >= 30 else None
                    tb_gross = (
                        float(np.mean(10_000.0 * np.where(wf_tb["oos_p"] >= 0.5, 1.0, -1.0) * tgt["tb_ret"][wf_tb["oos_idx"]]))
                        if len(wf_tb["oos_y"]) >= 30
                        else None
                    )
                    cont_metrics = {
                        "n_oos_cont": int(len(yt)),
                        "r2": round(r2, 6),
                        "ic": round(ic, 6),
                        "mean_mfe_bps": round(dir_mfe, 4),
                        "mean_mae_bps": round(dir_mae, 4),
                        "first_passage_n": int(len(wf_fp["oos_y"])),
                        "first_passage_wr": round(fp_wr, 6) if fp_wr is not None else None,
                        "triple_barrier_n": int(len(wf_tb["oos_y"])),
                        "triple_barrier_wr": round(tb_wr, 6) if tb_wr is not None else None,
                        "triple_barrier_gross_bps": round(tb_gross, 4) if tb_gross is not None else None,
                        "triple_barrier_net_bps": round(tb_gross - cost_floor, 4) if (tb_gross is not None and cost_floor is not None) else None,
                    }

            if m_name == "OHLCV_BASELINE":
                ohlcv_wr = wr

            inc_over_base = bool(m_name != "OHLCV_BASELINE" and ohlcv_wr is not None and wr > ohlcv_wr)
            model_evals[m_name] = {
                "n_oos": n_oos,
                "win_rate": round(wr, 6),
                "auc": round(auc, 6),
                "gross_ev_bps": round(gross_mean, 4),
                "net_ev_bps": round(net_mean, 4) if net_mean is not None else None,
                "net_bps_lcb_95": round(net_lcb95, 4) if net_lcb95 is not None else None,
                "net_bps_ucb_95": round(net_ucb95, 4) if net_ucb95 is not None else None,
                "ev_mean_binary_ref": round(ev_mean_bin, 6),
                "ev_lcb_95_binary_ref": round(ev_lcb_bin, 6),
                "p_value_vs_be80": round(p_val, 6),
                "non_overlapping_n": non_ov_n,
                "non_overlapping_wr": round(non_ov_wr, 6) if non_ov_wr is not None else None,
                "non_overlapping_gross_bps": round(non_ov_gross_bps, 4) if non_ov_gross_bps is not None else None,
                "cost_status": "DOCUMENTED_FEE_AND_OBSERVED_SPREAD_FLOOR" if has_known_costs else "INCONCLUSIVE_UNKNOWN_COSTS",
                "continuous_and_barrier_targets": cont_metrics,
            }

            hypothesis_records.append({
                "hypothesis_id": hyp_id,
                "dataset_label": dataset_label,
                "market": market,
                "symbol": symbol,
                "period_id": period_id,
                "timeframe": timeframe,
                "horizon_bars": h_int,
                "model": m_name,
                "data_blocked": False,
                "n_oos": n_oos,
                "p_value": p_val,
                "win_rate": round(wr, 6),
                "gross_ev_bps": round(gross_mean, 4),
                "net_ev_bps": round(net_mean, 4) if net_mean is not None else None,
                "ev_lcb_95_net_bps": round(net_lcb95, 4) if net_lcb95 is not None else None,
                "ev_lcb_95_binary_ref": round(ev_lcb_bin, 6),
                "costs_known": has_known_costs,
                "anti_leakage_passed": bool(anti_leak.get("passed", False)),
                "incremental_over_baseline": inc_over_base,
            })

        # Select primary model (H5 if book exists, else OHLCV) for abstention, regimes, and LOSS diagnostics
        diag_wf = h5_wf_cache if (h5_wf_cache is not None and len(h5_wf_cache["oos_y"]) >= 30) else primary_wf_cache
        abstention_res: dict[str, Any] | None = None
        regime_res: dict[str, Any] | None = None
        loss_res: dict[str, Any] | None = None

        if run_full_diagnostics and diag_wf is not None and len(diag_wf["oos_y"]) >= 30:
            oos_i = diag_wf["oos_idx"]
            oos_p = diag_wf["oos_p"]
            oos_y = diag_wf["oos_y"]
            oos_r = fut_ret_h[oos_i]
            abstention_res = evaluate_economic_abstention(
                oos_p, oos_y, oos_r, cost_floor_bps=cost_floor, block_size=blk
            )
            if h_int in (1, 5):
                reg_full = evaluate_regime_persistence_and_transitions(
                    bars, oos_i, oos_p, oos_y, oos_r, cost_floor_bps=cost_floor, block_size=blk
                )
                reg_out = reg_full.pop("regime_out")
                regime_res = reg_full
                loss_res = evaluate_loss_engine_with_costs(
                    bars, oos_i, oos_p, oos_y, oos_r, reg_out, cost_floor_bps=cost_floor
                )

        horizon_results[f"H{h_int}"] = {
            "horizon_bars": h_int,
            "target_definition": tgt["target_definition"],
            "embargo_bars": embargo,
            "bootstrap_block_size": blk,
            "empirical_mean_abs_return_bps": round(mean_abs_bps, 4),
            "empirical_std_return_bps": round(std_bps, 4),
            "exchange_feasibility_frontier": exchange_frontier,
            "models": model_evals,
            "selective_abstention": abstention_res,
            "regime_persistence": regime_res,
            "loss_engine": loss_res,
        }

    # Latency & signal decay (evaluated on H5 if has_book else OHLCV, at h=1)
    latency_decay = None
    if run_full_diagnostics and n >= 200:
        X_lat = models["H5_LIQUIDITY_IMBALANCE"] if models["H5_LIQUIDITY_IMBALANCE"] is not None else models["OHLCV_BASELINE"]
        if X_lat is not None:
            latency_decay = evaluate_latency_and_signal_decay(
                bars, X_lat, horizon=1, delay_bars=DELAY_BARS_DEFAULT, market=market
            )

    return {
        "dataset_label": dataset_label,
        "market": market,
        "symbol": symbol,
        "period_id": period_id,
        "timeframe": timeframe,
        "has_book": has_book,
        "n_bars": n,
        "chronological_integrity": chrono,
        "anti_leakage": anti_leak,
        "observed_spread_bps": round(obs_spread, 4) if obs_spread is not None else None,
        "documented_fee_rt_bps": fee_rt,
        "cost_floor_bps": round(cost_floor, 4) if cost_floor is not None else None,
        "cost_status": "DOCUMENTED_FEE_AND_OBSERVED_SPREAD_FLOOR" if has_known_costs else "INCONCLUSIVE_UNKNOWN_COSTS",
        "horizons": horizon_results,
        "latency_and_signal_decay": latency_decay,
        "hypothesis_records": hypothesis_records,
    }


def run_front_j_full_validation(
    datasets: Sequence[Mapping[str, Any]],
    *,
    repo_root: str | Path | None = None,
    audit_paths: Mapping[str, str | Path] | None = None,
) -> dict[str, Any]:
    """Execute the complete Front J economic feasibility & multi-horizon validation pipeline."""
    period_check = validate_period_separation(datasets)
    if not period_check["valid"]:
        raise ValueError(f"Period separation violation: {period_check['violations']}")

    # Locate BTCUSDT 2024-01 and 2024-03 for independent B-I reproducibility audit
    btc_2024_01 = next(
        (d for d in datasets if d.get("symbol") == "BTCUSDT" and d.get("period_id") == "PERIOD_A_2024_01" and d.get("has_book")),
        None,
    )
    btc_2024_03 = next(
        (d for d in datasets if d.get("symbol") == "BTCUSDT" and d.get("period_id") == "PERIOD_B_2024_03" and d.get("has_book")),
        None,
    )
    consolidated_audit = audit_fronts_b_to_i_consolidated(
        audit_paths=audit_paths,
        btc_book_2024_01_bars=btc_2024_01,
        btc_book_2024_03_bars=btc_2024_03,
    )

    binary_frontier = compute_binary_directional_feasibility_frontier()

    evaluations: list[dict[str, Any]] = []
    all_hypotheses: list[dict[str, Any]] = []

    for ds in datasets:
        # M1: full horizons (1, 2, 3, 5, 10) + full diagnostics
        ev_m1 = evaluate_dataset_horizons_and_feasibility(
            ds, timeframe="M1", horizons=(1, 2, 3, 5, 10), run_full_diagnostics=True
        )
        all_hypotheses.extend(ev_m1.pop("hypothesis_records"))
        evaluations.append(ev_m1)

        # M5 & M15: evaluate horizons (1, 2, 3, 5) for book datasets (and h=1,3 for non-book)
        m5 = aggregate_microstructure_m1_to_timeframe(ds, "M5")
        m5["period_id"] = ds.get("period_id", "UNKNOWN")
        m5["quality"] = ds.get("quality", {})
        ev_m5 = evaluate_dataset_horizons_and_feasibility(
            m5,
            timeframe="M5",
            horizons=(1, 2, 3, 5) if bool(ds.get("has_book", False)) else (1, 3),
            run_full_diagnostics=bool(ds.get("has_book", False)),
        )
        all_hypotheses.extend(ev_m5.pop("hypothesis_records"))
        evaluations.append(ev_m5)

        m15 = aggregate_microstructure_m1_to_timeframe(ds, "M15")
        m15["period_id"] = ds.get("period_id", "UNKNOWN")
        m15["quality"] = ds.get("quality", {})
        ev_m15 = evaluate_dataset_horizons_and_feasibility(
            m15,
            timeframe="M15",
            horizons=(1, 2, 3) if bool(ds.get("has_book", False)) else (1,),
            run_full_diagnostics=False,
        )
        all_hypotheses.extend(ev_m15.pop("hypothesis_records"))
        evaluations.append(ev_m15)

    # Global multiple-testing correction across ALL tested (non-data-blocked) hypotheses
    tested_indices = [i for i, h in enumerate(all_hypotheses) if not h["data_blocked"] and h["n_oos"] >= 30]
    p_vals = [float(all_hypotheses[i]["p_value"]) for i in tested_indices]
    mtc_rows = apply_multiple_testing_corrections(p_vals, alpha=0.05) if p_vals else []
    bh_set = {tested_indices[k] for k, row in enumerate(mtc_rows) if row.get("bh_significant")}
    bonf_set = {tested_indices[k] for k, row in enumerate(mtc_rows) if row.get("bonferroni_significant")}
    bonf_thresh = (0.05 / len(p_vals)) if p_vals else 0.05

    counts_by_class: dict[str, int] = {k: 0 for k in sorted(VALID_HYPOTHESIS_STATUSES)}
    for idx, h in enumerate(all_hypotheses):
        survives_mtc = (idx in bh_set) and (idx in bonf_set)
        # Strictly require positive net EV_LCB_95 on exchange costs (NOT binary payout proxy)
        verdict = classify_front_j_hypothesis(
            data_blocked=bool(h["data_blocked"]),
            n_oos=int(h["n_oos"]),
            ev_lcb_95_net=h["ev_lcb_95_net_bps"],
            net_ev_mean=h["net_ev_bps"],
            has_oos_evidence=int(h["n_oos"]) > 0,
            survives_multiple_testing=survives_mtc,
            anti_leakage_passed=bool(h["anti_leakage_passed"]),
            incremental_over_baseline=bool(h["incremental_over_baseline"]),
            independently_reproduced=False,
            stability_passed=False,
            costs_known=bool(h["costs_known"]),
        )
        h["survives_bh_fdr_005"] = idx in bh_set
        h["survives_bonferroni_005"] = idx in bonf_set
        h["classification"] = verdict["classification"]
        h["failed_conditions"] = verdict["failed_conditions"]
        counts_by_class[verdict["classification"]] += 1

    # Aggregate summary of H5 across horizons (M1 book datasets)
    h5_horizon_summary: dict[str, list[dict[str, Any]]] = {f"H{h}": [] for h in HORIZONS_DEFAULT}
    for ev in evaluations:
        if ev["timeframe"] == "M1" and ev["has_book"]:
            for h_key, h_data in ev["horizons"].items():
                m_h5 = h_data["models"].get("H5_LIQUIDITY_IMBALANCE", {})
                if h_key in h5_horizon_summary and "win_rate" in m_h5:
                    h5_horizon_summary[h_key].append({
                        "dataset_label": ev["dataset_label"],
                        "symbol": ev["symbol"],
                        "period_id": ev["period_id"],
                        "n_oos": m_h5["n_oos"],
                        "win_rate": m_h5["win_rate"],
                        "auc": m_h5["auc"],
                        "gross_ev_bps": m_h5["gross_ev_bps"],
                        "net_ev_bps": m_h5["net_ev_bps"],
                        "net_bps_lcb_95": m_h5["net_bps_lcb_95"],
                        "ev_lcb_95_binary_ref": m_h5["ev_lcb_95_binary_ref"],
                        "mean_abs_return_bps": h_data["empirical_mean_abs_return_bps"],
                    })

    # Aggregate LOSS engine cross-period check
    loss_factor_diffs: dict[str, list[float]] = {}
    for ev in evaluations:
        if ev["timeframe"] == "M1" and ev["has_book"]:
            le = ev["horizons"]["H1"].get("loss_engine")
            if le:
                for fid, fd in le.get("factors", {}).items():
                    d = fd.get("loss_recall_minus_false_block_risk")
                    if d is not None:
                        loss_factor_diffs.setdefault(fid, []).append(float(d))
    loss_summary = {
        fid: {
            "n_datasets": len(vals),
            "mean_recall_minus_false_block": round(float(np.mean(vals)), 6),
            "min_recall_minus_false_block": round(float(np.min(vals)), 6),
            "max_recall_minus_false_block": round(float(np.max(vals)), 6),
            "economically_justified": bool(all(v >= 0.03 for v in vals) and len(vals) >= 2),
        }
        for fid, vals in sorted(loss_factor_diffs.items())
    }

    all_anti_leak_passed = all(bool(ev["anti_leakage"].get("passed", False)) for ev in evaluations if ev["n_bars"] >= 120)

    return {
        "front": "FRONT_J_ECONOMIC_FEASIBILITY_AND_PREDICTIVE_HORIZONS",
        "guardrails": guardrails_snapshot(repo_root=repo_root),
        "operational_decision": OPERATIONAL_DECISION,
        "period_separation": period_check,
        "fronts_b_to_i_consolidated_audit": consolidated_audit,
        "binary_directional_feasibility_frontier": binary_frontier,
        "evaluations": evaluations,
        "h5_horizon_summary_m1_book": h5_horizon_summary,
        "loss_engine_summary_m1_book_h1": loss_summary,
        "global_multiple_testing": {
            "total_hypotheses_cataloged": len(all_hypotheses),
            "total_hypotheses_tested": len(tested_indices),
            "bh_fdr_q005_survivors": len(bh_set),
            "bonferroni_alpha005_survivors": len(bonf_set),
            "bonferroni_threshold": round(float(bonf_thresh), 8),
            "classification_counts": counts_by_class,
        },
        "summary": {
            "datasets_evaluated": len(datasets),
            "total_dataset_timeframe_evaluations": len(evaluations),
            "all_anti_leakage_passed": bool(all_anti_leak_passed),
            "promotion_candidates": int(counts_by_class[STATUS_PROMOTION_CANDIDATE]),
            "rejected_or_blocked_total": int(len(all_hypotheses) - counts_by_class[STATUS_PROMOTION_CANDIDATE]),
            "any_loss_factor_justified": any(v["economically_justified"] for v in loss_summary.values()),
            "operational_decision": OPERATIONAL_DECISION,
        },
    }
