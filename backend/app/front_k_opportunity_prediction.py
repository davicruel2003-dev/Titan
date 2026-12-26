"""TITAN VISION AI — Front K: Opportunity Prediction Architecture, Movement
Distribution Estimation & Temporal Signal Validity.

100% offline, read-only, strictly independent from XGlobal, zero paid mandatory
dependencies, zero live orders, zero holdout access, zero synthetic data.
Composes cleanly on top of Front B..J engines without duplicating them.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.preprocessing import StandardScaler

from .architecture_registry import extract_minimal_causal_features
from .front_b_predictive_intelligence import purged_walk_forward_splits
from .front_g_independent_edge_and_loss import (
    PROTECTED_FILES_SHA256,
    verify_protected_files_sha256,
)
from .front_h_microstructure_orderflow import (
    EPS,
    MARKET_CONVENTIONAL_OTHER,
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_FX_SPOT,
    MARKET_XGLOBAL_OTC,
    VALID_MARKETS,
    aggregate_microstructure_m1_to_timeframe,
    compute_microstructure_hypothesis_features,
    DOCUMENTED_MARKET_FEES_BPS_PER_SIDE,
    evaluate_market_cost_model,
    validate_market_isolation,
)
from .front_i_edge_persistence import (
    CAUSAL_REGIME_CATEGORIES,
    CausalMarketRegimeClassifier,
    evaluate_front_i_loss_engine,
    validate_dataset_chronological_integrity,
    validate_period_separation,
)
from .front_j_economic_feasibility import (
    MODALITY_BINARY_DIRECTIONAL,
    MODALITY_CONVENTIONAL_EXCHANGE,
    STATUS_DATA_BLOCKED,
    STATUS_INSUFFICIENT_EVIDENCE,
    STATUS_NEGATIVE_EDGE,
    STATUS_NOT_PROMOTED,
    STATUS_PROMOTION_CANDIDATE,
    VALID_HYPOTHESIS_STATUSES,
    _block_bootstrap_mean_lcb95,
    _purged_wf_binary_oos,
    audit_fronts_b_to_i_consolidated,
    build_multi_horizon_targets,
    validate_modality_separation,
)
from .frontier_signal_investigation import apply_multiple_testing_corrections

# =====================================================================
# HARD-LOCKED GOVERNANCE CONSTANTS (NON-NEGOTIABLE — SECTION 1)
# =====================================================================

FRONT_K_MODE: str = "OFFLINE_OPPORTUNITY_PREDICTION_AND_MOVEMENT_FEASIBILITY_ONLY"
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

# Opportunity Detector states (Section 4)
OPP_STATE_OPPORTUNITY: str = "OPPORTUNITY"
OPP_STATE_NO_OPPORTUNITY: str = "NO_OPPORTUNITY"
OPP_STATE_INSUFFICIENT_DATA: str = "INSUFFICIENT_DATA"
OPP_STATE_STALE_SIGNAL: str = "STALE_SIGNAL"
VALID_OPPORTUNITY_STATES: frozenset[str] = frozenset({
    OPP_STATE_OPPORTUNITY,
    OPP_STATE_NO_OPPORTUNITY,
    OPP_STATE_INSUFFICIENT_DATA,
    OPP_STATE_STALE_SIGNAL,
})

# Dynamic Economic Feasibility states (Section 6)
FEASIBILITY_ECONOMICALLY_FEASIBLE: str = "ECONOMICALLY_FEASIBLE"
FEASIBILITY_NOT_FEASIBLE: str = "NOT_FEASIBLE"
FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS: str = "INCONCLUSIVE_UNKNOWN_COSTS"
VALID_FEASIBILITY_STATES: frozenset[str] = frozenset({
    FEASIBILITY_ECONOMICALLY_FEASIBLE,
    FEASIBILITY_NOT_FEASIBLE,
    FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS,
})

# 3-State Experimental Offline Gate (Section 9)
GATE_COMPRAR: str = "COMPRAR"
GATE_VENDER: str = "VENDER"
GATE_AGUARDAR: str = "AGUARDAR"
VALID_GATE_STATES: frozenset[str] = frozenset({
    GATE_COMPRAR,
    GATE_VENDER,
    GATE_AGUARDAR,
})

HORIZONS_M1: tuple[int, ...] = (1, 2, 3, 5, 10)
HORIZONS_HIGHER_TF: tuple[int, ...] = (1, 2, 3)
DELAY_BARS_DEFAULT: tuple[int, ...] = (0, 1, 2, 3)
COST_FRONTIER_TIERS_BPS: tuple[float, ...] = (0.0, 2.0, 5.0, 10.0, 15.0, 20.0)
MIN_SAMPLE_PROMOTION: int = 200

# 9 LOSS factors explicitly required by Section 11 (mapped onto Front I taxonomy)
FRONT_K_LOSS_FACTOR_MAP: dict[str, str] = {
    "L01_LATE_ENTRY": "late_entry",
    "L03_INSUFFICIENT_MOMENTUM": "insufficient_movement",
    "L02_CONTEXT_DIRECTION_DIVERGENCE": "directional_divergence",
    "L04_FALSE_BREAKOUT": "false_breakout",
    "L05_LATERALIZATION": "lateralization",
    "L06_VOLATILITY_SHOCK": "volatility_shock",
    "L09_UNFAVORABLE_SPREAD": "unfavorable_spread",
    "L07_LIQUIDITY_IMBALANCE": "liquidity_imbalance",
    "L08_AGGRESSIVE_FLOW_DETERIORATION": "aggressive_flow_deterioration",
}


def guardrails_snapshot(repo_root: str | Path | None = None) -> dict[str, Any]:
    """Return hard-locked Front K governance & security snapshot."""
    snap: dict[str, Any] = {
        "FRONT_K_MODE": FRONT_K_MODE,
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
        "DECISION": OPERATIONAL_DECISION,
    }
    if repo_root is not None:
        snap["protected_sha256_check"] = verify_protected_files_sha256(repo_root)
    return snap


# =====================================================================
# 1. CONSOLIDATED AUDIT OF FRONTS B–J (SECTION 3)
# =====================================================================

def audit_fronts_b_to_j_consolidated(
    datasets: Sequence[Mapping[str, Any]],
    *,
    repo_root: str | Path | None = None,
    front_j_results_path: Path = Path("/workspace/gb109-front-j-audit/results.json"),
) -> dict[str, Any]:
    """Reuse Front B..J artifacts and independently verify Front J reproduction."""
    btc_a_ds = next((d for d in datasets if str(d.get("symbol")) == "BTCUSDT" and str(d.get("period_id")) == "PERIOD_A_2024_01" and bool(d.get("has_book"))), None)
    btc_b_ds = next((d for d in datasets if str(d.get("symbol")) == "BTCUSDT" and str(d.get("period_id")) == "PERIOD_B_2024_03" and bool(d.get("has_book"))), None)
    base_b_to_i = audit_fronts_b_to_i_consolidated(btc_book_2024_01_bars=btc_a_ds, btc_book_2024_03_bars=btc_b_ds)

    front_j_entry: dict[str, Any] = {
        "path": str(front_j_results_path),
        "exists": front_j_results_path.exists(),
    }
    front_j_btc_a_h1: dict[str, Any] | None = None
    if front_j_results_path.exists():
        try:
            jdata = json.loads(front_j_results_path.read_text(encoding="utf-8"))
            front_j_entry["summary"] = jdata.get("summary", {})
            front_j_entry["global_multiple_testing"] = jdata.get("global_multiple_testing", {})
            for row in jdata.get("h5_horizon_summary_m1_book", {}).get("H1", []):
                if row.get("symbol") == "BTCUSDT" and row.get("period_id") == "PERIOD_A_2024_01":
                    front_j_btc_a_h1 = row
                    break
        except Exception as exc:
            front_j_entry["load_error"] = str(exc)

    # Independent reproduction of Front J BTCUSDT Period A M1 H1 mean_abs_return_bps & H5 WR
    repro_j: dict[str, Any] = {"executed": False}
    btc_a = next(
        (
            d
            for d in datasets
            if str(d.get("symbol")) == "BTCUSDT"
            and str(d.get("period_id")) == "PERIOD_A_2024_01"
            and bool(d.get("has_book"))
        ),
        None,
    )
    if btc_a is not None:
        tgt = build_multi_horizon_targets(btc_a, horizon=1)
        abs_ret_bps = np.abs(tgt["fut_ret"]) * 10_000.0
        valid_r = abs_ret_bps[np.isfinite(abs_ret_bps)]
        mean_abs_bps = float(np.mean(valid_r)) if len(valid_r) > 0 else 0.0
        h5_x, _, _ = compute_microstructure_hypothesis_features(btc_a, "H5_LIQUIDITY_IMBALANCE")
        wf = _purged_wf_binary_oos(h5_x, tgt["y_dir"], embargo=5, n_splits=5)
        wr = float(np.mean((wf["oos_p"] >= 0.5) == (wf["oos_y"] >= 0.5))) if len(wf["oos_y"]) > 0 else 0.0
        rep_wr = float(front_j_btc_a_h1["win_rate"]) if front_j_btc_a_h1 is not None else None
        repro_j = {
            "executed": True,
            "n_oos": int(len(wf["oos_y"])),
            "reproduced_h5_wr": round(wr, 6),
            "front_j_reported_h5_wr": round(rep_wr, 6) if rep_wr is not None else None,
            "wr_abs_diff": round(abs(wr - rep_wr), 8) if rep_wr is not None else None,
            "exact_reproduction": (abs(wr - rep_wr) < 1e-6) if rep_wr is not None else None,
            "reproduced_mean_abs_ret_bps_h1": round(mean_abs_bps, 4),
            "front_j_reported_mean_abs_ret_bps_h1": (
                round(float(front_j_btc_a_h1["mean_abs_return_bps"]), 4)
                if front_j_btc_a_h1 is not None
                else None
            ),
        }

    inventory = dict(base_b_to_i["artifacts"])
    inventory["front_j"] = front_j_entry

    divergences = list(base_b_to_i["divergences"]) + [
        "Front J established the structural limit on M1: BTCUSDT H1 mean |r| = 5.77 bps < 10.0 bps documented VIP0 taker RT fee (WR breakeven impossible > 100%); on H3..H10 and M5/M15 where amplitude exceeds costs, H5 directional signal decays (half-life < 1 bar). 560 hypotheses cataloged, 435 tested, 0 BH/FDR survivors, 0 promoted.",
        "Front K investigates whether predicting movement magnitude and opportunity windows causally before predicting direction can isolate subsets whose net movement LCB95 exceeds known costs.",
    ]

    return {
        "artifacts": inventory,
        "front_h_h5_reproduction": base_b_to_i["front_h_h5_reproduction"],
        "front_i_period_b_reproduction": base_b_to_i["front_i_period_b_reproduction"],
        "front_j_h1_reproduction": repro_j,
        "divergences": divergences,
        "data_dependencies": list(base_b_to_i["data_dependencies"]),
        "prior_reports_treated_as_new_experiments": False,
    }


# =====================================================================
# 2. SIGNAL VALIDITY CONTRACT & TEMPORAL DECAY (SECTION 8)
# =====================================================================

@dataclass(frozen=True)
class SignalValidityContract:
    """Explicit causal temporal contract for each predictive signal (Section 8)."""

    event_timestamp: int | None
    available_timestamp: int | None
    decision_timestamp: int | None
    expiry_timestamp: int | None
    source_timestamp: int | None
    source_origin: str | None = "BINANCE_PUBLIC_DATA_VISION"
    signal_id: str | None = None
    data_complete: bool = True
    signal_age_ms: float | None = field(init=False)

    def __post_init__(self) -> None:
        if (
            self.decision_timestamp is not None
            and self.event_timestamp is not None
            and np.isfinite(self.decision_timestamp)
            and np.isfinite(self.event_timestamp)
        ):
            age = float(self.decision_timestamp - self.event_timestamp)
        else:
            age = None
        object.__setattr__(self, "signal_age_ms", age)

    def validate(
        self,
        *,
        last_event_timestamp: int | None = None,
        seen_keys: set[tuple[str, int]] | None = None,
    ) -> dict[str, Any]:
        """Causally validate temporal contract and reject invalid/stale/duplicate/OOO signals."""
        reasons: list[str] = []

        # 1. Incomplete data
        if not self.data_complete:
            reasons.append("INCOMPLETE_DATA")

        # 2. Unknown temporal origin
        if not self.source_origin or str(self.source_origin).strip().upper() in {"UNKNOWN", "NONE", ""}:
            reasons.append("UNKNOWN_TEMPORAL_ORIGIN")

        # 3. Missing or invalid timestamps
        ts_fields = {
            "source_timestamp": self.source_timestamp,
            "event_timestamp": self.event_timestamp,
            "available_timestamp": self.available_timestamp,
            "decision_timestamp": self.decision_timestamp,
            "expiry_timestamp": self.expiry_timestamp,
        }
        invalid_ts = False
        for name, val in ts_fields.items():
            if val is None or not isinstance(val, (int, np.integer)) or int(val) <= 0:
                reasons.append(f"INVALID_TIMESTAMP:{name}")
                invalid_ts = True

        if not invalid_ts:
            src_ts = int(self.source_timestamp)  # type: ignore[arg-type]
            evt_ts = int(self.event_timestamp)  # type: ignore[arg-type]
            avl_ts = int(self.available_timestamp)  # type: ignore[arg-type]
            dec_ts = int(self.decision_timestamp)  # type: ignore[arg-type]
            exp_ts = int(self.expiry_timestamp)  # type: ignore[arg-type]

            if src_ts > evt_ts:
                reasons.append("INVALID_TIMESTAMP:source_after_event")
            if evt_ts > avl_ts:
                reasons.append("INVALID_TIMESTAMP:event_after_available")
            if avl_ts > dec_ts:
                reasons.append("INVALID_TIMESTAMP:decision_before_available")
            if exp_ts < avl_ts:
                reasons.append("INVALID_TIMESTAMP:expiry_before_available")

            # 4. Out-of-order check
            if last_event_timestamp is not None and evt_ts < int(last_event_timestamp):
                reasons.append("OUT_OF_ORDER")

            # 5. Duplicate check
            dedup_key = (str(self.signal_id or ""), evt_ts)
            if seen_keys is not None and dedup_key in seen_keys:
                reasons.append("DUPLICATE_EVENT")

            # 6. Expiration check
            if dec_ts > exp_ts:
                reasons.append("EXPIRED_SIGNAL")

        is_valid = len(reasons) == 0
        if is_valid:
            state = "VALID"
        elif any(r == "EXPIRED_SIGNAL" for r in reasons) and not any(
            r.startswith("INVALID_TIMESTAMP") or r in {"INCOMPLETE_DATA", "UNKNOWN_TEMPORAL_ORIGIN"}
            for r in reasons
        ):
            state = OPP_STATE_STALE_SIGNAL
        else:
            state = OPP_STATE_INSUFFICIENT_DATA

        return {
            "is_valid": is_valid,
            "state": state,
            "reasons": reasons,
            "event_timestamp": self.event_timestamp,
            "available_timestamp": self.available_timestamp,
            "decision_timestamp": self.decision_timestamp,
            "expiry_timestamp": self.expiry_timestamp,
            "source_timestamp": self.source_timestamp,
            "signal_age_ms": self.signal_age_ms,
            "source_origin": self.source_origin,
        }

    @staticmethod
    def validate_stream(contracts: Sequence["SignalValidityContract"]) -> dict[str, Any]:
        """Validate a stream of signals causally, tracking duplicates and out-of-order events."""
        last_evt: int | None = None
        seen: set[tuple[str, int]] = set()
        accepted = 0
        rejected_counts: dict[str, int] = {}
        results: list[dict[str, Any]] = []

        for c in contracts:
            res = c.validate(last_event_timestamp=last_evt, seen_keys=seen)
            results.append(res)
            if res["is_valid"]:
                accepted += 1
                evt_ts = int(c.event_timestamp)  # type: ignore[arg-type]
                last_evt = evt_ts if last_evt is None else max(last_evt, evt_ts)
                seen.add((str(c.signal_id or ""), evt_ts))
            else:
                for r in res["reasons"]:
                    key = r.split(":")[0]
                    rejected_counts[key] = rejected_counts.get(key, 0) + 1

        return {
            "total": len(contracts),
            "accepted": accepted,
            "rejected": len(contracts) - accepted,
            "rejected_counts": rejected_counts,
            "results": results,
        }


def evaluate_temporal_validity_and_half_life(
    bars: Mapping[str, Any],
    *,
    oos_idx: np.ndarray,
    oos_p: np.ndarray,
    horizon: int = 1,
    regime_out: Mapping[str, Any] | None = None,
    delay_bars: Sequence[int] = DELAY_BARS_DEFAULT,
    cost_bps: float | None = None,
) -> dict[str, Any]:
    """Measure observed feed latency vs simulated delay decay, half-life & condition degradation."""
    quality = bars.get("quality", {}) if isinstance(bars.get("quality"), Mapping) else {}
    observed_feed_latency = {
        "measurement_type": "OBSERVED_EXCHANGE_FEED_LATENCY",
        "has_book": bool(bars.get("has_book", False)),
        "book_latency_ms_p50": quality.get("book_latency_ms_p50"),
        "book_latency_ms_p95": quality.get("book_latency_ms_p95"),
        "book_latency_ms_p99": quality.get("book_latency_ms_p99"),
        "book_latency_ms_max": quality.get("book_latency_ms_max"),
        "book_delayed_excluded": quality.get("book_delayed_excluded"),
        "observed_fill_latency_available": False,
    }

    c = np.asarray(bars["c"], dtype=np.float64)
    bv = np.asarray(bars["buy_vol"], dtype=np.float64)
    sv = np.asarray(bars["sell_vol"], dtype=np.float64)
    n = len(c)
    has_book = bool(bars.get("has_book", False))

    pred_dir = np.where(oos_p >= 0.5, 1.0, -1.0)
    delay_rows: list[dict[str, Any]] = []
    base_wr: float | None = None
    base_gross: float | None = None

    for d in delay_bars:
        d_int = int(d)
        entry_idx = oos_idx + d_int
        exit_idx = oos_idx + d_int + int(horizon)
        valid = (entry_idx < n) & (exit_idx < n)
        if int(np.sum(valid)) < 20:
            delay_rows.append({
                "delay_bars": d_int,
                "measurement_type": "SIMULATED_EXECUTION_DELAY_NOT_OBSERVED_FILL",
                "n_oos": int(np.sum(valid)),
                "status": STATUS_INSUFFICIENT_EVIDENCE,
            })
            continue
        e_c = c[entry_idx[valid]]
        x_c = c[exit_idx[valid]]
        raw_ret_bps = 10_000.0 * (x_c - e_c) / np.maximum(e_c, EPS)
        # Front L-D2 fix: exclude exact ties (x_c == e_c) consistently with Front B/H/J targets
        nz_mask = raw_ret_bps != 0.0
        n_ties_excluded = int(np.sum(~nz_mask))
        if int(np.sum(nz_mask)) < 20:
            delay_rows.append({
                "delay_bars": d_int,
                "measurement_type": "SIMULATED_EXECUTION_DELAY_NOT_OBSERVED_FILL",
                "n_oos": int(np.sum(nz_mask)),
                "n_ties_excluded": n_ties_excluded,
                "status": STATUS_INSUFFICIENT_EVIDENCE,
            })
            continue
        signed_bps = pred_dir[valid][nz_mask] * raw_ret_bps[nz_mask]
        wr = float(np.mean(signed_bps > 0.0))
        gross = float(np.mean(signed_bps))
        # Front L-D1 fix: never substitute unknown costs (cost_bps is None) with zero
        cost_known = cost_bps is not None and np.isfinite(cost_bps)
        net = float(gross - float(cost_bps)) if cost_known else None
        if base_wr is None:
            base_wr = wr
            base_gross = gross
        delay_rows.append({
            "delay_bars": d_int,
            "measurement_type": "SIMULATED_EXECUTION_DELAY_NOT_OBSERVED_FILL",
            "n_oos": int(np.sum(nz_mask)),
            "n_ties_excluded": n_ties_excluded,
            "win_rate": round(wr, 6),
            "delta_wr_vs_d0": round(wr - base_wr, 6),
            "gross_mean_bps": round(gross, 4),
            "delta_gross_bps_vs_d0": round(gross - float(base_gross or 0.0), 4),
            "net_mean_bps": round(net, 4) if net is not None else None,
            "cost_status": (
                "DOCUMENTED_FEE_AND_OBSERVED_SPREAD_FLOOR"
                if cost_known
                else FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS
            ),
        })

    # Estimate predictive half-life in bars (where excess WR above 0.50 drops by >= 50%)
    half_life_bars: float | None = None
    if len(delay_rows) >= 2 and "win_rate" in delay_rows[0]:
        edge0 = float(delay_rows[0]["win_rate"]) - 0.5
        if edge0 > 0.002:
            for row in delay_rows[1:]:
                if "win_rate" in row:
                    edge_d = float(row["win_rate"]) - 0.5
                    if edge_d <= 0.5 * edge0:
                        half_life_bars = float(row["delay_bars"])
                        break
            if half_life_bars is None:
                half_life_bars = float(delay_rows[-1]["delay_bars"])
        else:
            half_life_bars = 0.0

    # Condition-specific degradation at d=0
    cond_degradation: dict[str, Any] = {}
    exit0 = oos_idx + int(horizon)
    v0 = exit0 < n
    if int(np.sum(v0)) >= 30:
        idx0 = oos_idx[v0]
        signed0 = pred_dir[v0] * 10_000.0 * (c[exit0[v0]] - c[idx0]) / np.maximum(c[idx0], EPS)

        # 1. Regime switch
        if regime_out is not None and "primary_regimes" in regime_out:
            prim = np.asarray(regime_out["primary_regimes"])
            prev_idx = np.maximum(idx0 - 1, 0)
            switched = prim[idx0] != prim[prev_idx]
            cond_degradation["regime_switch"] = {
                "n_switched": int(np.sum(switched)),
                "wr_switched": round(float(np.mean(signed0[switched] > 0.0)), 6) if np.any(switched) else None,
                "wr_stable": round(float(np.mean(signed0[~switched] > 0.0)), 6) if np.any(~switched) else None,
                "gross_bps_switched": round(float(np.mean(signed0[switched])), 4) if np.any(switched) else None,
                "gross_bps_stable": round(float(np.mean(signed0[~switched])), 4) if np.any(~switched) else None,
            }

        # 2. Spread widening (causal p75 over last 60 bars)
        if has_book and "spread_bps" in bars:
            sp = np.nan_to_num(np.asarray(bars["spread_bps"], dtype=np.float64), nan=0.0)
            sp_p75 = np.array([
                float(np.percentile(sp[max(0, i - 59) : i + 1], 75))
                for i in range(n)
            ])
            wide = sp[idx0] > sp_p75[idx0]
            cond_degradation["spread_widening"] = {
                "n_wide": int(np.sum(wide)),
                "wr_wide": round(float(np.mean(signed0[wide] > 0.0)), 6) if np.any(wide) else None,
                "wr_normal": round(float(np.mean(signed0[~wide] > 0.0)), 6) if np.any(~wide) else None,
                "gross_bps_wide": round(float(np.mean(signed0[wide])), 4) if np.any(wide) else None,
                "gross_bps_normal": round(float(np.mean(signed0[~wide])), 4) if np.any(~wide) else None,
            }
        else:
            cond_degradation["spread_widening"] = {"status": STATUS_DATA_BLOCKED}

        # 3. Aggressive flow deterioration
        ofi = (bv - sv) / np.maximum(bv + sv, EPS)
        d_ofi = np.diff(ofi, prepend=ofi[0])
        flow_det = (pred_dir[v0] * d_ofi[idx0]) < 0.0
        cond_degradation["flow_deterioration"] = {
            "n_deteriorated": int(np.sum(flow_det)),
            "wr_deteriorated": round(float(np.mean(signed0[flow_det] > 0.0)), 6) if np.any(flow_det) else None,
            "wr_aligned": round(float(np.mean(signed0[~flow_det] > 0.0)), 6) if np.any(~flow_det) else None,
            "gross_bps_deteriorated": round(float(np.mean(signed0[flow_det])), 4) if np.any(flow_det) else None,
            "gross_bps_aligned": round(float(np.mean(signed0[~flow_det])), 4) if np.any(~flow_det) else None,
        }

    return {
        "observed_feed_latency": observed_feed_latency,
        "simulated_delay_decay": delay_rows,
        "estimated_half_life_bars": half_life_bars,
        "condition_degradation": cond_degradation,
    }


# =====================================================================
# 3. MOVEMENT DISTRIBUTION ESTIMATOR (SECTION 5)
# =====================================================================

def _causal_rolling_mean(arr: np.ndarray, win: int) -> np.ndarray:
    n = len(arr)
    out = np.zeros(n, dtype=np.float64)
    cs = np.cumsum(np.insert(arr, 0, 0.0))
    for i in range(n):
        w0 = max(0, i - win + 1)
        out[i] = (cs[i + 1] - cs[w0]) / float(i - w0 + 1)
    return out


def _causal_rolling_std(arr: np.ndarray, win: int) -> np.ndarray:
    n = len(arr)
    out = np.zeros(n, dtype=np.float64)
    for i in range(n):
        w0 = max(0, i - win + 1)
        out[i] = float(np.std(arr[w0 : i + 1]))
    return out


def extract_causal_movement_features(
    bars: Mapping[str, Any],
    *,
    include_microstructure: bool = False,
) -> tuple[np.ndarray, list[str]]:
    """Build strictly causal features for magnitude/movement prediction (zero lookahead)."""
    o = np.asarray(bars["o"], dtype=np.float64)
    h = np.asarray(bars["h"], dtype=np.float64)
    l = np.asarray(bars["l"], dtype=np.float64)
    c = np.asarray(bars["c"], dtype=np.float64)
    v = np.asarray(bars["v"], dtype=np.float64)
    rv = np.nan_to_num(np.asarray(bars["intrabar_rv"], dtype=np.float64), nan=0.0)
    tc = np.nan_to_num(np.asarray(bars["trade_count"], dtype=np.float64), nan=0.0)
    bv = np.nan_to_num(np.asarray(bars["buy_vol"], dtype=np.float64), nan=0.0)
    sv = np.nan_to_num(np.asarray(bars["sell_vol"], dtype=np.float64), nan=0.0)
    n = len(c)

    ret1 = np.zeros(n, dtype=np.float64)
    if n > 1:
        ret1[1:] = (c[1:] - c[:-1]) / np.maximum(c[:-1], EPS)
    abs_ret1_bps = np.abs(ret1) * 10_000.0
    range_bps = 10_000.0 * np.maximum(h - l, 0.0) / np.maximum(c, EPS)
    body_bps = 10_000.0 * np.abs(c - o) / np.maximum(c, EPS)

    atr5 = _causal_rolling_mean(range_bps, 5)
    atr20 = _causal_rolling_mean(range_bps, 20)
    vol_ratio = atr5 / np.maximum(atr20, EPS)
    rv5 = _causal_rolling_mean(rv * 10_000.0, 5)
    rv20 = _causal_rolling_mean(rv * 10_000.0, 20)
    abs_r5 = _causal_rolling_mean(abs_ret1_bps, 5)
    abs_r20 = _causal_rolling_mean(abs_ret1_bps, 20)
    log_v = np.log1p(np.maximum(v, 0.0))
    log_tc = np.log1p(np.maximum(tc, 0.0))
    ofi_abs = np.abs((bv - sv) / np.maximum(bv + sv, EPS))

    cols: list[np.ndarray] = [
        abs_ret1_bps,
        range_bps,
        body_bps,
        atr5,
        atr20,
        vol_ratio,
        rv5,
        rv20,
        abs_r5,
        abs_r20,
        log_v,
        log_tc,
        ofi_abs,
    ]
    names: list[str] = [
        "abs_ret1_bps",
        "range_bps",
        "body_bps",
        "atr5_bps",
        "atr20_bps",
        "vol_expansion_ratio",
        "rv5_bps",
        "rv20_bps",
        "abs_r5_bps",
        "abs_r20_bps",
        "log_volume",
        "log_trade_count",
        "abs_ofi",
    ]

    if include_microstructure and bool(bars.get("has_book", False)):
        sp = np.nan_to_num(np.asarray(bars["spread_bps"], dtype=np.float64), nan=0.0)
        li = np.abs(np.nan_to_num(np.asarray(bars["mean_liq_imb"], dtype=np.float64), nan=0.0))
        ofi_b = np.abs(np.nan_to_num(np.asarray(bars["ofi_book"], dtype=np.float64), nan=0.0))
        cols.extend([sp, _causal_rolling_mean(sp, 10), li, ofi_b])
        names.extend(["spread_bps", "spread_ma10_bps", "abs_liq_imb", "abs_ofi_book"])

    X = np.column_stack(cols)
    X = np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)
    return X, names


def _expected_calibration_error(y_true: np.ndarray, y_prob: np.ndarray, n_bins: int = 10) -> float:
    if len(y_true) == 0:
        return 0.0
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = float(len(y_true))
    for i in range(n_bins):
        mask = (y_prob >= bins[i]) & (y_prob <= bins[i + 1] if i == n_bins - 1 else y_prob < bins[i + 1])
        cnt = int(np.sum(mask))
        if cnt > 0:
            ece += (cnt / n) * abs(float(np.mean(y_true[mask])) - float(np.mean(y_prob[mask])))
    return float(ece)


class MovementDistributionEstimator:
    """Strictly causal OOS estimator for movement magnitude & distribution (Section 5).

    Strictly separates magnitude prediction from directional prediction.
    """

    separate_magnitude_from_direction: bool = True

    def __init__(self, *, n_splits: int = 5, ridge_alpha: float = 10.0, c_reg: float = 1.0) -> None:
        self.n_splits = int(n_splits)
        self.ridge_alpha = float(ridge_alpha)
        self.c_reg = float(c_reg)

    def evaluate_oos(
        self,
        bars: Mapping[str, Any],
        *,
        horizon: int = 1,
        cost_bps: float = 10.0,
        include_microstructure: bool = False,
        extra_features: np.ndarray | None = None,
    ) -> dict[str, Any]:
        """Run Purged Walk-Forward OOS estimation of |r|, quantiles, P(|r|>cost), MFE, MAE, FP & TB."""
        h_int = int(horizon)
        embargo = max(5, h_int)
        X, feat_names = extract_causal_movement_features(bars, include_microstructure=include_microstructure)
        if extra_features is not None:
            X = np.column_stack([X, np.nan_to_num(extra_features, nan=0.0, posinf=0.0, neginf=0.0)])

        tgt = build_multi_horizon_targets(bars, horizon=h_int)
        abs_ret_bps = np.abs(tgt["fut_ret"]) * 10_000.0
        mfe_sym_bps = np.maximum(tgt["mfe_long_bps"], tgt["mae_long_bps"])
        mae_sym_bps = np.minimum(tgt["mfe_long_bps"], tgt["mae_long_bps"])
        suff_move_intrabar = (mfe_sym_bps > float(cost_bps)).astype(np.float64)
        exceed_cost = (abs_ret_bps > float(cost_bps)).astype(np.float64)

        valid_mask = (
            np.isfinite(abs_ret_bps)
            & np.isfinite(mfe_sym_bps)
            & np.isfinite(mae_sym_bps)
            & np.all(np.isfinite(X), axis=1)
        )
        valid_idx = np.where(valid_mask)[0]
        if len(valid_idx) < 80:
            return {
                "horizon": h_int,
                "n_oos": 0,
                "status": STATUS_INSUFFICIENT_EVIDENCE,
                "separate_magnitude_from_direction": True,
            }

        splits = purged_walk_forward_splits(
            len(valid_idx),
            n_folds=self.n_splits,
            embargo_bars=embargo,
            min_train_bars=max(60, len(valid_idx) // 4),
        )

        oos_idx_l: list[np.ndarray] = []
        pred_abs_l: list[np.ndarray] = []
        obs_abs_l: list[np.ndarray] = []
        pred_p_cost_l: list[np.ndarray] = []
        obs_exceed_l: list[np.ndarray] = []
        pred_mfe_l: list[np.ndarray] = []
        pred_mae_l: list[np.ndarray] = []
        obs_mfe_l: list[np.ndarray] = []
        obs_mae_l: list[np.ndarray] = []
        q25_l: list[np.ndarray] = []
        q50_l: list[np.ndarray] = []
        q75_l: list[np.ndarray] = []
        q90_l: list[np.ndarray] = []
        pred_std_l: list[np.ndarray] = []

        for tr_pos, te_pos in splits:
            # Horizon-aware purge: drop train rows whose target window overlaps test start
            te_start_bar = int(valid_idx[te_pos[0]])
            tr_bars = valid_idx[tr_pos]
            tr_bars = tr_bars[(tr_bars + h_int) < te_start_bar]
            te_bars = valid_idx[te_pos]
            if len(tr_bars) < 40 or len(te_bars) < 5:
                continue

            scaler = StandardScaler()
            X_tr = np.clip(scaler.fit_transform(X[tr_bars]), -5.0, 5.0)
            X_te = np.clip(scaler.transform(X[te_bars]), -5.0, 5.0)

            # 1. Expected |r| in bps via log1p Ridge (strictly causal train-quantile ceiling)
            y_tr_log = np.log1p(np.maximum(abs_ret_bps[tr_bars], 0.0))
            y_log_cap = float(np.quantile(y_tr_log, 0.995))
            reg_abs = Ridge(alpha=self.ridge_alpha)
            reg_abs.fit(X_tr, y_tr_log)
            p_tr_abs = np.maximum(np.expm1(np.clip(reg_abs.predict(X_tr), 0.0, y_log_cap)), 0.0)
            p_te_abs = np.maximum(np.expm1(np.clip(reg_abs.predict(X_te), 0.0, y_log_cap)), 0.0)

            # Multiplicative residual ratios on training set for strictly causal quantiles
            ratios = abs_ret_bps[tr_bars] / np.maximum(p_tr_abs, 0.25)
            r_q25, r_q50, r_q75, r_q90 = np.quantile(ratios, [0.25, 0.50, 0.75, 0.90])
            resid_std = float(np.std(abs_ret_bps[tr_bars] - p_tr_abs))

            # 2. P(|r| > cost_bps)
            y_tr_cost = exceed_cost[tr_bars]
            if len(np.unique(y_tr_cost)) > 1:
                clf = LogisticRegression(C=self.c_reg, max_iter=300, solver="lbfgs")
                clf.fit(X_tr, y_tr_cost)
                p_cost = clf.predict_proba(X_te)[:, 1]
            else:
                p_cost = np.full(len(te_bars), float(np.mean(y_tr_cost)), dtype=np.float64)

            # 3. Expected MFE & MAE (strictly causal train-quantile ceiling)
            y_mfe_log = np.log1p(np.maximum(mfe_sym_bps[tr_bars], 0.0))
            mfe_cap = float(np.quantile(y_mfe_log, 0.995))
            reg_mfe = Ridge(alpha=self.ridge_alpha)
            reg_mfe.fit(X_tr, y_mfe_log)
            p_mfe = np.maximum(np.expm1(np.clip(reg_mfe.predict(X_te), 0.0, mfe_cap)), 0.0)

            y_mae_log = np.log1p(np.maximum(mae_sym_bps[tr_bars], 0.0))
            mae_cap = float(np.quantile(y_mae_log, 0.995))
            reg_mae = Ridge(alpha=self.ridge_alpha)
            reg_mae.fit(X_tr, y_mae_log)
            p_mae = np.maximum(np.expm1(np.clip(reg_mae.predict(X_te), 0.0, mae_cap)), 0.0)

            oos_idx_l.append(te_bars)
            pred_abs_l.append(p_te_abs)
            obs_abs_l.append(abs_ret_bps[te_bars])
            pred_p_cost_l.append(p_cost)
            obs_exceed_l.append(exceed_cost[te_bars])
            pred_mfe_l.append(p_mfe)
            pred_mae_l.append(p_mae)
            obs_mfe_l.append(mfe_sym_bps[te_bars])
            obs_mae_l.append(mae_sym_bps[te_bars])
            q25_l.append(p_te_abs * r_q25)
            q50_l.append(p_te_abs * r_q50)
            q75_l.append(p_te_abs * r_q75)
            q90_l.append(p_te_abs * r_q90)
            pred_std_l.append(np.full(len(te_bars), resid_std, dtype=np.float64))

        if not oos_idx_l:
            return {
                "horizon": h_int,
                "n_oos": 0,
                "status": STATUS_INSUFFICIENT_EVIDENCE,
                "separate_magnitude_from_direction": True,
            }

        oos_idx = np.concatenate(oos_idx_l)
        pred_abs = np.concatenate(pred_abs_l)
        obs_abs = np.concatenate(obs_abs_l)
        pred_p_cost = np.concatenate(pred_p_cost_l)
        obs_exceed = np.concatenate(obs_exceed_l)
        pred_mfe = np.concatenate(pred_mfe_l)
        pred_mae = np.concatenate(pred_mae_l)
        obs_mfe = np.concatenate(obs_mfe_l)
        obs_mae = np.concatenate(obs_mae_l)
        q25 = np.concatenate(q25_l)
        q50 = np.concatenate(q50_l)
        q75 = np.concatenate(q75_l)
        q90 = np.concatenate(q90_l)
        pred_std = np.concatenate(pred_std_l)

        # Metrics
        mae_err = float(np.mean(np.abs(obs_abs - pred_abs)))
        rmse_err = float(np.sqrt(np.mean((obs_abs - pred_abs) ** 2)))
        ss_tot = float(np.sum((obs_abs - float(np.mean(obs_abs))) ** 2))
        r2 = float(1.0 - float(np.sum((obs_abs - pred_abs) ** 2)) / max(ss_tot, EPS)) if ss_tot > EPS else 0.0
        corr = (
            float(np.corrcoef(pred_abs, obs_abs)[0, 1])
            if np.std(pred_abs) > EPS and np.std(obs_abs) > EPS
            else 0.0
        )
        brier = float(brier_score_loss(obs_exceed, np.clip(pred_p_cost, 0.0, 1.0)))
        ece = _expected_calibration_error(obs_exceed, np.clip(pred_p_cost, 0.0, 1.0))
        auc_cost = (
            float(roc_auc_score(obs_exceed, pred_p_cost))
            if len(np.unique(obs_exceed)) > 1
            else 0.5
        )

        # First-passage & Triple Barrier summary on OOS bars
        fp_oos = tgt["fp_label"][oos_idx]
        tb_oos = tgt["tb_label"][oos_idx]
        fp_valid = fp_oos[np.isfinite(fp_oos)]
        tb_valid = tb_oos[np.isfinite(tb_oos)]
        suff_oos = suff_move_intrabar[oos_idx]

        return {
            "horizon": h_int,
            "embargo": embargo,
            "n_oos": int(len(oos_idx)),
            "cost_bps_reference": float(cost_bps),
            "separate_magnitude_from_direction": True,
            "feature_count": len(feat_names),
            "mean_pred_abs_bps": round(float(np.mean(pred_abs)), 4),
            "mean_obs_abs_bps": round(float(np.mean(obs_abs)), 4),
            "mae_bps": round(mae_err, 4),
            "rmse_bps": round(rmse_err, 4),
            "r2": round(r2, 6),
            "corr_pred_obs": round(corr, 6),
            "quantiles_pred_mean_bps": {
                "q25": round(float(np.mean(q25)), 4),
                "q50": round(float(np.mean(q50)), 4),
                "q75": round(float(np.mean(q75)), 4),
                "q90": round(float(np.mean(q90)), 4),
            },
            "quantiles_obs_bps": {
                "q25": round(float(np.quantile(obs_abs, 0.25)), 4),
                "q50": round(float(np.quantile(obs_abs, 0.50)), 4),
                "q75": round(float(np.quantile(obs_abs, 0.75)), 4),
                "q90": round(float(np.quantile(obs_abs, 0.90)), 4),
            },
            "prob_exceed_cost_pred_mean": round(float(np.mean(pred_p_cost)), 6),
            "prob_exceed_cost_obs_rate": round(float(np.mean(obs_exceed)), 6),
            "prob_exceed_cost_auc": round(auc_cost, 6),
            "prob_exceed_cost_brier": round(brier, 6),
            "prob_exceed_cost_ece": round(ece, 6),
            "mean_pred_mfe_bps": round(float(np.mean(pred_mfe)), 4),
            "mean_obs_mfe_bps": round(float(np.mean(obs_mfe)), 4),
            "mean_pred_mae_bps": round(float(np.mean(pred_mae)), 4),
            "mean_obs_mae_bps": round(float(np.mean(obs_mae)), 4),
            "mfe_to_mae_ratio_obs": round(float(np.mean(obs_mfe) / max(float(np.mean(obs_mae)), EPS)), 4),
            "first_passage_hit_rate": round(float(len(fp_valid) / max(len(oos_idx), 1)), 6),
            "triple_barrier_up_rate": round(float(np.mean(tb_valid > 0.0)), 6) if len(tb_valid) > 0 else None,
            "prob_sufficient_intrabar_move": round(float(np.mean(suff_oos)), 6),
            # Arrays for downstream components (stripped before JSON serialization)
            "_arrays": {
                "oos_idx": oos_idx,
                "pred_abs": pred_abs,
                "obs_abs": obs_abs,
                "pred_p_cost": pred_p_cost,
                "obs_exceed": obs_exceed,
                "pred_mfe": pred_mfe,
                "pred_mae": pred_mae,
                "obs_mfe": obs_mfe,
                "obs_mae": obs_mae,
                "pred_std": pred_std,
                "q25": q25,
                "q50": q50,
                "q75": q75,
                "q90": q90,
            },
        }


# =====================================================================
# 4. DYNAMIC ECONOMIC FEASIBILITY FRONTIER (SECTION 6)
# =====================================================================

class DynamicEconomicFeasibility:
    """Dynamic per-opportunity economic feasibility reusing Front J cost governance (Section 6)."""

    def __init__(self, *, z_lcb: float = 1.96) -> None:
        self.z_lcb = float(z_lcb)

    def assess_opportunity(
        self,
        *,
        expected_move_bps: float,
        expected_adverse_move_bps: float,
        move_uncertainty_se_bps: float,
        fee_bps: float | None,
        spread_bps: float | None,
        slippage_bps: float | None,
        modality: str = MODALITY_CONVENTIONAL_EXCHANGE,
        binary_payout: float | None = None,
    ) -> dict[str, Any]:
        """Compute dynamic economic feasibility; never substitutes unknown costs with zero."""
        # Enforce Front J modality separation (raises ValueError if binary payout passed for exchange)
        if modality == MODALITY_CONVENTIONAL_EXCHANGE and binary_payout is not None:
            validate_modality_separation(modality, binary_payout=binary_payout)

        missing_costs: list[str] = []
        if fee_bps is None or not np.isfinite(fee_bps) or fee_bps < 0.0:
            missing_costs.append("fee_bps")
        if spread_bps is None or not np.isfinite(spread_bps) or spread_bps < 0.0:
            missing_costs.append("spread_bps")
        if slippage_bps is None or not np.isfinite(slippage_bps) or slippage_bps < 0.0:
            missing_costs.append("slippage_bps")

        if missing_costs:
            return {
                "EXPECTED_MOVE_BPS": round(float(expected_move_bps), 4),
                "EXPECTED_COST_BPS": None,
                "EXPECTED_NET_MOVE_BPS": None,
                "NET_MOVE_LCB_95_BPS": None,
                "EXPECTED_ADVERSE_MOVE_BPS": round(float(expected_adverse_move_bps), 4),
                "feasibility_status": FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS,
                "missing_cost_components": missing_costs,
                "economically_feasible": False,
                "unknown_costs_replaced_with_zero": False,
            }

        total_cost = float(fee_bps) + float(spread_bps) + float(slippage_bps)  # type: ignore[arg-type]
        exp_net = float(expected_move_bps) - total_cost
        lcb_95 = exp_net - self.z_lcb * max(float(move_uncertainty_se_bps), 0.0)
        feasible = (exp_net > 0.0) and (lcb_95 > 0.0)

        return {
            "EXPECTED_MOVE_BPS": round(float(expected_move_bps), 4),
            "EXPECTED_COST_BPS": round(total_cost, 4),
            "EXPECTED_NET_MOVE_BPS": round(exp_net, 4),
            "NET_MOVE_LCB_95_BPS": round(lcb_95, 4),
            "EXPECTED_ADVERSE_MOVE_BPS": round(float(expected_adverse_move_bps), 4),
            "feasibility_status": (
                FEASIBILITY_ECONOMICALLY_FEASIBLE if feasible else FEASIBILITY_NOT_FEASIBLE
            ),
            "missing_cost_components": [],
            "economically_feasible": feasible,
            "unknown_costs_replaced_with_zero": False,
        }

    def compute_dynamic_cost_frontier(
        self,
        expected_moves_bps: np.ndarray,
        observed_moves_bps: np.ndarray,
        *,
        documented_cost_bps: float,
        cost_tiers_bps: Sequence[float] = COST_FRONTIER_TIERS_BPS,
        block_size: int = 20,
    ) -> dict[str, Any]:
        """Compute share of bars whose net movement LCB95 exceeds each cost tier."""
        rows: list[dict[str, Any]] = []
        n = int(len(observed_moves_bps))
        for tier in cost_tiers_bps:
            t_bps = float(tier)
            net_obs = observed_moves_bps - t_bps
            lcb95 = _block_bootstrap_mean_lcb95(net_obs, block_size=block_size)[0] if n > 0 else 0.0
            rows.append({
                "cost_tier_bps": t_bps,
                "tier_tag": (
                    "DOCUMENTED_TAKER_FEE_REFERENCE"
                    if abs(t_bps - documented_cost_bps) < 0.25
                    else "COST_SIMULATION_NOT_OBSERVED"
                ),
                "share_pred_above_cost": round(float(np.mean(expected_moves_bps > t_bps)), 6) if n > 0 else 0.0,
                "share_obs_above_cost": round(float(np.mean(observed_moves_bps > t_bps)), 6) if n > 0 else 0.0,
                "mean_net_abs_move_bps": round(float(np.mean(net_obs)), 4) if n > 0 else 0.0,
                "net_abs_move_lcb95_bps": round(float(lcb95), 4),
            })
        return {
            "n_obs": n,
            "documented_cost_bps": round(float(documented_cost_bps), 4),
            "tiers": rows,
        }


# =====================================================================
# 5. OPPORTUNITY DETECTOR (SECTION 4)
# =====================================================================

class OpportunityDetector:
    """Independent causal Opportunity Detector (Section 4).

    Returns strictly one of:
      OPPORTUNITY | NO_OPPORTUNITY | INSUFFICIENT_DATA | STALE_SIGNAL
    Never auto-converts OPPORTUNITY into an order.
    """

    auto_convert_to_order: bool = False
    separate_from_directional_prediction: bool = True

    def __init__(
        self,
        *,
        min_prob_exceed_cost: float = 0.55,
        max_regime_uncertainty: float = 0.65,
        min_mfe_to_mae_ratio: float = 1.10,
        max_spread_to_move_ratio: float = 0.35,
    ) -> None:
        self.min_prob_exceed_cost = float(min_prob_exceed_cost)
        self.max_regime_uncertainty = float(max_regime_uncertainty)
        self.min_mfe_to_mae_ratio = float(min_mfe_to_mae_ratio)
        self.max_spread_to_move_ratio = float(max_spread_to_move_ratio)
        self.feasibility = DynamicEconomicFeasibility()

    def detect_single(
        self,
        *,
        validity_contract: SignalValidityContract,
        expected_move_bps: float | None,
        expected_adverse_move_bps: float | None,
        move_uncertainty_se_bps: float | None,
        prob_exceed_cost: float | None,
        regime_uncertainty: float | None,
        fee_bps: float | None,
        spread_bps: float | None,
        slippage_bps: float | None,
        liquidity_ok: bool = True,
        flow_imbalance_abs: float | None = None,
    ) -> dict[str, Any]:
        """Causally classify a single bar into one of the 4 exact opportunity states."""
        v_res = validity_contract.validate()
        if not v_res["is_valid"]:
            state = OPP_STATE_STALE_SIGNAL if v_res["state"] == OPP_STATE_STALE_SIGNAL else OPP_STATE_INSUFFICIENT_DATA
            return {
                "state": state,
                "reasons": list(v_res["reasons"]),
                "auto_convert_to_order": False,
                "separate_from_directional_prediction": True,
                "feasibility": None,
            }

        req_vals = [expected_move_bps, expected_adverse_move_bps, move_uncertainty_se_bps, prob_exceed_cost, regime_uncertainty]
        if any(x is None or not np.isfinite(x) for x in req_vals):
            return {
                "state": OPP_STATE_INSUFFICIENT_DATA,
                "reasons": ["MISSING_NUMERIC_FEATURES"],
                "auto_convert_to_order": False,
                "separate_from_directional_prediction": True,
                "feasibility": None,
            }

        feas = self.feasibility.assess_opportunity(
            expected_move_bps=float(expected_move_bps),  # type: ignore[arg-type]
            expected_adverse_move_bps=float(expected_adverse_move_bps),  # type: ignore[arg-type]
            move_uncertainty_se_bps=float(move_uncertainty_se_bps),  # type: ignore[arg-type]
            fee_bps=fee_bps if fee_bps is not None else float('nan'),
            spread_bps=spread_bps,
            slippage_bps=slippage_bps,
        )

        if feas["feasibility_status"] == FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS:
            return {
                "state": OPP_STATE_INSUFFICIENT_DATA,
                "reasons": ["INCONCLUSIVE_UNKNOWN_COSTS"],
                "auto_convert_to_order": False,
                "separate_from_directional_prediction": True,
                "feasibility": feas,
            }

        fail_reasons: list[str] = []
        if not feas["economically_feasible"]:
            fail_reasons.append("NET_MOVE_LCB95_NON_POSITIVE")
        if float(prob_exceed_cost) < self.min_prob_exceed_cost:  # type: ignore[arg-type]
            fail_reasons.append("PROB_EXCEED_COST_BELOW_THRESHOLD")
        if float(regime_uncertainty) > self.max_regime_uncertainty:  # type: ignore[arg-type]
            fail_reasons.append("CONTEXT_UNCERTAINTY_HIGH")
        if not liquidity_ok:
            fail_reasons.append("LIQUIDITY_INSUFFICIENT")
        mfe_mae = float(expected_move_bps) / max(float(expected_adverse_move_bps), EPS)  # type: ignore[arg-type]
        if mfe_mae < self.min_mfe_to_mae_ratio:
            fail_reasons.append("ADVERSE_MOVE_RISK_HIGH")
        if spread_bps is not None and float(expected_move_bps) > EPS:  # type: ignore[arg-type]
            if float(spread_bps) / float(expected_move_bps) > self.max_spread_to_move_ratio:  # type: ignore[arg-type]
                fail_reasons.append("SPREAD_RATIO_EXCESSIVE")

        state = OPP_STATE_OPPORTUNITY if not fail_reasons else OPP_STATE_NO_OPPORTUNITY
        return {
            "state": state,
            "reasons": fail_reasons,
            "auto_convert_to_order": False,
            "separate_from_directional_prediction": True,
            "feasibility": feas,
            "flow_imbalance_abs": flow_imbalance_abs,
        }

    def evaluate_oos_series(
        self,
        *,
        bars: Mapping[str, Any],
        mov_arrays: Mapping[str, np.ndarray],
        regime_out: Mapping[str, Any],
        fee_bps: float,
        spread_bps_known: float | None,
        slippage_bps: float = 0.0,
    ) -> dict[str, Any]:
        """Vectorized causal evaluation of OpportunityDetector on OOS bars with precision/recall/FP/FN."""
        oos_idx = mov_arrays["oos_idx"]
        pred_abs = mov_arrays["pred_abs"]
        pred_mfe = mov_arrays["pred_mfe"]
        pred_mae = mov_arrays["pred_mae"]
        pred_p_cost = mov_arrays["pred_p_cost"]
        obs_exceed = mov_arrays["obs_exceed"]
        pred_std = mov_arrays["pred_std"]
        n_oos = int(len(oos_idx))

        if n_oos == 0:
            return {
                "n_oos": 0,
                "states_count": {OPP_STATE_INSUFFICIENT_DATA: 0},
                "precision": 0.0,
                "recall": 0.0,
                "tp": 0,
                "fp": 0,
                "fn": 0,
                "tn": 0,
                "coverage": 0.0,
                "opp_mask": np.zeros(0, dtype=bool),
            }

        has_book = bool(bars.get("has_book", False))
        sp_arr = (
            np.nan_to_num(np.asarray(bars["spread_bps"], dtype=np.float64), nan=np.nan)
            if has_book and "spread_bps" in bars
            else np.full(len(bars["c"]), np.nan if spread_bps_known is None else float(spread_bps_known))
        )
        reg_unc = np.asarray(regime_out["uncertainty"], dtype=np.float64)[oos_idx]
        tc = np.asarray(bars["trade_count"], dtype=np.float64)[oos_idx]

        # Standard error of expected move at rolling sample scale
        se_bps = pred_std / math.sqrt(max(n_oos / 5.0, 1.0))

        sp_oos = sp_arr[oos_idx]
        known_cost_mask = np.isfinite(sp_oos) & np.isfinite(fee_bps) & np.isfinite(slippage_bps)
        total_cost = np.where(known_cost_mask, float(fee_bps) + sp_oos + float(slippage_bps), np.nan)
        net_lcb = pred_abs - total_cost - 1.96 * se_bps
        mfe_mae = pred_mfe / np.maximum(pred_mae, 0.25)

        opp_mask = (
            known_cost_mask
            & (net_lcb > 0.0)
            & (pred_p_cost >= self.min_prob_exceed_cost)
            & (reg_unc <= self.max_regime_uncertainty)
            & (tc > 0.0)
            & (mfe_mae >= self.min_mfe_to_mae_ratio)
            & ((sp_oos / np.maximum(pred_abs, EPS)) <= self.max_spread_to_move_ratio)
        )

        y_true = obs_exceed >= 0.5
        tp = int(np.sum(opp_mask & y_true))
        fp = int(np.sum(opp_mask & (~y_true)))
        fn = int(np.sum((~opp_mask) & y_true))
        tn = int(np.sum((~opp_mask) & (~y_true)))
        precision = float(tp / max(tp + fp, 1)) if (tp + fp) > 0 else 0.0
        recall = float(tp / max(tp + fn, 1)) if (tp + fn) > 0 else 0.0

        n_insuff = int(np.sum(~known_cost_mask))
        n_opp = int(np.sum(opp_mask))
        n_no_opp = n_oos - n_insuff - n_opp

        return {
            "n_oos": n_oos,
            "states_count": {
                OPP_STATE_OPPORTUNITY: n_opp,
                OPP_STATE_NO_OPPORTUNITY: n_no_opp,
                OPP_STATE_INSUFFICIENT_DATA: n_insuff,
                OPP_STATE_STALE_SIGNAL: 0,
            },
            "coverage": round(float(n_opp / max(n_oos, 1)), 6),
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": tn,
            "opp_mask": opp_mask,
        }


# =====================================================================
# 6. THREE-STATE EXPERIMENTAL DECISION GATE (SECTION 9)
# =====================================================================

class OpportunityDecisionGate:
    """Offline experimental 3-state gate: COMPRAR | VENDER | AGUARDAR (Section 9).

    REAL_ORDERS = 0, LIVE_EXECUTION = DISABLED.
    Any failed mandatory requirement forces AGUARDAR.
    """

    real_orders: int = REAL_ORDERS
    live_execution: str = LIVE_EXECUTION

    def __init__(
        self,
        *,
        min_directional_prob: float = 0.55,
        max_regime_uncertainty: float = 0.65,
    ) -> None:
        self.min_directional_prob = float(min_directional_prob)
        self.max_regime_uncertainty = float(max_regime_uncertainty)
        self.feasibility = DynamicEconomicFeasibility()

    def decide(
        self,
        *,
        data_valid: bool,
        validity_contract: SignalValidityContract,
        regime_uncertainty: float | None,
        directional_prob_up: float | None,
        expected_move_bps: float | None,
        expected_adverse_move_bps: float | None,
        move_uncertainty_se_bps: float | None,
        directional_ev_lcb95_bps: float | None,
        fee_bps: float | None,
        spread_bps: float | None,
        slippage_bps: float | None,
        blocking_adverse_condition: bool = False,
    ) -> dict[str, Any]:
        """Evaluate all 8 mandatory conditions and return COMPRAR, VENDER, or AGUARDAR."""
        failed: list[str] = []

        # 1. Valid data
        if not data_valid:
            failed.append("1_INVALID_DATA")

        # 2. Signal within validity window
        v_res = validity_contract.validate()
        if not v_res["is_valid"]:
            failed.append("2_SIGNAL_OUTSIDE_VALIDITY")

        # 3. Context sufficiently reliable
        if regime_uncertainty is None or not np.isfinite(regime_uncertainty) or float(regime_uncertainty) > self.max_regime_uncertainty:
            failed.append("3_UNRELIABLE_CONTEXT")

        # 4 & 5 & 6. Expected move sufficient, costs known, net expectation favorable
        feas: dict[str, Any] | None = None
        if expected_move_bps is None or expected_adverse_move_bps is None or move_uncertainty_se_bps is None:
            failed.append("4_INSUFFICIENT_EXPECTED_MOVE")
            failed.append("5_COSTS_OR_MOVE_UNKNOWN")
        else:
            feas = self.feasibility.assess_opportunity(
                expected_move_bps=float(expected_move_bps),
                expected_adverse_move_bps=float(expected_adverse_move_bps),
                move_uncertainty_se_bps=float(move_uncertainty_se_bps),
                fee_bps=fee_bps,
                spread_bps=spread_bps,
                slippage_bps=slippage_bps,
            )
            if feas["feasibility_status"] == FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS:
                failed.append("5_UNKNOWN_COSTS")
            else:
                if float(feas["EXPECTED_MOVE_BPS"]) <= float(feas["EXPECTED_COST_BPS"]):
                    failed.append("4_INSUFFICIENT_EXPECTED_MOVE")
                if float(feas["EXPECTED_NET_MOVE_BPS"]) <= 0.0:
                    failed.append("6_UNFAVORABLE_NET_EXPECTATION")
                if float(feas["NET_MOVE_LCB_95_BPS"]) <= 0.0:
                    failed.append("7_NON_POSITIVE_NET_MOVE_LCB95")

        # 7. Positive conservative directional LCB95
        if directional_ev_lcb95_bps is None or not np.isfinite(directional_ev_lcb95_bps) or float(directional_ev_lcb95_bps) <= 0.0:
            failed.append("7_NON_POSITIVE_DIRECTIONAL_EV_LCB95")

        # 8. Absence of blocking adverse conditions
        if blocking_adverse_condition:
            failed.append("8_BLOCKING_ADVERSE_CONDITION")

        # Directional conviction check
        if directional_prob_up is None or not np.isfinite(directional_prob_up):
            failed.append("DIRECTIONAL_PROB_MISSING")
        else:
            p = float(directional_prob_up)
            if max(p, 1.0 - p) < self.min_directional_prob:
                failed.append("DIRECTIONAL_CONVICTION_BELOW_THRESHOLD")

        if failed:
            decision = GATE_AGUARDAR
        else:
            decision = GATE_COMPRAR if float(directional_prob_up) >= 0.5 else GATE_VENDER  # type: ignore[arg-type]

        return {
            "decision": decision,
            "failed_conditions": failed,
            "feasibility": feas,
            "experimental_offline_only": True,
            "real_orders": REAL_ORDERS,
            "live_execution": LIVE_EXECUTION,
        }


# =====================================================================
# 7. HYPOTHESIS CLASSIFICATION (SECTION 15) & ANTI-LEAKAGE (SECTION 12)
# =====================================================================

def classify_front_k_hypothesis(
    *,
    data_blocked: bool,
    n_oos: int,
    net_ev_bps: float | None,
    ev_lcb_95_bps: float | None,
    costs_known: bool,
    bh_fdr_significant: bool,
    anti_leakage_passed: bool,
    beats_baseline: bool,
    temporally_stable: bool,
    reproducible: bool = True,
    min_sample: int = MIN_SAMPLE_PROMOTION,
) -> str:
    """Exact 5-way hypothesis classification (Section 15)."""
    if data_blocked:
        return STATUS_DATA_BLOCKED
    if not costs_known or n_oos < min_sample or net_ev_bps is None or ev_lcb_95_bps is None:
        return STATUS_INSUFFICIENT_EVIDENCE
    if (
        net_ev_bps > 0.0
        and ev_lcb_95_bps > 0.0
        and bh_fdr_significant
        and anti_leakage_passed
        and beats_baseline
        and temporally_stable
        and reproducible
    ):
        return STATUS_PROMOTION_CANDIDATE
    if net_ev_bps < 0.0:
        return STATUS_NEGATIVE_EDGE
    return STATUS_NOT_PROMOTED


def verify_front_k_anti_leakage(bars: Mapping[str, Any]) -> dict[str, Any]:
    """Perturb future bars [split_idx:] and verify causal movement & regime features [0:split_idx] are unchanged."""
    n = len(bars["c"])
    split_idx = n // 2
    has_book = bool(bars.get("has_book", False))

    X_orig, _ = extract_causal_movement_features(bars, include_microstructure=has_book)
    reg_orig = CausalMarketRegimeClassifier().classify(bars)

    pert = dict(bars)
    for key in ("o", "h", "l", "c", "v", "buy_vol", "sell_vol", "trade_count", "intrabar_rv", "spread_bps", "mean_liq_imb", "ofi_book"):
        if key in pert and isinstance(pert[key], np.ndarray):
            arr = pert[key].astype(np.float64).copy()
            arr[split_idx:] = arr[split_idx:] * 2.5 + 13.7
            pert[key] = arr

    X_pert, _ = extract_causal_movement_features(pert, include_microstructure=has_book)
    reg_pert = CausalMarketRegimeClassifier().classify(pert)

    max_diff_mov = float(np.max(np.abs(X_orig[:split_idx] - X_pert[:split_idx]))) if split_idx > 0 else 0.0
    reg_diff = int(np.sum(np.asarray(reg_orig["primary_regimes"][:split_idx]) != np.asarray(reg_pert["primary_regimes"][:split_idx])))

    return {
        "split_idx": split_idx,
        "max_abs_diff_movement_features": max_diff_mov,
        "regime_label_mismatches_before_split": reg_diff,
        "passed": (max_diff_mov == 0.0) and (reg_diff == 0),
    }


# =====================================================================
# 8. M1–M7 EXPERIMENTAL COMPARISON & LOSS ENGINE (SECTIONS 10, 11, 12)
# =====================================================================

def _eval_directional_subset(
    *,
    oos_idx: np.ndarray,
    oos_p: np.ndarray,
    oos_y: np.ndarray,
    fut_ret_bps: np.ndarray,
    mfe_bps: np.ndarray,
    mae_bps: np.ndarray,
    active_mask: np.ndarray,
    cost_bps: float | None,
    horizon: int,
    cost_bps_series: np.ndarray | None = None,
) -> dict[str, Any]:
    """Compute exact directional + economic + calibration metrics on active OOS subset."""
    n_total = int(len(oos_idx))
    n_active = int(np.sum(active_mask))
    coverage = float(n_active / max(n_total, 1))
    if n_active == 0:
        return {
            "n_total": n_total,
            "n_active": 0,
            "coverage": 0.0,
            "zero_coverage_note": "ZERO_COVERAGE_NOT_SUCCESS",
            "win_rate": None,
            "gross_ev_bps": None,
            "cost_bps": round(float(cost_bps), 4) if cost_bps is not None else None,
            "net_ev_bps": None,
            "ev_lcb_95_bps": None,
            "p_value_net_gt_0": 1.0,
            "mean_mfe_bps": None,
            "mean_mae_bps": None,
            "brier": None,
            "ece": None,
        }

    p_act = oos_p[active_mask]
    y_act = oos_y[active_mask]
    idx_act = oos_idx[active_mask]
    pred_dir = np.where(p_act >= 0.5, 1.0, -1.0)
    signed_bps = pred_dir * fut_ret_bps[idx_act]
    wr = float(np.mean((p_act >= 0.5) == (y_act >= 0.5)))
    gross = float(np.mean(signed_bps))

    mfe_act = np.where(pred_dir > 0, mfe_bps[idx_act], mae_bps[idx_act])
    mae_act = np.where(pred_dir > 0, mae_bps[idx_act], mfe_bps[idx_act])
    brier = float(brier_score_loss(y_act, np.clip(p_act, 0.0, 1.0)))
    ece = _expected_calibration_error(y_act, np.clip(p_act, 0.0, 1.0))

    if cost_bps is None:
        return {
            "n_total": n_total,
            "n_active": n_active,
            "coverage": round(coverage, 6),
            "win_rate": round(wr, 6),
            "gross_ev_bps": round(gross, 4),
            "cost_bps": None,
            "net_ev_bps": None,
            "ev_lcb_95_bps": None,
            "p_value_net_gt_0": 1.0,
            "mean_mfe_bps": round(float(np.mean(mfe_act)), 4),
            "mean_mae_bps": round(float(np.mean(mae_act)), 4),
            "brier": round(brier, 6),
            "ece": round(ece, 6),
            "feasibility_status": FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS,
        }

    # Front L-D3 fix: prefer causal per-bar cost series when available (avoiding full-series spread mean)
    if cost_bps_series is not None:
        bar_costs = np.asarray(cost_bps_series, dtype=np.float64)[idx_act]
        valid_c = np.isfinite(bar_costs)
        eff_cost = np.where(valid_c, bar_costs, float(cost_bps))
        net_arr = signed_bps - eff_cost
        mean_cost_reported = float(np.mean(eff_cost))
    else:
        net_arr = signed_bps - float(cost_bps)
        mean_cost_reported = float(cost_bps)
    net_mean = float(np.mean(net_arr))
    block_sz = max(20, 2 * int(horizon))
    lcb95 = _block_bootstrap_mean_lcb95(net_arr, block_size=block_sz)[0]

    # One-sided normal z-test corrected for overlap via effective sample size n / h
    n_eff = max(1.0, float(n_active) / float(max(horizon, 1)))
    se = float(np.std(net_arr, ddof=1) / math.sqrt(n_eff)) if n_active > 1 else 1e9
    z_stat = net_mean / max(se, EPS)
    pval = float(0.5 * math.erfc(z_stat / math.sqrt(2.0)))

    return {
        "n_total": n_total,
        "n_active": n_active,
        "coverage": round(coverage, 6),
        "win_rate": round(wr, 6),
        "gross_ev_bps": round(gross, 4),
        "cost_bps": round(mean_cost_reported, 4),
        "net_ev_bps": round(net_mean, 4),
        "ev_lcb_95_bps": round(float(lcb95), 4),
        "p_value_net_gt_0": round(pval, 8),
        "mean_mfe_bps": round(float(np.mean(mfe_act)), 4),
        "mean_mae_bps": round(float(np.mean(mae_act)), 4),
        "brier": round(brier, 6),
        "ece": round(ece, 6),
    }


def evaluate_front_k_loss_engine(
    *,
    bars: Mapping[str, Any],
    oos_idx: np.ndarray,
    oos_p: np.ndarray,
    oos_y: np.ndarray,
    regime_out: Mapping[str, Any],
    opp_mask: np.ndarray,
) -> dict[str, Any]:
    """Reuse Front I causal LOSS engine + measure whether OpportunityDetector avoids LOSSes."""
    base_loss = evaluate_front_i_loss_engine(bars, oos_idx, oos_p, oos_y, regime_out)
    factors_9: dict[str, Any] = {}
    for fid, slug in FRONT_K_LOSS_FACTOR_MAP.items():
        if fid in base_loss.get("factors", {}):
            row = dict(base_loss["factors"][fid])
            row["front_k_slug"] = slug
            row["epistemic_tag"] = "CORRELATION_NOT_PROVEN_CAUSE"
            factors_9[fid] = row

    # Opportunity detector abstention as LOSS filter (blocking non-opportunity bars)
    is_loss = ((oos_p >= 0.5) != (oos_y >= 0.5))
    is_win = ~is_loss
    blocked = ~opp_mask
    loss_recall = float(np.sum(blocked & is_loss) / max(int(np.sum(is_loss)), 1))
    false_block = float(np.sum(blocked & is_win) / max(int(np.sum(is_win)), 1))
    net_gain = loss_recall - false_block

    return {
        "n_oos": int(len(oos_idx)),
        "factors": factors_9,
        "opportunity_filter_loss_avoidance": {
            "blocked_share": round(float(np.mean(blocked)), 6) if len(blocked) > 0 else 0.0,
            "loss_recall": round(loss_recall, 6),
            "false_block_risk": round(false_block, 6),
            "loss_recall_minus_false_block": round(net_gain, 6),
            "approved": bool(net_gain > 0.03 and float(np.mean(opp_mask)) >= 0.05),
            "epistemic_tag": "CORRELATION_NOT_PROVEN_CAUSE",
        },
        "correlation_not_proven_cause": True,
    }


def evaluate_dataset_front_k(
    bars: Mapping[str, Any],
    *,
    timeframe: str = "M1",
    horizons: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Run full Front K evaluation (magnitude, opportunity, M1..M7, temporal decay, LOSS, regimes)."""
    symbol = str(bars.get("symbol", "UNKNOWN"))
    market = str(bars.get("market", MARKET_CRYPTO_FUTURES))
    period_id = str(bars.get("period_id", "UNKNOWN"))
    has_book = bool(bars.get("has_book", False))
    validate_market_isolation(market, market)

    tf_bars = bars if timeframe == "M1" else aggregate_microstructure_m1_to_timeframe(bars, timeframe)
    chrono = validate_dataset_chronological_integrity(tf_bars)
    anti_leak = verify_front_k_anti_leakage(tf_bars)
    regime_out = CausalMarketRegimeClassifier().classify(tf_bars)

    # Cost model (documented Binance VIP0 taker + observed spread when book exists)
    fee_side = DOCUMENTED_MARKET_FEES_BPS_PER_SIDE.get(market)
    fee_bps = float(2.0 * fee_side) if fee_side is not None else None
    obs_spread_bps = (
        float(np.nanmean(np.asarray(tf_bars["spread_bps"], dtype=np.float64)))
        if has_book and "spread_bps" in tf_bars and np.any(np.isfinite(tf_bars["spread_bps"]))
        else None
    )
    total_known_cost_bps = float(fee_bps + obs_spread_bps) if (fee_bps is not None and obs_spread_bps is not None) else None
    # Front L-D3 fix: build causal per-bar cost floor series (fee_bps + spread_bps[t]) when book exists
    causal_cost_bps_series: np.ndarray | None = (
        float(fee_bps) + np.asarray(tf_bars["spread_bps"], dtype=np.float64)
        if (has_book and fee_bps is not None and "spread_bps" in tf_bars)
        else None
    )
    # Reference cost for target thresholding (when spread is DATA_BLOCKED, use documented fee only for magnitude target, while marking exchange cost INCONCLUSIVE)
    ref_cost_bps = total_known_cost_bps if total_known_cost_bps is not None else (fee_bps if fee_bps is not None else 10.0)

    # Pre-build feature matrices for M1..M7
    X_ohlcv = extract_minimal_causal_features(
        np.asarray(tf_bars["o"], dtype=np.float64),
        np.asarray(tf_bars["h"], dtype=np.float64),
        np.asarray(tf_bars["l"], dtype=np.float64),
        np.asarray(tf_bars["c"], dtype=np.float64),
    )
    h4_x, _, _ = compute_microstructure_hypothesis_features(tf_bars, "H4_AGGRESSIVE_TRADE_FLOW")
    if has_book:
        h5_x, _, h5_status = compute_microstructure_hypothesis_features(tf_bars, "H5_LIQUIDITY_IMBALANCE")
    else:
        h5_x, h5_status = None, STATUS_DATA_BLOCKED

    # Causal regime numeric encoding (one-hot flags + uncertainty)
    reg_cols = [np.asarray(regime_out["flags"][cat], dtype=np.float64) for cat in CAUSAL_REGIME_CATEGORIES]
    reg_cols.append(np.asarray(regime_out["uncertainty"], dtype=np.float64))
    X_regime = np.column_stack(reg_cols)

    X_mov_base, _ = extract_causal_movement_features(tf_bars, include_microstructure=False)
    X_m5_ctx = np.column_stack([X_ohlcv, X_mov_base, X_regime])
    X_m6_micro = (
        np.column_stack([X_m5_ctx, h5_x, h4_x])
        if has_book and h5_x is not None and h4_x is not None
        else None
    )

    h_list = list(horizons) if horizons is not None else (list(HORIZONS_M1) if timeframe == "M1" else list(HORIZONS_HIGHER_TF))
    mov_est = MovementDistributionEstimator(n_splits=5)
    opp_det = OpportunityDetector()
    dyn_feas = DynamicEconomicFeasibility()

    horizon_results: dict[str, Any] = {}
    hypothesis_records: list[dict[str, Any]] = []

    for h_int in h_list:
        hk = f"h{h_int}"
        embargo = max(5, h_int)
        tgt = build_multi_horizon_targets(tf_bars, horizon=h_int)
        fut_ret_bps = tgt["fut_ret"] * 10_000.0
        mfe_bps = tgt["mfe_long_bps"]
        mae_bps = tgt["mae_long_bps"]

        # 1. Magnitude Distribution Estimation (Section 5)
        mov_res = mov_est.evaluate_oos(
            tf_bars,
            horizon=h_int,
            cost_bps=ref_cost_bps,
            include_microstructure=has_book,
        )
        if mov_res.get("n_oos", 0) == 0:
            horizon_results[hk] = {"horizon": h_int, "status": STATUS_INSUFFICIENT_EVIDENCE}
            continue
        mov_arr = mov_res.pop("_arrays")

        # 2. Dynamic Cost Frontier (Section 6)
        cost_frontier = dyn_feas.compute_dynamic_cost_frontier(
            mov_arr["pred_abs"],
            mov_arr["obs_abs"],
            documented_cost_bps=ref_cost_bps,
            block_size=max(20, 2 * h_int),
        )

        # 3. Opportunity Detector OOS (Section 4)
        opp_res = opp_det.evaluate_oos_series(
            bars=tf_bars,
            mov_arrays=mov_arr,
            regime_out=regime_out,
            fee_bps=fee_bps,
            spread_bps_known=obs_spread_bps,
            slippage_bps=0.0,
        )
        opp_mask = opp_res.pop("opp_mask")

        # 4. Directional models M1..M7 under identical Purged Walk-Forward (Section 10)
        wf_m1 = _purged_wf_binary_oos(X_ohlcv, tgt["y_dir"], embargo=embargo, n_splits=5, min_train=min(400, max(60, len(tgt["y_dir"]) // 4)))
        wf_m5 = _purged_wf_binary_oos(X_m5_ctx, tgt["y_dir"], embargo=embargo, n_splits=5, min_train=min(400, max(60, len(tgt["y_dir"]) // 4)))

        # Align OOS masks for M3 (magnitude-gated), M4 (opportunity-gated), M7 (3-state economic gate)
        # Map mov_arr["oos_idx"] -> position for fast lookup
        mov_pos_map = {int(b): i for i, b in enumerate(mov_arr["oos_idx"])}

        def _align_mask(wf_idx: np.ndarray, mode: str, wf_p: np.ndarray) -> np.ndarray:
            mask = np.zeros(len(wf_idx), dtype=bool)
            for k, b in enumerate(wf_idx):
                mp = mov_pos_map.get(int(b))
                if mp is None:
                    continue
                if mode == "M3_MAG":
                    mask[k] = bool(mov_arr["pred_p_cost"][mp] >= 0.50)
                elif mode == "M4_OPP":
                    mask[k] = bool(opp_mask[mp])
                elif mode == "M7_GATE":
                    # Strict 8-condition offline gate requires positive net move LCB95 AND directional conviction >= 0.55
                    if total_known_cost_bps is None:
                        mask[k] = False
                    else:
                        se_k = float(mov_arr["pred_std"][mp]) / math.sqrt(max(len(wf_idx) / 5.0, 1.0))
                        bar_cost_k = (
                            float(causal_cost_bps_series[int(b)])
                            if (causal_cost_bps_series is not None and np.isfinite(causal_cost_bps_series[int(b)]))
                            else float(total_known_cost_bps)
                        )
                        net_lcb_k = float(mov_arr["pred_abs"][mp]) - bar_cost_k - 1.96 * se_k
                        conv_k = max(float(wf_p[k]), 1.0 - float(wf_p[k]))
                        mask[k] = bool(opp_mask[mp] and net_lcb_k > 0.0 and conv_k >= 0.55)
            return mask

        models_out: dict[str, Any] = {}

        # M1: OHLCV frozen baseline
        models_out["M1_OHLCV_BASELINE"] = _eval_directional_subset(
            oos_idx=wf_m1["oos_idx"],
            oos_p=wf_m1["oos_p"],
            oos_y=wf_m1["oos_y"],
            fut_ret_bps=fut_ret_bps,
            mfe_bps=mfe_bps,
            mae_bps=mae_bps,
            active_mask=np.ones(len(wf_m1["oos_idx"]), dtype=bool),
            cost_bps=total_known_cost_bps,
            horizon=h_int,
            cost_bps_series=causal_cost_bps_series,
        )

        # M2: H5 isolated
        if has_book and h5_x is not None and h5_status == "AVAILABLE":
            wf_m2 = _purged_wf_binary_oos(h5_x, tgt["y_dir"], embargo=embargo, n_splits=5, min_train=min(400, max(60, len(tgt["y_dir"]) // 4)))
            models_out["M2_H5_ISOLATED"] = _eval_directional_subset(
                oos_idx=wf_m2["oos_idx"],
                oos_p=wf_m2["oos_p"],
                oos_y=wf_m2["oos_y"],
                fut_ret_bps=fut_ret_bps,
                mfe_bps=mfe_bps,
                mae_bps=mae_bps,
                active_mask=np.ones(len(wf_m2["oos_idx"]), dtype=bool),
                cost_bps=total_known_cost_bps,
                horizon=h_int,
                cost_bps_series=causal_cost_bps_series,
            )
            wf_for_decay = wf_m2
        else:
            models_out["M2_H5_ISOLATED"] = {"status": STATUS_DATA_BLOCKED, "reason": "NO_BOOK_TICKER"}
            wf_for_decay = wf_m1

        # M3: Magnitude prediction gating baseline direction
        m3_mask = _align_mask(wf_m1["oos_idx"], "M3_MAG", wf_m1["oos_p"])
        models_out["M3_MAGNITUDE_PREDICTION"] = _eval_directional_subset(
            oos_idx=wf_m1["oos_idx"],
            oos_p=wf_m1["oos_p"],
            oos_y=wf_m1["oos_y"],
            fut_ret_bps=fut_ret_bps,
            mfe_bps=mfe_bps,
            mae_bps=mae_bps,
            active_mask=m3_mask,
            cost_bps=total_known_cost_bps,
            horizon=h_int,
            cost_bps_series=causal_cost_bps_series,
        )

        # M4: Opportunity detection gating baseline direction
        m4_mask = _align_mask(wf_m1["oos_idx"], "M4_OPP", wf_m1["oos_p"])
        m4_eval = _eval_directional_subset(
            oos_idx=wf_m1["oos_idx"],
            oos_p=wf_m1["oos_p"],
            oos_y=wf_m1["oos_y"],
            fut_ret_bps=fut_ret_bps,
            mfe_bps=mfe_bps,
            mae_bps=mae_bps,
            active_mask=m4_mask,
            cost_bps=total_known_cost_bps,
            horizon=h_int,
            cost_bps_series=causal_cost_bps_series,
        )
        m4_eval["opportunity_precision"] = opp_res["precision"]
        m4_eval["opportunity_recall"] = opp_res["recall"]
        m4_eval["opportunity_fp"] = opp_res["fp"]
        m4_eval["opportunity_fn"] = opp_res["fn"]
        models_out["M4_OPPORTUNITY_DETECTION"] = m4_eval

        # M5: Magnitude + context (regimes + OHLCV)
        models_out["M5_MAGNITUDE_CONTEXT"] = _eval_directional_subset(
            oos_idx=wf_m5["oos_idx"],
            oos_p=wf_m5["oos_p"],
            oos_y=wf_m5["oos_y"],
            fut_ret_bps=fut_ret_bps,
            mfe_bps=mfe_bps,
            mae_bps=mae_bps,
            active_mask=np.ones(len(wf_m5["oos_idx"]), dtype=bool),
            cost_bps=total_known_cost_bps,
            horizon=h_int,
            cost_bps_series=causal_cost_bps_series,
        )

        # M6: Magnitude + context + microstructure
        if X_m6_micro is not None:
            wf_m6 = _purged_wf_binary_oos(X_m6_micro, tgt["y_dir"], embargo=embargo, n_splits=5, min_train=min(400, max(60, len(tgt["y_dir"]) // 4)))
            models_out["M6_MAGNITUDE_CONTEXT_MICRO"] = _eval_directional_subset(
                oos_idx=wf_m6["oos_idx"],
                oos_p=wf_m6["oos_p"],
                oos_y=wf_m6["oos_y"],
                fut_ret_bps=fut_ret_bps,
                mfe_bps=mfe_bps,
                mae_bps=mae_bps,
                active_mask=np.ones(len(wf_m6["oos_idx"]), dtype=bool),
                cost_bps=total_known_cost_bps,
                horizon=h_int,
                cost_bps_series=causal_cost_bps_series,
            )
            wf_m7_src = wf_m6
        else:
            models_out["M6_MAGNITUDE_CONTEXT_MICRO"] = {"status": STATUS_DATA_BLOCKED, "reason": "NO_BOOK_TICKER"}
            wf_m7_src = wf_m5

        # M7: Economic abstention gate (3-state: COMPRAR / VENDER / AGUARDAR)
        m7_mask = _align_mask(wf_m7_src["oos_idx"], "M7_GATE", wf_m7_src["oos_p"])
        m7_eval = _eval_directional_subset(
            oos_idx=wf_m7_src["oos_idx"],
            oos_p=wf_m7_src["oos_p"],
            oos_y=wf_m7_src["oos_y"],
            fut_ret_bps=fut_ret_bps,
            mfe_bps=mfe_bps,
            mae_bps=mae_bps,
            active_mask=m7_mask,
            cost_bps=total_known_cost_bps,
            horizon=h_int,
            cost_bps_series=causal_cost_bps_series,
        )
        n_comp = int(np.sum(m7_mask & (wf_m7_src["oos_p"] >= 0.5)))
        n_vend = int(np.sum(m7_mask & (wf_m7_src["oos_p"] < 0.5)))
        n_ag = int(len(m7_mask) - n_comp - n_vend)
        m7_eval["gate_counts"] = {
            GATE_COMPRAR: n_comp,
            GATE_VENDER: n_vend,
            GATE_AGUARDAR: n_ag,
        }
        models_out["M7_ECONOMIC_ABSTENTION_GATE"] = m7_eval

        # Ablation deltas vs M1 baseline
        m1_net = models_out["M1_OHLCV_BASELINE"].get("net_ev_bps")
        ablation_vs_m1: dict[str, float | None] = {}
        for mname, mres in models_out.items():
            if mname == "M1_OHLCV_BASELINE":
                continue
            mn = mres.get("net_ev_bps")
            ablation_vs_m1[mname] = round(float(mn - m1_net), 4) if (mn is not None and m1_net is not None) else None

        # Regime breakdown for M1 & best available directional source (M2/M5)
        regime_breakdown: dict[str, Any] = {}
        prim_reg = np.asarray(regime_out["primary_regimes"])
        for reg_name in CAUSAL_REGIME_CATEGORIES:
            rmask = prim_reg[wf_for_decay["oos_idx"]] == reg_name
            if int(np.sum(rmask)) >= 20:
                regime_breakdown[reg_name] = _eval_directional_subset(
                    oos_idx=wf_for_decay["oos_idx"],
                    oos_p=wf_for_decay["oos_p"],
                    oos_y=wf_for_decay["oos_y"],
                    fut_ret_bps=fut_ret_bps,
                    mfe_bps=mfe_bps,
                    mae_bps=mae_bps,
                    active_mask=rmask,
                    cost_bps=total_known_cost_bps,
                    horizon=h_int,
                    cost_bps_series=causal_cost_bps_series,
                )

        # Temporal validity & half-life (on h=1, 2, 5 to keep JSON compact)
        temp_val = (
            evaluate_temporal_validity_and_half_life(
                tf_bars,
                oos_idx=wf_for_decay["oos_idx"],
                oos_p=wf_for_decay["oos_p"],
                horizon=h_int,
                regime_out=regime_out,
                cost_bps=total_known_cost_bps,
            )
            if h_int in (1, 2, 5)
            else None
        )

        # LOSS engine on h=1 (reusing Front I + opportunity filter)
        loss_res = None
        if h_int == 1:
            opp_aligned_for_loss = _align_mask(wf_for_decay["oos_idx"], "M4_OPP", wf_for_decay["oos_p"])
            loss_res = evaluate_front_k_loss_engine(
                bars=tf_bars,
                oos_idx=wf_for_decay["oos_idx"],
                oos_p=wf_for_decay["oos_p"],
                oos_y=wf_for_decay["oos_y"],
                regime_out=regime_out,
                opp_mask=opp_aligned_for_loss,
            )

        # Record all 7 model hypotheses for global BH/FDR & Bonferroni
        for mname, mres in models_out.items():
            is_blocked = mres.get("status") == STATUS_DATA_BLOCKED
            n_act = int(mres.get("n_active", 0))
            pval = float(mres.get("p_value_net_gt_0", 1.0)) if not is_blocked else None
            hypothesis_records.append({
                "hypothesis_id": f"{symbol}|{market}|{period_id}|{timeframe}|{hk}|{mname}",
                "symbol": symbol,
                "market": market,
                "period_id": period_id,
                "timeframe": timeframe,
                "horizon": h_int,
                "model": mname,
                "data_blocked": is_blocked,
                "costs_known": total_known_cost_bps is not None,
                "n_oos": n_act,
                "net_ev_bps": mres.get("net_ev_bps"),
                "ev_lcb_95_bps": mres.get("ev_lcb_95_bps"),
                "p_value": pval,
                "beats_baseline": (
                    mres.get("net_ev_bps") is not None
                    and m1_net is not None
                    and float(mres["net_ev_bps"]) > float(m1_net)
                ),
                "anti_leakage_passed": bool(anti_leak["passed"]),
            })

        horizon_results[hk] = {
            "horizon": h_int,
            "embargo": embargo,
            "movement_distribution": mov_res,
            "dynamic_cost_frontier": cost_frontier,
            "opportunity_detector": opp_res,
            "models_m1_to_m7": models_out,
            "ablation_net_ev_vs_m1_bps": ablation_vs_m1,
            "regime_breakdown": regime_breakdown,
            "temporal_validity": temp_val,
            "loss_engine": loss_res,
        }

    return {
        "dataset_label": f"{symbol}_{market}_{period_id}_{timeframe}",
        "symbol": symbol,
        "market": market,
        "period_id": period_id,
        "timeframe": timeframe,
        "has_book": has_book,
        "n_bars": int(len(tf_bars["c"])),
        "chronological_integrity": chrono,
        "anti_leakage": anti_leak,
        "cost_model": {
            "fee_round_trip_bps": fee_bps,
            "observed_spread_bps": obs_spread_bps,
            "total_known_cost_bps": total_known_cost_bps,
            "costs_known": total_known_cost_bps is not None,
            "unknown_cost_status": None if total_known_cost_bps is not None else FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS,
        },
        "horizons": horizon_results,
        "hypothesis_records": hypothesis_records,
    }


# =====================================================================
# 9. FULL ORCHESTRATOR & OPPORTUNITY EVALUATION REPORT (SECTIONS 13, 16, 17)
# =====================================================================

class OpportunityEvaluationReport:
    """Full Front K validation orchestrator across all cached real datasets."""

    @staticmethod
    def run_full_validation(
        datasets: Sequence[Mapping[str, Any]],
        *,
        repo_root: str | Path | None = None,
        timeframes: Sequence[str] = ("M1", "M5", "M15"),
    ) -> dict[str, Any]:
        """Execute Front K end-to-end across all datasets and timeframes with global FDR/Bonferroni."""
        guardrails = guardrails_snapshot(repo_root=repo_root)
        period_sep = validate_period_separation(datasets)
        markets_present = sorted({str(d.get("market", "UNKNOWN")) for d in datasets})
        market_iso = {
            "markets_present": markets_present,
            "per_market_checks": {m: validate_market_isolation(m, m) for m in markets_present},
            "xglobal_otc_excluded": MARKET_XGLOBAL_OTC not in markets_present,
        }
        b_to_j_audit = audit_fronts_b_to_j_consolidated(datasets, repo_root=repo_root)

        evaluations: list[dict[str, Any]] = []
        all_hyps: list[dict[str, Any]] = []

        for ds in datasets:
            for tf in timeframes:
                ev = evaluate_dataset_front_k(ds, timeframe=tf)
                all_hyps.extend(ev.pop("hypothesis_records"))
                evaluations.append(ev)

        # Global multiple-hypothesis correction (BH/FDR q=0.05 + Bonferroni alpha=0.05)
        tested_indices = [
            i for i, h in enumerate(all_hyps)
            if (not h["data_blocked"]) and h["costs_known"] and h["n_oos"] > 0 and h["p_value"] is not None
        ]
        raw_pvals = [float(all_hyps[i]["p_value"]) for i in tested_indices]
        if raw_pvals:
            corr = apply_multiple_testing_corrections(raw_pvals, alpha=0.05)
            bh_sig_arr = [bool(r["bh_significant"]) for r in corr]
            bonf_sig_arr = [bool(r["bonferroni_significant"]) for r in corr]
            bonf_thr = 0.05 / float(len(raw_pvals))
        else:
            bh_sig_arr = []
            bonf_sig_arr = []
            bonf_thr = 0.05

        tested_map = {idx: pos for pos, idx in enumerate(tested_indices)}

        # Cross-period stability map (Period A vs Period B for same symbol/tf/h/model)
        pos_net_by_key: dict[tuple[str, str, int, str], set[str]] = {}
        for h in all_hyps:
            if h["net_ev_bps"] is not None and float(h["net_ev_bps"]) > 0.0:
                k = (h["symbol"], h["timeframe"], int(h["horizon"]), h["model"])
                pos_net_by_key.setdefault(k, set()).add(h["period_id"])

        status_counts: dict[str, int] = {s: 0 for s in VALID_HYPOTHESIS_STATUSES}
        bh_survivors = 0
        bonf_survivors = 0

        for idx, h in enumerate(all_hyps):
            pos = tested_map.get(idx)
            bh_sig = bool(bh_sig_arr[pos]) if pos is not None else False
            bonf_sig = bool(bonf_sig_arr[pos]) if pos is not None else False
            if bh_sig:
                bh_survivors += 1
            if bonf_sig:
                bonf_survivors += 1
            k = (h["symbol"], h["timeframe"], int(h["horizon"]), h["model"])
            stable = len(pos_net_by_key.get(k, set())) >= 2
            status = classify_front_k_hypothesis(
                data_blocked=bool(h["data_blocked"]),
                n_oos=int(h["n_oos"]),
                net_ev_bps=h["net_ev_bps"],
                ev_lcb_95_bps=h["ev_lcb_95_bps"],
                costs_known=bool(h["costs_known"]),
                bh_fdr_significant=bh_sig,
                anti_leakage_passed=bool(h["anti_leakage_passed"]),
                beats_baseline=bool(h["beats_baseline"]),
                temporally_stable=stable,
            )
            h["bh_fdr_significant"] = bh_sig
            h["bonferroni_significant"] = bonf_sig
            h["status"] = status
            status_counts[status] = status_counts.get(status, 0) + 1

        # Aggregate M1 book summaries for quick reporting
        m1_book_evals = [e for e in evaluations if e["timeframe"] == "M1" and e["has_book"]]
        anti_leak_passed = sum(1 for e in evaluations if e["anti_leakage"]["passed"])

        # Aggregate LOSS engine across M1 book datasets
        loss_agg: dict[str, list[float]] = {}
        opp_filter_gains: list[float] = []
        for e in m1_book_evals:
            le = e["horizons"].get("h1", {}).get("loss_engine")
            if not le:
                continue
            for fid, row in le["factors"].items():
                if row.get("status") == "EVALUATED" and "loss_recall_minus_false_block_risk" in row:
                    loss_agg.setdefault(fid, []).append(float(row["loss_recall_minus_false_block_risk"]))
            opp_filter_gains.append(float(le["opportunity_filter_loss_avoidance"]["loss_recall_minus_false_block"]))

        loss_summary = {
            fid: {
                "n_datasets": len(vals),
                "mean_recall_minus_false_block": round(float(np.mean(vals)), 6),
                "min_recall_minus_false_block": round(float(np.min(vals)), 6),
                "max_recall_minus_false_block": round(float(np.max(vals)), 6),
                "approved": bool(float(np.mean(vals)) > 0.03 and float(np.min(vals)) > 0.0),
            }
            for fid, vals in sorted(loss_agg.items())
        }

        return {
            "guardrails": guardrails,
            "period_separation": period_sep,
            "market_isolation": market_iso,
            "fronts_b_to_j_consolidated_audit": b_to_j_audit,
            "summary": {
                "n_datasets": len(datasets),
                "n_evaluations": len(evaluations),
                "anti_leakage_passed": anti_leak_passed,
                "anti_leakage_total": len(evaluations),
                "any_promotion_candidate": status_counts[STATUS_PROMOTION_CANDIDATE] > 0,
                "operational_decision": OPERATIONAL_DECISION,
            },
            "global_multiple_testing": {
                "total_cataloged": len(all_hyps),
                "total_tested": len(tested_indices),
                "bh_fdr_q": 0.05,
                "bh_fdr_survivors": bh_survivors,
                "bonferroni_alpha": 0.05,
                "bonferroni_threshold": round(bonf_thr, 8),
                "bonferroni_survivors": bonf_survivors,
                "status_counts": status_counts,
            },
            "loss_engine_summary_m1_book_h1": {
                "factors": loss_summary,
                "opportunity_filter_mean_gain": (
                    round(float(np.mean(opp_filter_gains)), 6) if opp_filter_gains else None
                ),
                "any_loss_factor_approved": any(v["approved"] for v in loss_summary.values()),
                "correlation_not_proven_cause": True,
            },
            "evaluations": evaluations,
            "hypotheses": all_hyps,
        }


def run_front_k_full_validation(
    datasets: Sequence[Mapping[str, Any]],
    *,
    repo_root: str | Path | None = None,
    timeframes: Sequence[str] = ("M1", "M5", "M15"),
) -> dict[str, Any]:
    """Convenience entrypoint delegating to OpportunityEvaluationReport.run_full_validation."""
    return OpportunityEvaluationReport.run_full_validation(
        datasets,
        repo_root=repo_root,
        timeframes=timeframes,
    )
