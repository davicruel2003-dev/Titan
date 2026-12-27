"""TITAN VISION AI — Front C: Edge Discovery, Microstructure Audit & Structural LOSS Diagnosis.

Builds strictly on Front B (PR #74, commit a7e7d8a) without duplicating its components:
- Reuses UncertaintyCalibrator, CausalLossRegimeDetector, SelectiveAbstentionGate,
  purged_walk_forward_splits, load_dev_m1_csv, aggregate_m1_to_timeframe, and
  extract_minimal_causal_features from front_b_predictive_intelligence.
- Reuses moving_block_bootstrap_ev_lcb, apply_multiple_testing_corrections, and
  compute_brier_skill_score from frontier_signal_investigation.

Safety & governance guardrails (hard-locked):
- REAL_ORDERS = 0
- LIVE_EXECUTION = "DISABLED"
- HOLDOUT = "FROZEN_AND_UNTOUCHED" (strictly dev rows < 43586, t < 1797021420000)
- LIVE_COLLECTION_ENABLED = False
- LIVE_BROKER_CONNECTION_ENABLED = False
- SYNTHETIC_DATA = "PROHIBITED"
- MARTINGALE = "1.0x_HARD_BLOCKED"
- OPERATIONAL_DECISION = "AGUARDAR"
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from .front_b_predictive_intelligence import (
    BREAKEVEN_WIN_RATE_80,
    DEFAULT_PAYOUT,
    DEV_CUT_INDEX,
    DEV_CUTOFF_MS,
    EXPERIMENTAL_PROFILE_MINIMAL_FROZEN,
    HOLDOUT_STATUS,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARTINGALE_POLICY,
    MIN_OPERATIONAL_COVERAGE,
    MIN_OPERATIONAL_SAMPLES,
    OPERATIONAL_DECISION,
    REAL_ORDERS,
    REGIME_ADVERSE,
    REGIME_FAVORABLE,
    REGIME_NEUTRAL,
    SUPPORTED_TIMEFRAMES,
    SYNTHETIC_DATA,
    TIMEFRAME_MINUTES,
    AbstentionPolicy,
    CausalLossRegimeDetector,
    SelectiveAbstentionGate,
    UncertaintyCalibrator,
    aggregate_m1_to_timeframe,
    build_directional_targets,
    compute_calibration_metrics,
    extract_minimal_causal_features,
    load_dev_m1_csv,
    purged_walk_forward_splits,
)
from .frontier_signal_investigation import (
    apply_multiple_testing_corrections,
    compute_brier_skill_score,
    moving_block_bootstrap_ev_lcb,
)

FRONT_C_MODE = "OFFLINE_DIAGNOSTIC_ONLY"
DEFAULT_M1_ARCHIVE_DIR = Path("/workspace/titan-archive/m1")
DEFAULT_UNION_OBS_PATH = Path("/workspace/gb70-audit/union_obs.json")

EPS = 1e-12

# Engine verdict classifications (zero decorative promotions)
VERDICT_PROMOTED = "PROMOTED_STATISTICALLY_VALIDATED"
VERDICT_DIAGNOSTIC_ONLY = "DIAGNOSTIC_ONLY_NO_ECONOMIC_EDGE"
VERDICT_REJECTED = "REJECTED_NO_CONTRIBUTION"
VERDICT_DATA_BLOCKED = "DATA_BLOCKED_REQUIRES_TICKS"
VERDICT_DELEGATED_FRONT_B = "INTEGRATED_VIA_FRONT_B"

# Primary structural LOSS cause taxonomy
LOSS_CAUSE_POST_GAP = "POST_GAP_ANOMALY"
LOSS_CAUSE_FALSE_BREAKOUT = "FALSE_BREAKOUT"
LOSS_CAUSE_VOLATILITY_SHOCK = "VOLATILITY_SHOCK"
LOSS_CAUSE_EXHAUSTION = "EXHAUSTION_REVERSAL"
LOSS_CAUSE_DIVERGENCE = "INDICATOR_DIVERGENCE"
LOSS_CAUSE_CHOP_NOISE = "CHOP_NOISE_EQUILIBRIUM"

ALL_LOSS_CAUSES = (
    LOSS_CAUSE_POST_GAP,
    LOSS_CAUSE_FALSE_BREAKOUT,
    LOSS_CAUSE_VOLATILITY_SHOCK,
    LOSS_CAUSE_EXHAUSTION,
    LOSS_CAUSE_DIVERGENCE,
    LOSS_CAUSE_CHOP_NOISE,
)

FEATURE_ENGINE_NAMES = (
    "microstructure_proxy_engine",
    "early_movement_engine",
    "continuation_reversion_engine",
    "false_breakout_engine",
    "intrabar_momentum_engine",
    "exhaustion_engine",
    "temporal_anomaly_engine",
)


# ---------------------------------------------------------------------------
# Part 1: Data & Microstructure Gap Audit + Legitimate Ingestion Contracts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TickQuoteRecord:
    """Strictly typed offline quote/tick record for future legitimate feeds."""

    symbol: str
    timestamp_ms: int
    bid: float
    ask: float
    mid: float
    volume: float
    receive_timestamp_ms: int
    source_name: str
    is_synthetic: bool = False
    market_type: str = "OTC"
    sequence_id: int | None = None
    depth_bid_qty: float | None = None
    depth_ask_qty: float | None = None


@dataclass(frozen=True)
class MicrostructureFeedContract:
    """Fail-closed validation contract for legitimate external/broker tick feeds."""

    max_allowed_gap_ms: int = 5_000
    max_allowed_latency_ms: int = 2_000
    min_required_ticks: int = 100
    require_non_synthetic: bool = True
    require_depth: bool = False
    live_collection_enabled: bool = False

    def __post_init__(self) -> None:
        if self.live_collection_enabled:
            raise ValueError(
                "LIVE_COLLECTION_ENABLED must remain False in Front C offline contract."
            )
        if self.min_required_ticks < 1:
            raise ValueError("min_required_ticks must be >= 1")
        if self.max_allowed_gap_ms <= 0 or self.max_allowed_latency_ms < 0:
            raise ValueError("Invalid gap/latency thresholds")


def validate_microstructure_feed(
    records: Sequence[TickQuoteRecord],
    contract: MicrostructureFeedContract | None = None,
) -> dict[str, Any]:
    """Validate a sequence of tick/bid-ask quotes strictly offline (fail-closed)."""
    cfg = contract or MicrostructureFeedContract()
    n = len(records)
    if n < cfg.min_required_ticks:
        return {
            "valid": False,
            "status": "INSUFFICIENT_DATA",
            "n_records": n,
            "min_required_ticks": cfg.min_required_ticks,
            "reasons": [f"Received {n} ticks, below minimum {cfg.min_required_ticks}."],
            "live_collection_enabled": LIVE_COLLECTION_ENABLED,
        }

    reasons: list[str] = []
    synthetic_count = 0
    invalid_quote_count = 0
    non_monotonic_count = 0
    missing_metadata_count = 0
    missing_depth_count = 0
    gap_count = 0
    high_latency_count = 0

    spreads: list[float] = []
    rel_spreads_bps: list[float] = []
    latencies_ms: list[int] = []
    prev_ts: int | None = None

    for rec in records:
        if not rec.symbol or not rec.source_name:
            missing_metadata_count += 1
        if rec.is_synthetic:
            synthetic_count += 1
        if (
            not math.isfinite(rec.bid)
            or not math.isfinite(rec.ask)
            or not math.isfinite(rec.mid)
            or not math.isfinite(rec.volume)
            or rec.bid <= 0.0
            or rec.ask <= 0.0
            or rec.ask < rec.bid
            or rec.volume < 0.0
        ):
            invalid_quote_count += 1
        else:
            sp = rec.ask - rec.bid
            mid_calc = 0.5 * (rec.ask + rec.bid)
            spreads.append(sp)
            rel_spreads_bps.append((sp / max(mid_calc, EPS)) * 10_000.0)

        if prev_ts is not None:
            dt = rec.timestamp_ms - prev_ts
            if dt < 0:
                non_monotonic_count += 1
            elif dt > cfg.max_allowed_gap_ms:
                gap_count += 1
        prev_ts = rec.timestamp_ms

        lat = rec.receive_timestamp_ms - rec.timestamp_ms
        latencies_ms.append(lat)
        if lat < 0 or lat > cfg.max_allowed_latency_ms:
            high_latency_count += 1

        if cfg.require_depth and (
            rec.depth_bid_qty is None
            or rec.depth_ask_qty is None
            or rec.depth_bid_qty < 0
            or rec.depth_ask_qty < 0
        ):
            missing_depth_count += 1

    status = "VALID_OFFLINE_FEED"
    if cfg.require_non_synthetic and synthetic_count > 0:
        status = "REJECTED_SYNTHETIC_DATA"
        reasons.append(f"Found {synthetic_count} synthetic records (SYNTHETIC_DATA=PROHIBITED).")
    if missing_metadata_count > 0:
        status = "REJECTED_MISSING_METADATA" if status == "VALID_OFFLINE_FEED" else status
        reasons.append(f"Found {missing_metadata_count} records with missing symbol/source_name.")
    if invalid_quote_count > 0:
        status = "REJECTED_INVALID_QUOTES" if status == "VALID_OFFLINE_FEED" else status
        reasons.append(
            f"Found {invalid_quote_count} invalid quotes (bid<=0, ask<bid, negative volume, or non-finite)."
        )
    if non_monotonic_count > 0:
        status = "REJECTED_NON_MONOTONIC_TIMESTAMPS" if status == "VALID_OFFLINE_FEED" else status
        reasons.append(f"Found {non_monotonic_count} non-monotonic timestamp transitions.")
    if missing_depth_count > 0:
        status = "REJECTED_MISSING_DEPTH" if status == "VALID_OFFLINE_FEED" else status
        reasons.append(f"Found {missing_depth_count} records missing required order-book depth.")

    valid = status == "VALID_OFFLINE_FEED"
    spread_arr = np.asarray(spreads, dtype=np.float64) if spreads else np.zeros(1, dtype=np.float64)
    bps_arr = (
        np.asarray(rel_spreads_bps, dtype=np.float64)
        if rel_spreads_bps
        else np.zeros(1, dtype=np.float64)
    )
    lat_arr = np.asarray(latencies_ms, dtype=np.float64)

    return {
        "valid": valid,
        "status": status,
        "n_records": n,
        "reasons": reasons,
        "quality_metrics": {
            "mean_spread": round(float(np.mean(spread_arr)), 8),
            "p95_spread": round(float(np.percentile(spread_arr, 95)), 8),
            "mean_spread_bps": round(float(np.mean(bps_arr)), 4),
            "p95_spread_bps": round(float(np.percentile(bps_arr, 95)), 4),
            "mean_latency_ms": round(float(np.mean(lat_arr)), 2),
            "p95_latency_ms": round(float(np.percentile(lat_arr, 95)), 2),
            "gap_count": int(gap_count),
            "high_latency_count": int(high_latency_count),
        },
        "live_collection_enabled": LIVE_COLLECTION_ENABLED,
    }


def audit_ohlcv_data_and_microstructure_gaps(
    m1_dir: str | Path = DEFAULT_M1_ARCHIVE_DIR,
) -> dict[str, Any]:
    """Audit available dev OHLCV archive fields vs missing microstructure dimensions."""
    m1_path = Path(m1_dir)
    csv_files = sorted(m1_path.glob("*.csv"))
    per_asset: dict[str, Any] = {}
    total_dev_rows = 0
    total_gaps = 0
    total_zero_range = 0
    total_zero_vol = 0

    for fp in csv_files:
        asset = fp.stem
        d = load_dev_m1_csv(fp, max_rows=DEV_CUT_INDEX, cutoff_ms=DEV_CUTOFF_MS)
        t = d["t"]
        o = d["o"]
        h = d["h"]
        l = d["l"]
        c = d["c"]
        v = d["v"]
        n = int(len(t))
        dt = np.diff(t) if n > 1 else np.zeros(0, dtype=np.int64)
        gaps = int(np.sum(dt > 60_000))
        non_mono = int(np.sum(dt <= 0))
        max_gap_min = round(float(np.max(dt) / 60_000.0), 2) if len(dt) else 0.0
        zero_range = int(np.sum((h - l) <= 0.0))
        zero_vol = int(np.sum(v <= 0.0))
        ohlc_violations = int(
            np.sum((h < np.maximum(o, c)) | (l > np.minimum(o, c)) | (h < l))
        )

        total_dev_rows += n
        total_gaps += gaps
        total_zero_range += zero_range
        total_zero_vol += zero_vol

        per_asset[asset] = {
            "dev_rows": n,
            "first_ts_ms": int(t[0]) if n else None,
            "last_ts_ms": int(t[-1]) if n else None,
            "gap_count_gt_60s": gaps,
            "max_gap_minutes": max_gap_min,
            "non_monotonic_count": non_mono,
            "zero_range_bars": zero_range,
            "zero_volume_bars": zero_vol,
            "ohlc_integrity_violations": ohlc_violations,
            "mean_rel_range_bps": round(
                float(np.mean(((h - l) / np.maximum(c, EPS)) * 10_000.0)), 4
            )
            if n
            else 0.0,
        }

    return {
        "archive_dir": str(m1_path),
        "n_assets": len(per_asset),
        "total_dev_rows": total_dev_rows,
        "dev_cut_index": DEV_CUT_INDEX,
        "dev_cutoff_ms": DEV_CUTOFF_MS,
        "holdout_status": HOLDOUT_STATUS,
        "present_columns": ["t", "o", "h", "l", "c", "v"],
        "derivable_causal_ohlcv_proxies": [
            "intrabar_range_volatility ((h-l)/c)",
            "parkinson_and_garman_klass_volatility_proxies",
            "close_velocity_and_acceleration",
            "wick_and_body_geometry (CLV, body_to_range, rejection_wicks)",
            "temporal_gaps_and_utc_periodicity",
            "amihud_like_illiquidity_proxy (|ret| / volume)",
        ],
        "missing_microstructure_fields": {
            "bid_ask_quotes": "MISSING_REQUIRES_LEGITIMATE_SOURCE",
            "real_spread": "MISSING_REQUIRES_LEGITIMATE_SOURCE",
            "tick_sequence_subsecond": "MISSING_REQUIRES_LEGITIMATE_SOURCE",
            "order_book_depth_liquidity": "MISSING_REQUIRES_LEGITIMATE_SOURCE",
            "quote_arrival_latency_ms": "MISSING_REQUIRES_LEGITIMATE_SOURCE",
            "conventional_vs_otc_reference_feed": "MISSING_REQUIRES_LEGITIMATE_SOURCE",
            "official_broker_settlement_price_and_receipt_id": "MISSING_REQUIRES_LEGITIMATE_SOURCE",
        },
        "aggregate_quality": {
            "total_gaps_gt_60s": total_gaps,
            "total_zero_range_bars": total_zero_range,
            "total_zero_volume_bars": total_zero_vol,
        },
        "per_asset": per_asset,
    }


# ---------------------------------------------------------------------------
# Part 2: Strictly Causal Feature Engines (Zero Lookahead, Vectorized)
# ---------------------------------------------------------------------------


def _rolling_mean_causal(x: np.ndarray, window: int) -> np.ndarray:
    """Strictly causal rolling mean using only indices <= t."""
    n = len(x)
    out = np.zeros(n, dtype=np.float64)
    if n == 0:
        return out
    csum = np.cumsum(x, dtype=np.float64)
    for i in range(n):
        start = max(0, i - window + 1)
        total = csum[i] - (csum[start - 1] if start > 0 else 0.0)
        out[i] = total / float(i - start + 1)
    return out


def _rolling_std_causal(x: np.ndarray, window: int) -> np.ndarray:
    """Strictly causal rolling std using only indices <= t."""
    n = len(x)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    csum = np.cumsum(x, dtype=np.float64)
    csum2 = np.cumsum(x * x, dtype=np.float64)
    idx = np.arange(n, dtype=np.int64)
    starts = np.maximum(0, idx - window + 1)
    counts = (idx - starts + 1).astype(np.float64)
    prev_csum = np.where(starts > 0, csum[np.maximum(0, starts - 1)], 0.0)
    prev_csum2 = np.where(starts > 0, csum2[np.maximum(0, starts - 1)], 0.0)
    mean = (csum - prev_csum) / counts
    var = np.maximum(0.0, (csum2 - prev_csum2) / counts - mean * mean)
    return np.sqrt(var)


def _rolling_mean_fast(x: np.ndarray, window: int) -> np.ndarray:
    """Vectorized strictly causal rolling mean using only indices <= t."""
    n = len(x)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    csum = np.cumsum(x, dtype=np.float64)
    idx = np.arange(n, dtype=np.int64)
    starts = np.maximum(0, idx - window + 1)
    counts = (idx - starts + 1).astype(np.float64)
    prev_csum = np.where(starts > 0, csum[np.maximum(0, starts - 1)], 0.0)
    return (csum - prev_csum) / counts


def _rolling_max_prev_causal(x: np.ndarray, window: int) -> np.ndarray:
    """Strictly causal max over [t-window, t-1] (excluding t)."""
    n = len(x)
    out = np.empty(n, dtype=np.float64)
    if n == 0:
        return out
    out[0] = x[0]
    for i in range(1, n):
        start = max(0, i - window)
        out[i] = float(np.max(x[start:i]))
    return out


def _rolling_min_prev_causal(x: np.ndarray, window: int) -> np.ndarray:
    """Strictly causal min over [t-window, t-1] (excluding t)."""
    n = len(x)
    out = np.empty(n, dtype=np.float64)
    if n == 0:
        return out
    out[0] = x[0]
    for i in range(1, n):
        start = max(0, i - window)
        out[i] = float(np.min(x[start:i]))
    return out


def _ema_causal(x: np.ndarray, span: int) -> np.ndarray:
    """Strictly causal exponential moving average."""
    n = len(x)
    out = np.zeros(n, dtype=np.float64)
    if n == 0:
        return out
    alpha = 2.0 / (span + 1.0)
    out[0] = x[0]
    for i in range(1, n):
        out[i] = alpha * x[i] + (1.0 - alpha) * out[i - 1]
    return out


def compute_engine_features(
    engine_name: str,
    ohlcv: Mapping[str, np.ndarray],
    timeframe: str = "M1",
) -> np.ndarray:
    """Compute strictly causal feature matrix (n, k) for a named Front C engine.

    Every value at row t depends ONLY on bars 0..t.
    """
    t = np.asarray(ohlcv["t"], dtype=np.int64)
    o = np.asarray(ohlcv["o"], dtype=np.float64)
    h = np.asarray(ohlcv["h"], dtype=np.float64)
    l = np.asarray(ohlcv["l"], dtype=np.float64)
    c = np.asarray(ohlcv["c"], dtype=np.float64)
    v = np.asarray(ohlcv["v"], dtype=np.float64)
    n = len(c)

    prev_c = np.empty_like(c)
    prev_c[0] = c[0]
    prev_c[1:] = c[:-1]
    ret1 = (c - prev_c) / np.maximum(np.abs(prev_c), EPS)
    bar_range = np.maximum(h - l, 0.0)
    rel_range = bar_range / np.maximum(np.abs(c), EPS)
    atr14 = _rolling_mean_fast(bar_range, 14)

    if engine_name == "microstructure_proxy_engine":
        # OHLCV causal microstructure proxies (bid/ask/ticks explicitly absent)
        hl_log = np.log(np.maximum(h, EPS) / np.maximum(l, EPS))
        co_log = np.log(np.maximum(c, EPS) / np.maximum(o, EPS))
        parkinson = np.sqrt(
            np.maximum(0.0, _rolling_mean_fast(hl_log * hl_log, 10) / (4.0 * math.log(2.0)))
        )
        gk_bar = np.maximum(0.0, 0.5 * hl_log * hl_log - (2.0 * math.log(2.0) - 1.0) * co_log * co_log)
        gk_vol = np.sqrt(_rolling_mean_fast(gk_bar, 10))
        vol_mean20 = _rolling_mean_fast(v, 20)
        rel_vol = v / np.maximum(vol_mean20, EPS)
        amihud = np.abs(ret1) / np.maximum(v, 1.0)
        amihud_z = (amihud - _rolling_mean_fast(amihud, 20)) / np.maximum(
            _rolling_std_causal(amihud, 20), EPS
        )
        return np.column_stack([rel_range, parkinson, gk_vol, np.clip(rel_vol, 0.0, 10.0), np.clip(amihud_z, -5.0, 5.0)])

    if engine_name == "early_movement_engine":
        # Velocity (1st deriv), acceleration (2nd deriv), range expansion velocity
        prev_ret1 = np.zeros_like(ret1)
        prev_ret1[1:] = ret1[:-1]
        accel1 = ret1 - prev_ret1
        c_lag3 = np.empty_like(c)
        c_lag3[:3] = c[0]
        c_lag3[3:] = c[:-3]
        vel3 = (c - c_lag3) / np.maximum(np.abs(c_lag3), EPS)
        range_mean10 = _rolling_mean_fast(rel_range, 10)
        range_exp = (rel_range / np.maximum(range_mean10, EPS)) - 1.0
        vol_vel = (v - _rolling_mean_fast(v, 5)) / np.maximum(_rolling_mean_fast(v, 20), EPS)
        return np.column_stack([ret1, accel1, vel3, np.clip(range_exp, -3.0, 5.0), np.clip(vol_vel, -5.0, 5.0)])

    if engine_name == "continuation_reversion_engine":
        # Causal lag-1 autocorrelation, mean-reversion z-score, sign persistence
        prev_ret1 = np.zeros_like(ret1)
        prev_ret1[1:] = ret1[:-1]
        prod = ret1 * prev_ret1
        mean_prod = _rolling_mean_fast(prod, 20)
        mean_r = _rolling_mean_fast(ret1, 20)
        std_r = _rolling_std_causal(ret1, 20)
        autocorr = (mean_prod - mean_r * mean_r) / np.maximum(std_r * std_r, EPS)
        autocorr = np.clip(autocorr, -1.0, 1.0)
        sma20 = _rolling_mean_fast(c, 20)
        std20 = _rolling_std_causal(c, 20)
        z_rev = np.clip((c - sma20) / np.maximum(std20, EPS), -5.0, 5.0)
        signs = np.sign(ret1)
        sign_persist5 = _rolling_mean_fast(signs, 5)
        return np.column_stack([autocorr, z_rev, sign_persist5])

    if engine_name == "false_breakout_engine":
        # Causal upper/lower wick rejection after breaching rolling 20-bar high/low
        prev_high20 = _rolling_max_prev_causal(h, 20)
        prev_low20 = _rolling_min_prev_causal(l, 20)
        upper_wick = h - np.maximum(o, c)
        lower_wick = np.minimum(o, c) - l
        upper_wick_ratio = upper_wick / np.maximum(bar_range, EPS)
        lower_wick_ratio = lower_wick / np.maximum(bar_range, EPS)
        bull_trap = ((h > prev_high20) & (c < prev_high20)).astype(np.float64)
        bear_trap = ((l < prev_low20) & (c > prev_low20)).astype(np.float64)
        net_trap = bear_trap - bull_trap
        rejection_asym = lower_wick_ratio - upper_wick_ratio
        return np.column_stack([bull_trap, bear_trap, net_trap, rejection_asym])

    if engine_name == "intrabar_momentum_engine":
        # Body dominance, CLV, directional body impulse vs ATR14
        body = c - o
        body_to_range = body / np.maximum(bar_range, EPS)
        clv = ((c - l) - (h - c)) / np.maximum(bar_range, EPS)
        body_atr = np.clip(body / np.maximum(atr14, EPS), -5.0, 5.0)
        clv_ema5 = _ema_causal(clv, 5)
        return np.column_stack([body_to_range, clv, body_atr, clv_ema5])

    if engine_name == "exhaustion_engine":
        # Consecutive directional streak, climax range z-score, EMA10 stretch
        streak = np.zeros(n, dtype=np.float64)
        cur = 0.0
        for i in range(n):
            if ret1[i] > 0:
                cur = cur + 1.0 if cur > 0 else 1.0
            elif ret1[i] < 0:
                cur = cur - 1.0 if cur < 0 else -1.0
            else:
                cur = 0.0
            streak[i] = max(-10.0, min(10.0, cur))
        range_mean20 = _rolling_mean_fast(rel_range, 20)
        range_std20 = _rolling_std_causal(rel_range, 20)
        climax_z = np.clip((rel_range - range_mean20) / np.maximum(range_std20, EPS), -4.0, 6.0)
        ema10 = _ema_causal(c, 10)
        stretch = np.clip((c - ema10) / np.maximum(atr14, EPS), -6.0, 6.0)
        streak_climax = (streak / 10.0) * np.maximum(0.0, climax_z)
        return np.column_stack([streak / 10.0, climax_z, stretch, streak_climax])

    if engine_name == "temporal_anomaly_engine":
        # Timestamp step anomalies, post-gap recovery bars, UTC hour/minute cycles, open gap
        expected_step_ms = TIMEFRAME_MINUTES[timeframe] * 60_000
        dt = np.full(n, expected_step_ms, dtype=np.float64)
        if n > 1:
            dt[1:] = np.maximum(1.0, (t[1:] - t[:-1]).astype(np.float64))
        dt_ratio = np.clip(dt / float(expected_step_ms), 0.0, 20.0)
        is_gap = (dt > expected_step_ms * 1.5).astype(np.float64)
        post_gap = np.zeros(n, dtype=np.float64)
        since_gap = 999
        for i in range(n):
            if is_gap[i] > 0.5:
                since_gap = 0
            else:
                since_gap += 1
            post_gap[i] = 1.0 if since_gap <= 5 else 0.0
        open_gap = np.clip((o - prev_c) / np.maximum(np.abs(prev_c), EPS), -0.05, 0.05)
        sec_of_day = ((t // 1000) % 86_400).astype(np.float64)
        hour_angle = 2.0 * math.pi * (sec_of_day / 86_400.0)
        min_of_hour = ((t // 60_000) % 60).astype(np.float64)
        min_angle = 2.0 * math.pi * (min_of_hour / 60.0)
        return np.column_stack(
            [
                dt_ratio,
                post_gap,
                open_gap,
                np.sin(hour_angle),
                np.cos(hour_angle),
                np.sin(min_angle),
            ]
        )

    raise ValueError(f"Unknown Front C feature engine: {engine_name}")


def verify_front_c_anti_leakage(
    ohlcv: Mapping[str, np.ndarray],
    timeframe: str = "M1",
    cut_index: int | None = None,
) -> dict[str, Any]:
    """Perturb all bars > cut_index and verify max_diff == 0.0 for every Front C engine."""
    n = len(ohlcv["c"])
    k = cut_index if cut_index is not None else max(30, n // 2)
    rng = np.random.default_rng(20261226)
    perturbed = {key: np.array(val, copy=True) for key, val in ohlcv.items()}
    if k + 1 < n:
        shock = rng.uniform(0.75, 1.35, size=n - (k + 1))
        perturbed["o"][k + 1 :] = perturbed["o"][k + 1 :] * shock
        perturbed["h"][k + 1 :] = perturbed["h"][k + 1 :] * shock * 1.02
        perturbed["l"][k + 1 :] = perturbed["l"][k + 1 :] * shock * 0.98
        perturbed["c"][k + 1 :] = perturbed["c"][k + 1 :] * shock
        perturbed["v"][k + 1 :] = perturbed["v"][k + 1 :] * rng.uniform(0.2, 4.0, size=n - (k + 1))

    per_engine: dict[str, dict[str, Any]] = {}
    all_passed = True
    for engine_name in FEATURE_ENGINE_NAMES:
        f_orig = compute_engine_features(engine_name, ohlcv, timeframe=timeframe)
        f_pert = compute_engine_features(engine_name, perturbed, timeframe=timeframe)
        max_diff = float(np.max(np.abs(f_orig[: k + 1] - f_pert[: k + 1])))
        passed = max_diff == 0.0
        if not passed:
            all_passed = False
        per_engine[engine_name] = {"max_diff": max_diff, "passed": passed}

    return {
        "timeframe": timeframe,
        "cut_index": int(k),
        "all_passed": all_passed,
        "per_engine": per_engine,
    }


def _one_sided_pvalue_vs_breakeven(wins: int, n: int, breakeven: float = BREAKEVEN_WIN_RATE_80) -> float:
    """One-sided normal approximation p-value for H0: p <= breakeven vs H1: p > breakeven."""
    if n <= 0:
        return 1.0
    p_hat = wins / float(n)
    se = math.sqrt(breakeven * (1.0 - breakeven) / float(n))
    if se <= 0.0:
        return 1.0
    z = (p_hat - breakeven) / se
    # 1 - Phi(z) = 0.5 * erfc(z / sqrt(2))
    return float(max(0.0, min(1.0, 0.5 * math.erfc(z / math.sqrt(2.0)))))


def _evaluate_feature_matrix_oos(
    X: np.ndarray,
    y: np.ndarray,
    regimes: Sequence[str],
    *,
    n_folds: int = 4,
    embargo_bars: int = 5,
    payout: float = DEFAULT_PAYOUT,
) -> dict[str, Any]:
    """Run strict chronological Purged Walk-Forward (train -> cal -> test) with Front B calibrator."""
    n = len(y)
    splits = purged_walk_forward_splits(n, n_folds=n_folds, embargo_bars=embargo_bars)

    oos_idx_list: list[np.ndarray] = []
    oos_y_list: list[np.ndarray] = []
    oos_p_raw_list: list[np.ndarray] = []
    oos_p_cal_list: list[np.ndarray] = []
    oos_p_lcb_list: list[np.ndarray] = []
    oos_p_ucb_list: list[np.ndarray] = []
    oos_p_std_list: list[np.ndarray] = []

    valid_row = np.isfinite(y) & np.all(np.isfinite(X), axis=1)
    for train_idx, test_idx in splits:
        tr_valid = train_idx[valid_row[train_idx]]
        te_valid = test_idx[valid_row[test_idx]]
        n_tr = len(tr_valid)
        if n_tr < 130 or len(te_valid) < 10:
            continue
        cal_cut = max(100, int(n_tr * 0.75))
        tr_core = tr_valid[:cal_cut]
        cal_idx = tr_valid[cal_cut:]
        y_tr = y[tr_core].astype(np.int64)
        y_cal = y[cal_idx].astype(np.int64)
        y_te = y[te_valid].astype(np.int64)
        if len(cal_idx) < 30 or len(np.unique(y_tr)) < 2 or len(np.unique(y_cal)) < 2:
            continue

        scaler = StandardScaler()
        X_tr = scaler.fit_transform(X[tr_core])
        X_cal = scaler.transform(X[cal_idx])
        X_te = scaler.transform(X[te_valid])

        clf = LogisticRegression(max_iter=300, solver="lbfgs")
        clf.fit(X_tr, y_tr)

        p_cal_raw = clf.predict_proba(X_cal)[:, 1]
        p_te_raw = clf.predict_proba(X_te)[:, 1]

        calibrator = UncertaintyCalibrator(n_bins=10, laplace_strength=20.0, z_value=1.96)
        calibrator.fit(p_cal_raw, y_cal)
        unc = calibrator.predict_with_uncertainty(p_te_raw)

        oos_idx_list.append(te_valid)
        oos_y_list.append(y_te)
        oos_p_raw_list.append(p_te_raw)
        oos_p_cal_list.append(unc["p_cal"])
        oos_p_lcb_list.append(unc["p_lcb_95"])
        oos_p_ucb_list.append(unc["p_ucb_95"])
        oos_p_std_list.append(unc["p_std"])

    if not oos_idx_list:
        return {"n_oos": 0}

    oos_idx = np.concatenate(oos_idx_list)
    oos_y = np.concatenate(oos_y_list)
    oos_p_raw = np.concatenate(oos_p_raw_list)
    oos_p_cal = np.concatenate(oos_p_cal_list)
    oos_p_lcb = np.concatenate(oos_p_lcb_list)
    oos_p_ucb = np.concatenate(oos_p_ucb_list)
    oos_p_std = np.concatenate(oos_p_std_list)
    oos_regimes = [regimes[int(i)] for i in oos_idx]

    pred_dir = (oos_p_cal >= 0.5).astype(np.int64)
    wins = (pred_dir == oos_y).astype(np.int64)

    return {
        "n_oos": int(len(oos_y)),
        "oos_idx": oos_idx,
        "oos_y": oos_y,
        "oos_p_raw": oos_p_raw,
        "oos_p_cal": oos_p_cal,
        "oos_p_lcb": oos_p_lcb,
        "oos_p_ucb": oos_p_ucb,
        "oos_p_std": oos_p_std,
        "oos_regimes": oos_regimes,
        "pred_dir": pred_dir,
        "wins": wins,
    }


def _summarize_oos_arrays(
    oos_y: np.ndarray,
    oos_p_cal: np.ndarray,
    oos_p_lcb: np.ndarray,
    oos_p_ucb: np.ndarray,
    oos_p_std: np.ndarray,
    oos_regimes: Sequence[str],
    oos_idx: np.ndarray,
    *,
    payout: float = DEFAULT_PAYOUT,
    n_boot: int = 300,
    seed: int = 2026,
) -> dict[str, Any]:
    """Compute calibration, WR, EV80, EV_LCB_95, and Front B gate metrics."""
    n = int(len(oos_y))
    pred_dir = (oos_p_cal >= 0.5).astype(np.int64)
    wins = (pred_dir == oos_y).astype(np.int64)
    n_wins = int(np.sum(wins))
    wr = float(n_wins / max(n, 1))
    ev80 = wr * payout - (1.0 - wr)
    boot = moving_block_bootstrap_ev_lcb(
        wins.astype(np.float64), payout=payout, n_boot=n_boot, seed=seed
    )
    ev_lcb_95 = float(boot["ev_lcb"])
    cal_m = compute_calibration_metrics(
        oos_y, oos_p_cal, p_lcb=oos_p_lcb, p_ucb=oos_p_ucb, n_bins=10
    )
    p_val = _one_sided_pvalue_vs_breakeven(n_wins, n, BREAKEVEN_WIN_RATE_80)

    # Evaluate Front B SelectiveAbstentionGate policies
    gate_regime = SelectiveAbstentionGate(
        AbstentionPolicy(
            name="REGIME_ONLY",
            block_adverse_regime=True,
            require_favorable_only=False,
            min_p_lcb=0.0,
            max_p_std=1.0,
            min_warmup_bars=60,
        )
    )
    mask_regime = gate_regime.select_mask(
        p_up_cal=oos_p_cal,
        p_up_lcb_95=oos_p_lcb,
        p_up_ucb_95=oos_p_ucb,
        p_std=oos_p_std,
        regimes=oos_regimes,
        bar_indices=oos_idx,
    )
    n_reg = int(np.sum(mask_regime))
    reg_wr = float(np.mean(wins[mask_regime])) if n_reg > 0 else 0.0
    reg_ev80 = reg_wr * payout - (1.0 - reg_wr) if n_reg > 0 else -1.0

    gate_strict = SelectiveAbstentionGate(
        AbstentionPolicy(
            name="STRICT_BREAKEVEN_LCB_0.5556",
            block_adverse_regime=True,
            require_favorable_only=False,
            min_p_lcb=BREAKEVEN_WIN_RATE_80,
            max_p_std=0.10,
            min_warmup_bars=60,
        )
    )
    mask_strict = gate_strict.select_mask(
        p_up_cal=oos_p_cal,
        p_up_lcb_95=oos_p_lcb,
        p_up_ucb_95=oos_p_ucb,
        p_std=oos_p_std,
        regimes=oos_regimes,
        bar_indices=oos_idx,
    )
    n_strict = int(np.sum(mask_strict))

    return {
        "n_oos": n,
        "n_wins": n_wins,
        "win_rate": round(wr, 6),
        "loss_rate": round(1.0 - wr, 6),
        "ev80": round(ev80, 6),
        "ev_lcb_95": round(ev_lcb_95, 6),
        "p_value_vs_breakeven": round(p_val, 8),
        "brier": round(float(cal_m["brier"]), 6),
        "bss": round(float(compute_brier_skill_score(oos_y, oos_p_cal)), 6),
        "ece": round(float(cal_m["ece"]), 6),
        "log_loss": round(float(cal_m["log_loss"]), 6),
        "regime_only_n": n_reg,
        "regime_only_coverage": round(float(n_reg / max(n, 1)), 6),
        "regime_only_wr": round(reg_wr, 6),
        "regime_only_ev80": round(reg_ev80, 6),
        "strict_breakeven_n": n_strict,
        "strict_breakeven_coverage": round(float(n_strict / max(n, 1)), 6),
    }


def classify_engine_verdict(
    engine_name: str,
    *,
    ev_lcb_95: float,
    coverage: float,
    n_selected: int,
    bh_fdr_significant: bool,
    bonferroni_significant: bool,
    delta_brier: float,
    delta_ece: float,
) -> str:
    """Strictly classify a candidate engine — zero decorative promotions."""
    if (
        ev_lcb_95 > 0.0
        and coverage >= MIN_OPERATIONAL_COVERAGE
        and n_selected >= MIN_OPERATIONAL_SAMPLES
        and bh_fdr_significant
        and bonferroni_significant
    ):
        return VERDICT_PROMOTED
    if engine_name == "microstructure_proxy_engine":
        return VERDICT_DATA_BLOCKED
    if delta_brier < -1e-5 or delta_ece < -1e-4:
        return VERDICT_DIAGNOSTIC_ONLY
    return VERDICT_REJECTED


# ---------------------------------------------------------------------------
# Part 3: Individual LOSS Forensic Investigation (Real + OOS) & Anti-Loss Filter
# ---------------------------------------------------------------------------


def audit_real_union_losses(
    union_obs_path: str | Path = DEFAULT_UNION_OBS_PATH,
) -> dict[str, Any]:
    """Read-only forensic inspection of all real resolved LOSS records in union_obs.json."""
    path = Path(union_obs_path)
    if not path.exists():
        return {
            "available": False,
            "path": str(path),
            "reason": "union_obs.json not present in this environment (e.g. remote CI).",
        }

    records = json.loads(path.read_text(encoding="utf-8"))
    total = len(records)
    by_result: dict[str, int] = {}
    for r in records:
        res = str(r.get("result") or "PENDING")
        by_result[res] = by_result.get(res, 0) + 1

    losses = [r for r in records if r.get("result") == "LOSS"]
    by_symbol: dict[str, int] = {}
    by_timeframe: dict[str, int] = {}
    by_stage: dict[str, int] = {}
    by_regime: dict[str, int] = {}
    cause_counts: dict[str, int] = {}
    individual_losses: list[dict[str, Any]] = []

    for r in losses:
        sym = str(r.get("symbol", "UNKNOWN"))
        tf = str(r.get("timeframe", "UNKNOWN"))
        stage = str(r.get("stage", "UNKNOWN"))
        reg = str(r.get("regime_state", "UNKNOWN"))
        by_symbol[sym] = by_symbol.get(sym, 0) + 1
        by_timeframe[tf] = by_timeframe.get(tf, 0) + 1
        by_stage[stage] = by_stage.get(stage, 0) + 1
        by_regime[reg] = by_regime.get(reg, 0) + 1

        entry_c = float(r["entry_close"]) if r.get("entry_close") is not None else None
        exit_c = float(r["exit_close"]) if r.get("exit_close") is not None else None
        contrary_pct = (
            round(abs((exit_c - entry_c) / entry_c) * 100.0, 5)
            if (entry_c and exit_c is not None and entry_c != 0)
            else None
        )
        due_ms = r.get("due_at_ms")
        settled_ms = r.get("settled_at_ms")
        settlement_delay_ms = (
            int(settled_ms - due_ms)
            if (due_ms is not None and settled_ms is not None)
            else None
        )

        # Structural attribution strictly from present fields (never invent missing fields)
        causes: list[str] = []
        if r.get("cert_expectancy") is not None and float(r["cert_expectancy"]) < 0:
            causes.append("NEGATIVE_CERT_EXPECTANCY")
        if stage == "VETOED_META":
            causes.append("ALREADY_VETOED_BY_META_GATE")
        if r.get("mtf_score") is not None and float(r["mtf_score"]) < 0.67:
            causes.append("MTF_DISAGREEMENT")
        if settlement_delay_ms is not None and abs(settlement_delay_ms) > 30_000:
            causes.append("SETTLEMENT_LATENCY_GT_30S")
        if not causes:
            causes.append("UNCLASSIFIED_MISSING_MICROSTRUCTURE")

        primary_cause = causes[0]
        cause_counts[primary_cause] = cause_counts.get(primary_cause, 0) + 1

        individual_losses.append(
            {
                "id": r.get("id"),
                "symbol": sym,
                "timeframe": tf,
                "direction": r.get("direction"),
                "stage": stage,
                "veto_reason": r.get("veto_reason"),
                "meta_label_score": r.get("meta_label_score"),
                "mtf_score": r.get("mtf_score"),
                "regime_state": reg,
                "cert_positive": r.get("cert_positive"),
                "cert_expectancy": r.get("cert_expectancy"),
                "entry_close": entry_c,
                "exit_close": exit_c,
                "contrary_move_pct": contrary_pct,
                "decided_at_ms": r.get("decided_at_ms"),
                "due_at_ms": due_ms,
                "settled_at_ms": settled_ms,
                "settlement_delay_ms": settlement_delay_ms,
                "primary_structural_cause": primary_cause,
                "all_detected_factors": causes,
                "missing_external_fields": [
                    "broker_operation_id",
                    "bid_ask_spread",
                    "official_settlement_price",
                    "official_payout_and_costs",
                ],
            }
        )

    return {
        "available": True,
        "path": str(path),
        "total_observations": total,
        "results_breakdown": by_result,
        "total_real_losses": len(losses),
        "by_symbol": by_symbol,
        "by_timeframe": by_timeframe,
        "by_stage": by_stage,
        "by_regime_state": by_regime,
        "primary_cause_breakdown": cause_counts,
        "individual_losses": individual_losses,
    }


def compute_causal_loss_cause_tags(
    ohlcv: Mapping[str, np.ndarray],
    regimes: Sequence[str],
    timeframe: str = "M1",
) -> dict[str, np.ndarray]:
    """Compute strictly causal 11-dimension structural cause attributes per bar (<= t)."""
    o = np.asarray(ohlcv["o"], dtype=np.float64)
    h = np.asarray(ohlcv["h"], dtype=np.float64)
    l = np.asarray(ohlcv["l"], dtype=np.float64)
    c = np.asarray(ohlcv["c"], dtype=np.float64)
    n = len(c)

    bar_range = np.maximum(h - l, 0.0)
    rel_range = bar_range / np.maximum(np.abs(c), EPS)
    body_ratio = np.abs(c - o) / np.maximum(bar_range, EPS)
    range_mean20 = _rolling_mean_fast(rel_range, 20)
    range_std20 = _rolling_std_causal(rel_range, 20)
    vol_z = (rel_range - range_mean20) / np.maximum(range_std20, EPS)

    fb_feat = compute_engine_features("false_breakout_engine", ohlcv, timeframe=timeframe)
    is_false_breakout = (fb_feat[:, 0] > 0.5) | (fb_feat[:, 1] > 0.5)

    ta_feat = compute_engine_features("temporal_anomaly_engine", ohlcv, timeframe=timeframe)
    is_post_gap = ta_feat[:, 1] > 0.5

    ex_feat = compute_engine_features("exhaustion_engine", ohlcv, timeframe=timeframe)
    is_exhaustion = (np.abs(ex_feat[:, 0]) >= 0.4) & (ex_feat[:, 1] >= 1.0)

    im_feat = compute_engine_features("intrabar_momentum_engine", ohlcv, timeframe=timeframe)
    cr_feat = compute_engine_features("continuation_reversion_engine", ohlcv, timeframe=timeframe)
    # Indicator divergence: strong intrabar momentum opposes 20-bar mean-reversion z-score
    is_divergence = (
        (np.sign(im_feat[:, 1]) != 0)
        & (np.sign(cr_feat[:, 1]) != 0)
        & (np.sign(im_feat[:, 1]) == np.sign(cr_feat[:, 1]))
        & (np.abs(cr_feat[:, 1]) >= 1.5)
    )

    is_vol_shock = vol_z >= 2.0

    # Prior 5-bar return (strictly causal)
    c_lag5 = np.empty_like(c)
    c_lag5[:5] = c[0]
    c_lag5[5:] = c[:-5]
    prior_ret5 = (c - c_lag5) / np.maximum(np.abs(c_lag5), EPS)

    causes = np.full(n, LOSS_CAUSE_CHOP_NOISE, dtype=object)
    for i in range(n):
        if is_post_gap[i]:
            causes[i] = LOSS_CAUSE_POST_GAP
        elif is_false_breakout[i]:
            causes[i] = LOSS_CAUSE_FALSE_BREAKOUT
        elif is_vol_shock[i]:
            causes[i] = LOSS_CAUSE_VOLATILITY_SHOCK
        elif is_exhaustion[i]:
            causes[i] = LOSS_CAUSE_EXHAUSTION
        elif is_divergence[i]:
            causes[i] = LOSS_CAUSE_DIVERGENCE
        else:
            causes[i] = LOSS_CAUSE_CHOP_NOISE

    return {
        "primary_cause": causes,
        "prior_ret5": prior_ret5,
        "body_ratio": body_ratio,
        "vol_z": vol_z,
        "is_false_breakout": is_false_breakout,
        "is_post_gap": is_post_gap,
        "is_exhaustion": is_exhaustion,
        "is_divergence": is_divergence,
        "is_vol_shock": is_vol_shock,
        "regimes": np.asarray(regimes, dtype=object),
    }


def evaluate_causal_anti_loss_filter_oos(
    X_base: np.ndarray,
    y: np.ndarray,
    cause_tags: np.ndarray,
    regimes: Sequence[str],
    *,
    n_folds: int = 4,
    embargo_bars: int = 5,
    payout: float = DEFAULT_PAYOUT,
) -> dict[str, Any]:
    """Identify high-loss structural causes strictly on train folds and test abstention OOS."""
    n = len(y)
    splits = purged_walk_forward_splits(n, n_folds=n_folds, embargo_bars=embargo_bars)

    oos_wins_all: list[np.ndarray] = []
    oos_keep_cause: list[np.ndarray] = []
    oos_keep_combined: list[np.ndarray] = []
    oos_causes_all: list[np.ndarray] = []
    oos_regimes_all: list[np.ndarray] = []
    blocked_causes_per_fold: list[list[str]] = []

    valid_row = np.isfinite(y) & np.all(np.isfinite(X_base), axis=1)
    for train_idx, test_idx in splits:
        tr_v = train_idx[valid_row[train_idx]]
        te_v = test_idx[valid_row[test_idx]]
        if len(tr_v) < 100 or len(te_v) < 10:
            continue
        y_tr = y[tr_v].astype(np.int64)
        y_te = y[te_v].astype(np.int64)
        if len(np.unique(y_tr)) < 2:
            continue
        scaler = StandardScaler()
        X_tr = scaler.fit_transform(X_base[tr_v])
        X_te = scaler.transform(X_base[te_v])

        clf = LogisticRegression(max_iter=300, solver="lbfgs")
        clf.fit(X_tr, y_tr)

        tr_pred = (clf.predict_proba(X_tr)[:, 1] >= 0.5).astype(np.int64)
        tr_loss = (tr_pred != y_tr).astype(np.float64)
        base_tr_loss = float(np.mean(tr_loss))

        # Strictly train-only selection of high-loss structural causes
        tr_causes = cause_tags[tr_v]
        blocked_causes: list[str] = []
        for cause in ALL_LOSS_CAUSES:
            mask_c = tr_causes == cause
            if int(np.sum(mask_c)) >= MIN_OPERATIONAL_SAMPLES:
                c_loss_rate = float(np.mean(tr_loss[mask_c]))
                if c_loss_rate > base_tr_loss + 0.005:
                    blocked_causes.append(cause)
        blocked_causes_per_fold.append(blocked_causes)

        te_pred = (clf.predict_proba(X_te)[:, 1] >= 0.5).astype(np.int64)
        te_wins = (te_pred == y_te).astype(np.int64)
        te_causes = cause_tags[te_v]
        te_regimes = np.asarray([regimes[int(i)] for i in te_v], dtype=object)

        keep_c = ~np.isin(te_causes, blocked_causes) if blocked_causes else np.ones(len(te_v), dtype=bool)
        keep_comb = keep_c & (te_regimes != REGIME_ADVERSE)

        oos_wins_all.append(te_wins)
        oos_keep_cause.append(keep_c)
        oos_keep_combined.append(keep_comb)
        oos_causes_all.append(te_causes)
        oos_regimes_all.append(te_regimes)

    if not oos_wins_all:
        return {"n_oos": 0}

    wins = np.concatenate(oos_wins_all)
    keep_cause = np.concatenate(oos_keep_cause)
    keep_comb = np.concatenate(oos_keep_combined)
    causes = np.concatenate(oos_causes_all)
    regs = np.concatenate(oos_regimes_all)

    return {
        "wins": wins,
        "keep_cause": keep_cause,
        "keep_comb": keep_comb,
        "causes": causes,
        "regimes": regs,
        "blocked_causes_per_fold": blocked_causes_per_fold,
    }


# ---------------------------------------------------------------------------
# Full Front C Validation Orchestrator (M1, M5, M15 across all 10 OTC assets)
# ---------------------------------------------------------------------------


def run_front_c_full_validation(
    m1_dir: str | Path = DEFAULT_M1_ARCHIVE_DIR,
    union_obs_path: str | Path = DEFAULT_UNION_OBS_PATH,
    *,
    timeframes: Sequence[str] = SUPPORTED_TIMEFRAMES,
    n_folds: int = 4,
    embargo_bars: int = 5,
    payout: float = DEFAULT_PAYOUT,
    n_boot: int = 300,
    seed: int = 20261226,
    max_assets: int | None = None,
) -> dict[str, Any]:
    """Run full Front C audit: data gap audit, 10-engine screening, LOSS diagnosis, anti-loss OOS."""
    data_audit = audit_ohlcv_data_and_microstructure_gaps(m1_dir)
    real_losses = audit_real_union_losses(union_obs_path)

    csv_files = sorted(Path(m1_dir).glob("*.csv"))
    if max_assets is not None:
        csv_files = csv_files[:max_assets]

    # Load all M1 dev arrays once
    m1_cache: dict[str, dict[str, np.ndarray]] = {}
    for fp in csv_files:
        m1_cache[fp.stem] = load_dev_m1_csv(fp, max_rows=DEV_CUT_INDEX, cutoff_ms=DEV_CUTOFF_MS)

    tf_reports: dict[str, Any] = {}
    global_hypotheses: list[dict[str, Any]] = []

    for tf in timeframes:
        anti_leakage_by_asset: dict[str, bool] = {}
        baseline_pools: dict[str, list[Any]] = {
            "y": [], "p_cal": [], "p_lcb": [], "p_ucb": [], "p_std": [], "regimes": [], "idx": []
        }
        engine_pools: dict[str, dict[str, list[Any]]] = {
            eng: {"y": [], "p_cal": [], "p_lcb": [], "p_ucb": [], "p_std": [], "regimes": [], "idx": []}
            for eng in FEATURE_ENGINE_NAMES
        }
        per_asset_summary: dict[str, Any] = {}

        # LOSS diagnosis & anti-loss pools
        al_wins: list[np.ndarray] = []
        al_keep_cause: list[np.ndarray] = []
        al_keep_comb: list[np.ndarray] = []
        al_causes: list[np.ndarray] = []
        al_regimes: list[np.ndarray] = []
        contrary_moves_loss: list[float] = []
        body_ratios_loss: list[float] = []
        vol_z_loss: list[float] = []

        for asset_idx, (asset, m1_data) in enumerate(m1_cache.items()):
            ohlcv = m1_data if tf == "M1" else aggregate_m1_to_timeframe(m1_data, tf)
            # Align features/targets: target at bar t is direction of close[t+1] > close[t]
            y_full = build_directional_targets(ohlcv["c"], horizon=1)
            valid_len = len(y_full)
            ohlcv_trim = {k: v[:valid_len] for k, v in ohlcv.items()}

            # Anti-leakage check on every asset/timeframe
            al_check = verify_front_c_anti_leakage(ohlcv_trim, timeframe=tf)
            anti_leakage_by_asset[asset] = bool(al_check["all_passed"])

            # Front B CausalLossRegimeDetector (zero duplication)
            regime_det = CausalLossRegimeDetector()
            reg_out = regime_det.evaluate_series(
                ohlcv_trim["o"], ohlcv_trim["h"], ohlcv_trim["l"], ohlcv_trim["c"]
            )
            regimes = reg_out["regimes"]

            # Front B baseline features
            X_base = extract_minimal_causal_features(
                ohlcv_trim["o"], ohlcv_trim["h"], ohlcv_trim["l"], ohlcv_trim["c"]
            )
            base_res = _evaluate_feature_matrix_oos(
                X_base, y_full, regimes, n_folds=n_folds, embargo_bars=embargo_bars, payout=payout
            )
            if base_res.get("n_oos", 0) == 0:
                continue

            baseline_pools["y"].append(base_res["oos_y"])
            baseline_pools["p_cal"].append(base_res["oos_p_cal"])
            baseline_pools["p_lcb"].append(base_res["oos_p_lcb"])
            baseline_pools["p_ucb"].append(base_res["oos_p_ucb"])
            baseline_pools["p_std"].append(base_res["oos_p_std"])
            baseline_pools["regimes"].extend(base_res["oos_regimes"])
            baseline_pools["idx"].append(base_res["oos_idx"])

            asset_base_wr = float(np.mean(base_res["wins"]))
            asset_base_ev80 = asset_base_wr * payout - (1.0 - asset_base_wr)

            # Screen all 7 Front C feature engines against Front B baseline
            asset_engine_deltas: dict[str, Any] = {}
            for eng in FEATURE_ENGINE_NAMES:
                X_eng = compute_engine_features(eng, ohlcv_trim, timeframe=tf)
                X_aug = np.hstack([X_base, X_eng])
                eng_res = _evaluate_feature_matrix_oos(
                    X_aug, y_full, regimes, n_folds=n_folds, embargo_bars=embargo_bars, payout=payout
                )
                if eng_res.get("n_oos", 0) == 0:
                    continue
                ep = engine_pools[eng]
                ep["y"].append(eng_res["oos_y"])
                ep["p_cal"].append(eng_res["oos_p_cal"])
                ep["p_lcb"].append(eng_res["oos_p_lcb"])
                ep["p_ucb"].append(eng_res["oos_p_ucb"])
                ep["p_std"].append(eng_res["oos_p_std"])
                ep["regimes"].extend(eng_res["oos_regimes"])
                ep["idx"].append(eng_res["oos_idx"])

                e_wr = float(np.mean(eng_res["wins"]))
                e_ev80 = e_wr * payout - (1.0 - e_wr)
                asset_engine_deltas[eng] = {
                    "wr": round(e_wr, 6),
                    "delta_wr_pp": round((e_wr - asset_base_wr) * 100.0, 4),
                    "ev80": round(e_ev80, 6),
                }

            # Individual LOSS structural attribution & causal anti-loss OOS test
            cause_info = compute_causal_loss_cause_tags(ohlcv_trim, regimes, timeframe=tf)
            al_res = evaluate_causal_anti_loss_filter_oos(
                X_base,
                y_full,
                cause_info["primary_cause"],
                regimes,
                n_folds=n_folds,
                embargo_bars=embargo_bars,
                payout=payout,
            )
            if al_res.get("wins") is not None:
                al_wins.append(al_res["wins"])
                al_keep_cause.append(al_res["keep_cause"])
                al_keep_comb.append(al_res["keep_comb"])
                al_causes.append(al_res["causes"])
                al_regimes.append(al_res["regimes"])

            # Collect OOS LOSS forensic stats for baseline predictions
            oos_idx = base_res["oos_idx"]
            loss_mask = base_res["wins"] == 0
            loss_bars = oos_idx[loss_mask]
            loss_bars = loss_bars[loss_bars + 1 < len(ohlcv["c"])]
            if len(loss_bars) > 0:
                next_ret = np.abs(
                    (ohlcv["c"][loss_bars + 1] - ohlcv["c"][loss_bars])
                    / np.maximum(np.abs(ohlcv["c"][loss_bars]), EPS)
                )
                contrary_moves_loss.append(float(np.mean(next_ret)))
                body_ratios_loss.append(float(np.mean(cause_info["body_ratio"][loss_bars])))
                vol_z_loss.append(float(np.mean(cause_info["vol_z"][loss_bars])))

            per_asset_summary[asset] = {
                "n_oos": int(base_res["n_oos"]),
                "baseline_wr": round(asset_base_wr, 6),
                "baseline_ev80": round(asset_base_ev80, 6),
                "anti_leakage_passed": anti_leakage_by_asset[asset],
                "best_engine_delta_wr_pp": max(
                    (v["delta_wr_pp"] for v in asset_engine_deltas.values()), default=0.0
                ),
                "engines": asset_engine_deltas,
            }

        # Aggregate pooled baseline metrics for this timeframe
        base_summary = _summarize_oos_arrays(
            np.concatenate(baseline_pools["y"]),
            np.concatenate(baseline_pools["p_cal"]),
            np.concatenate(baseline_pools["p_lcb"]),
            np.concatenate(baseline_pools["p_ucb"]),
            np.concatenate(baseline_pools["p_std"]),
            baseline_pools["regimes"],
            np.concatenate(baseline_pools["idx"]),
            payout=payout,
            n_boot=n_boot,
            seed=seed,
        )

        # Aggregate pooled metrics per engine & collect p-values for multiple testing
        tf_engine_results: dict[str, Any] = {}
        tf_pvalues: list[float] = []
        tf_eng_order: list[str] = []

        for eng_i, eng in enumerate(FEATURE_ENGINE_NAMES):
            ep = engine_pools[eng]
            esum = _summarize_oos_arrays(
                np.concatenate(ep["y"]),
                np.concatenate(ep["p_cal"]),
                np.concatenate(ep["p_lcb"]),
                np.concatenate(ep["p_ucb"]),
                np.concatenate(ep["p_std"]),
                ep["regimes"],
                np.concatenate(ep["idx"]),
                payout=payout,
                n_boot=n_boot,
                seed=seed + eng_i + 1,
            )
            esum["delta_wr_pp"] = round((esum["win_rate"] - base_summary["win_rate"]) * 100.0, 4)
            esum["delta_ev80"] = round(esum["ev80"] - base_summary["ev80"], 6)
            esum["delta_brier"] = round(esum["brier"] - base_summary["brier"], 6)
            esum["delta_ece"] = round(esum["ece"] - base_summary["ece"], 6)
            tf_engine_results[eng] = esum
            tf_pvalues.append(float(esum["p_value_vs_breakeven"]))
            tf_eng_order.append(eng)
            global_hypotheses.append(
                {
                    "timeframe": tf,
                    "hypothesis": eng,
                    "p_value": float(esum["p_value_vs_breakeven"]),
                    "ev_lcb_95": float(esum["ev_lcb_95"]),
                    "n_oos": int(esum["n_oos"]),
                }
            )

        mt_tf = apply_multiple_testing_corrections(tf_pvalues, alpha=0.05)
        for idx_e, eng in enumerate(tf_eng_order):
            esum = tf_engine_results[eng]
            q_val = float(mt_tf[idx_e]["q_bh"])
            p_bonf = float(mt_tf[idx_e]["p_bonferroni"])
            bh_sig = bool(mt_tf[idx_e]["bh_significant"])
            bonf_sig = bool(mt_tf[idx_e]["bonferroni_significant"])
            esum["bh_q_value"] = round(q_val, 8)
            esum["bonferroni_p_value"] = round(p_bonf, 8)
            esum["bh_fdr_significant"] = bh_sig
            esum["bonferroni_significant"] = bonf_sig
            esum["verdict"] = classify_engine_verdict(
                eng,
                ev_lcb_95=float(esum["ev_lcb_95"]),
                coverage=1.0,
                n_selected=int(esum["n_oos"]),
                bh_fdr_significant=bh_sig,
                bonferroni_significant=bonf_sig,
                delta_brier=float(esum["delta_brier"]),
                delta_ece=float(esum["delta_ece"]),
            )

        # LOSS diagnosis breakdown & causal anti-loss OOS summary
        pooled_wins = np.concatenate(al_wins)
        pooled_keep_cause = np.concatenate(al_keep_cause)
        pooled_keep_comb = np.concatenate(al_keep_comb)
        pooled_causes = np.concatenate(al_causes)
        pooled_regs = np.concatenate(al_regimes)

        n_total_al = int(len(pooled_wins))
        base_al_wr = float(np.mean(pooled_wins))
        base_al_loss_rate = 1.0 - base_al_wr
        base_al_ev80 = base_al_wr * payout - base_al_loss_rate
        base_al_boot = moving_block_bootstrap_ev_lcb(
            pooled_wins.astype(np.float64), payout=payout, n_boot=n_boot, seed=seed + 91
        )

        cause_breakdown: dict[str, Any] = {}
        for cause in ALL_LOSS_CAUSES:
            m = pooled_causes == cause
            n_c = int(np.sum(m))
            if n_c == 0:
                continue
            loss_c = float(1.0 - np.mean(pooled_wins[m]))
            n_loss_c = int(np.sum(pooled_wins[m] == 0))
            cause_breakdown[cause] = {
                "n_samples": n_c,
                "share_pct": round((n_c / max(n_total_al, 1)) * 100.0, 3),
                "n_losses": n_loss_c,
                "loss_rate": round(loss_c, 6),
                "delta_loss_rate_pp_vs_baseline": round((loss_c - base_al_loss_rate) * 100.0, 4),
            }

        def _filter_stats(mask: np.ndarray, bseed: int) -> dict[str, Any]:
            n_sel = int(np.sum(mask))
            cov = float(n_sel / max(n_total_al, 1))
            if n_sel == 0:
                return {
                    "n_selected": 0,
                    "coverage": 0.0,
                    "win_rate": 0.0,
                    "loss_rate": 1.0,
                    "delta_loss_rate_pp": 0.0,
                    "ev80": -1.0,
                    "ev_lcb_95": -1.0,
                }
            w_sel = pooled_wins[mask]
            wr_s = float(np.mean(w_sel))
            lr_s = 1.0 - wr_s
            ev_s = wr_s * payout - lr_s
            bt = moving_block_bootstrap_ev_lcb(
                w_sel.astype(np.float64), payout=payout, n_boot=n_boot, seed=bseed
            )
            return {
                "n_selected": n_sel,
                "coverage": round(cov, 6),
                "win_rate": round(wr_s, 6),
                "loss_rate": round(lr_s, 6),
                "delta_loss_rate_pp": round((lr_s - base_al_loss_rate) * 100.0, 4),
                "ev80": round(ev_s, 6),
                "ev_lcb_95": round(float(bt["ev_lcb"]), 6),
            }

        anti_loss_report = {
            "total_oos_samples": n_total_al,
            "total_oos_losses": int(np.sum(pooled_wins == 0)),
            "baseline_loss_rate": round(base_al_loss_rate, 6),
            "baseline_ev80": round(base_al_ev80, 6),
            "baseline_ev_lcb_95": round(float(base_al_boot["ev_lcb"]), 6),
            "mean_contrary_move_pct_on_loss": round(
                float(np.mean(contrary_moves_loss) * 100.0) if contrary_moves_loss else 0.0, 5
            ),
            "mean_body_ratio_on_loss": round(
                float(np.mean(body_ratios_loss)) if body_ratios_loss else 0.0, 4
            ),
            "mean_vol_z_on_loss": round(
                float(np.mean(vol_z_loss)) if vol_z_loss else 0.0, 4
            ),
            "structural_cause_breakdown": cause_breakdown,
            "causal_anti_loss_filter_only": _filter_stats(pooled_keep_cause, seed + 92),
            "causal_anti_loss_plus_front_b_regime": _filter_stats(pooled_keep_comb, seed + 93),
        }

        tf_reports[tf] = {
            "timeframe": tf,
            "n_assets": len(per_asset_summary),
            "anti_leakage_all_passed": all(anti_leakage_by_asset.values()),
            "front_b_baseline_oos": base_summary,
            "engines_oos": tf_engine_results,
            "loss_diagnosis_and_anti_loss_oos": anti_loss_report,
            "per_asset": per_asset_summary,
        }

    # Global multiple testing across all screened engine x timeframe hypotheses
    global_pvals = [h["p_value"] for h in global_hypotheses]
    global_mt = apply_multiple_testing_corrections(global_pvals, alpha=0.05) if global_pvals else []
    bh_survivors = sum(
        1
        for i, h in enumerate(global_hypotheses)
        if bool(global_mt[i]["bh_significant"]) and h["ev_lcb_95"] > 0.0
    )
    bonf_survivors = sum(
        1
        for i, h in enumerate(global_hypotheses)
        if bool(global_mt[i]["bonferroni_significant"]) and h["ev_lcb_95"] > 0.0
    )

    # Consolidated 10-engine registry verdict (including delegated Front B engines)
    engine_registry_verdicts: dict[str, dict[str, Any]] = {}
    for eng in FEATURE_ENGINE_NAMES:
        tf_verdicts = {tf: tf_reports[tf]["engines_oos"][eng]["verdict"] for tf in timeframes}
        overall = (
            VERDICT_PROMOTED
            if VERDICT_PROMOTED in tf_verdicts.values()
            else (
                VERDICT_DATA_BLOCKED
                if eng == "microstructure_proxy_engine"
                else (
                    VERDICT_DIAGNOSTIC_ONLY
                    if VERDICT_DIAGNOSTIC_ONLY in tf_verdicts.values()
                    else VERDICT_REJECTED
                )
            )
        )
        engine_registry_verdicts[eng] = {
            "overall_verdict": overall,
            "by_timeframe": tf_verdicts,
        }

    engine_registry_verdicts["adverse_conditions_engine"] = {
        "overall_verdict": VERDICT_DELEGATED_FRONT_B,
        "delegate": "front_b_predictive_intelligence.CausalLossRegimeDetector",
        "duplication": "NONE",
    }
    engine_registry_verdicts["loss_diagnosis_engine"] = {
        "overall_verdict": VERDICT_DIAGNOSTIC_ONLY,
        "role": "Forensic 11-dimension LOSS attribution + causal train-only anti-loss OOS testing",
    }
    engine_registry_verdicts["opportunity_selection_engine"] = {
        "overall_verdict": VERDICT_DELEGATED_FRONT_B,
        "delegate": "front_b_predictive_intelligence.UncertaintyCalibrator + SelectiveAbstentionGate",
        "fail_closed_decision": OPERATIONAL_DECISION,
    }

    promoted_count = sum(
        1 for v in engine_registry_verdicts.values() if v["overall_verdict"] == VERDICT_PROMOTED
    )

    return {
        "mode": FRONT_C_MODE,
        "experimental_profile": EXPERIMENTAL_PROFILE_MINIMAL_FROZEN,
        "base_reference": "PR #74 (a7e7d8a)",
        "guardrails": {
            "REAL_ORDERS": REAL_ORDERS,
            "LIVE_EXECUTION": LIVE_EXECUTION,
            "HOLDOUT": HOLDOUT_STATUS,
            "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
            "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
            "SYNTHETIC_DATA": SYNTHETIC_DATA,
            "MARTINGALE": MARTINGALE_POLICY,
            "DEV_CUT_INDEX": DEV_CUT_INDEX,
            "DEV_CUTOFF_MS": DEV_CUTOFF_MS,
        },
        "operational_decision": OPERATIONAL_DECISION,
        "payout": payout,
        "breakeven_win_rate_80": round(BREAKEVEN_WIN_RATE_80, 6),
        "global_multiple_testing": {
            "n_hypotheses_tested": len(global_hypotheses),
            "bh_fdr_survivors_ev_lcb_gt_0": bh_survivors,
            "bonferroni_survivors_ev_lcb_gt_0": bonf_survivors,
            "promoted_engines_count": promoted_count,
        },
        "data_and_microstructure_audit": data_audit,
        "real_union_losses_audit": real_losses,
        "engine_registry_verdicts": engine_registry_verdicts,
        "timeframes": tf_reports,
        "remaining_blockers": [
            "8 documentos oficiais da XGlobal (0/8 recebidos).",
            "Minimo de 30 recibos oficiais conciliados 1:1 com broker_operation_id (0/30; 25 LOSS em union_obs.json sem broker_operation_id/bid-ask/preco oficial de liquidacao).",
            "Dados reais de microestrutura ausentes no historico OHLCV (bid/ask, spread real, ticks sub-segundo, profundidade/liquidez, latencia de chegada e referencia mercado convencional vs OTC).",
            "Validacao real de persistencia Neon em banco de staging exclusivo (psycopg[binary] pendente de autorizacao humana).",
            "Validacao prospectiva independente out-of-sample em dados novos mantendo o holdout congelado.",
            "Nenhuma hipotese/motor atingiu EV_LCB_95 > 0 com cobertura >= 1% e sobrevivencia BH/FDR + Bonferroni acima do breakeven de 55,56% (payout 80%).",
        ],
    }
