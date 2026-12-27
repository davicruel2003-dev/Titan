"""TITAN VISION AI — Front I: Statistical Persistence, Cross-Asset Generalization,
Causal Market Regimes, Selective Abstention & Net Edge Discovery.

100% offline, read-only, strictly independent from XGlobal, zero paid mandatory
dependencies, zero live orders, zero holdout access, zero synthetic data.
Reuses Front B/G/H engines without duplicating existing implementations.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

from .architecture_registry import extract_minimal_causal_features
from .front_b_predictive_intelligence import (
    CausalLossRegimeDetector,
    build_directional_targets,
    compute_calibration_metrics,
    purged_walk_forward_splits,
)
from .front_c_edge_discovery import _one_sided_pvalue_vs_breakeven
from .front_g_independent_edge_and_loss import (
    PROTECTED_FILES_SHA256,
    verify_protected_files_sha256,
)
from .frontier_signal_investigation import (
    apply_multiple_testing_corrections,
    compute_brier_skill_score,
    moving_block_bootstrap_ev_lcb,
)
from .front_h_microstructure_orderflow import (
    BREAKEVEN_WIN_RATE_80,
    DEFAULT_PAYOUT,
    EPS,
    FRONT_H_HYPOTHESES_CATALOG,
    MARKET_CONVENTIONAL_OTHER,
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_FX_SPOT,
    MARKET_XGLOBAL_OTC,
    VALID_MARKETS,
    _causal_align_higher_tf,
    _causal_zscore,
    _rolling_mean_fast,
    _evaluate_binary_oos,
    _summarize_model_oos,
    aggregate_microstructure_m1_to_timeframe,
    compute_microstructure_hypothesis_features,
    evaluate_market_cost_model,
    evaluate_new_predictive_targets_oos,
    validate_market_isolation,
    verify_front_h_anti_leakage,
)

# =====================================================================
# HARD-LOCKED GOVERNANCE CONSTANTS (NON-NEGOTIABLE)
# =====================================================================

FRONT_I_MODE: str = "OFFLINE_EDGE_PERSISTENCE_AND_GENERALIZATION_ONLY"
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

DECISION_COMPRAR: str = "COMPRAR"
DECISION_VENDER: str = "VENDER"
DECISION_AGUARDAR: str = "AGUARDAR"

# Strict promotion classifications (Section 14)
STATUS_PROMOTED_CANDIDATE: str = "PROMOTED_CANDIDATE"
STATUS_NOT_PROMOTED: str = "NOT_PROMOTED"
STATUS_INSUFFICIENT_EVIDENCE: str = "INSUFFICIENT_EVIDENCE"
STATUS_NEGATIVE_EDGE: str = "NEGATIVE_EDGE"

MIN_SAMPLE_FOR_PROMOTION: int = 200
MIN_SAMPLE_FOR_GATE_SLICE: int = 50

# 10 causal market regime categories (Section 6)
CAUSAL_REGIME_CATEGORIES: tuple[str, ...] = (
    "TREND",
    "RANGE_LATERAL",
    "HIGH_VOLATILITY",
    "LOW_VOLATILITY",
    "VOLATILITY_EXPANSION",
    "VOLATILITY_CONTRACTION",
    "LIQUIDITY_IMBALANCE",
    "BUY_PRESSURE",
    "SELL_PRESSURE",
    "LOW_LIQUIDITY",
)

# 8 interaction combinations (Section 7)
INTERACTION_CATALOG: tuple[dict[str, str], ...] = (
    {"id": "INT1_OHLCV_PLUS_H5", "components": "OHLCV + H5_LIQUIDITY_IMBALANCE", "requires_book": "true"},
    {"id": "INT2_OHLCV_PLUS_H4", "components": "OHLCV + H4_AGGRESSIVE_TRADE_FLOW", "requires_book": "false"},
    {"id": "INT3_LIQUIDITY_PLUS_VOLUME_DELTA", "components": "H5_LIQUIDITY + H2_VOLUME_DELTA", "requires_book": "true"},
    {"id": "INT4_REGIME_PLUS_LIQUIDITY", "components": "CAUSAL_REGIME + H5_LIQUIDITY", "requires_book": "true"},
    {"id": "INT5_REGIME_PLUS_VOLATILITY", "components": "CAUSAL_REGIME + H7_VOLATILITY_FLOW", "requires_book": "false"},
    {"id": "INT6_AGGRESSIVE_FLOW_PLUS_DIRECTIONAL_CONTEXT", "components": "H4_AGGRESSIVE_FLOW + DIRECTIONAL_CONTEXT", "requires_book": "false"},
    {"id": "INT7_MICROSTRUCTURE_PLUS_MOVE_QUALITY", "components": "H1_H4_H5 + INTRABAR_MOVE_QUALITY", "requires_book": "false"},
    {"id": "INT8_MULTI_TIMEFRAME_M1_M5_M15", "components": "M1_MICRO + COMPLETED_M5 + COMPLETED_M15", "requires_book": "false"},
)

# 10 causal pre-entry LOSS factors (Section 9)
LOSS_FACTOR_SPECS: tuple[dict[str, str], ...] = (
    {
        "id": "L01_LATE_ENTRY",
        "epistemic_class": "HYPOTHESIS",
        "description": "Entry after extended 3-bar directional run in predicted direction (|3-bar ret| > 1.5 sigma).",
    },
    {
        "id": "L02_CONTEXT_DIRECTION_DIVERGENCE",
        "epistemic_class": "OBSERVED_CAUSE",
        "description": "Predicted direction opposes causal 20-bar trend slope (close vs causal EMA20).",
    },
    {
        "id": "L03_INSUFFICIENT_MOMENTUM",
        "epistemic_class": "HYPOTHESIS",
        "description": "Low causal trade intensity (log trade count z20 < -0.75) and tiny candle body.",
    },
    {
        "id": "L04_FALSE_BREAKOUT",
        "epistemic_class": "HYPOTHESIS",
        "description": "Long adverse wick (>60% of bar range) rejecting the predicted direction.",
    },
    {
        "id": "L05_LATERALIZATION",
        "epistemic_class": "OBSERVED_CAUSE",
        "description": "Causal RANGE_LATERAL regime (efficiency ratio < 0.25 over rolling 20 bars).",
    },
    {
        "id": "L06_VOLATILITY_SHOCK",
        "epistemic_class": "OBSERVED_CAUSE",
        "description": "Causal HIGH_VOLATILITY or VOLATILITY_EXPANSION (intrabar RV z20 > 1.5).",
    },
    {
        "id": "L07_LIQUIDITY_IMBALANCE",
        "epistemic_class": "OBSERVED_CAUSE",
        "description": "Adverse top-of-book liquidity imbalance opposing predicted direction (requires bookTicker).",
    },
    {
        "id": "L08_AGGRESSIVE_FLOW_DETERIORATION",
        "epistemic_class": "OBSERVED_CAUSE",
        "description": "Adverse aggressive order-flow imbalance and negative OFI velocity against signal.",
    },
    {
        "id": "L09_UNFAVORABLE_SPREAD",
        "epistemic_class": "OBSERVED_CAUSE",
        "description": "Observed top-of-book spread above causal rolling 80th percentile (requires bookTicker).",
    },
    {
        "id": "L10_CLASSIFICATION_UNCERTAINTY",
        "epistemic_class": "INFERENCE",
        "description": "High model/regime uncertainty (|p - 0.5| < 0.025 or regime uncertainty >= 0.65).",
    },
)


def guardrails_snapshot() -> dict[str, Any]:
    """Return hard-locked Front I governance guardrails."""
    return {
        "FRONT_I_MODE": FRONT_I_MODE,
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


# =====================================================================
# 1. DATA INTEGRITY, MARKET & PERIOD SEPARATION
# =====================================================================

def validate_dataset_chronological_integrity(bars: Mapping[str, Any]) -> dict[str, Any]:
    """Audit chronological integrity, NaNs/missing values, duplicates, and out-of-order timestamps."""
    t = np.asarray(bars.get("t", []), dtype=np.int64)
    c = np.asarray(bars.get("c", []), dtype=np.float64)
    o = np.asarray(bars.get("o", []), dtype=np.float64)
    h = np.asarray(bars.get("h", []), dtype=np.float64)
    l = np.asarray(bars.get("l", []), dtype=np.float64)
    v = np.asarray(bars.get("v", []), dtype=np.float64)
    n = int(len(t))
    if n == 0:
        return {
            "valid": False,
            "n_bars": 0,
            "duplicates": 0,
            "out_of_order": 0,
            "gaps": 0,
            "missing_ohlcv": 0,
            "reason": "EMPTY_SERIES",
        }
    diffs = np.diff(t) if n > 1 else np.array([], dtype=np.int64)
    duplicates = int(np.sum(diffs == 0))
    out_of_order = int(np.sum(diffs < 0))
    positive_diffs = diffs[diffs > 0]
    step_ms = int(np.median(positive_diffs)) if len(positive_diffs) > 0 else 60_000
    gaps = int(np.sum(positive_diffs > step_ms)) if len(positive_diffs) > 0 else 0
    missing_ohlcv = int(
        np.sum(~np.isfinite(o))
        + np.sum(~np.isfinite(h))
        + np.sum(~np.isfinite(l))
        + np.sum(~np.isfinite(c))
        + np.sum(~np.isfinite(v))
    )
    ohlc_violation = int(np.sum((h < l) | (c <= 0.0) | (o <= 0.0)))
    valid = (duplicates == 0) and (out_of_order == 0) and (missing_ohlcv == 0) and (ohlc_violation == 0)
    return {
        "valid": bool(valid),
        "n_bars": n,
        "start_ms": int(t[0]),
        "end_ms": int(t[-1]),
        "step_ms": step_ms,
        "duplicates": duplicates,
        "out_of_order": out_of_order,
        "gaps": gaps,
        "missing_ohlcv": missing_ohlcv,
        "ohlc_violation": ohlc_violation,
    }


def validate_period_separation(datasets: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Ensure chronological periods are explicitly labeled and never artificially stitched."""
    seen_keys: set[tuple[str, str, str]] = set()
    by_asset_market: dict[tuple[str, str], list[tuple[str, int, int]]] = {}
    violations: list[str] = []

    for ds in datasets:
        market = str(ds.get("market", ""))
        symbol = str(ds.get("symbol", ""))
        period_id = str(ds.get("period_id", ""))
        if market not in VALID_MARKETS:
            violations.append(f"invalid_market:{market}")
        if not period_id:
            violations.append(f"missing_period_id:{market}:{symbol}")
        t = np.asarray(ds.get("t", []), dtype=np.int64)
        if len(t) == 0:
            violations.append(f"empty_dataset:{market}:{symbol}:{period_id}")
            continue
        diffs = np.diff(t)
        if len(diffs) > 0:
            step = int(np.median(diffs[diffs > 0])) if np.any(diffs > 0) else 60_000
            max_gap = int(np.max(diffs))
            # Detect artificially stitched disconnected periods (> 24h jump inside a single series)
            if max_gap > max(step * 10, 86_400_000):
                violations.append(f"artificially_stitched_period:{market}:{symbol}:{period_id}:max_gap_ms={max_gap}")
        key = (market, symbol, period_id)
        if key in seen_keys:
            violations.append(f"duplicate_period_key:{key}")
        seen_keys.add(key)
        by_asset_market.setdefault((market, symbol), []).append((period_id, int(t[0]), int(t[-1])))

    # Check overlaps across distinct periods for the same (market, symbol)
    for (market, symbol), spans in by_asset_market.items():
        spans_sorted = sorted(spans, key=lambda x: x[1])
        for i in range(1, len(spans_sorted)):
            prev_id, _, prev_end = spans_sorted[i - 1]
            cur_id, cur_start, _ = spans_sorted[i]
            if cur_start <= prev_end:
                violations.append(f"overlapping_periods:{market}:{symbol}:{prev_id}_vs_{cur_id}")

    return {
        "valid": len(violations) == 0,
        "dataset_count": len(datasets),
        "violations": violations,
    }


# =====================================================================
# 2. AUDIT OF FRONTS B-H REPRODUCIBILITY (SECTION 3)
# =====================================================================

def audit_fronts_b_to_h_reproducibility(
    audit_paths: Mapping[str, str | Path] | None = None,
    btc_book_2024_bars: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit existing Front B-H artifacts and independently reproduce Front H's H5 benchmark."""
    default_paths = {
        "front_b": Path("/workspace/gb101-front-b-audit/results.json"),
        "front_c": Path("/workspace/gb102-front-c-audit/results.json"),
        "front_d": Path("/workspace/gb103-front-d-audit/results.json"),
        "front_e": Path("/workspace/gb104-front-e-audit/results.json"),
        "front_f": Path("/workspace/gb105-front-f-audit/front_f_audit_results.json"),
        "front_g": Path("/workspace/gb106-front-g-audit/results.json"),
        "front_h": Path("/workspace/gb107-front-h-audit/results.json"),
    }
    paths = {k: Path(v) for k, v in (audit_paths or default_paths).items()}
    inventory: dict[str, Any] = {}
    divergences: list[str] = [
        "Front B/C evaluated historical XGlobal OTC binary-settlement observations (80% payout contract); Front G/H/I evaluate public conventional crypto spot/futures (taker fee + spread contract) and never claim OTC equivalence.",
        "Front G evaluated Binance Spot OHLCV M1/M5/M15 without order-flow; Front H added aggTrades (2026-12) and historical UM Futures bookTicker (2024-01); Front I adds independent chronological period 2024-03 and multi-asset ETH/SOL bookTicker.",
        "Front H's 53.37% WR / 0.5394 AUC on H5 was measured on a single 3-day window (2024-01-01..03) of a single asset (BTCUSDT UM Futures) with EV_LCB_95 = -0.0663 (NOT promoted).",
    ]

    front_h_reported_h5: dict[str, Any] | None = None
    for front_key, p in paths.items():
        if not p.exists():
            inventory[front_key] = {"exists": False, "path": str(p)}
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            inventory[front_key] = {"exists": True, "path": str(p), "parse_error": str(exc)}
            continue
        entry: dict[str, Any] = {
            "exists": True,
            "path": str(p),
            "bytes": p.stat().st_size,
            "operational_decision": raw.get("operational_decision", raw.get("final_operational_decision", raw.get("summary", {}).get("operational_decision", "UNKNOWN"))),
        }
        if front_key == "front_b":
            entry["global_multiple_testing"] = raw.get("global_multiple_testing", {})
        elif front_key == "front_c":
            entry["global_multiple_testing"] = raw.get("global_multiple_testing", {})
        elif front_key == "front_f":
            entry["defects_found"] = raw.get("defects_found")
            entry["entry_criteria_progress"] = raw.get("entry_criteria_progress")
        elif front_key == "front_g":
            entry["multiple_testing_summary"] = raw.get("multiple_testing_summary", {})
        elif front_key == "front_h":
            entry["summary"] = raw.get("summary", {})
            for ev in raw.get("evaluations", []):
                if ev.get("dataset_label") == "CRYPTO_FUTURES:BTCUSDT_BOOK" and ev.get("timeframe") == "M1":
                    front_h_reported_h5 = ev.get("hypotheses_h1_h8", {}).get("H5_LIQUIDITY_IMBALANCE")
        inventory[front_key] = entry

    reproduction: dict[str, Any] = {"executed": False}
    if btc_book_2024_bars is not None:
        X_h5, names_h5, status_h5 = compute_microstructure_hypothesis_features(
            btc_book_2024_bars, "H5_LIQUIDITY_IMBALANCE"
        )
        c = np.asarray(btc_book_2024_bars["c"], dtype=np.float64)
        y = np.asarray(build_directional_targets(c), dtype=np.float64)
        idx, p, yt = _evaluate_binary_oos(X_h5, y, n_folds=4, embargo=5)
        repro = _summarize_model_oos(
            "H5_LIQUIDITY_IMBALANCE_REPRO", idx, p, yt, btc_book_2024_bars, MARKET_CRYPTO_FUTURES
        )
        reproduction = {
            "executed": True,
            "availability_status": status_h5,
            "feature_names": names_h5,
            "n_oos": repro["n_oos"],
            "reproduced_win_rate": repro["win_rate"],
            "reproduced_auc": repro["auc"],
            "reproduced_ev_lcb_95": repro["ev_lcb_95"],
            "reproduced_gross_bps": repro["conventional_cost_model"]["gross_mean_bps"],
            "reproduced_net_bps": repro["conventional_cost_model"]["net_mean_bps_documented_floor"],
        }
        if front_h_reported_h5 is not None:
            reproduction["front_h_reported_win_rate"] = front_h_reported_h5.get("win_rate")
            reproduction["front_h_reported_auc"] = front_h_reported_h5.get("auc")
            reproduction["abs_diff_win_rate"] = abs(repro["win_rate"] - float(front_h_reported_h5.get("win_rate", 0.0)))
            reproduction["abs_diff_auc"] = abs(repro["auc"] - float(front_h_reported_h5.get("auc", 0.0)))
            reproduction["exact_reproduction"] = (
                reproduction["abs_diff_win_rate"] < 1e-9 and reproduction["abs_diff_auc"] < 1e-9
            )

    return {
        "fronts_inventory": inventory,
        "h5_independent_reproduction": reproduction,
        "contract_and_methodology_divergences": divergences,
    }


# =====================================================================
# 3. CAUSAL MARKET REGIME ENGINE (SECTION 6)
# =====================================================================

@dataclass(frozen=True)
class CausalRegimeThresholds:
    trend_er_min: float = 0.40
    lateral_er_max: float = 0.25
    high_vol_z: float = 1.25
    low_vol_z: float = -0.75
    vol_expansion_ratio: float = 1.35
    vol_contraction_ratio: float = 0.72
    liq_imb_abs_min: float = 0.35
    flow_pressure_min: float = 0.25
    low_liq_depth_z: float = -1.0


class CausalMarketRegimeClassifier:
    """Strictly causal 10-category market regime classifier (uses ONLY data <= t).

    Never uses future bars or post-hoc WIN/LOSS labels. Emits multi-label flags,
    a primary regime label, numeric causal regime features, and an explicit
    classification uncertainty score in [0, 1].
    """

    def __init__(self, thresholds: CausalRegimeThresholds | None = None) -> None:
        self.thresholds = thresholds or CausalRegimeThresholds()

    def classify(self, bars: Mapping[str, Any]) -> dict[str, Any]:
        th = self.thresholds
        c = np.asarray(bars["c"], dtype=np.float64)
        o = np.asarray(bars["o"], dtype=np.float64)
        h = np.asarray(bars["h"], dtype=np.float64)
        l = np.asarray(bars["l"], dtype=np.float64)
        bv = np.asarray(bars["buy_vol"], dtype=np.float64)
        sv = np.asarray(bars["sell_vol"], dtype=np.float64)
        rv = np.asarray(bars["intrabar_rv"], dtype=np.float64)
        has_book = bool(bars.get("has_book", False))
        n = len(c)

        # Causal Kaufman Efficiency Ratio over 20 bars: |c[t] - c[t-20]| / sum(|diff(c)|)
        abs_dc = np.abs(np.diff(c, prepend=c[0]))
        path_20 = _rolling_mean_fast(abs_dc, 20) * 20.0
        net_20 = np.zeros(n, dtype=np.float64)
        if n > 20:
            net_20[20:] = np.abs(c[20:] - c[:-20])
        elif n > 1:
            net_20[1:] = np.abs(c[1:] - c[0])
        er_20 = np.clip(net_20 / np.maximum(path_20, EPS), 0.0, 1.0)

        # Causal volatility z-score and short/long expansion ratio
        rv_z20 = _causal_zscore(rv, 20)
        rv_s5 = _rolling_mean_fast(rv, 5)
        rv_l30 = _rolling_mean_fast(rv, 30)
        vol_ratio = np.clip(rv_s5 / np.maximum(rv_l30, EPS), 0.0, 5.0)

        # Causal aggressive order-flow pressure
        ofi = (bv - sv) / np.maximum(bv + sv, EPS)
        ofi_ma5 = _rolling_mean_fast(ofi, 5)

        # Causal liquidity imbalance & depth (only if real bookTicker exists)
        if has_book:
            li_mean = np.nan_to_num(np.asarray(bars["mean_liq_imb"], dtype=np.float64), nan=0.0)
            bq = np.nan_to_num(np.asarray(bars["bid_qty"], dtype=np.float64), nan=0.0)
            aq = np.nan_to_num(np.asarray(bars["ask_qty"], dtype=np.float64), nan=0.0)
            depth_z20 = _causal_zscore(np.log1p(np.maximum(bq + aq, 0.0)), 20)
        else:
            li_mean = np.zeros(n, dtype=np.float64)
            depth_z20 = _causal_zscore(np.log1p(np.maximum(bv + sv, 0.0)), 20)

        flags: dict[str, np.ndarray] = {
            "TREND": (er_20 >= th.trend_er_min),
            "RANGE_LATERAL": (er_20 <= th.lateral_er_max),
            "HIGH_VOLATILITY": (rv_z20 >= th.high_vol_z),
            "LOW_VOLATILITY": (rv_z20 <= th.low_vol_z),
            "VOLATILITY_EXPANSION": (vol_ratio >= th.vol_expansion_ratio),
            "VOLATILITY_CONTRACTION": (vol_ratio <= th.vol_contraction_ratio),
            "LIQUIDITY_IMBALANCE": (np.abs(li_mean) >= th.liq_imb_abs_min) if has_book else np.zeros(n, dtype=bool),
            "BUY_PRESSURE": (ofi_ma5 >= th.flow_pressure_min),
            "SELL_PRESSURE": (ofi_ma5 <= -th.flow_pressure_min),
            "LOW_LIQUIDITY": (depth_z20 <= th.low_liq_depth_z),
        }

        # Deterministic primary regime label (strictly causal priority)
        primary: list[str] = []
        uncertainty = np.zeros(n, dtype=np.float64)
        for i in range(n):
            if flags["HIGH_VOLATILITY"][i]:
                primary.append("HIGH_VOLATILITY")
            elif flags["LOW_LIQUIDITY"][i]:
                primary.append("LOW_LIQUIDITY")
            elif flags["LIQUIDITY_IMBALANCE"][i]:
                primary.append("LIQUIDITY_IMBALANCE")
            elif flags["VOLATILITY_EXPANSION"][i]:
                primary.append("VOLATILITY_EXPANSION")
            elif flags["TREND"][i]:
                primary.append("TREND")
            elif flags["RANGE_LATERAL"][i]:
                primary.append("RANGE_LATERAL")
            elif flags["BUY_PRESSURE"][i]:
                primary.append("BUY_PRESSURE")
            elif flags["SELL_PRESSURE"][i]:
                primary.append("SELL_PRESSURE")
            elif flags["LOW_VOLATILITY"][i]:
                primary.append("LOW_VOLATILITY")
            else:
                primary.append("VOLATILITY_CONTRACTION" if flags["VOLATILITY_CONTRACTION"][i] else "NEUTRAL_MIXED")

            # Uncertainty: proximity to ER & vol thresholds + penalty when book is unavailable
            d_er = min(abs(er_20[i] - th.trend_er_min), abs(er_20[i] - th.lateral_er_max))
            d_vol = min(abs(rv_z20[i] - th.high_vol_z), abs(rv_z20[i] - th.low_vol_z))
            boundary_unc = math.exp(-3.0 * min(d_er, 1.0)) * 0.5 + math.exp(-1.5 * min(d_vol, 3.0)) * 0.35
            book_penalty = 0.0 if has_book else 0.15
            uncertainty[i] = float(np.clip(boundary_unc + book_penalty, 0.0, 1.0))

        # Numeric matrix for downstream interaction models (strictly causal)
        regime_matrix = np.column_stack(
            [
                er_20,
                rv_z20,
                vol_ratio,
                ofi_ma5,
                li_mean,
                depth_z20,
                uncertainty,
                flags["TREND"].astype(np.float64),
                flags["RANGE_LATERAL"].astype(np.float64),
                flags["HIGH_VOLATILITY"].astype(np.float64),
            ]
        )
        regime_feature_names = [
            "reg_er20",
            "reg_rv_z20",
            "reg_vol_ratio",
            "reg_ofi_ma5",
            "reg_liq_imb",
            "reg_depth_z20",
            "reg_uncertainty",
            "reg_is_trend",
            "reg_is_lateral",
            "reg_is_high_vol",
        ]

        counts = {k: int(np.sum(v)) for k, v in flags.items()}
        shares = {k: float(np.mean(v)) if n > 0 else 0.0 for k, v in flags.items()}
        return {
            "primary_regimes": primary,
            "flags": flags,
            "uncertainty": uncertainty,
            "mean_uncertainty": float(np.mean(uncertainty)) if n > 0 else 1.0,
            "regime_counts": counts,
            "regime_shares": shares,
            "regime_matrix": regime_matrix,
            "regime_feature_names": regime_feature_names,
            "has_book": has_book,
        }


def verify_regime_anti_leakage(bars: Mapping[str, Any]) -> dict[str, Any]:
    """Perturb all data strictly after t_cut and prove zero regime/feature drift up to t_cut."""
    n = len(bars["c"])
    t_cut = max(30, int(n * 0.6))
    perturbed = {k: (np.array(v, copy=True) if isinstance(v, np.ndarray) else v) for k, v in bars.items()}
    for key in (
        "o", "h", "l", "c", "v", "buy_vol", "sell_vol", "intrabar_rv",
        "mean_liq_imb", "bid_qty", "ask_qty", "spread_bps",
    ):
        if key in perturbed and isinstance(perturbed[key], np.ndarray) and len(perturbed[key]) == n:
            perturbed[key][t_cut + 1 :] = perturbed[key][t_cut + 1 :] * 1.9 + 7.7

    clf = CausalMarketRegimeClassifier()
    r0 = clf.classify(bars)
    r1 = clf.classify(perturbed)
    max_diff = float(np.max(np.abs(r0["regime_matrix"][: t_cut + 1] - r1["regime_matrix"][: t_cut + 1])))
    label_mismatches = int(
        sum(1 for a, b in zip(r0["primary_regimes"][: t_cut + 1], r1["primary_regimes"][: t_cut + 1]) if a != b)
    )
    return {
        "t_cut": t_cut,
        "max_abs_diff": max_diff,
        "label_mismatches": label_mismatches,
        "passed": (max_diff == 0.0 and label_mismatches == 0),
    }


def evaluate_regime_threshold_stability_and_baseline_comparison(
    bars: Mapping[str, Any],
) -> dict[str, Any]:
    """Measure threshold perturbation stability (±15%) and compare vs Front B CausalLossRegimeDetector."""
    base_th = CausalRegimeThresholds()
    lo_th = CausalRegimeThresholds(
        trend_er_min=base_th.trend_er_min * 0.85,
        lateral_er_max=base_th.lateral_er_max * 0.85,
        high_vol_z=base_th.high_vol_z * 0.85,
        low_vol_z=base_th.low_vol_z * 0.85,
        vol_expansion_ratio=1.0 + (base_th.vol_expansion_ratio - 1.0) * 0.85,
        vol_contraction_ratio=1.0 - (1.0 - base_th.vol_contraction_ratio) * 0.85,
        liq_imb_abs_min=base_th.liq_imb_abs_min * 0.85,
        flow_pressure_min=base_th.flow_pressure_min * 0.85,
        low_liq_depth_z=base_th.low_liq_depth_z * 0.85,
    )
    hi_th = CausalRegimeThresholds(
        trend_er_min=base_th.trend_er_min * 1.15,
        lateral_er_max=base_th.lateral_er_max * 1.15,
        high_vol_z=base_th.high_vol_z * 1.15,
        low_vol_z=base_th.low_vol_z * 1.15,
        vol_expansion_ratio=1.0 + (base_th.vol_expansion_ratio - 1.0) * 1.15,
        vol_contraction_ratio=1.0 - (1.0 - base_th.vol_contraction_ratio) * 1.15,
        liq_imb_abs_min=base_th.liq_imb_abs_min * 1.15,
        flow_pressure_min=base_th.flow_pressure_min * 1.15,
        low_liq_depth_z=base_th.low_liq_depth_z * 1.15,
    )
    r_base = CausalMarketRegimeClassifier(base_th).classify(bars)
    r_lo = CausalMarketRegimeClassifier(lo_th).classify(bars)
    r_hi = CausalMarketRegimeClassifier(hi_th).classify(bars)
    n = len(bars["c"])
    agree_lo = float(np.mean([a == b for a, b in zip(r_base["primary_regimes"], r_lo["primary_regimes"])])) if n else 0.0
    agree_hi = float(np.mean([a == b for a, b in zip(r_base["primary_regimes"], r_hi["primary_regimes"])])) if n else 0.0

    # Compare vs existing Front B CausalLossRegimeDetector (OHLCV-only)
    fb_det = CausalLossRegimeDetector()
    fb_out = fb_det.evaluate_series(bars["o"], bars["h"], bars["l"], bars["c"])
    fb_adverse = np.array([reg == "ADVERSE" for reg in fb_out["regimes"]], dtype=bool)
    fi_adverse = r_base["flags"]["HIGH_VOLATILITY"] | r_base["flags"]["LOW_LIQUIDITY"] | r_base["flags"]["RANGE_LATERAL"]
    adverse_agreement = float(np.mean(fb_adverse == fi_adverse)) if n else 0.0

    return {
        "threshold_minus_15pct_agreement": agree_lo,
        "threshold_plus_15pct_agreement": agree_hi,
        "mean_uncertainty": r_base["mean_uncertainty"],
        "front_b_adverse_rate": float(np.mean(fb_adverse)) if n else 0.0,
        "front_i_adverse_rate": float(np.mean(fi_adverse)) if n else 0.0,
        "adverse_agreement_vs_front_b": adverse_agreement,
        "regime_shares": r_base["regime_shares"],
    }


# =====================================================================
# 4. PARAMETERIZED H5 + COST SENSITIVITY + PERSISTENCE SUITE (SECTION 5)
# =====================================================================

def compute_h5_features_param(bars: Mapping[str, Any], z_window: int = 20) -> tuple[np.ndarray, list[str], str]:
    """Compute H5_LIQUIDITY_IMBALANCE features with configurable causal rolling z-score window."""
    n = len(bars["c"])
    if not bool(bars.get("has_book", False)):
        return np.zeros((n, 0), dtype=np.float64), [], "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK"
    bq = np.nan_to_num(np.asarray(bars["bid_qty"], dtype=np.float64), nan=0.0)
    aq = np.nan_to_num(np.asarray(bars["ask_qty"], dtype=np.float64), nan=0.0)
    li_last = (bq - aq) / np.maximum(bq + aq, EPS)
    li_mean = np.nan_to_num(np.asarray(bars["mean_liq_imb"], dtype=np.float64), nan=0.0)
    d_li = np.diff(li_mean, prepend=li_mean[0])
    cols = [li_last, li_mean, d_li, _causal_zscore(li_mean, z_window)]
    return np.column_stack(cols), ["liq_imb_last", "liq_imb_mean", "delta_liq_imb", f"liq_imb_z{z_window}"], "AVAILABLE"


def _wf_oos_logreg_c(
    X: np.ndarray,
    y: np.ndarray,
    C: float = 1.0,
    n_folds: int = 4,
    embargo: int = 5,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Purged walk-forward logistic regression with configurable L2 C (strictly causal)."""
    n = len(y)
    splits = purged_walk_forward_splits(
        n, n_folds=n_folds, embargo_bars=embargo, min_train_bars=min(200, max(60, n // 4))
    )
    idxs, probs, ys = [], [], []
    for tr, te in splits:
        tr_ok = tr[np.isfinite(y[tr]) & np.all(np.isfinite(X[tr]), axis=1)]
        te_ok = te[np.isfinite(y[te]) & np.all(np.isfinite(X[te]), axis=1)]
        if len(tr_ok) < 40 or len(te_ok) < 10:
            continue
        y_tr = y[tr_ok].astype(np.int64)
        if len(np.unique(y_tr)) < 2:
            continue
        sc = StandardScaler()
        X_tr = sc.fit_transform(X[tr_ok])
        X_te = sc.transform(X[te_ok])
        clf = LogisticRegression(max_iter=300, random_state=42) if C == 1.0 else LogisticRegression(C=C, max_iter=300, random_state=42)
        clf.fit(X_tr, y_tr)
        p = np.clip(clf.predict_proba(X_te)[:, 1], 1e-4, 1.0 - 1e-4)
        idxs.append(te_ok)
        probs.append(p)
        ys.append(y[te_ok])
    if not idxs:
        return np.array([], dtype=np.int64), np.array([], dtype=np.float64), np.array([], dtype=np.float64)
    return np.concatenate(idxs), np.concatenate(probs), np.concatenate(ys)


def build_cost_sensitivity_report(
    bars: Mapping[str, Any],
    oos_idx: np.ndarray,
    oos_p: np.ndarray,
    market: str,
) -> dict[str, Any]:
    """Separate observed/documented costs from explicitly labeled simulated sensitivity scenarios."""
    c = np.asarray(bars["c"], dtype=np.float64)
    fut_r = np.zeros(len(c), dtype=np.float64)
    fut_r[:-1] = (c[1:] - c[:-1]) / np.maximum(c[:-1], EPS)
    pos = np.where(oos_p >= 0.5, 1.0, -1.0)
    has_book = bool(bars.get("has_book", False))
    sp = np.asarray(bars["spread_bps"], dtype=np.float64)[oos_idx] if has_book else None
    base = evaluate_market_cost_model(market, fut_r[oos_idx], pos, observed_spread_bps=sp)
    gross_bps = float(base["gross_mean_bps"])
    obs_spread_bps = float(base["mean_observed_spread_bps"]) if base["mean_observed_spread_bps"] is not None else None
    doc_fee_rt = float(base["fee_bps_round_trip"]) if base.get("fee_bps_round_trip") is not None else None

    # Simulated sensitivity scenarios — NEVER presented as observed costs
    spread_eff = obs_spread_bps if obs_spread_bps is not None else 0.0
    scenarios = {
        "documented_vip0_taker_observed_spread": {
            "kind": "OBSERVED_SPREAD_PLUS_DOCUMENTED_FEE" if obs_spread_bps is not None and doc_fee_rt is not None else "INCONCLUSIVE_UNKNOWN_COSTS",
            "round_trip_cost_bps": (doc_fee_rt + spread_eff) if (doc_fee_rt is not None and obs_spread_bps is not None) else None,
            "net_mean_bps": (gross_bps - doc_fee_rt - spread_eff) if (doc_fee_rt is not None and obs_spread_bps is not None) else None,
        },
        "sim_maker_vip0_4bps_rt": {
            "kind": "COST_SIMULATION_NOT_OBSERVED",
            "round_trip_cost_bps": 4.0 + spread_eff,
            "net_mean_bps": gross_bps - 4.0 - spread_eff,
        },
        "sim_vip_low_2bps_rt": {
            "kind": "COST_SIMULATION_NOT_OBSERVED",
            "round_trip_cost_bps": 2.0 + spread_eff,
            "net_mean_bps": gross_bps - 2.0 - spread_eff,
        },
        "sim_taker_plus_2bps_slippage_per_side": {
            "kind": "COST_SIMULATION_NOT_OBSERVED",
            "round_trip_cost_bps": (doc_fee_rt or 10.0) + spread_eff + 4.0,
            "net_mean_bps": gross_bps - (doc_fee_rt or 10.0) - spread_eff - 4.0,
        },
        "sim_taker_plus_5bps_slippage_per_side": {
            "kind": "COST_SIMULATION_NOT_OBSERVED",
            "round_trip_cost_bps": (doc_fee_rt or 10.0) + spread_eff + 10.0,
            "net_mean_bps": gross_bps - (doc_fee_rt or 10.0) - spread_eff - 10.0,
        },
    }
    return {
        "market": market,
        "cost_status": base["cost_status"],
        "gross_mean_bps": gross_bps,
        "observed_spread_bps": obs_spread_bps,
        "documented_round_trip_fee_bps": doc_fee_rt,
        "net_mean_bps_documented_floor": base["net_mean_bps_documented_floor"],
        "unknown_cost_components": (
            []
            if (obs_spread_bps is not None and doc_fee_rt is not None)
            else ["observed_spread_bps", "realized_slippage_bps", "execution_latency_bps"]
        ),
        "scenarios": scenarios,
    }


def evaluate_h5_persistence_on_dataset(
    bars: Mapping[str, Any],
    m5_bars: Mapping[str, Any] | None = None,
    m15_bars: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run full H5 evaluation, OHLCV baseline comparison, H1-H8 comparison, parameter sweep & cost sensitivity."""
    symbol = str(bars["symbol"])
    market = str(bars["market"])
    period_id = str(bars["period_id"])
    has_book = bool(bars.get("has_book", False))
    c = np.asarray(bars["c"], dtype=np.float64)
    y = np.asarray(build_directional_targets(c), dtype=np.float64)

    # Frozen OHLCV baseline
    X_ohlcv = extract_minimal_causal_features(bars["o"], bars["h"], bars["l"], bars["c"])
    idx_b, p_b, y_b = _evaluate_binary_oos(X_ohlcv, y, n_folds=4, embargo=5)
    ohlcv_res = _summarize_model_oos("OHLCV_FROZEN_BASELINE", idx_b, p_b, y_b, bars, market)

    # All H1-H8 comparison
    h1_h8: dict[str, Any] = {}
    for spec in FRONT_H_HYPOTHESES_CATALOG:
        hid = spec["id"]
        X_h, _, status = compute_microstructure_hypothesis_features(bars, hid, m5_bars=m5_bars, m15_bars=m15_bars)
        if status != "AVAILABLE":
            h1_h8[hid] = {"status": status, "promotion_status": STATUS_INSUFFICIENT_EVIDENCE}
            continue
        ix, pr, yt = _evaluate_binary_oos(X_h, y, n_folds=4, embargo=5)
        summ = _summarize_model_oos(hid, ix, pr, yt, bars, market)
        summ["status"] = "EVALUATED"
        h1_h8[hid] = summ

    if not has_book:
        return {
            "symbol": symbol,
            "market": market,
            "period_id": period_id,
            "has_book": False,
            "status": "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK",
            "promotion_status": STATUS_INSUFFICIENT_EVIDENCE,
            "ohlcv_baseline": ohlcv_res,
            "h1_h8": h1_h8,
            "h5_default": None,
            "parameter_stability": [],
            "cost_sensitivity": None,
            "incremental_vs_ohlcv": None,
        }

    # H5 default + parameter stability sweep
    X_h5, _, _ = compute_h5_features_param(bars, z_window=20)
    idx_5, p_5, y_5 = _evaluate_binary_oos(X_h5, y, n_folds=4, embargo=5)
    h5_res = _summarize_model_oos("H5_LIQUIDITY_IMBALANCE", idx_5, p_5, y_5, bars, market)
    cost_sens = build_cost_sensitivity_report(bars, idx_5, p_5, market)

    sweep: list[dict[str, Any]] = []
    for zw in (10, 20, 40):
        Xz, _, _ = compute_h5_features_param(bars, z_window=zw)
        for C_val in (0.1, 1.0, 5.0):
            ix, pr, yt = _wf_oos_logreg_c(Xz, y, C=C_val, n_folds=4, embargo=5)
            sm = _summarize_model_oos(f"H5_z{zw}_C{C_val}", ix, pr, yt, bars, market)
            sweep.append(
                {
                    "z_window": zw,
                    "C": C_val,
                    "n_oos": sm["n_oos"],
                    "win_rate": sm["win_rate"],
                    "auc": sm["auc"],
                    "ev_lcb_95": sm["ev_lcb_95"],
                    "net_bps": sm.get("conventional_cost_model", {}).get("net_mean_bps_documented_floor"),
                }
            )

    wrs = [r["win_rate"] for r in sweep]
    aucs = [r["auc"] for r in sweep]
    inc = {
        "delta_win_rate_vs_ohlcv": float(h5_res["win_rate"] - ohlcv_res["win_rate"]),
        "delta_auc_vs_ohlcv": float(h5_res["auc"] - ohlcv_res["auc"]),
        "delta_brier_vs_ohlcv": float(h5_res["brier"] - ohlcv_res["brier"]),
        "delta_ev_lcb_95_vs_ohlcv": float(h5_res["ev_lcb_95"] - ohlcv_res["ev_lcb_95"]),
        "param_sweep_wr_range": float(max(wrs) - min(wrs)) if wrs else 0.0,
        "param_sweep_auc_range": float(max(aucs) - min(aucs)) if aucs else 0.0,
    }

    return {
        "symbol": symbol,
        "market": market,
        "period_id": period_id,
        "has_book": True,
        "status": "EVALUATED",
        "ohlcv_baseline": ohlcv_res,
        "h1_h8": h1_h8,
        "h5_default": h5_res,
        "h5_oos_idx": idx_5,
        "h5_oos_p": p_5,
        "h5_oos_y": y_5,
        "parameter_stability": sweep,
        "cost_sensitivity": cost_sens,
        "incremental_vs_ohlcv": inc,
    }


# =====================================================================
# 5. INTERACTIONS, GENERALIZATION & ABLATION (SECTION 7)
# =====================================================================

def evaluate_interactions_and_ablation(
    bars: Mapping[str, Any],
    regime_out: Mapping[str, Any],
    m5_bars: Mapping[str, Any] | None = None,
    m15_bars: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate all 8 Section-7 interaction hypotheses + ablation deltas vs simple models."""
    market = str(bars["market"])
    has_book = bool(bars.get("has_book", False))
    c = np.asarray(bars["c"], dtype=np.float64)
    o = np.asarray(bars["o"], dtype=np.float64)
    h = np.asarray(bars["h"], dtype=np.float64)
    l = np.asarray(bars["l"], dtype=np.float64)
    y = np.asarray(build_directional_targets(c), dtype=np.float64)

    X_ohlcv = extract_minimal_causal_features(o, h, l, c)
    X_h1, _, _ = compute_microstructure_hypothesis_features(bars, "H1_ORDER_FLOW_IMBALANCE")
    X_h2, _, _ = compute_microstructure_hypothesis_features(bars, "H2_VOLUME_DELTA")
    X_h4, _, _ = compute_microstructure_hypothesis_features(bars, "H4_AGGRESSIVE_TRADE_FLOW")
    X_h5, _, st_h5 = compute_microstructure_hypothesis_features(bars, "H5_LIQUIDITY_IMBALANCE")
    X_h7, _, _ = compute_microstructure_hypothesis_features(bars, "H7_VOLATILITY_FLOW_INTERACTION")
    X_h8, _, _ = compute_microstructure_hypothesis_features(bars, "H8_MULTI_SCALE_PREDICTIVE", m5_bars=m5_bars, m15_bars=m15_bars)
    X_reg = np.asarray(regime_out["regime_matrix"], dtype=np.float64)

    # Causal directional context (close vs rolling 20-bar mean, 5-bar momentum)
    ma20 = _rolling_mean_fast(c, 20)
    dir_ctx = np.column_stack(
        [
            (c - ma20) / np.maximum(ma20, EPS) * 10_000.0,
            np.where(np.arange(len(c)) >= 5, (c - np.roll(c, 5)) / np.maximum(np.roll(c, 5), EPS) * 10_000.0, 0.0),
        ]
    )
    # Causal intrabar move quality (body-to-range ratio, close position in range)
    rng = np.maximum(h - l, EPS)
    move_qual = np.column_stack([(c - o) / rng, (c - l) / rng - 0.5])

    combos: dict[str, tuple[np.ndarray | None, str]] = {
        "INT1_OHLCV_PLUS_H5": (np.column_stack([X_ohlcv, X_h5]) if has_book else None, st_h5),
        "INT2_OHLCV_PLUS_H4": (np.column_stack([X_ohlcv, X_h4]), "AVAILABLE"),
        "INT3_LIQUIDITY_PLUS_VOLUME_DELTA": (np.column_stack([X_h5, X_h2]) if has_book else None, st_h5),
        "INT4_REGIME_PLUS_LIQUIDITY": (np.column_stack([X_reg, X_h5]) if has_book else None, st_h5),
        "INT5_REGIME_PLUS_VOLATILITY": (np.column_stack([X_reg, X_h7]), "AVAILABLE"),
        "INT6_AGGRESSIVE_FLOW_PLUS_DIRECTIONAL_CONTEXT": (np.column_stack([X_h4, dir_ctx]), "AVAILABLE"),
        "INT7_MICROSTRUCTURE_PLUS_MOVE_QUALITY": (
            np.column_stack([X_h1, X_h4, X_h5, move_qual]) if has_book else np.column_stack([X_h1, X_h4, move_qual]),
            "AVAILABLE",
        ),
        "INT8_MULTI_TIMEFRAME_M1_M5_M15": (np.column_stack([X_h8, X_h5]) if has_book else X_h8, "AVAILABLE"),
    }

    results: dict[str, Any] = {}
    for cid, (X_c, st) in combos.items():
        if X_c is None or st != "AVAILABLE":
            results[cid] = {"status": st, "promotion_status": STATUS_INSUFFICIENT_EVIDENCE}
            continue
        ix, pr, yt = _evaluate_binary_oos(X_c, y, n_folds=4, embargo=5)
        sm = _summarize_model_oos(cid, ix, pr, yt, bars, market)
        sm["status"] = "EVALUATED"
        sm["n_features"] = int(X_c.shape[1])
        results[cid] = sm

    # Ablation: compare simple H5 (4 feats) vs OHLCV (minimal) vs OHLCV+H5 vs ALL_COMBINED
    ablation: dict[str, Any] = {}
    idx_o, p_o, y_o = _evaluate_binary_oos(X_ohlcv, y, n_folds=4, embargo=5)
    sm_o = _summarize_model_oos("ABL_OHLCV_ONLY", idx_o, p_o, y_o, bars, market)
    ablation["OHLCV_ONLY"] = {"win_rate": sm_o["win_rate"], "auc": sm_o["auc"], "brier": sm_o["brier"], "ev_lcb_95": sm_o["ev_lcb_95"], "n_features": int(X_ohlcv.shape[1])}
    if has_book:
        idx_5, p_5, y_5 = _evaluate_binary_oos(X_h5, y, n_folds=4, embargo=5)
        sm_5 = _summarize_model_oos("ABL_H5_ONLY", idx_5, p_5, y_5, bars, market)
        ablation["H5_ONLY_SIMPLE"] = {"win_rate": sm_5["win_rate"], "auc": sm_5["auc"], "brier": sm_5["brier"], "ev_lcb_95": sm_5["ev_lcb_95"], "n_features": int(X_h5.shape[1])}
        X_all = np.column_stack([X_ohlcv, X_h1, X_h2, X_h4, X_h5, X_h7, X_reg])
        idx_a, p_a, y_a = _evaluate_binary_oos(X_all, y, n_folds=4, embargo=5)
        sm_a = _summarize_model_oos("ABL_COMPLEX_ALL", idx_a, p_a, y_a, bars, market)
        ablation["COMPLEX_ALL"] = {"win_rate": sm_a["win_rate"], "auc": sm_a["auc"], "brier": sm_a["brier"], "ev_lcb_95": sm_a["ev_lcb_95"], "n_features": int(X_all.shape[1])}
        ablation["delta_complex_minus_h5_simple_wr"] = float(sm_a["win_rate"] - sm_5["win_rate"])
        ablation["delta_complex_minus_h5_simple_auc"] = float(sm_a["auc"] - sm_5["auc"])
        ablation["delta_ohlcv_h5_minus_h5_only_wr"] = float(results["INT1_OHLCV_PLUS_H5"]["win_rate"] - sm_5["win_rate"])
        ablation["simpler_model_preferred"] = bool(sm_5["auc"] >= sm_a["auc"])

    return {"interactions": results, "ablation": ablation}


# =====================================================================
# 6. SELECTIVE OPPORTUNITY GATE & ABSTENTION ANALYSIS (SECTION 8)
# =====================================================================

def evaluate_selective_abstention_gate(
    bars: Mapping[str, Any],
    oos_idx: np.ndarray,
    oos_p: np.ndarray,
    oos_y: np.ndarray,
    regime_out: Mapping[str, Any],
    market: str,
    payout: float = DEFAULT_PAYOUT,
) -> dict[str, Any]:
    """Sweep probability thresholds and measure coverage, abstention, false blocks, and EV_LCB_95."""
    n_total = int(len(oos_y))
    if n_total == 0:
        return {"n_oos": 0, "thresholds": [], "by_regime": {}}

    c = np.asarray(bars["c"], dtype=np.float64)
    fut_r = np.zeros(len(c), dtype=np.float64)
    fut_r[:-1] = (c[1:] - c[:-1]) / np.maximum(c[:-1], EPS)
    sp = np.asarray(bars["spread_bps"], dtype=np.float64) if bool(bars.get("has_book", False)) else None

    pred_up = oos_p >= 0.5
    base_wins = (pred_up == (oos_y >= 0.5))
    conf = np.maximum(oos_p, 1.0 - oos_p)

    rows: list[dict[str, Any]] = []
    for thr in (0.50, 0.52, 0.54, BREAKEVEN_WIN_RATE_80, 0.58, 0.60):
        take = conf >= thr
        n_take = int(np.sum(take))
        n_abs = n_total - n_take
        cov = float(n_take / n_total)
        abs_pct = float(n_abs / n_total)

        blocked = ~take
        loss_avoided = int(np.sum(blocked & (~base_wins)))
        win_blocked = int(np.sum(blocked & base_wins))
        total_losses = int(np.sum(~base_wins))
        total_wins = int(np.sum(base_wins))
        loss_avoid_rate = float(loss_avoided / total_losses) if total_losses > 0 else 0.0
        false_block_rate = float(win_blocked / total_wins) if total_wins > 0 else 0.0

        n_comprar = int(np.sum(take & pred_up))
        n_vender = int(np.sum(take & (~pred_up)))

        if n_take == 0:
            rows.append(
                {
                    "threshold": float(thr),
                    "n_trades": 0,
                    "n_comprar": 0,
                    "n_vender": 0,
                    "n_aguardar": n_abs,
                    "coverage": 0.0,
                    "abstention_rate": 1.0,
                    "win_rate": None,
                    "ev_80_reference": None,
                    "ev_lcb_95": None,
                    "gross_mean_bps": None,
                    "net_mean_bps": None,
                    "loss_avoided": loss_avoided,
                    "win_blocked": win_blocked,
                    "loss_avoid_rate": loss_avoid_rate,
                    "false_block_rate": false_block_rate,
                    "sample_status": STATUS_INSUFFICIENT_EVIDENCE,
                    "abstention_warning": "100%_AGUARDAR_NOT_AN_ASSERTIVENESS_IMPROVEMENT",
                }
            )
            continue

        w_sel = base_wins[take].astype(np.float64)
        wr = float(np.mean(w_sel))
        ev_80 = payout * wr - (1.0 - wr)
        boot = moving_block_bootstrap_ev_lcb(w_sel, payout=payout, block_size=min(10, max(2, n_take // 5)), n_boot=300, seed=42)
        pos_sel = np.where(pred_up[take], 1.0, -1.0)
        cost_sel = evaluate_market_cost_model(
            market=market,
            gross_returns=fut_r[oos_idx[take]],
            positions=pos_sel,
            observed_spread_bps=(sp[oos_idx[take]] if sp is not None else None),
        )
        sample_status = "SUFFICIENT_SAMPLE" if n_take >= MIN_SAMPLE_FOR_GATE_SLICE else STATUS_INSUFFICIENT_EVIDENCE
        rows.append(
            {
                "threshold": float(thr),
                "n_trades": n_take,
                "n_comprar": n_comprar,
                "n_vender": n_vender,
                "n_aguardar": n_abs,
                "coverage": cov,
                "abstention_rate": abs_pct,
                "win_rate": wr,
                "ev_80_reference": float(ev_80),
                "ev_lcb_95": float(boot["ev_lcb"]),
                "ev_ci95_low": float(boot["ev_lcb"]),
                "gross_mean_bps": float(cost_sel["gross_mean_bps"]),
                "net_mean_bps": cost_sel["net_mean_bps_documented_floor"],
                "cost_status": cost_sel["cost_status"],
                "loss_avoided": loss_avoided,
                "win_blocked": win_blocked,
                "loss_avoid_rate": loss_avoid_rate,
                "false_block_rate": false_block_rate,
                "sample_status": sample_status,
                "abstention_warning": None,
            }
        )

    # Breakdown by causal regime (at full OOS coverage)
    by_regime: dict[str, Any] = {}
    for reg_name, reg_arr in regime_out["flags"].items():
        mask = np.asarray(reg_arr, dtype=bool)[oos_idx]
        n_r = int(np.sum(mask))
        if n_r < 25:
            by_regime[reg_name] = {"n_oos": n_r, "status": STATUS_INSUFFICIENT_EVIDENCE}
            continue
        w_r = base_wins[mask].astype(np.float64)
        wr_r = float(np.mean(w_r))
        ev_r = payout * wr_r - (1.0 - wr_r)
        boot_r = moving_block_bootstrap_ev_lcb(w_r, payout=payout, block_size=min(10, max(2, n_r // 5)), n_boot=200, seed=42)
        pos_r = np.where(pred_up[mask], 1.0, -1.0)
        cost_r = evaluate_market_cost_model(
            market=market,
            gross_returns=fut_r[oos_idx[mask]],
            positions=pos_r,
            observed_spread_bps=(sp[oos_idx[mask]] if sp is not None else None),
        )
        by_regime[reg_name] = {
            "n_oos": n_r,
            "status": "EVALUATED",
            "win_rate": wr_r,
            "ev_80_reference": float(ev_r),
            "ev_lcb_95": float(boot_r["ev_lcb"]),
            "gross_mean_bps": float(cost_r["gross_mean_bps"]),
            "net_mean_bps": cost_r["net_mean_bps_documented_floor"],
        }

    return {"n_oos": n_total, "thresholds": rows, "by_regime": by_regime}


# =====================================================================
# 7. INCREMENTAL LOSS ENGINE VALIDATION (SECTION 9)
# =====================================================================

def evaluate_front_i_loss_engine(
    bars: Mapping[str, Any],
    oos_idx: np.ndarray,
    oos_p: np.ndarray,
    oos_y: np.ndarray,
    regime_out: Mapping[str, Any],
) -> dict[str, Any]:
    """Evaluate all 10 causal pre-entry LOSS factors and measure loss_recall - false_block_risk."""
    n_oos = int(len(oos_y))
    if n_oos == 0:
        return {"n_oos": 0, "factors": {}, "incremental_loss_filter_justified": False}

    c = np.asarray(bars["c"], dtype=np.float64)
    o = np.asarray(bars["o"], dtype=np.float64)
    h = np.asarray(bars["h"], dtype=np.float64)
    l = np.asarray(bars["l"], dtype=np.float64)
    bv = np.asarray(bars["buy_vol"], dtype=np.float64)
    sv = np.asarray(bars["sell_vol"], dtype=np.float64)
    tc = np.asarray(bars["trade_count"], dtype=np.float64)
    rv = np.asarray(bars["intrabar_rv"], dtype=np.float64)
    has_book = bool(bars.get("has_book", False))
    n = len(c)

    pred_dir = np.where(oos_p >= 0.5, 1.0, -1.0)
    is_loss = ((oos_p >= 0.5) != (oos_y >= 0.5))
    is_win = ~is_loss
    total_loss = max(1, int(np.sum(is_loss)))
    total_win = max(1, int(np.sum(is_win)))

    # Strictly causal pre-entry features
    ret_3 = np.zeros(n, dtype=np.float64)
    if n > 3:
        ret_3[3:] = (c[3:] - c[:-3]) / np.maximum(c[:-3], EPS)
    ret_3_z = _causal_zscore(ret_3, 20)

    ma20 = _rolling_mean_fast(c, 20)
    trend_dir = np.sign(c - ma20)

    tc_z = _causal_zscore(np.log1p(np.maximum(tc, 0.0)), 20)
    rng = np.maximum(h - l, EPS)
    body_ratio = np.abs(c - o) / rng
    upper_wick = (h - np.maximum(o, c)) / rng
    lower_wick = (np.minimum(o, c) - l) / rng

    ofi = (bv - sv) / np.maximum(bv + sv, EPS)
    d_ofi = np.diff(ofi, prepend=ofi[0])

    flags_oos: dict[str, tuple[np.ndarray | None, str]] = {
        "L01_LATE_ENTRY": ((pred_dir * ret_3_z[oos_idx]) > 1.5, "EVALUATED"),
        "L02_CONTEXT_DIRECTION_DIVERGENCE": ((pred_dir * trend_dir[oos_idx]) < 0.0, "EVALUATED"),
        "L03_INSUFFICIENT_MOMENTUM": ((tc_z[oos_idx] < -0.75) & (body_ratio[oos_idx] < 0.35), "EVALUATED"),
        "L04_FALSE_BREAKOUT": (
            np.where(pred_dir > 0, upper_wick[oos_idx] > 0.60, lower_wick[oos_idx] > 0.60),
            "EVALUATED",
        ),
        "L05_LATERALIZATION": (np.asarray(regime_out["flags"]["RANGE_LATERAL"], dtype=bool)[oos_idx], "EVALUATED"),
        "L06_VOLATILITY_SHOCK": (
            (
                np.asarray(regime_out["flags"]["HIGH_VOLATILITY"], dtype=bool)
                | np.asarray(regime_out["flags"]["VOLATILITY_EXPANSION"], dtype=bool)
            )[oos_idx],
            "EVALUATED",
        ),
        "L08_AGGRESSIVE_FLOW_DETERIORATION": (
            ((pred_dir * ofi[oos_idx]) < -0.15) & ((pred_dir * d_ofi[oos_idx]) < 0.0),
            "EVALUATED",
        ),
        "L10_CLASSIFICATION_UNCERTAINTY": (
            (np.abs(oos_p - 0.5) < 0.025) | (np.asarray(regime_out["uncertainty"], dtype=np.float64)[oos_idx] >= 0.65),
            "EVALUATED",
        ),
    }

    if has_book:
        li_mean = np.nan_to_num(np.asarray(bars["mean_liq_imb"], dtype=np.float64), nan=0.0)
        sp = np.nan_to_num(np.asarray(bars["spread_bps"], dtype=np.float64), nan=0.0)
        # Strictly causal rolling 80th percentile of spread over past 60 bars
        sp_p80 = np.zeros(n, dtype=np.float64)
        for i in range(n):
            w0 = max(0, i - 59)
            sp_p80[i] = float(np.percentile(sp[w0 : i + 1], 80))
        flags_oos["L07_LIQUIDITY_IMBALANCE"] = ((pred_dir * li_mean[oos_idx]) < -0.25, "EVALUATED")
        flags_oos["L09_UNFAVORABLE_SPREAD"] = (sp[oos_idx] > sp_p80[oos_idx], "EVALUATED")
    else:
        flags_oos["L07_LIQUIDITY_IMBALANCE"] = (None, "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK")
        flags_oos["L09_UNFAVORABLE_SPREAD"] = (None, "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK")

    out_factors: dict[str, Any] = {}
    any_justified = False
    for spec in LOSS_FACTOR_SPECS:
        fid = spec["id"]
        mask, status = flags_oos[fid]
        if mask is None:
            out_factors[fid] = {
                "status": status,
                "epistemic_class": spec["epistemic_class"],
                "description": spec["description"],
                "justified": False,
            }
            continue
        n_trig = int(np.sum(mask))
        loss_hit = int(np.sum(mask & is_loss))
        win_hit = int(np.sum(mask & is_win))
        loss_recall = float(loss_hit / total_loss)
        false_block_risk = float(win_hit / total_win)
        net_gain = float(loss_recall - false_block_risk)
        justified = bool(n_trig >= 30 and net_gain >= 0.05)
        if justified:
            any_justified = True
        out_factors[fid] = {
            "status": status,
            "epistemic_class": spec["epistemic_class"],
            "description": spec["description"],
            "n_triggered": n_trig,
            "loss_blocked": loss_hit,
            "win_blocked": win_hit,
            "loss_recall": loss_recall,
            "false_block_risk": false_block_risk,
            "loss_recall_minus_false_block_risk": net_gain,
            "justified": justified,
        }

    return {
        "n_oos": n_oos,
        "total_losses": int(np.sum(is_loss)),
        "total_wins": int(np.sum(is_win)),
        "factors": out_factors,
        "incremental_loss_filter_justified": any_justified,
    }


# =====================================================================
# 8. STRICT PROMOTION CLASSIFIER (SECTION 14)
# =====================================================================

def classify_hypothesis_promotion(
    *,
    n_oos: int,
    ev_lcb_95: float | None,
    net_mean_bps: float | None,
    cost_status: str,
    bh_significant: bool,
    bonferroni_significant: bool,
    anti_leakage_passed: bool,
    temporal_stable: bool,
    cross_asset_stable: bool,
    incremental_over_baseline: bool,
    reproduced_independently: bool,
) -> dict[str, Any]:
    """Classify hypothesis strictly per Section 14 criteria without relaxing any gate."""
    failed: list[str] = []
    if n_oos < MIN_SAMPLE_FOR_PROMOTION or ev_lcb_95 is None:
        return {
            "classification": STATUS_INSUFFICIENT_EVIDENCE,
            "promoted": False,
            "failed_criteria": ["insufficient_sample"],
        }
    if cost_status == "INCONCLUSIVE_UNKNOWN_COSTS" or net_mean_bps is None:
        failed.append("unknown_costs")
    if ev_lcb_95 <= 0.0:
        failed.append("ev_lcb_95_not_positive")
    if net_mean_bps is not None and net_mean_bps <= 0.0:
        failed.append("net_return_bps_not_positive")
    if not bh_significant:
        failed.append("failed_bh_fdr")
    if not anti_leakage_passed:
        failed.append("failed_anti_leakage")
    if not temporal_stable:
        failed.append("failed_temporal_stability")
    if not cross_asset_stable:
        failed.append("failed_cross_asset_stability")
    if not incremental_over_baseline:
        failed.append("no_incremental_gain_over_baseline")
    if not reproduced_independently:
        failed.append("not_independently_reproduced")

    if not failed:
        return {
            "classification": STATUS_PROMOTED_CANDIDATE,
            "promoted": True,
            "failed_criteria": [],
            "bonferroni_significant": bool(bonferroni_significant),
        }
    if (ev_lcb_95 < 0.0) or (net_mean_bps is not None and net_mean_bps < 0.0):
        status = STATUS_NEGATIVE_EDGE if "unknown_costs" not in failed else STATUS_NOT_PROMOTED
    else:
        status = STATUS_NOT_PROMOTED
    return {
        "classification": status,
        "promoted": False,
        "failed_criteria": failed,
        "bonferroni_significant": bool(bonferroni_significant),
    }


# =====================================================================
# 9. MASTER ORCHESTRATOR — RUN FRONT I FULL VALIDATION
# =====================================================================

def run_front_i_full_validation(
    datasets: Sequence[Mapping[str, Any]],
    repo_root: str | Path | None = None,
    audit_paths: Mapping[str, str | Path] | None = None,
) -> dict[str, Any]:
    """Execute the complete Front I empirical suite on real public datasets (strictly offline)."""
    period_check = validate_period_separation(datasets)
    if not period_check["valid"]:
        raise ValueError(f"Period/market separation failed: {period_check['violations']}")

    sha_check = verify_protected_files_sha256(repo_root)

    # Locate BTCUSDT Period A (2024-01) for independent Front H reproduction
    btc_2024_01 = None
    for ds in datasets:
        if (
            str(ds.get("market")) == MARKET_CRYPTO_FUTURES
            and str(ds.get("symbol")) == "BTCUSDT"
            and bool(ds.get("has_book", False))
            and "2024_01" in str(ds.get("period_id", ""))
        ):
            btc_2024_01 = ds
            break

    fronts_b_h_audit = audit_fronts_b_to_h_reproducibility(
        audit_paths=audit_paths,
        btc_book_2024_bars=btc_2024_01,
    )

    data_inventory: list[dict[str, Any]] = []
    anti_leakage: dict[str, Any] = {}
    evaluations: list[dict[str, Any]] = []

    # Track all tested hypotheses for global BH/FDR & Bonferroni correction
    all_tests: list[tuple[str, float]] = []

    for ds in datasets:
        symbol = str(ds["symbol"])
        market = str(ds["market"])
        period_id = str(ds["period_id"])
        has_book = bool(ds.get("has_book", False))
        label = f"{market}:{symbol}:{period_id}"

        validate_market_isolation(market, market)
        integ = validate_dataset_chronological_integrity(ds)
        q = dict(ds.get("quality", {}))
        data_inventory.append(
            {
                "dataset_label": label,
                "source": "Binance Public Data Vision (free, public, read-only)",
                "asset": symbol,
                "market": market,
                "period_id": period_id,
                "dates": list(ds.get("dates", [])),
                "timeframe_base": "M1",
                "has_trades": True,
                "has_book_ticker": has_book,
                "book_ticker_status": "AVAILABLE" if has_book else "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK",
                "chronological_integrity": integ,
                "quality": q,
                "known_costs": (
                    ["documented_vip0_taker_fee", "observed_top_of_book_spread"]
                    if has_book
                    else ["documented_vip0_taker_fee"]
                ),
                "unknown_costs": (
                    ["realized_slippage", "queue_latency_impact"]
                    if has_book
                    else ["observed_spread_bps", "realized_slippage", "queue_latency_impact"]
                ),
            }
        )

        # Anti-leakage proofs on M1
        al_h = verify_front_h_anti_leakage(ds)
        al_r = verify_regime_anti_leakage(ds)
        anti_leakage[label] = {
            "microstructure_features": al_h,
            "causal_regime_engine": al_r,
            "passed": bool(al_h["passed"] and al_r["passed"]),
        }

        m5 = aggregate_microstructure_m1_to_timeframe(ds, "M5")
        m15 = aggregate_microstructure_m1_to_timeframe(ds, "M15")
        m5["period_id"] = period_id
        m15["period_id"] = period_id

        # Evaluate M1, M5, M15 (full suite on M1; H5 + OHLCV + MTF on M5 & M15)
        for tf_name, tf_bars in (("M1", ds), ("M5", m5), ("M15", m15)):
            reg_out = CausalMarketRegimeClassifier().classify(tf_bars)
            reg_stab = evaluate_regime_threshold_stability_and_baseline_comparison(tf_bars)
            h5_eval = evaluate_h5_persistence_on_dataset(
                tf_bars,
                m5_bars=(m5 if tf_name == "M1" else None),
                m15_bars=(m15 if tf_name in ("M1", "M5") else None),
            )
            inter_eval = evaluate_interactions_and_ablation(
                tf_bars,
                reg_out,
                m5_bars=(m5 if tf_name == "M1" else None),
                m15_bars=(m15 if tf_name in ("M1", "M5") else None),
            )

            # Use H5 OOS predictions when book exists, else H4 aggressive flow for gate & LOSS analysis
            if has_book and h5_eval.get("h5_oos_idx") is not None:
                gate_idx = h5_eval.pop("h5_oos_idx")
                gate_p = h5_eval.pop("h5_oos_p")
                gate_y = h5_eval.pop("h5_oos_y")
                gate_model = "H5_LIQUIDITY_IMBALANCE"
            else:
                X_h4, _, _ = compute_microstructure_hypothesis_features(tf_bars, "H4_AGGRESSIVE_TRADE_FLOW")
                c_tf = np.asarray(tf_bars["c"], dtype=np.float64)
                y_tf = np.asarray(build_directional_targets(c_tf), dtype=np.float64)
                gate_idx, gate_p, gate_y = _evaluate_binary_oos(X_h4, y_tf, n_folds=4, embargo=5)
                gate_model = "H4_AGGRESSIVE_TRADE_FLOW"

            gate_eval = evaluate_selective_abstention_gate(
                tf_bars, gate_idx, gate_p, gate_y, reg_out, market
            )
            loss_eval = evaluate_front_i_loss_engine(
                tf_bars, gate_idx, gate_p, gate_y, reg_out
            )

            # Continuous targets on M1 (separate from 1-candle directional WR)
            cont_targets = None
            if tf_name == "M1":
                X_cont = (
                    compute_h5_features_param(tf_bars, 20)[0]
                    if has_book
                    else compute_microstructure_hypothesis_features(tf_bars, "H4_AGGRESSIVE_TRADE_FLOW")[0]
                )
                cont_targets = evaluate_new_predictive_targets_oos(tf_bars, X_cont, market)

            # Register all evaluated p-values for global BH/FDR & Bonferroni
            for hid, hr in h5_eval["h1_h8"].items():
                if hr.get("status") == "EVALUATED":
                    all_tests.append((f"{label}:{tf_name}:{hid}", float(hr["p_value_vs_be"])))
            for cid, cr in inter_eval["interactions"].items():
                if cr.get("status") == "EVALUATED":
                    all_tests.append((f"{label}:{tf_name}:{cid}", float(cr["p_value_vs_be"])))

            evaluations.append(
                {
                    "dataset_label": label,
                    "symbol": symbol,
                    "market": market,
                    "period_id": period_id,
                    "timeframe": tf_name,
                    "has_book": has_book,
                    "gate_source_model": gate_model,
                    "regime_summary": reg_stab,
                    "h5_persistence": h5_eval,
                    "interactions_and_ablation": inter_eval,
                    "selective_abstention_gate": gate_eval,
                    "loss_engine": loss_eval,
                    "continuous_targets": cont_targets,
                }
            )

    # Global multiple-testing correction (BH/FDR q=0.05 + Bonferroni alpha=0.05)
    pvals = [pv for _, pv in all_tests]
    mt_out = apply_multiple_testing_corrections(pvals, alpha=0.05) if pvals else []
    bh_flags = [bool(row.get("bh_significant", False)) for row in mt_out]
    bonf_flags = [bool(row.get("bonferroni_significant", False)) for row in mt_out]
    bonf_thr = 0.05 / max(1, len(pvals))
    test_sig_map: dict[str, tuple[bool, bool]] = {}
    for (tid, _), bh_ok, bonf_ok in zip(all_tests, bh_flags, bonf_flags):
        test_sig_map[tid] = (bh_ok, bonf_ok)

    # Cross-period degradation summary for H5 (M1, M5, M15) across BTC, ETH, SOL
    h5_degradation: dict[str, Any] = {}
    for tf_name in ("M1", "M5", "M15"):
        tf_deg: dict[str, Any] = {}
        for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
            ev_a = next(
                (e for e in evaluations if e["symbol"] == sym and e["timeframe"] == tf_name and e["has_book"] and "2024_01" in e["period_id"]),
                None,
            )
            ev_b = next(
                (e for e in evaluations if e["symbol"] == sym and e["timeframe"] == tf_name and e["has_book"] and "2024_03" in e["period_id"]),
                None,
            )
            if ev_a and ev_b:
                ha = ev_a["h5_persistence"]["h5_default"]
                hb = ev_b["h5_persistence"]["h5_default"]
                tf_deg[sym] = {
                    "period_a_wr": ha["win_rate"],
                    "period_b_wr": hb["win_rate"],
                    "delta_wr_b_minus_a": float(hb["win_rate"] - ha["win_rate"]),
                    "period_a_auc": ha["auc"],
                    "period_b_auc": hb["auc"],
                    "delta_auc_b_minus_a": float(hb["auc"] - ha["auc"]),
                    "period_a_ev_lcb_95": ha["ev_lcb_95"],
                    "period_b_ev_lcb_95": hb["ev_lcb_95"],
                    "period_a_net_bps": ha.get("conventional_cost_model", {}).get("net_mean_bps_documented_floor"),
                    "period_b_net_bps": hb.get("conventional_cost_model", {}).get("net_mean_bps_documented_floor"),
                    "both_periods_positive_ev_lcb": bool(ha["ev_lcb_95"] > 0.0 and hb["ev_lcb_95"] > 0.0),
                    "both_periods_positive_net_bps": bool(
                        (ha.get("conventional_cost_model", {}).get("net_mean_bps_documented_floor") or -1.0) > 0.0
                        and (hb.get("conventional_cost_model", {}).get("net_mean_bps_documented_floor") or -1.0) > 0.0
                    ),
                }
        h5_degradation[tf_name] = tf_deg

    # Apply strict Section-14 promotion classification to every evaluated hypothesis & interaction
    promoted_count = 0
    rejected_count = 0
    insufficient_count = 0
    negative_edge_count = 0

    for ev in evaluations:
        label = ev["dataset_label"]
        tf_name = ev["timeframe"]
        al_ok = bool(anti_leakage[label]["passed"])
        ohlcv_wr = float(ev["h5_persistence"]["ohlcv_baseline"]["win_rate"])

        for hid, hr in ev["h5_persistence"]["h1_h8"].items():
            if hr.get("status") != "EVALUATED":
                insufficient_count += 1
                continue
            bh_ok, bonf_ok = test_sig_map.get(f"{label}:{tf_name}:{hid}", (False, False))
            cm = hr.get("conventional_cost_model", {"net_mean_bps_documented_floor": None, "cost_status": "INCONCLUSIVE_UNKNOWN_COSTS"})
            deg = h5_degradation.get(tf_name, {}).get(ev["symbol"], {})
            temp_ok = bool(deg.get("both_periods_positive_ev_lcb", False)) if hid == "H5_LIQUIDITY_IMBALANCE" else False
            cls = classify_hypothesis_promotion(
                n_oos=int(hr["n_oos"]),
                ev_lcb_95=float(hr["ev_lcb_95"]),
                net_mean_bps=cm["net_mean_bps_documented_floor"],
                cost_status=str(cm["cost_status"]),
                bh_significant=bh_ok,
                bonferroni_significant=bonf_ok,
                anti_leakage_passed=al_ok,
                temporal_stable=temp_ok,
                cross_asset_stable=False,
                incremental_over_baseline=(float(hr["win_rate"]) > ohlcv_wr),
                reproduced_independently=bool(fronts_b_h_audit["h5_independent_reproduction"].get("exact_reproduction", False)),
            )
            hr["bh_significant"] = bh_ok
            hr["bonferroni_significant"] = bonf_ok
            hr["promotion_verdict"] = cls
            hr["promoted"] = cls["promoted"]
            if cls["promoted"]:
                promoted_count += 1
            else:
                rejected_count += 1
                if cls["classification"] == STATUS_NEGATIVE_EDGE:
                    negative_edge_count += 1
                elif cls["classification"] == STATUS_INSUFFICIENT_EVIDENCE:
                    insufficient_count += 1

        for cid, cr in ev["interactions_and_ablation"]["interactions"].items():
            if cr.get("status") != "EVALUATED":
                insufficient_count += 1
                continue
            bh_ok, bonf_ok = test_sig_map.get(f"{label}:{tf_name}:{cid}", (False, False))
            cm = cr.get("conventional_cost_model", {"net_mean_bps_documented_floor": None, "cost_status": "INCONCLUSIVE_UNKNOWN_COSTS"})
            cls = classify_hypothesis_promotion(
                n_oos=int(cr["n_oos"]),
                ev_lcb_95=float(cr["ev_lcb_95"]),
                net_mean_bps=cm["net_mean_bps_documented_floor"],
                cost_status=str(cm["cost_status"]),
                bh_significant=bh_ok,
                bonferroni_significant=bonf_ok,
                anti_leakage_passed=al_ok,
                temporal_stable=False,
                cross_asset_stable=False,
                incremental_over_baseline=(float(cr["win_rate"]) > ohlcv_wr),
                reproduced_independently=True,
            )
            cr["bh_significant"] = bh_ok
            cr["bonferroni_significant"] = bonf_ok
            cr["promotion_verdict"] = cls
            cr["promoted"] = cls["promoted"]
            if cls["promoted"]:
                promoted_count += 1
            else:
                rejected_count += 1
                if cls["classification"] == STATUS_NEGATIVE_EDGE:
                    negative_edge_count += 1
                elif cls["classification"] == STATUS_INSUFFICIENT_EVIDENCE:
                    insufficient_count += 1

    # Cross-period LOSS engine stability (check if any factor is justified in BOTH Period A and Period B)
    loss_cross_period: dict[str, Any] = {}
    for spec in LOSS_FACTOR_SPECS:
        fid = spec["id"]
        gains_a, gains_b = [], []
        for ev in evaluations:
            if ev["timeframe"] != "M1" or not ev["has_book"]:
                continue
            frec = ev["loss_engine"]["factors"].get(fid, {})
            if frec.get("status") == "EVALUATED":
                g = float(frec["loss_recall_minus_false_block_risk"])
                if "2024_01" in ev["period_id"]:
                    gains_a.append(g)
                elif "2024_03" in ev["period_id"]:
                    gains_b.append(g)
        mean_a = float(np.mean(gains_a)) if gains_a else None
        mean_b = float(np.mean(gains_b)) if gains_b else None
        loss_cross_period[fid] = {
            "epistemic_class": spec["epistemic_class"],
            "period_a_mean_net_gain": mean_a,
            "period_b_mean_net_gain": mean_b,
            "persistent_across_periods": bool(
                mean_a is not None and mean_b is not None and mean_a >= 0.05 and mean_b >= 0.05
            ),
        }

    return {
        "front": "FRONT_I_EDGE_PERSISTENCE_AND_GENERALIZATION",
        "guardrails": guardrails_snapshot(),
        "protected_files_sha256": sha_check,
        "period_separation_check": period_check,
        "fronts_b_to_h_reproducibility": fronts_b_h_audit,
        "data_inventory": data_inventory,
        "anti_leakage": anti_leakage,
        "h5_cross_period_degradation": h5_degradation,
        "loss_engine_cross_period_stability": loss_cross_period,
        "global_multiple_testing": {
            "total_hypotheses_tested": len(all_tests),
            "bh_fdr_q": 0.05,
            "bh_fdr_survivors": int(sum(1 for b in bh_flags if b)),
            "bonferroni_alpha": 0.05,
            "bonferroni_threshold": bonf_thr,
            "bonferroni_survivors": int(sum(1 for _, pv in all_tests if pv <= bonf_thr)),
        },
        "evaluations": evaluations,
        "summary": {
            "total_datasets": len(datasets),
            "total_evaluations": len(evaluations),
            "total_hypotheses_tested": len(all_tests),
            "promoted_count": promoted_count,
            "rejected_count": rejected_count,
            "negative_edge_count": negative_edge_count,
            "insufficient_evidence_count": insufficient_count,
            "all_anti_leakage_passed": all(v["passed"] for v in anti_leakage.values()),
            "all_5_protected_sha256_verified": bool(sha_check["all_5_verified"]),
            "any_persistent_loss_filter": any(v["persistent_across_periods"] for v in loss_cross_period.values()),
            "operational_decision": OPERATIONAL_DECISION,
        },
    }
