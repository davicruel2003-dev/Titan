"""Novas Features Causais de Mercado (Ciclo 30 — TITAN VISION AI).

Todas as features são 100% causais: o vetor no índice t depende EXCLUSIVAMENTE de barras <= t.
Qualquer mutação nas barras > t não altera um único bit da linha t.
"""

from __future__ import annotations

from typing import Any

import numpy as np

CAUSAL_EDGE_FEATURE_SPECS: tuple[dict[str, Any], ...] = (
    {"name": "ret_2", "formula": "log(close[t] / close[t-2])", "lookback": 2, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "ret_3", "formula": "log(close[t] / close[t-3])", "lookback": 3, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "ret_8", "formula": "log(close[t] / close[t-8])", "lookback": 8, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "ret_20", "formula": "log(close[t] / close[t-20])", "lookback": 20, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "slope_10", "formula": "OLS_slope(log(close[t-9..t]))", "lookback": 10, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "slope_accel_5_15", "formula": "OLS_slope_5[t] - OLS_slope_15[t]", "lookback": 15, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "rvol_10", "formula": "std(ret_1[t-9..t])", "lookback": 10, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "rvol_30", "formula": "std(ret_1[t-29..t])", "lookback": 30, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "vol_comp_exp_ratio", "formula": "rvol_10[t] / (rvol_30[t] + 1e-8)", "lookback": 30, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "1.0_and_masked"},
    {"name": "rel_range_10", "formula": "(high[t]-low[t]) / (mean(high-low)[t-9..t] + 1e-8)", "lookback": 10, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "1.0_and_masked"},
    {"name": "close_pos_in_bar", "formula": "(close[t]-low[t]) / (high[t]-low[t] + 1e-8)", "lookback": 1, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.5_and_masked"},
    {"name": "dist_support_20", "formula": "(close[t] - min(low[t-19..t])) / (close[t] * rvol_30[t] + 1e-8)", "lookback": 20, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "dist_resistance_20", "formula": "(max(high[t-19..t]) - close[t]) / (close[t] * rvol_30[t] + 1e-8)", "lookback": 20, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "dist_prev_high_10", "formula": "(close[t] - max(high[t-10..t-1])) / (close[t] + 1e-8)", "lookback": 10, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "dist_prev_low_10", "formula": "(close[t] - min(low[t-10..t-1])) / (close[t] + 1e-8)", "lookback": 10, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "breakout_up_10", "formula": "1.0 if close[t] > max(high[t-10..t-1]) else 0.0", "lookback": 10, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "breakout_down_10", "formula": "1.0 if close[t] < min(low[t-10..t-1]) else 0.0", "lookback": 10, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "dir_persistence_5", "formula": "mean(sign(ret_1[t-4..t]))", "lookback": 5, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "velocity_delta_3", "formula": "ret_3[t] - ret_3[t-3]", "lookback": 6, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "return_asymmetry_12", "formula": "skewness(ret_1[t-11..t])", "lookback": 12, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
    {"name": "vol_transition_zscore", "formula": "zscore(vol_comp_exp_ratio[t], window=20)", "lookback": 50, "availability_rule": "bar_close_ms = open_time_ms[t] + bar_ms", "missing_rule": "0.0_and_masked"},
)

CAUSAL_EDGE_FEATURE_NAMES: tuple[str, ...] = tuple(spec["name"] for spec in CAUSAL_EDGE_FEATURE_SPECS)


def _rolling_ols_slope(arr: np.ndarray, window: int) -> np.ndarray:
    """Inclinação OLS causal sobre janela fixa usando convolução causal (O(n))."""
    n = len(arr)
    out = np.zeros(n, dtype=np.float64)
    if n < window:
        return out
    x = np.arange(window, dtype=np.float64)
    xm = x - np.mean(x)
    denom = float(np.dot(xm, xm))
    weights = (xm / denom)[::-1]  # reversed for causal np.convolve
    conv = np.convolve(arr, weights, mode="valid")
    out[window - 1 :] = conv
    return out


def _rolling_mean(arr: np.ndarray, window: int) -> np.ndarray:
    n = len(arr)
    out = np.zeros(n, dtype=np.float64)
    if n < window:
        return out
    cs = np.concatenate(([0.0], np.cumsum(arr)))
    out[window - 1 :] = (cs[window:] - cs[:-window]) / float(window)
    return out


def _rolling_std(arr: np.ndarray, window: int) -> np.ndarray:
    n = len(arr)
    out = np.zeros(n, dtype=np.float64)
    if n < window:
        return out
    cs1 = np.concatenate(([0.0], np.cumsum(arr)))
    cs2 = np.concatenate(([0.0], np.cumsum(arr * arr)))
    m = (cs1[window:] - cs1[:-window]) / float(window)
    v = np.maximum(0.0, (cs2[window:] - cs2[:-window]) / float(window) - m * m)
    out[window - 1 :] = np.sqrt(v)
    return out


def _rolling_max(arr: np.ndarray, window: int) -> np.ndarray:
    n = len(arr)
    out = np.copy(arr)
    if n < window:
        return out
    from numpy.lib.stride_tricks import sliding_window_view
    sw = sliding_window_view(arr, window)
    out[window - 1 :] = np.max(sw, axis=1)
    return out


def _rolling_min(arr: np.ndarray, window: int) -> np.ndarray:
    n = len(arr)
    out = np.copy(arr)
    if n < window:
        return out
    from numpy.lib.stride_tricks import sliding_window_view
    sw = sliding_window_view(arr, window)
    out[window - 1 :] = np.min(sw, axis=1)
    return out


def _rolling_skew(arr: np.ndarray, window: int) -> np.ndarray:
    n = len(arr)
    out = np.zeros(n, dtype=np.float64)
    if n < window:
        return out
    from numpy.lib.stride_tricks import sliding_window_view
    sw = sliding_window_view(arr, window)
    m = np.mean(sw, axis=1, keepdims=True)
    d = sw - m
    s2 = np.mean(d * d, axis=1)
    s3 = np.mean(d * d * d, axis=1)
    denom = np.power(np.maximum(s2, 1e-18), 1.5)
    sk = np.where(s2 > 1e-16, s3 / denom, 0.0)
    out[window - 1 :] = np.clip(sk, -5.0, 5.0)
    return out


def compute_causal_edge_features(
    open_time_ms: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    *,
    bar_ms: int = 60_000,
) -> dict[str, Any]:
    """Calcula a matriz de 21 features causais de mercado + timestamps de disponibilidade + máscara válida."""
    t = np.asarray(open_time_ms, dtype=np.int64)
    o = np.asarray(open_, dtype=np.float64)
    hi = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    c = np.asarray(close, dtype=np.float64)
    n = len(t)
    k = len(CAUSAL_EDGE_FEATURE_NAMES)
    availability_ms = t + int(bar_ms)

    if n == 0:
        return {
            "X": np.zeros((0, k), dtype=np.float64),
            "names": CAUSAL_EDGE_FEATURE_NAMES,
            "availability_ms": availability_ms,
            "valid_mask": np.zeros(0, dtype=bool),
        }

    # Sanitize invalid inputs causally without leaking future values
    ohlc_valid = (
        np.isfinite(o) & np.isfinite(hi) & np.isfinite(lo) & np.isfinite(c)
        & (o > 0.0) & (hi > 0.0) & (lo > 0.0) & (c > 0.0)
        & (hi >= lo)
    )
    c_safe = np.where(ohlc_valid, c, 1.0)
    hi_safe = np.where(ohlc_valid, hi, 1.0)
    lo_safe = np.where(ohlc_valid, lo, 1.0)
    log_c = np.log(c_safe)

    ret_1 = np.zeros(n, dtype=np.float64)
    if n > 1:
        both = ohlc_valid[1:] & ohlc_valid[:-1]
        ret_1[1:] = np.where(both, log_c[1:] - log_c[:-1], 0.0)

    def _lag_ret(lag: int) -> np.ndarray:
        out = np.zeros(n, dtype=np.float64)
        if n > lag:
            both = ohlc_valid[lag:] & ohlc_valid[:-lag]
            out[lag:] = np.where(both, log_c[lag:] - log_c[:-lag], 0.0)
        return out

    ret_2 = _lag_ret(2)
    ret_3 = _lag_ret(3)
    ret_8 = _lag_ret(8)
    ret_20 = _lag_ret(20)

    slope_5 = _rolling_ols_slope(log_c, 5)
    slope_10 = _rolling_ols_slope(log_c, 10)
    slope_15 = _rolling_ols_slope(log_c, 15)
    slope_accel_5_15 = slope_5 - slope_15

    rvol_10 = _rolling_std(ret_1, 10)
    rvol_30 = _rolling_std(ret_1, 30)
    vol_comp_exp_ratio = np.clip(rvol_10 / (rvol_30 + 1e-8), 0.0, 5.0)

    bar_range = np.maximum(0.0, hi_safe - lo_safe)
    mean_range_10 = _rolling_mean(bar_range, 10)
    rel_range_10 = np.clip(bar_range / (mean_range_10 + 1e-8), 0.0, 10.0)
    close_pos_in_bar = np.where(bar_range > 1e-12, np.clip((c_safe - lo_safe) / np.maximum(bar_range, 1e-12), 0.0, 1.0), 0.5)

    roll_low_20 = _rolling_min(lo_safe, 20)
    roll_high_20 = _rolling_max(hi_safe, 20)
    scale_px = c_safe * np.maximum(rvol_30, 1e-5)
    dist_support_20 = np.clip((c_safe - roll_low_20) / scale_px, -20.0, 20.0)
    dist_resistance_20 = np.clip((roll_high_20 - c_safe) / scale_px, -20.0, 20.0)

    # Prior 10-bar high/low excluding current bar t -> strictly t-10..t-1
    prev_high_10 = np.copy(hi_safe)
    prev_low_10 = np.copy(lo_safe)
    if n > 1:
        rmax10 = _rolling_max(hi_safe, 10)
        rmin10 = _rolling_min(lo_safe, 10)
        prev_high_10[1:] = rmax10[:-1]
        prev_low_10[1:] = rmin10[:-1]

    dist_prev_high_10 = np.clip((c_safe - prev_high_10) / (c_safe + 1e-8), -0.2, 0.2)
    dist_prev_low_10 = np.clip((c_safe - prev_low_10) / (c_safe + 1e-8), -0.2, 0.2)
    breakout_up_10 = (c_safe > prev_high_10).astype(np.float64)
    breakout_down_10 = (c_safe < prev_low_10).astype(np.float64)
    breakout_up_10[:10] = 0.0
    breakout_down_10[:10] = 0.0

    dir_persistence_5 = _rolling_mean(np.sign(ret_1), 5)

    velocity_delta_3 = np.zeros(n, dtype=np.float64)
    if n > 3:
        velocity_delta_3[3:] = ret_3[3:] - ret_3[:-3]

    return_asymmetry_12 = _rolling_skew(ret_1, 12)

    vce_mean = _rolling_mean(vol_comp_exp_ratio, 20)
    vce_std = _rolling_std(vol_comp_exp_ratio, 20)
    vol_transition_zscore = np.clip((vol_comp_exp_ratio - vce_mean) / (vce_std + 1e-6), -5.0, 5.0)

    X = np.column_stack([
        ret_2,
        ret_3,
        ret_8,
        ret_20,
        slope_10,
        slope_accel_5_15,
        rvol_10,
        rvol_30,
        vol_comp_exp_ratio,
        rel_range_10,
        close_pos_in_bar,
        dist_support_20,
        dist_resistance_20,
        dist_prev_high_10,
        dist_prev_low_10,
        breakout_up_10,
        breakout_down_10,
        dir_persistence_5,
        velocity_delta_3,
        return_asymmetry_12,
        vol_transition_zscore,
    ])
    X = np.where(np.isfinite(X), X, 0.0)

    valid_mask = np.zeros(n, dtype=bool)
    if n > 50:
        valid_mask[50:] = ohlc_valid[50:]
        # Require no invalid OHLC in recent 30 bars
        cs_bad = np.concatenate(([0], np.cumsum((~ohlc_valid).astype(np.int64))))
        recent_bad = (cs_bad[51:] - cs_bad[21 : n - 29]) > 0
        # Wait: ensure exact index alignment for 30-bar window ending at i
        idx = np.arange(50, n)
        recent_bad = (cs_bad[idx + 1] - cs_bad[idx - 29]) > 0
        valid_mask[idx[recent_bad]] = False

    return {
        "X": X,
        "names": CAUSAL_EDGE_FEATURE_NAMES,
        "availability_ms": availability_ms,
        "valid_mask": valid_mask,
    }


def audit_feature_redundancy(
    X: np.ndarray,
    names: tuple[str, ...] | list[str],
    *,
    corr_threshold: float = 0.70,
) -> dict[str, Any]:
    """Audita correlação pairwise, redundância e variância de features sem usar targets."""
    mat = np.asarray(X, dtype=np.float64)
    n, d = mat.shape
    stds = np.std(mat, axis=0) if n > 1 else np.zeros(d)
    non_finite = int(np.sum(~np.isfinite(mat)))
    redundant_pairs: list[dict[str, Any]] = []

    if n > 5 and d > 1:
        valid_cols = stds > 1e-12
        corr = np.zeros((d, d), dtype=np.float64)
        if np.any(valid_cols):
            sub = mat[:, valid_cols]
            sub_corr = np.corrcoef(sub, rowvar=False)
            idxs = np.where(valid_cols)[0]
            for a_i, ia in enumerate(idxs):
                for b_i, ib in enumerate(idxs):
                    corr[ia, ib] = float(sub_corr[a_i, b_i])
        for i in range(d):
            for j in range(i + 1, d):
                r = float(corr[i, j])
                if abs(r) >= corr_threshold:
                    redundant_pairs.append({
                        "feature_a": str(names[i]),
                        "feature_b": str(names[j]),
                        "pearson_r": round(r, 4),
                    })
        redundant_pairs.sort(key=lambda item: abs(item["pearson_r"]), reverse=True)

    return {
        "n_rows": n,
        "n_features": d,
        "non_finite_values": non_finite,
        "zero_variance_features": [str(names[i]) for i in range(d) if stds[i] <= 1e-12],
        "corr_threshold": float(corr_threshold),
        "redundant_pair_count": len(redundant_pairs),
        "redundant_pairs": redundant_pairs,
    }
