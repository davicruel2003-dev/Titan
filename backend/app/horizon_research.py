"""Pesquisa Multi-Horizonte Estritamente Causal (Ciclo 29 — TITAN VISION AI).

Avalia horizontes separados sem misturar resultados e com isolamento rigoroso de lacunas temporais:
- M1: 1, 2, 3 e 5 barras
- M5: 1, 2, 3 e 6 barras
- M15: 1, 2, 3 e 4 barras

Princípios:
- Zero lookahead: volatilidade de entrada (entry_vol) usa exclusivamente retornos fechados <= t.
- Alinhamento temporal exato: expiry_time_ms[t] == open_time_ms[t + H] == open_time_ms[t] + H * bar_ms.
- Barreiras simétricas com marcação explícita de colisão dupla na mesma barra (AMBIGUOUS = 2).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

HORIZON_GRID: dict[str, tuple[int, ...]] = {
    "1m": (1, 2, 3, 5),
    "5m": (1, 2, 3, 6),
    "15m": (1, 2, 3, 4),
}

TIMEFRAME_BAR_MS: dict[str, int] = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
}

BARRIER_INVALID = -1
BARRIER_LOWER = 0
BARRIER_UPPER = 1
BARRIER_AMBIGUOUS = 2
BARRIER_TIMEOUT = 3


def normalize_timeframe(tf: str) -> str:
    s = str(tf or "").strip().lower()
    mapping = {"m1": "1m", "1m": "1m", "m5": "5m", "5m": "5m", "m15": "15m", "15m": "15m"}
    if s not in mapping:
        raise ValueError(f"Unsupported timeframe: {tf!r}")
    return mapping[s]


def compute_causal_entry_volatility(close: np.ndarray, window: int = 20) -> np.ndarray:
    """Volatilidade realizada estritamente causal dos retornos logarítmicos até t (inclusive)."""
    c = np.asarray(close, dtype=np.float64)
    n = len(c)
    vol = np.full(n, np.nan, dtype=np.float64)
    if n < window + 2:
        return vol
    valid_c = np.isfinite(c) & (c > 0.0)
    log_ret = np.full(n, np.nan, dtype=np.float64)
    both = valid_c[1:] & valid_c[:-1]
    log_ret[1:] = np.where(both, np.log(np.where(both, c[1:], 1.0) / np.where(both, c[:-1], 1.0)), np.nan)

    # Prefix sums for O(n) exact causal rolling std
    finite = np.isfinite(log_ret).astype(np.int64)
    vals = np.where(np.isfinite(log_ret), log_ret, 0.0)
    cs_cnt = np.concatenate(([0], np.cumsum(finite)))
    cs_sum = np.concatenate(([0.0], np.cumsum(vals)))
    cs_sq = np.concatenate(([0.0], np.cumsum(vals * vals)))

    idx = np.arange(window, n)
    cnt = cs_cnt[idx + 1] - cs_cnt[idx + 1 - window]
    s1 = cs_sum[idx + 1] - cs_sum[idx + 1 - window]
    s2 = cs_sq[idx + 1] - cs_sq[idx + 1 - window]
    ok = cnt == window
    mean = np.where(ok, s1 / window, 0.0)
    var = np.where(ok, np.maximum(0.0, (s2 / window) - mean * mean), np.nan)
    vol[idx] = np.sqrt(var)
    return vol


def build_multi_horizon_labels(
    open_time_ms: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    *,
    timeframe: str,
    horizon: int,
    barrier_sigma_mult: float = 1.0,
    vol_window: int = 20,
) -> dict[str, Any]:
    """Constrói labels rigorosos para um único par (timeframe, horizon), sem misturar horizontes."""
    tf = normalize_timeframe(timeframe)
    h_int = int(horizon)
    if h_int < 1:
        raise ValueError("horizon must be >= 1")
    bar_ms = TIMEFRAME_BAR_MS[tf]

    t = np.asarray(open_time_ms, dtype=np.int64)
    o = np.asarray(open_, dtype=np.float64)
    hi = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    c = np.asarray(close, dtype=np.float64)
    n = len(t)
    if not (len(o) == len(hi) == len(lo) == len(c) == n):
        raise ValueError("OHLCV arrays must have identical length")

    entry_vol = compute_causal_entry_volatility(c, window=vol_window)

    valid_mask = np.zeros(n, dtype=bool)
    close_direction = np.full(n, -1, dtype=np.int8)
    cum_return = np.full(n, np.nan, dtype=np.float64)
    mfe_up = np.full(n, np.nan, dtype=np.float64)
    mae_up = np.full(n, np.nan, dtype=np.float64)
    mfe_down = np.full(n, np.nan, dtype=np.float64)
    mae_down = np.full(n, np.nan, dtype=np.float64)
    reversed_before_expiry = np.full(n, -1, dtype=np.int8)
    trend_continued = np.full(n, -1, dtype=np.int8)
    barrier_outcome = np.full(n, BARRIER_INVALID, dtype=np.int8)
    entry_time_ms = t + bar_ms  # decisão ocorre no fechamento da barra t
    expiry_time_ms = t + (h_int + 1) * bar_ms  # fechamento da barra t + H

    if n <= vol_window + h_int:
        return {
            "timeframe": tf,
            "horizon": h_int,
            "bar_ms": bar_ms,
            "entry_time_ms": entry_time_ms,
            "expiry_time_ms": expiry_time_ms,
            "valid_mask": valid_mask,
            "close_direction": close_direction,
            "cum_return": cum_return,
            "mfe_up": mfe_up,
            "mae_up": mae_up,
            "mfe_down": mfe_down,
            "mae_down": mae_down,
            "reversed_before_expiry": reversed_before_expiry,
            "trend_continued": trend_continued,
            "barrier_outcome": barrier_outcome,
            "entry_vol": entry_vol,
        }

    # Check exact timestamp contiguity across t..t+H
    dt = np.diff(t)
    step_ok = (dt == bar_ms).astype(np.int64)
    cs_step = np.concatenate(([0], np.cumsum(step_ok)))
    ohlc_ok = (
        np.isfinite(o) & np.isfinite(hi) & np.isfinite(lo) & np.isfinite(c)
        & (o > 0.0) & (hi > 0.0) & (lo > 0.0) & (c > 0.0)
        & (hi >= np.maximum(o, c)) & (lo <= np.minimum(o, c))
    )
    cs_ohlc = np.concatenate(([0], np.cumsum(ohlc_ok.astype(np.int64))))

    max_i = n - h_int
    idx = np.arange(vol_window, max_i)
    contig_future = (cs_step[idx + h_int] - cs_step[idx]) == h_int
    ohlc_span_ok = (cs_ohlc[idx + h_int + 1] - cs_ohlc[idx]) == (h_int + 1)
    vol_ok = np.isfinite(entry_vol[idx]) & (entry_vol[idx] > 1e-12)
    prev_ok = (idx >= 1) & ohlc_ok[idx - 1]
    ok_idx = idx[contig_future & ohlc_span_ok & vol_ok & prev_ok]

    valid_mask[ok_idx] = True
    c0 = c[ok_idx]
    ch = c[ok_idx + h_int]
    ret_h = (ch - c0) / c0
    cum_return[ok_idx] = ret_h

    up = ch > c0
    dn = ch < c0
    close_direction[ok_idx] = np.where(up, 1, np.where(dn, 0, -1)).astype(np.int8)

    # Prior bar direction (strictly causal at t)
    prev_up = c[ok_idx] > c[ok_idx - 1]
    prev_dn = c[ok_idx] < c[ok_idx - 1]
    both_dir = (up | dn) & (prev_up | prev_dn)
    trend_continued[ok_idx] = np.where(
        both_dir,
        np.where((up & prev_up) | (dn & prev_dn), 1, 0),
        -1,
    ).astype(np.int8)

    # Excursion & barrier calculations over t+1 .. t+H
    # Vectorized over offsets k = 1..H
    max_hi = np.full(len(ok_idx), -np.inf, dtype=np.float64)
    min_lo = np.full(len(ok_idx), np.inf, dtype=np.float64)
    sqrt_h = math.sqrt(float(h_int))
    half_band = barrier_sigma_mult * entry_vol[ok_idx] * sqrt_h
    upper_px = c0 * (1.0 + half_band)
    lower_px = c0 * (1.0 - half_band)

    b_out = np.full(len(ok_idx), BARRIER_TIMEOUT, dtype=np.int8)
    unresolved = np.ones(len(ok_idx), dtype=bool)

    for k in range(1, h_int + 1):
        hk = hi[ok_idx + k]
        lk = lo[ok_idx + k]
        max_hi = np.maximum(max_hi, hk)
        min_lo = np.minimum(min_lo, lk)

        hit_u = unresolved & (hk >= upper_px)
        hit_l = unresolved & (lk <= lower_px)
        both_hit = hit_u & hit_l
        only_u = hit_u & (~hit_l)
        only_l = hit_l & (~hit_u)

        b_out[both_hit] = BARRIER_AMBIGUOUS
        b_out[only_u] = BARRIER_UPPER
        b_out[only_l] = BARRIER_LOWER
        unresolved = unresolved & (~(hit_u | hit_l))

    barrier_outcome[ok_idx] = b_out
    mfe_u = (max_hi - c0) / c0
    mae_u = (min_lo - c0) / c0
    mfe_up[ok_idx] = mfe_u
    mae_up[ok_idx] = mae_u
    mfe_down[ok_idx] = -mae_u
    mae_down[ok_idx] = -mfe_u

    # Reversal before expiry: touched >= 0.5*sigma favorable excursion in prior direction then closed opposite
    rev_thresh = 0.5 * entry_vol[ok_idx]
    rev_from_up = prev_up & (mfe_u >= rev_thresh) & dn
    rev_from_dn = prev_dn & ((-mae_u) >= rev_thresh) & up
    reversed_before_expiry[ok_idx] = np.where(
        both_dir,
        np.where(rev_from_up | rev_from_dn, 1, 0),
        -1,
    ).astype(np.int8)

    return {
        "timeframe": tf,
        "horizon": h_int,
        "bar_ms": bar_ms,
        "entry_time_ms": entry_time_ms,
        "expiry_time_ms": expiry_time_ms,
        "valid_mask": valid_mask,
        "close_direction": close_direction,
        "cum_return": cum_return,
        "mfe_up": mfe_up,
        "mae_up": mae_up,
        "mfe_down": mfe_down,
        "mae_down": mae_down,
        "reversed_before_expiry": reversed_before_expiry,
        "trend_continued": trend_continued,
        "barrier_outcome": barrier_outcome,
        "entry_vol": entry_vol,
    }


def summarize_horizon_dataset(labels: dict[str, Any]) -> dict[str, Any]:
    """Sumariza estatísticas descritivas de um único par (timeframe, horizon)."""
    vm = np.asarray(labels["valid_mask"], dtype=bool)
    n_valid = int(np.sum(vm))
    if n_valid == 0:
        return {
            "timeframe": labels["timeframe"],
            "horizon": int(labels["horizon"]),
            "n_total": int(len(vm)),
            "n_valid": 0,
        }

    cd = np.asarray(labels["close_direction"])[vm]
    non_tie = cd >= 0
    n_nontie = int(np.sum(non_tie))
    n_ties = int(n_valid - n_nontie)
    up_rate = float(np.mean(cd[non_tie] == 1)) if n_nontie > 0 else 0.5

    cr = np.asarray(labels["cum_return"])[vm]
    mfe_u = np.asarray(labels["mfe_up"])[vm]
    mae_u = np.asarray(labels["mae_up"])[vm]
    rev = np.asarray(labels["reversed_before_expiry"])[vm]
    tc = np.asarray(labels["trend_continued"])[vm]
    bo = np.asarray(labels["barrier_outcome"])[vm]
    ev = np.asarray(labels["entry_vol"])[vm]

    rev_valid = rev >= 0
    tc_valid = tc >= 0

    # Volatility tertiles (strictly descriptive on entry_vol)
    q33, q66 = np.quantile(ev, [1.0 / 3.0, 2.0 / 3.0])
    vol_buckets: dict[str, dict[str, Any]] = {}
    for bname, bmask in (
        ("low_vol", ev <= q33),
        ("mid_vol", (ev > q33) & (ev <= q66)),
        ("high_vol", ev > q66),
    ):
        bm = bmask & non_tie
        vol_buckets[bname] = {
            "n": int(np.sum(bm)),
            "up_rate_pct": round(float(np.mean(cd[bm] == 1) * 100.0), 3) if np.any(bm) else None,
            "mean_abs_ret_bps": round(float(np.mean(np.abs(cr[bm])) * 10_000.0), 3) if np.any(bm) else None,
        }

    return {
        "timeframe": labels["timeframe"],
        "horizon": int(labels["horizon"]),
        "n_total": int(len(vm)),
        "n_valid": n_valid,
        "n_non_tie": n_nontie,
        "n_ties": n_ties,
        "up_rate_pct": round(up_rate * 100.0, 4),
        "mean_cum_return_bps": round(float(np.mean(cr) * 10_000.0), 4),
        "mean_mfe_up_bps": round(float(np.mean(mfe_u) * 10_000.0), 4),
        "mean_mae_up_bps": round(float(np.mean(mae_u) * 10_000.0), 4),
        "reversal_before_expiry_pct": round(float(np.mean(rev[rev_valid] == 1) * 100.0), 4) if np.any(rev_valid) else None,
        "trend_continuation_pct": round(float(np.mean(tc[tc_valid] == 1) * 100.0), 4) if np.any(tc_valid) else None,
        "barrier_upper_pct": round(float(np.mean(bo == BARRIER_UPPER) * 100.0), 4),
        "barrier_lower_pct": round(float(np.mean(bo == BARRIER_LOWER) * 100.0), 4),
        "barrier_ambiguous_pct": round(float(np.mean(bo == BARRIER_AMBIGUOUS) * 100.0), 4),
        "barrier_timeout_pct": round(float(np.mean(bo == BARRIER_TIMEOUT) * 100.0), 4),
        "volatility_effect": vol_buckets,
    }
