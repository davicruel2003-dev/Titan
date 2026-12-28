"""
Causal Chart Exhaustion & Walk-Forward Calibrated Logit Shadow Tool (1m & 15m)
with Explainable Anti-Loss Level 1 Brake (Level 2 Inversion strictly OFF).

Strictly SHADOW-ONLY module built from closed OHLCV candles with:
- Zero future leakage (future_perturbation max_diff == 0.0).
- Zero synthetic data in production.
- Zero external ML dependencies (pure Python + math).
- Explainable Anti-Loss Level 1 (brake/abstain only):
  - 1m: VETO_SHORT_AMPLITUDE_LT_6BP (atr_bps < 6.0)
        VETO_TAKER_ALIGNED_BREAKOUT (aligned strong breakout against reversion)
        VETO_HIGH_OPEN_GAP_GT_2BP (max |O[k]-C[k-1]|/C[k-1] over closed bars k in [t-4..t] > 2.0 bps)
  - 15m: VETO_TRENDING_ER_VR_REGIME (er14 >= 0.45 and vr4 >= 1.05)
         VETO_LOSS_CLUSTER_COOLDOWN (causal consec_losses >= 2)
  - Parallel selective tag: htf_trend_aligned (EMA50/100 alignment)
  - Level 2 inversion strictly OFF (reproved across 100% of 23 OOS error clusters).
- Live SQLite persistence in shadow_learning.db (table chart_exhaustion_shadow_signals)
  measuring C[t], O[t+1], C[t+1], and adverse observed_slippage_bps.
- Operational contract locked:
  DECISION="AGUARDAR", REAL_ORDERS=0, MARTINGALE="1.0x_HARD_BLOCKED", cost="R$ 0".
"""
from __future__ import annotations

import math
import sqlite3
try:
    import numpy as _np
except Exception:  # pragma: no cover - pure-Python fallback
    _np = None
import threading
from dataclasses import dataclass
from typing import Any, Sequence

from .online_loss_learner import OnlineLossLearner, extract_causal_fingerprint

from .safety import MARTINGALE, REAL_ORDERS
from .shadow_optimizer import wilson_lcb_95

DECISION = "AGUARDAR"
STATUS_LABEL = "SHADOW_CHALLENGER_ONLY"
SUPPORTED_INTERVALS: tuple[str, ...] = ("1m", "15m")
DEFAULT_TAU = 0.60
DEFAULT_MIN_TRAIN_BARS = 200
DEFAULT_MAX_TRAIN_BARS = 1000
MIN_HISTORY_BARS = 105

# Explainable Anti-Loss Level 1 constants (Level 2 inversion strictly OFF)
ANTI_LOSS_LEVEL1_ENABLED = True
ANTI_LOSS_LEVEL2_INVERSION_ENABLED = False
ANTI_LOSS_LEVEL2_REJECTION_REASON = "LEVEL2_INVERSION_REPROVED_ALL_23_CLUSTERS_OOS"

VETO_SHORT_AMPLITUDE_LT_6BP = "VETO_SHORT_AMPLITUDE_LT_6BP"
VETO_TAKER_ALIGNED_BREAKOUT = "VETO_TAKER_ALIGNED_BREAKOUT"
VETO_TRENDING_ER_VR_REGIME = "VETO_TRENDING_ER_VR_REGIME"
VETO_LOSS_CLUSTER_COOLDOWN = "VETO_LOSS_CLUSTER_COOLDOWN"
VETO_HIGH_OPEN_GAP_GT_2BP = "VETO_HIGH_OPEN_GAP_GT_2BP"

ALL_VETO_REASONS: tuple[str, ...] = (
    VETO_SHORT_AMPLITUDE_LT_6BP,
    VETO_TAKER_ALIGNED_BREAKOUT,
    VETO_TRENDING_ER_VR_REGIME,
    VETO_LOSS_CLUSTER_COOLDOWN,
    VETO_HIGH_OPEN_GAP_GT_2BP,
)

# Exact validated thresholds from GB-170 walk-forward study
MIN_ATR_BPS_1M = 6.0
BREAKOUT_TAKER_ALIGNED_MIN = 0.35
BREAKOUT_BODY_RATIO_MIN = 0.65
BREAKOUT_CLOSE_EXTREME_MIN = 0.85
BREAKOUT_RNG_ATR_MIN = 1.50
TRENDING_ER14_MIN = 0.45
TRENDING_VR4_MIN = 1.05
LOSS_CLUSTER_CONSEC_MIN = 2
# GB-176: causal 1m open-gap lock (max open gap over the last 5 closed bars)
ANTILOSS_1M_MAX_OPEN_GAP_5BAR_BPS = 2.0

# GB-185: Strictly causal Dual-Consensus 1m direction & timing engine (OOS validated)
SHADOW_SYSTEM_VERSION = "v2.0-dual-consensus-1m"
DUAL_CONSENSUS_TAU_C2C = 0.65
DUAL_CONSENSUS_TAU_O2C = 0.60
DUAL_CONSENSUS_L2 = 120.0
DUAL_CONSENSUS_STEPS = 200
DUAL_CONSENSUS_EXTRA_FEATURES: tuple[str, ...] = (
    "taker_imb",
    "taker_imb_3",
    "vol_log_ratio",
    "close_pos",
    "wick_asym",
    "z_ret_2",
    "z_ret_3",
    "z_ret_accel",
    "z_body",
    "z_gap",
    "body_x_zret",
    "taker_div",
    "vol_x_zret",
)

SHADOW_GUARDRAILS: dict[str, Any] = {
    "shadow_only": True,
    "status": STATUS_LABEL,
    "DECISION": DECISION,
    "REAL_ORDERS": REAL_ORDERS,
    "MARTINGALE": MARTINGALE,
    "cost": "R$ 0",
    "SYNTHETIC_DATA": "PROHIBITED",
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
}

FEATURE_NAMES: tuple[str, ...] = (
    "z_ret",
    "z_ret_std",
    "dist_ema20",
    "dist_ema50",
    "ema_trend_slope",
    "htf_trend_slope",
    "rsi14",
    "signed_body",
    "body_ratio",
    "upper_wick",
    "lower_wick",
    "rng_atr",
    "streak",
    "er14",
    "vr4",
    "adx14",
    "dist_vwap20",
)
DUAL_CONSENSUS_FEATURE_NAMES: tuple[str, ...] = FEATURE_NAMES + DUAL_CONSENSUS_EXTRA_FEATURES

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chart_exhaustion_shadow_signals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  domain TEXT NOT NULL,
  interval TEXT NOT NULL,
  basis_open_time_ms INTEGER NOT NULL,
  target_open_time_ms INTEGER NOT NULL,
  direction TEXT NOT NULL,
  p_up REAL NOT NULL,
  confidence REAL NOT NULL,
  tau REAL NOT NULL,
  trained_samples INTEGER NOT NULL DEFAULT 0,
  reason TEXT NOT NULL,
  anti_loss_veto_reason TEXT,
  anti_loss_allowed INTEGER NOT NULL DEFAULT 1,
  htf_trend_aligned INTEGER NOT NULL DEFAULT 0,
  close_price_t REAL NOT NULL,
  next_open_price REAL,
  exit_close_price REAL,
  observed_slippage_bps REAL,
  outcome_close_to_close TEXT,
  hit_close_to_close INTEGER,
  outcome_open_to_close TEXT,
  hit_open_to_close INTEGER,
  created_at_ms INTEGER NOT NULL,
  settled_at_ms INTEGER,
  UNIQUE (symbol, domain, interval, target_open_time_ms)
);
CREATE INDEX IF NOT EXISTS idx_chart_exh_lookup
  ON chart_exhaustion_shadow_signals (symbol, domain, interval, basis_open_time_ms DESC);
CREATE INDEX IF NOT EXISTS idx_chart_exh_interval_settled
  ON chart_exhaustion_shadow_signals (interval, settled_at_ms);
"""

_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("anti_loss_veto_reason", "TEXT"),
    ("anti_loss_allowed", "INTEGER NOT NULL DEFAULT 1"),
    ("htf_trend_aligned", "INTEGER NOT NULL DEFAULT 0"),
    ("dual_consensus_direction", "TEXT"),
    ("dual_consensus_aligned", "INTEGER NOT NULL DEFAULT 0"),
    ("dual_consensus_p_up_c2c", "REAL"),
    ("dual_consensus_p_up_o2c", "REAL"),
    ("dual_consensus_hit_c2c", "INTEGER"),
    ("dual_consensus_hit_o2c", "INTEGER"),
    ("system_version", "TEXT"),
    ("online_loss_meta_p", "REAL"),
    ("online_loss_vetoed", "INTEGER NOT NULL DEFAULT 0"),
    ("online_loss_veto_reason", "TEXT"),
)


def _ema_series(values: Sequence[float], span: int) -> list[float]:
    n = len(values)
    if n == 0:
        return []
    a = 2.0 / (span + 1.0)
    out = [float(values[0])]
    for i in range(1, n):
        out.append(a * float(values[i]) + (1.0 - a) * out[-1])
    return out


def _compute_causal_series(
    candles: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, float]], list[dict[str, float | None]]]:
    """
    Compute 17 strictly causal OHLCV chart features AND causal anti-loss diagnostics
    for each closed candle. Every value at index t depends ONLY on candles[0..t].
    """
    n = len(candles)
    if n == 0:
        return [], []

    O = [float(c["open"]) for c in candles]
    H = [float(c["high"]) for c in candles]
    L = [float(c["low"]) for c in candles]
    C = [float(c["close"]) for c in candles]
    V = [float(c.get("volume", 0.0)) for c in candles]

    ret1 = [0.0] * n
    diff = [0.0] * n
    tr = [0.0] * n
    tr[0] = max(0.0, H[0] - L[0])
    for i in range(1, n):
        diff[i] = C[i] - C[i - 1]
        ret1[i] = diff[i] / max(C[i - 1], 1e-12)
        tr[i] = max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1]))

    # Causal ATR14 (simple rolling mean)
    atr14 = [0.0] * n
    cs_tr = 0.0
    prefix_tr = [0.0] * (n + 1)
    for i in range(n):
        cs_tr += tr[i]
        prefix_tr[i + 1] = cs_tr
        win = min(14, i + 1)
        atr14[i] = (prefix_tr[i + 1] - prefix_tr[i + 1 - win]) / win

    # Causal 20-bar return std
    ret_std20 = [0.0] * n
    prefix_r = [0.0] * (n + 1)
    prefix_r2 = [0.0] * (n + 1)
    for i in range(n):
        prefix_r[i + 1] = prefix_r[i] + ret1[i]
        prefix_r2[i + 1] = prefix_r2[i] + ret1[i] * ret1[i]
        if i >= 20:
            m = (prefix_r[i + 1] - prefix_r[i + 1 - 20]) / 20.0
            v = max(0.0, (prefix_r2[i + 1] - prefix_r2[i + 1 - 20]) / 20.0 - m * m)
            ret_std20[i] = math.sqrt(v)

    ema20 = _ema_series(C, 20)
    ema50 = _ema_series(C, 50)
    ema100 = _ema_series(C, 100)

    # Causal RSI-14
    gains = [max(d, 0.0) for d in diff]
    losses = [max(-d, 0.0) for d in diff]
    avg_g = _ema_series(gains, 14)
    avg_l = _ema_series(losses, 14)
    rsi14 = [
        (100.0 - 100.0 / (1.0 + avg_g[i] / avg_l[i]))
        if avg_l[i] > 1e-12
        else (100.0 if avg_g[i] > 1e-12 else 50.0)
        for i in range(n)
    ]

    # Causal ADX-14
    plus_dm = [0.0] * n
    minus_dm = [0.0] * n
    for i in range(1, n):
        up_m = H[i] - H[i - 1]
        dn_m = L[i - 1] - L[i]
        if up_m > dn_m and up_m > 0.0:
            plus_dm[i] = up_m
        if dn_m > up_m and dn_m > 0.0:
            minus_dm[i] = dn_m
    tr_s = _ema_series(tr, 14)
    pdm_s = _ema_series(plus_dm, 14)
    mdm_s = _ema_series(minus_dm, 14)
    dx = [0.0] * n
    for i in range(n):
        denom_tr = max(tr_s[i], 1e-12)
        pdi = 100.0 * pdm_s[i] / denom_tr
        mdi = 100.0 * mdm_s[i] / denom_tr
        s_di = pdi + mdi
        dx[i] = (100.0 * abs(pdi - mdi) / s_di) if s_di > 1e-12 else 0.0
    adx14 = _ema_series(dx, 14)

    # Causal ER14, VR4, VWAP20, streak
    prefix_ad = [0.0] * (n + 1)
    prefix_r4_2 = [0.0] * (n + 1)
    prefix_tpv = [0.0] * (n + 1)
    prefix_v = [0.0] * (n + 1)
    for i in range(n):
        prefix_ad[i + 1] = prefix_ad[i] + abs(diff[i])
        r4 = (C[i] - C[i - 4]) / max(C[i - 4], 1e-12) if i >= 4 else 0.0
        prefix_r4_2[i + 1] = prefix_r4_2[i] + r4 * r4
        tp = (H[i] + L[i] + C[i]) / 3.0
        prefix_tpv[i + 1] = prefix_tpv[i] + tp * V[i]
        prefix_v[i + 1] = prefix_v[i] + V[i]

    streak = [0.0] * n
    for i in range(1, n):
        if C[i] > O[i]:
            streak[i] = streak[i - 1] + 1.0 if streak[i - 1] > 0 else 1.0
        elif C[i] < O[i]:
            streak[i] = streak[i - 1] - 1.0 if streak[i - 1] < 0 else -1.0
        else:
            streak[i] = 0.0

    # Causal open gap in bps: |O[k] - C[k-1]| / C[k-1] * 1e4 (bar 0 has no prior close -> 0.0)
    open_gap_bps = [0.0] * n
    for k in range(1, n):
        prev_c = C[k - 1]
        if prev_c > 0.0 and math.isfinite(prev_c) and math.isfinite(O[k]):
            open_gap_bps[k] = abs(O[k] - prev_c) / prev_c * 10_000.0

    feat_rows: list[dict[str, float]] = []
    diag_rows: list[dict[str, float | None]] = []
    for i in range(n):
        # Strictly causal: only closed bars k in [max(1, i-4) .. i]; never i+1.
        gap_lo = max(1, i - 4)
        max_open_gap_5bar_bps = max(open_gap_bps[gap_lo : i + 1]) if gap_lo <= i else 0.0
        atr_i = max(atr14[i], 1e-12)
        atr_pct_i = atr_i / max(C[i], 1e-12)
        atr_bps_i = atr_pct_i * 10_000.0
        rng_i = max(H[i] - L[i], 1e-12)
        body_i = C[i] - O[i]
        body_ratio_i = abs(body_i) / rng_i
        rng_atr_i = rng_i / atr_i
        htf_slope_i = (ema50[i] - ema100[i]) / atr_i

        er_i = 0.0
        if i >= 14:
            path = prefix_ad[i + 1] - prefix_ad[i + 1 - 14]
            er_i = abs(C[i] - C[i - 14]) / path if path > 1e-12 else 0.0
        vr_i = 1.0
        if i >= 52:
            v1 = (prefix_r2[i + 1] - prefix_r2[i + 1 - 48]) / 48.0
            v4 = (prefix_r4_2[i + 1] - prefix_r4_2[i + 1 - 48]) / 48.0
            vr_i = v4 / (4.0 * v1) if v1 > 1e-14 else 1.0
        dist_vwap_i = 0.0
        if i >= 20:
            sv = prefix_v[i + 1] - prefix_v[i + 1 - 20]
            if sv > 1e-12:
                vwap = (prefix_tpv[i + 1] - prefix_tpv[i + 1 - 20]) / sv
                dist_vwap_i = (C[i] - vwap) / atr_i

        candle_sign = 1.0 if C[i] > O[i] else (-1.0 if C[i] < O[i] else 0.0)
        if candle_sign > 0.0:
            close_at_extreme = (C[i] - L[i]) / rng_i
        elif candle_sign < 0.0:
            close_at_extreme = (H[i] - C[i]) / rng_i
        else:
            close_at_extreme = 0.0

        # Optional taker buy base volume (if provided by exchange kline or caller)
        raw_taker = candles[i].get("taker_buy_base_vol")
        if raw_taker is None:
            raw_taker = candles[i].get("taker_buy_volume")
        taker_aligned: float | None = None
        if raw_taker is not None:
            try:
                tbv = float(raw_taker)
                if math.isfinite(tbv):
                    ratio = max(0.0, min(1.0, tbv / max(V[i], 1e-12))) if V[i] > 0.0 else 0.5
                    taker_imb = 2.0 * ratio - 1.0
                    taker_aligned = taker_imb * candle_sign
            except (TypeError, ValueError):
                taker_aligned = None

        feat_rows.append(
            {
                "z_ret": ret1[i] / max(atr_pct_i, 1e-9),
                "z_ret_std": ret1[i] / max(ret_std20[i], 1e-9) if ret_std20[i] > 1e-9 else 0.0,
                "dist_ema20": (C[i] - ema20[i]) / atr_i,
                "dist_ema50": (C[i] - ema50[i]) / atr_i,
                "ema_trend_slope": (ema20[i] - ema50[i]) / atr_i,
                "htf_trend_slope": htf_slope_i,
                "rsi14": rsi14[i],
                "signed_body": body_i / rng_i,
                "body_ratio": body_ratio_i,
                "upper_wick": (H[i] - max(O[i], C[i])) / rng_i,
                "lower_wick": (min(O[i], C[i]) - L[i]) / rng_i,
                "rng_atr": rng_atr_i,
                "streak": streak[i],
                "er14": er_i,
                "vr4": vr_i,
                "adx14": adx14[i],
                "dist_vwap20": dist_vwap_i,
            }
        )
        diag_rows.append(
            {
                "atr_bps": atr_bps_i,
                "body_ratio": body_ratio_i,
                "rng_atr": rng_atr_i,
                "er14": er_i,
                "vr4": vr_i,
                "htf_trend_slope": htf_slope_i,
                "candle_sign": candle_sign,
                "close_at_extreme": close_at_extreme,
                "taker_aligned_with_candle": taker_aligned,
                "max_open_gap_5bar_bps": max_open_gap_5bar_bps,
            }
        )
    return feat_rows, diag_rows


def compute_causal_chart_features(candles: Sequence[dict[str, Any]]) -> list[dict[str, float]]:
    """
    Compute 17 strictly causal OHLCV chart features for each closed candle.
    Each candle dict must contain: open, high, low, close, volume (float-convertible).
    Every feature at index t depends ONLY on candles[0..t].
    """
    feats, _ = _compute_causal_series(candles)
    return feats


def compute_causal_anti_loss_diagnostics(candles: Sequence[dict[str, Any]]) -> list[dict[str, float | None]]:
    """
    Compute strictly causal root-cause diagnostics for Explainable Anti-Loss Level 1.
    Every value at index t depends ONLY on candles[0..t].
    """
    _, diags = _compute_causal_series(candles)
    return diags


def compute_causal_dual_consensus_features(
    candles: Sequence[dict[str, Any]],
    *,
    base_feats: Sequence[dict[str, float]] | None = None,
    base_diags: Sequence[dict[str, float | None]] | None = None,
) -> list[dict[str, float]]:
    """
    Compute 30 strictly causal OHLCV + microstructure/timing features for Dual-Consensus.
    Every feature at index t depends ONLY on candles[0..t] (zero lookahead).
    Gracefully falls back to neutral taker_imb=0.0 when taker_buy_base_vol is absent.
    """
    n = len(candles)
    if n == 0:
        return []
    if base_feats is None or base_diags is None:
        base_feats, base_diags = _compute_causal_series(candles)

    O = [float(c["open"]) for c in candles]
    H = [float(c["high"]) for c in candles]
    L = [float(c["low"]) for c in candles]
    C = [float(c["close"]) for c in candles]
    V = [max(0.0, float(c.get("volume", 0.0))) for c in candles]

    taker_imb: list[float] = []
    for i in range(n):
        raw_t = candles[i].get("taker_buy_base_vol")
        if raw_t is None:
            raw_t = candles[i].get("taker_buy_volume")
        imb = 0.0
        if raw_t is not None and V[i] > 1e-12:
            try:
                tbv = float(raw_t)
                if math.isfinite(tbv):
                    ratio = max(0.0, min(1.0, tbv / V[i]))
                    imb = 2.0 * ratio - 1.0
            except (TypeError, ValueError):
                imb = 0.0
        taker_imb.append(imb)

    taker_imb_3 = [0.0] * n
    taker_imb_3[0] = taker_imb[0]
    for i in range(1, n):
        taker_imb_3[i] = 0.5 * taker_imb[i] + 0.5 * taker_imb_3[i - 1]

    prefix_v = [0.0] * (n + 1)
    for i in range(n):
        prefix_v[i + 1] = prefix_v[i] + V[i]

    out: list[dict[str, float]] = []
    prev_z_ret = 0.0
    for i in range(n):
        bf = base_feats[i]
        dg = base_diags[i]
        lo = max(0, i - 19)
        vol_ma20 = max((prefix_v[i + 1] - prefix_v[lo]) / float(i - lo + 1), 1e-12)
        vol_log_ratio = math.log1p(min(20.0, max(0.0, V[i] / vol_ma20)))
        rng = max(H[i] - L[i], 1e-12)
        close_pos = (C[i] - L[i]) / rng - 0.5
        z_ret = float(bf["z_ret"])
        body_ratio = float(bf["body_ratio"])
        wick_asym = float(bf["lower_wick"]) - float(bf["upper_wick"])
        atr_bps = float(dg.get("atr_bps") or 0.0)
        atr_pct = max(atr_bps / 10_000.0, 1e-9)
        z_ret_2 = (((C[i] - C[i - 2]) / max(C[i - 2], 1e-12)) / atr_pct) if i >= 2 else 0.0
        z_ret_3 = (((C[i] - C[i - 3]) / max(C[i - 3], 1e-12)) / atr_pct) if i >= 3 else 0.0
        z_ret_accel = z_ret - prev_z_ret
        prev_z_ret = z_ret
        z_body = ((C[i] - O[i]) / max(O[i], 1e-12)) / atr_pct
        z_gap = (((O[i] - C[i - 1]) / max(C[i - 1], 1e-12)) / atr_pct) if i >= 1 else 0.0
        body_x_zret = body_ratio * z_ret
        taker_div = taker_imb[i] - math.tanh(z_ret)
        vol_x_zret = vol_log_ratio * z_ret

        row = dict(bf)
        row.update(
            {
                "taker_imb": taker_imb[i],
                "taker_imb_3": taker_imb_3[i],
                "vol_log_ratio": vol_log_ratio,
                "close_pos": close_pos,
                "wick_asym": wick_asym,
                "z_ret_2": z_ret_2,
                "z_ret_3": z_ret_3,
                "z_ret_accel": z_ret_accel,
                "z_body": z_body,
                "z_gap": z_gap,
                "body_x_zret": body_x_zret,
                "taker_div": taker_div,
                "vol_x_zret": vol_x_zret,
            }
        )
        out.append(row)
    return out


def evaluate_explainable_anti_loss(
    *,
    interval: str,
    direction: str,
    diagnostics: dict[str, float | None],
    consec_losses: int = 0,
) -> dict[str, Any]:
    """
    Explainable Anti-Loss Level 1 Brake (purely causal, brake/abstain only).
    Level 2 (direction inversion) is strictly OFF because it failed OOS in 100% of 23 clusters.
    """
    consec = max(0, int(consec_losses))
    if direction not in ("CALL", "PUT"):
        return {
            "anti_loss_allowed": True,
            "anti_loss_veto_reason": None,
            "htf_trend_aligned": False,
            "level2_inversion_enabled": ANTI_LOSS_LEVEL2_INVERSION_ENABLED,
            "level2_rejection_reason": ANTI_LOSS_LEVEL2_REJECTION_REASON,
            "consec_losses": consec,
        }

    sig_dir = 1.0 if direction == "CALL" else -1.0
    htf_slope = float(diagnostics.get("htf_trend_slope") or 0.0)
    htf_trend_aligned = (sig_dir * htf_slope) >= 0.0

    veto_reason: str | None = None
    if interval == "1m":
        atr_bps = float(diagnostics.get("atr_bps") or 0.0)
        body_ratio = float(diagnostics.get("body_ratio") or 0.0)
        taker_aligned = diagnostics.get("taker_aligned_with_candle")
        if atr_bps < MIN_ATR_BPS_1M:
            veto_reason = VETO_SHORT_AMPLITUDE_LT_6BP
        elif taker_aligned is not None:
            if float(taker_aligned) >= BREAKOUT_TAKER_ALIGNED_MIN and body_ratio >= BREAKOUT_BODY_RATIO_MIN:
                veto_reason = VETO_TAKER_ALIGNED_BREAKOUT
        else:
            # Strictly causal OHLCV breakout proxy when exchange taker volume is not in the candle row
            close_ext = float(diagnostics.get("close_at_extreme") or 0.0)
            rng_atr = float(diagnostics.get("rng_atr") or 0.0)
            candle_sign = float(diagnostics.get("candle_sign") or 0.0)
            if (
                body_ratio >= BREAKOUT_BODY_RATIO_MIN
                and close_ext >= BREAKOUT_CLOSE_EXTREME_MIN
                and rng_atr >= BREAKOUT_RNG_ATR_MIN
                and (sig_dir * candle_sign) < 0.0
            ):
                veto_reason = VETO_TAKER_ALIGNED_BREAKOUT
        if veto_reason is None:
            # GB-176 causal high open-gap lock; absent diagnostic (legacy callers) -> no veto
            raw_gap = diagnostics.get("max_open_gap_5bar_bps")
            if raw_gap is not None:
                try:
                    gap_bps = float(raw_gap)
                except (TypeError, ValueError):
                    gap_bps = 0.0
                if math.isfinite(gap_bps) and gap_bps > ANTILOSS_1M_MAX_OPEN_GAP_5BAR_BPS:
                    veto_reason = VETO_HIGH_OPEN_GAP_GT_2BP
    elif interval == "15m":
        er14 = float(diagnostics.get("er14") or 0.0)
        vr4 = float(diagnostics.get("vr4") or 1.0)
        if er14 >= TRENDING_ER14_MIN and vr4 >= TRENDING_VR4_MIN:
            veto_reason = VETO_TRENDING_ER_VR_REGIME
        elif consec >= LOSS_CLUSTER_CONSEC_MIN:
            veto_reason = VETO_LOSS_CLUSTER_COOLDOWN

    return {
        "anti_loss_allowed": veto_reason is None,
        "anti_loss_veto_reason": veto_reason,
        "htf_trend_aligned": htf_trend_aligned,
        "level2_inversion_enabled": ANTI_LOSS_LEVEL2_INVERSION_ENABLED,
        "level2_rejection_reason": ANTI_LOSS_LEVEL2_REJECTION_REASON,
        "consec_losses": consec,
    }


@dataclass
class CausalChartExhaustionModel:
    """Strictly causal L2-regularized logistic model trained on past closed candles only."""

    feature_names: tuple[str, ...] = FEATURE_NAMES
    l2: float = 50.0
    lr: float = 0.15
    steps: int = 250
    regularize_bias: bool = False
    means: list[float] | None = None
    stds: list[float] | None = None
    weights: list[float] | None = None
    bias: float = 0.0
    trained_samples: int = 0

    def fit(self, feature_rows: Sequence[dict[str, float]], labels: Sequence[int]) -> "CausalChartExhaustionModel":
        n = len(feature_rows)
        if n == 0 or len(labels) != n:
            raise ValueError("feature_rows and labels must be non-empty and equal length")
        d = len(self.feature_names)

        X = [[float(row[k]) for k in self.feature_names] for row in feature_rows]
        y = [1.0 if int(lbl) == 1 else 0.0 for lbl in labels]

        if _np is not None:
            X_arr = _np.asarray(X, dtype=_np.float64)
            y_arr = _np.asarray(y, dtype=_np.float64)
            means_arr = X_arr.mean(axis=0)
            stds_arr = X_arr.std(axis=0)
            stds_arr = _np.where(stds_arr > 1e-8, stds_arr, 1.0)
            Xn_arr = _np.clip((X_arr - means_arr) / stds_arr, -5.0, 5.0)
            w_arr = _np.zeros(d, dtype=_np.float64)
            b = 0.0
            inv_n = 1.0 / n
            l2_n = self.l2 * inv_n
            for _ in range(self.steps):
                z = _np.clip(b + Xn_arr @ w_arr, -20.0, 20.0)
                p = 1.0 / (1.0 + _np.exp(-z))
                err = p - y_arr
                gb = float(err.sum()) * inv_n + (l2_n * b if self.regularize_bias else 0.0)
                gw = (Xn_arr.T @ err) * inv_n + l2_n * w_arr
                b -= self.lr * gb
                w_arr -= self.lr * gw
            self.means = means_arr.tolist()
            self.stds = stds_arr.tolist()
            self.weights = w_arr.tolist()
            self.bias = float(b)
            self.trained_samples = n
            return self

        means = [sum(X[i][j] for i in range(n)) / n for j in range(d)]
        stds: list[float] = []
        for j in range(d):
            var = sum((X[i][j] - means[j]) ** 2 for i in range(n)) / n
            s = math.sqrt(max(var, 0.0))
            stds.append(s if s > 1e-8 else 1.0)

        Xn = [
            [max(-5.0, min(5.0, (X[i][j] - means[j]) / stds[j])) for j in range(d)]
            for i in range(n)
        ]

        w = [0.0] * d
        b = 0.0
        inv_n = 1.0 / n
        l2_n = self.l2 * inv_n
        for _ in range(self.steps):
            gw = [0.0] * d
            gb = 0.0
            for i in range(n):
                z = b + sum(Xn[i][j] * w[j] for j in range(d))
                z = max(-20.0, min(20.0, z))
                p = 1.0 / (1.0 + math.exp(-z))
                err = p - y[i]
                gb += err
                for j in range(d):
                    gw[j] += Xn[i][j] * err
            b -= self.lr * (gb * inv_n + (l2_n * b if self.regularize_bias else 0.0))
            for j in range(d):
                w[j] -= self.lr * (gw[j] * inv_n + l2_n * w[j])

        self.means = means
        self.stds = stds
        self.weights = w
        self.bias = b
        self.trained_samples = n
        return self

    def predict_proba_up(self, feature_row: dict[str, float]) -> float:
        if self.means is None or self.stds is None or self.weights is None:
            return 0.5
        z = self.bias
        for j, k in enumerate(self.feature_names):
            xn = max(-5.0, min(5.0, (float(feature_row[k]) - self.means[j]) / self.stds[j]))
            z += xn * self.weights[j]
        z = max(-20.0, min(20.0, z))
        return 1.0 / (1.0 + math.exp(-z))


def predict_shadow_chart_signal(
    candles: Sequence[dict[str, Any]],
    *,
    interval: str,
    tau: float = DEFAULT_TAU,
    min_train_bars: int = DEFAULT_MIN_TRAIN_BARS,
    max_train_bars: int = DEFAULT_MAX_TRAIN_BARS,
    consec_losses: int = 0,
) -> dict[str, Any]:
    """
    Strictly causal shadow prediction for the latest closed candle candles[-1],
    annotated with Explainable Anti-Loss Level 1 brake and HTF trend alignment tag.
    Trains ONLY on past closed pairs (t -> t+1) where t+1 <= len(candles) - 1,
    never looking beyond candles[-1].
    """
    base: dict[str, Any] = {
        **SHADOW_GUARDRAILS,
        "module": "chart_exhaustion_logit_shadow",
        "interval": interval,
        "tau": float(tau),
        "direction": "ABSTAIN",
        "level1_direction": "ABSTAIN",
        "p_up": 0.5,
        "confidence": 0.5,
        "trained_samples": 0,
        "anti_loss_allowed": True,
        "anti_loss_veto_reason": None,
        "htf_trend_aligned": False,
        "level2_inversion_enabled": ANTI_LOSS_LEVEL2_INVERSION_ENABLED,
        "consec_losses": max(0, int(consec_losses)),
        "dual_consensus_direction": "ABSTAIN",
        "dual_consensus_aligned": False,
        "dual_consensus_p_up_c2c": 0.5,
        "dual_consensus_p_up_o2c": 0.5,
        "system_version": SHADOW_SYSTEM_VERSION,
        "reason": "READY",
    }
    if len(candles) < MIN_HISTORY_BARS + min_train_bars:
        base["reason"] = "INSUFFICIENT_HISTORY"
        return base

    feats, diags = _compute_causal_series(candles)
    train_rows: list[dict[str, float]] = []
    train_y: list[int] = []
    last_idx = len(candles) - 1
    start_idx = max(MIN_HISTORY_BARS, last_idx - max_train_bars) if max_train_bars > 0 else MIN_HISTORY_BARS
    for t in range(start_idx, last_idx):
        c0 = float(candles[t]["close"])
        c1 = float(candles[t + 1]["close"])
        if c1 == c0:
            continue
        train_rows.append(feats[t])
        train_y.append(1 if c1 > c0 else 0)

    if len(train_rows) < min_train_bars:
        base["reason"] = "INSUFFICIENT_NON_TIE_SAMPLES"
        return base

    model = CausalChartExhaustionModel().fit(train_rows, train_y)
    p_up = model.predict_proba_up(feats[last_idx])
    if not math.isfinite(p_up):
        base["reason"] = "NON_FINITE_PROBABILITY"
        return base
    direction = "CALL" if p_up >= tau else ("PUT" if p_up <= (1.0 - tau) else "ABSTAIN")
    conf = p_up if direction == "CALL" else ((1.0 - p_up) if direction == "PUT" else max(p_up, 1.0 - p_up))

    latest_diag = diags[last_idx]
    al = evaluate_explainable_anti_loss(
        interval=interval,
        direction=direction,
        diagnostics=latest_diag,
        consec_losses=consec_losses,
    )
    level1_direction = direction if (direction != "ABSTAIN" and al["anti_loss_allowed"]) else "ABSTAIN"

    # GB-185: Strictly causal Dual-Consensus (c2c exhaustion + o2c body agreement, regularized bias)
    dc_direction = "ABSTAIN"
    dc_p_c2c = 0.5
    dc_p_o2c = 0.5
    if interval == "1m":
        dc_feats = compute_causal_dual_consensus_features(
            candles, base_feats=feats, base_diags=diags
        )
        dc_c2c_rows: list[dict[str, float]] = []
        dc_c2c_y: list[int] = []
        dc_o2c_rows: list[dict[str, float]] = []
        dc_o2c_y: list[int] = []
        for t in range(start_idx, last_idx):
            c0 = float(candles[t]["close"])
            o1 = float(candles[t + 1]["open"])
            c1 = float(candles[t + 1]["close"])
            if c1 != c0:
                dc_c2c_rows.append(dc_feats[t])
                dc_c2c_y.append(1 if c1 > c0 else 0)
            if c1 != o1:
                dc_o2c_rows.append(dc_feats[t])
                dc_o2c_y.append(1 if c1 > o1 else 0)
        if len(dc_c2c_rows) >= min_train_bars and len(dc_o2c_rows) >= min_train_bars:
            m_c2c = CausalChartExhaustionModel(
                feature_names=DUAL_CONSENSUS_FEATURE_NAMES,
                l2=DUAL_CONSENSUS_L2,
                lr=0.15,
                steps=DUAL_CONSENSUS_STEPS,
                regularize_bias=True,
            ).fit(dc_c2c_rows, dc_c2c_y)
            m_o2c = CausalChartExhaustionModel(
                feature_names=DUAL_CONSENSUS_FEATURE_NAMES,
                l2=DUAL_CONSENSUS_L2,
                lr=0.15,
                steps=DUAL_CONSENSUS_STEPS,
                regularize_bias=True,
            ).fit(dc_o2c_rows, dc_o2c_y)
            dc_p_c2c = m_c2c.predict_proba_up(dc_feats[last_idx])
            dc_p_o2c = m_o2c.predict_proba_up(dc_feats[last_idx])
            if dc_p_c2c >= DUAL_CONSENSUS_TAU_C2C and dc_p_o2c >= DUAL_CONSENSUS_TAU_O2C:
                dc_direction = "CALL"
            elif (1.0 - dc_p_c2c) >= DUAL_CONSENSUS_TAU_C2C and (1.0 - dc_p_o2c) >= DUAL_CONSENSUS_TAU_O2C:
                dc_direction = "PUT"

    return {
        **base,
        "direction": direction,
        "level1_direction": level1_direction,
        "p_up": round(p_up, 6),
        "confidence": round(conf, 6),
        "trained_samples": model.trained_samples,
        "anti_loss_allowed": bool(al["anti_loss_allowed"]),
        "anti_loss_veto_reason": al["anti_loss_veto_reason"],
        "htf_trend_aligned": bool(al["htf_trend_aligned"]),
        "level2_inversion_enabled": ANTI_LOSS_LEVEL2_INVERSION_ENABLED,
        "consec_losses": int(al["consec_losses"]),
        "dual_consensus_direction": dc_direction,
        "dual_consensus_aligned": dc_direction in ("CALL", "PUT"),
        "dual_consensus_p_up_c2c": round(dc_p_c2c, 6),
        "dual_consensus_p_up_o2c": round(dc_p_o2c, 6),
        "system_version": SHADOW_SYSTEM_VERSION,
        "latest_features": {
            k: round(feats[last_idx][k], 6)
            for k in ("z_ret", "dist_ema20", "dist_vwap20", "rng_atr", "er14", "vr4")
        },
        "anti_loss_diagnostics": {
            k: (round(float(v), 6) if v is not None else None)
            for k, v in latest_diag.items()
        },
        "reason": "SIGNAL_EMITTED" if direction != "ABSTAIN" else "BELOW_CONFIDENCE_TAU",
    }


def compute_observed_slippage_bps(direction: str, close_price_t: float, next_open_price: float) -> float | None:
    """
    Adverse slippage in basis points between C[t] and O[t+1]:
    - CALL: (O[t+1] - C[t]) / C[t] * 10_000 (positive = paid higher = adverse)
    - PUT:  (C[t] - O[t+1]) / C[t] * 10_000 (positive = sold lower = adverse)
    - ABSTAIN: None
    """
    if direction not in ("CALL", "PUT") or close_price_t <= 0.0:
        return None
    if direction == "CALL":
        return ((next_open_price - close_price_t) / close_price_t) * 10_000.0
    return ((close_price_t - next_open_price) / close_price_t) * 10_000.0


def _bar_outcome(start_price: float, end_price: float) -> str:
    if end_price > start_price:
        return "UP"
    if end_price < start_price:
        return "DOWN"
    return "TIE"


def _ev_at_payout(hit_rate: float | None, payout: float) -> float | None:
    if hit_rate is None:
        return None
    return round(hit_rate * payout - (1.0 - hit_rate), 6)


def _row_int(row: sqlite3.Row, key: str, default: int) -> int:
    try:
        v = row[key]
        return default if v is None else int(v)
    except (IndexError, KeyError):
        return default


def _row_str_or_none(row: sqlite3.Row, key: str) -> str | None:
    try:
        v = row[key]
        return None if v is None else str(v)
    except (IndexError, KeyError):
        return None


def _summarize_rows(
    rows: Sequence[sqlite3.Row],
    *,
    require_anti_loss_allowed: bool = False,
    require_htf_aligned: bool = False,
) -> dict[str, Any]:
    pending = 0
    abstained = 0
    vetoed = 0
    hits = 0
    losses = 0
    ties = 0
    otc_hits = 0
    otc_losses = 0
    otc_ties = 0
    slippages: list[float] = []

    for r in rows:
        direction = str(r["direction"])
        if direction == "ABSTAIN":
            abstained += 1
            continue
        if require_anti_loss_allowed and _row_int(r, "anti_loss_allowed", 1) != 1:
            vetoed += 1
            abstained += 1
            continue
        if require_htf_aligned and _row_int(r, "htf_trend_aligned", 0) != 1:
            vetoed += 1
            abstained += 1
            continue
        if r["settled_at_ms"] is None:
            pending += 1
            continue
        slip = r["observed_slippage_bps"]
        if slip is not None and math.isfinite(float(slip)):
            slippages.append(float(slip))

        hc = r["hit_close_to_close"]
        if hc is None:
            ties += 1
        elif int(hc) == 1:
            hits += 1
        else:
            losses += 1

        ho = r["hit_open_to_close"]
        if ho is None:
            otc_ties += 1
        elif int(ho) == 1:
            otc_hits += 1
        else:
            otc_losses += 1

    n = hits + losses
    hr = (hits / n) if n > 0 else None
    lcb = wilson_lcb_95(hits, n) if n > 0 else None

    otc_n = otc_hits + otc_losses
    otc_hr = (otc_hits / otc_n) if otc_n > 0 else None
    otc_lcb = wilson_lcb_95(otc_hits, otc_n) if otc_n > 0 else None

    avg_slip = (sum(slippages) / len(slippages)) if slippages else None
    max_slip = max(slippages) if slippages else None

    return {
        "status": STATUS_LABEL,
        "n": n,
        "hits": hits,
        "losses": losses,
        "ties": ties,
        "abstained": abstained,
        "vetoed": vetoed,
        "pending": pending,
        "hit_rate": round(hr, 6) if hr is not None else None,
        "wilson_lcb_95": round(lcb, 6) if lcb is not None else None,
        "ev_85": _ev_at_payout(hr, 0.85),
        "ev_88": _ev_at_payout(hr, 0.88),
        "open_to_close_n": otc_n,
        "open_to_close_hits": otc_hits,
        "open_to_close_losses": otc_losses,
        "open_to_close_ties": otc_ties,
        "open_to_close_hit_rate": round(otc_hr, 6) if otc_hr is not None else None,
        "open_to_close_wilson_lcb_95": round(otc_lcb, 6) if otc_lcb is not None else None,
        "open_to_close_ev_85": _ev_at_payout(otc_hr, 0.85),
        "open_to_close_ev_88": _ev_at_payout(otc_hr, 0.88),
        "avg_observed_slippage_bps": round(avg_slip, 4) if avg_slip is not None else None,
        "max_observed_slippage_bps": round(max_slip, 4) if max_slip is not None else None,
    }


def _summarize_dual_consensus_rows(rows: Sequence[sqlite3.Row]) -> dict[str, Any]:
    hits = losses = ties = otc_hits = otc_losses = otc_ties = pending = abstained = 0
    for r in rows:
        if str(r["interval"]) != "1m":
            continue
        dc_dir = _row_str_or_none(r, "dual_consensus_direction")
        if dc_dir not in ("CALL", "PUT") or _row_int(r, "dual_consensus_aligned", 0) != 1:
            abstained += 1
            continue
        if r["settled_at_ms"] is None:
            pending += 1
            continue
        hc = r["dual_consensus_hit_c2c"] if "dual_consensus_hit_c2c" in r.keys() else None
        if hc is None:
            ties += 1
        elif int(hc) == 1:
            hits += 1
        else:
            losses += 1
        ho = r["dual_consensus_hit_o2c"] if "dual_consensus_hit_o2c" in r.keys() else None
        if ho is None:
            otc_ties += 1
        elif int(ho) == 1:
            otc_hits += 1
        else:
            otc_losses += 1
    n = hits + losses
    hr = (hits / n) if n > 0 else None
    otc_n = otc_hits + otc_losses
    otc_hr = (otc_hits / otc_n) if otc_n > 0 else None
    return {
        "status": STATUS_LABEL,
        "system_version": SHADOW_SYSTEM_VERSION,
        "n": n,
        "hits": hits,
        "losses": losses,
        "ties": ties,
        "abstained": abstained,
        "pending": pending,
        "hit_rate": round(hr, 6) if hr is not None else None,
        "wilson_lcb_95": round(wilson_lcb_95(hits, n), 6) if n > 0 else None,
        "ev_85": _ev_at_payout(hr, 0.85),
        "open_to_close_n": otc_n,
        "open_to_close_hits": otc_hits,
        "open_to_close_losses": otc_losses,
        "open_to_close_hit_rate": round(otc_hr, 6) if otc_hr is not None else None,
        "open_to_close_wilson_lcb_95": round(wilson_lcb_95(otc_hits, otc_n), 6) if otc_n > 0 else None,
        "open_to_close_ev_85": _ev_at_payout(otc_hr, 0.85),
    }


def _build_scoreboard(
    rows: Sequence[sqlite3.Row],
    *,
    require_anti_loss_allowed: bool = False,
    require_htf_aligned: bool = False,
) -> dict[str, Any]:
    by_interval: dict[str, Any] = {}
    for iv in SUPPORTED_INTERVALS:
        iv_rows = [r for r in rows if r["interval"] == iv]
        by_interval[iv] = {
            **_summarize_rows(
                iv_rows,
                require_anti_loss_allowed=require_anti_loss_allowed,
                require_htf_aligned=require_htf_aligned,
            ),
            "by_direction": {
                "CALL": _summarize_rows(
                    [r for r in iv_rows if r["direction"] == "CALL"],
                    require_anti_loss_allowed=require_anti_loss_allowed,
                    require_htf_aligned=require_htf_aligned,
                ),
                "PUT": _summarize_rows(
                    [r for r in iv_rows if r["direction"] == "PUT"],
                    require_anti_loss_allowed=require_anti_loss_allowed,
                    require_htf_aligned=require_htf_aligned,
                ),
            },
        }
    return {
        "overall": _summarize_rows(
            rows,
            require_anti_loss_allowed=require_anti_loss_allowed,
            require_htf_aligned=require_htf_aligned,
        ),
        "by_interval": by_interval,
    }


class ChartExhaustionShadowTracker:
    """
    Persists and settles strictly causal 1m & 15m chart-exhaustion shadow signals
    with Explainable Anti-Loss Level 1 annotations in shadow_learning.db.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        lock: threading.RLock,
        *,
        tau: float = DEFAULT_TAU,
        min_train_bars: int = DEFAULT_MIN_TRAIN_BARS,
        max_train_bars: int = DEFAULT_MAX_TRAIN_BARS,
        online_loss_learner: OnlineLossLearner | None = None,
    ) -> None:
        self._conn = conn
        self._lock = lock
        self.tau = float(tau)
        self.min_train_bars = int(min_train_bars)
        self.max_train_bars = int(max_train_bars)
        self.online_loss_learner = online_loss_learner
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._ensure_anti_loss_columns()
            self._conn.commit()

    def _ensure_anti_loss_columns(self) -> None:
        existing = {
            str(r[1])
            for r in self._conn.execute("PRAGMA table_info(chart_exhaustion_shadow_signals)").fetchall()
        }
        for col, ddl in _MIGRATION_COLUMNS:
            if col not in existing:
                self._conn.execute(
                    f"ALTER TABLE chart_exhaustion_shadow_signals ADD COLUMN {col} {ddl}"
                )

    def _causal_consec_losses(
        self,
        *,
        symbol: str,
        domain: str,
        interval: str,
        basis_open_time_ms: int,
    ) -> int:
        """
        Strictly causal consecutive loss counter: only inspects already-settled
        non-ABSTAIN rows whose target_open_time_ms <= basis_open_time_ms.
        """
        rows = self._conn.execute(
            """SELECT hit_close_to_close
               FROM chart_exhaustion_shadow_signals
               WHERE symbol=? AND domain=? AND interval=?
                 AND direction IN ('CALL', 'PUT')
                 AND settled_at_ms IS NOT NULL
                 AND target_open_time_ms <= ?
               ORDER BY basis_open_time_ms DESC, id DESC
               LIMIT 25""",
            (symbol, domain, interval, int(basis_open_time_ms)),
        ).fetchall()
        consec = 0
        for row in rows:
            hc = row["hit_close_to_close"]
            if hc is None:
                continue
            if int(hc) == 0:
                consec += 1
            else:
                break
        return consec

    def process_series(
        self,
        *,
        symbol: str,
        domain: str,
        interval: str,
        candles: Sequence[dict[str, Any]],
        now_ms: int,
        step_ms: int,
    ) -> dict[str, int]:
        """Settle pending signals and emit at most one causal signal for the latest closed bar."""
        if interval not in SUPPORTED_INTERVALS or not candles:
            return {"settled": 0, "inserted": 0}

        by_time = {int(c["open_time_ms"]): c for c in candles}
        settled = 0
        inserted = 0

        with self._lock:
            by_idx = {int(c["open_time_ms"]): i for i, c in enumerate(candles)}
            pending = self._conn.execute(
                """SELECT id, direction, dual_consensus_direction, p_up, basis_open_time_ms, target_open_time_ms, close_price_t
                   FROM chart_exhaustion_shadow_signals
                   WHERE symbol=? AND domain=? AND interval=? AND settled_at_ms IS NULL""",
                (symbol, domain, interval),
            ).fetchall()

            for row in pending:
                target = by_time.get(int(row["target_open_time_ms"]))
                if target is None:
                    continue
                close_t = float(row["close_price_t"])
                next_open = float(target["open"])
                exit_close = float(target["close"])
                direction = str(row["direction"])
                slip_bps = compute_observed_slippage_bps(direction, close_t, next_open)

                out_cc = _bar_outcome(close_t, exit_close)
                hit_cc: int | None = None
                if direction in ("CALL", "PUT") and out_cc != "TIE":
                    hit_cc = 1 if ((direction == "CALL") == (out_cc == "UP")) else 0

                out_oc = _bar_outcome(next_open, exit_close)
                hit_oc: int | None = None
                if direction in ("CALL", "PUT") and out_oc != "TIE":
                    hit_oc = 1 if ((direction == "CALL") == (out_oc == "UP")) else 0

                dc_dir = _row_str_or_none(row, "dual_consensus_direction") or "ABSTAIN"
                dc_hit_cc: int | None = None
                if dc_dir in ("CALL", "PUT") and out_cc != "TIE":
                    dc_hit_cc = 1 if ((dc_dir == "CALL") == (out_cc == "UP")) else 0
                dc_hit_oc: int | None = None
                if dc_dir in ("CALL", "PUT") and out_oc != "TIE":
                    dc_hit_oc = 1 if ((dc_dir == "CALL") == (out_oc == "UP")) else 0

                self._conn.execute(
                    """UPDATE chart_exhaustion_shadow_signals
                       SET next_open_price=?, exit_close_price=?, observed_slippage_bps=?,
                           outcome_close_to_close=?, hit_close_to_close=?,
                           outcome_open_to_close=?, hit_open_to_close=?,
                           dual_consensus_hit_c2c=?, dual_consensus_hit_o2c=?,
                           settled_at_ms=?
                       WHERE id=?""",
                    (
                        next_open,
                        exit_close,
                        round(slip_bps, 6) if slip_bps is not None else None,
                        out_cc,
                        hit_cc,
                        out_oc,
                        hit_oc,
                        dc_hit_cc,
                        dc_hit_oc,
                        now_ms,
                        int(row["id"]),
                    ),
                )
                settled += 1
                if self.online_loss_learner is not None:
                    basis_ms = int(row["basis_open_time_ms"]) if "basis_open_time_ms" in row.keys() and row["basis_open_time_ms"] is not None else 0
                    b_idx = by_idx.get(basis_ms)
                    learn_dir = dc_dir if (dc_dir in ("CALL", "PUT") and dc_hit_cc is not None) else direction
                    learn_hit = dc_hit_cc if (dc_dir in ("CALL", "PUT") and dc_hit_cc is not None) else hit_cc
                    learn_src = "dual_consensus_1m" if (dc_dir in ("CALL", "PUT") and dc_hit_cc is not None) else f"chart_exhaustion_{interval}"
                    if learn_dir in ("CALL", "PUT") and learn_hit in (0, 1):
                        fp = extract_causal_fingerprint(
                            candles, symbol=symbol, direction=learn_dir, basis_idx=b_idx
                        )
                        p_raw = float(row["p_up"]) if "p_up" in row.keys() and row["p_up"] is not None else None
                        self.online_loss_learner.record_closed_trade(
                            source=learn_src,
                            symbol=symbol,
                            domain=domain,
                            interval=interval,
                            direction=learn_dir,
                            won=(learn_hit == 1),
                            basis_open_time_ms=basis_ms,
                            settled_at_ms=now_ms,
                            fingerprint=fp,
                            p_up_raw=p_raw,
                        )

            last = candles[-1]
            basis_t = int(last["open_time_ms"])
            target_t = basis_t + int(step_ms)
            exists = self._conn.execute(
                """SELECT 1 FROM chart_exhaustion_shadow_signals
                   WHERE symbol=? AND domain=? AND interval=? AND target_open_time_ms=?""",
                (symbol, domain, interval, target_t),
            ).fetchone()

            if exists is None:
                consec_losses = self._causal_consec_losses(
                    symbol=symbol,
                    domain=domain,
                    interval=interval,
                    basis_open_time_ms=basis_t,
                )
                pred = predict_shadow_chart_signal(
                    candles,
                    interval=interval,
                    tau=self.tau,
                    min_train_bars=self.min_train_bars,
                    max_train_bars=self.max_train_bars,
                    consec_losses=consec_losses,
                )
                online_meta_p: float | None = None
                online_vetoed = 0
                online_veto_reason: str | None = None
                eval_dir = str(pred.get("dual_consensus_direction", "ABSTAIN"))
                if eval_dir not in ("CALL", "PUT"):
                    eval_dir = str(pred["direction"])
                if self.online_loss_learner is not None and eval_dir in ("CALL", "PUT"):
                    fp_now = extract_causal_fingerprint(
                        candles, symbol=symbol, direction=eval_dir, basis_idx=len(candles) - 1
                    )
                    ev_now = self.online_loss_learner.evaluate_signal(fp_now)
                    online_meta_p = float(ev_now["meta_reliability"])
                    online_vetoed = 1 if ev_now["vetoed"] else 0
                    online_veto_reason = ev_now["veto_reason"]
                self._conn.execute(
                    """INSERT OR IGNORE INTO chart_exhaustion_shadow_signals (
                           symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                           direction, p_up, confidence, tau, trained_samples, reason,
                           anti_loss_veto_reason, anti_loss_allowed, htf_trend_aligned,
                           dual_consensus_direction, dual_consensus_aligned,
                           dual_consensus_p_up_c2c, dual_consensus_p_up_o2c,
                           system_version, close_price_t, created_at_ms,
                           online_loss_meta_p, online_loss_vetoed, online_loss_veto_reason
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        symbol,
                        domain,
                        interval,
                        basis_t,
                        target_t,
                        str(pred["direction"]),
                        float(pred["p_up"]),
                        float(pred["confidence"]),
                        float(pred["tau"]),
                        int(pred.get("trained_samples", 0)),
                        str(pred["reason"]),
                        pred.get("anti_loss_veto_reason"),
                        1 if pred.get("anti_loss_allowed", True) else 0,
                        1 if pred.get("htf_trend_aligned", False) else 0,
                        str(pred.get("dual_consensus_direction", "ABSTAIN")),
                        1 if pred.get("dual_consensus_aligned", False) else 0,
                        float(pred.get("dual_consensus_p_up_c2c", 0.5)),
                        float(pred.get("dual_consensus_p_up_o2c", 0.5)),
                        str(pred.get("system_version", SHADOW_SYSTEM_VERSION)),
                        float(last["close"]),
                        now_ms,
                        online_meta_p,
                        online_vetoed,
                        online_veto_reason,
                    ),
                )
                inserted = 1

        return {"settled": settled, "inserted": inserted}

    def _fetch_all_rows(self) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(
                """SELECT * FROM chart_exhaustion_shadow_signals
                   ORDER BY basis_open_time_ms DESC, id DESC"""
            ).fetchall()

    def status(self, *, limit_recent: int = 25) -> dict[str, Any]:
        rows = self._fetch_all_rows()

        unfiltered = _build_scoreboard(rows)
        level1_filtered = _build_scoreboard(rows, require_anti_loss_allowed=True)
        htf_selective = _build_scoreboard(
            rows,
            require_anti_loss_allowed=True,
            require_htf_aligned=True,
        )

        veto_counts: dict[str, int] = {reason: 0 for reason in ALL_VETO_REASONS}
        for r in rows:
            vr = _row_str_or_none(r, "anti_loss_veto_reason")
            if vr:
                veto_counts[vr] = veto_counts.get(vr, 0) + 1

        symbols = sorted({str(r["symbol"]) for r in rows})
        by_symbol: dict[str, Any] = {}
        for sym in symbols:
            sym_rows = [r for r in rows if r["symbol"] == sym]
            by_symbol[sym] = {
                "overall": _summarize_rows(sym_rows),
                "level1_filtered": _summarize_rows(sym_rows, require_anti_loss_allowed=True),
                "htf_selective": _summarize_rows(
                    sym_rows,
                    require_anti_loss_allowed=True,
                    require_htf_aligned=True,
                ),
                "by_interval": {
                    iv: _summarize_rows([r for r in sym_rows if r["interval"] == iv])
                    for iv in SUPPORTED_INTERVALS
                },
            }

        recent = [
            {
                "id": int(r["id"]),
                "symbol": str(r["symbol"]),
                "domain": str(r["domain"]),
                "interval": str(r["interval"]),
                "basis_open_time_ms": int(r["basis_open_time_ms"]),
                "target_open_time_ms": int(r["target_open_time_ms"]),
                "direction": str(r["direction"]),
                "p_up": float(r["p_up"]),
                "confidence": float(r["confidence"]),
                "tau": float(r["tau"]),
                "trained_samples": int(r["trained_samples"]),
                "reason": str(r["reason"]),
                "anti_loss_allowed": bool(_row_int(r, "anti_loss_allowed", 1)),
                "anti_loss_veto_reason": _row_str_or_none(r, "anti_loss_veto_reason"),
                "htf_trend_aligned": bool(_row_int(r, "htf_trend_aligned", 0)),
                "close_price_t": float(r["close_price_t"]),
                "next_open_price": float(r["next_open_price"]) if r["next_open_price"] is not None else None,
                "exit_close_price": float(r["exit_close_price"]) if r["exit_close_price"] is not None else None,
                "observed_slippage_bps": (
                    float(r["observed_slippage_bps"]) if r["observed_slippage_bps"] is not None else None
                ),
                "outcome_close_to_close": r["outcome_close_to_close"],
                "hit_close_to_close": r["hit_close_to_close"],
                "outcome_open_to_close": r["outcome_open_to_close"],
                "hit_open_to_close": r["hit_open_to_close"],
                "settled_at_ms": r["settled_at_ms"],
            }
            for r in rows[: max(0, int(limit_recent))]
        ]

        return {
            **SHADOW_GUARDRAILS,
            "module": "chart_exhaustion_logit_shadow",
            "table": "chart_exhaustion_shadow_signals",
            "supported_intervals": list(SUPPORTED_INTERVALS),
            "tau": self.tau,
            "min_train_bars": self.min_train_bars,
            "feature_count": len(FEATURE_NAMES),
            "feature_names": list(FEATURE_NAMES),
            "level2_inversion_enabled": ANTI_LOSS_LEVEL2_INVERSION_ENABLED,
            "anti_loss_policy": {
                "level1_enabled": ANTI_LOSS_LEVEL1_ENABLED,
                "level2_inversion_enabled": ANTI_LOSS_LEVEL2_INVERSION_ENABLED,
                "level2_rejection_reason": ANTI_LOSS_LEVEL2_REJECTION_REASON,
                "rules": {
                    "1m": [
                        VETO_SHORT_AMPLITUDE_LT_6BP,
                        VETO_TAKER_ALIGNED_BREAKOUT,
                        VETO_HIGH_OPEN_GAP_GT_2BP,
                    ],
                    "15m": [VETO_TRENDING_ER_VR_REGIME, VETO_LOSS_CLUSTER_COOLDOWN],
                },
                "thresholds": {
                    "1m_min_atr_bps": MIN_ATR_BPS_1M,
                    "1m_max_open_gap_5bar_bps": ANTILOSS_1M_MAX_OPEN_GAP_5BAR_BPS,
                    "1m_breakout_taker_aligned_min": BREAKOUT_TAKER_ALIGNED_MIN,
                    "1m_breakout_body_ratio_min": BREAKOUT_BODY_RATIO_MIN,
                    "15m_trending_er14_min": TRENDING_ER14_MIN,
                    "15m_trending_vr4_min": TRENDING_VR4_MIN,
                    "15m_loss_cluster_consec_min": LOSS_CLUSTER_CONSEC_MIN,
                },
                "selective_tag": "htf_trend_aligned",
            },
            "total_rows": len(rows),
            "overall": unfiltered["overall"],
            "by_interval": unfiltered["by_interval"],
            "by_direction": {
                "CALL": _summarize_rows([r for r in rows if r["direction"] == "CALL"]),
                "PUT": _summarize_rows([r for r in rows if r["direction"] == "PUT"]),
            },
            "system_version": SHADOW_SYSTEM_VERSION,
            "dual_consensus_policy": {
                "enabled": True,
                "intervals": ["1m"],
                "tau_c2c": DUAL_CONSENSUS_TAU_C2C,
                "tau_o2c": DUAL_CONSENSUS_TAU_O2C,
                "l2": DUAL_CONSENSUS_L2,
                "regularize_bias": True,
                "feature_count": len(DUAL_CONSENSUS_FEATURE_NAMES),
            },
            "unfiltered_scoreboard": unfiltered,
            "level1_filtered_scoreboard": level1_filtered,
            "htf_selective_scoreboard": htf_selective,
            "dual_consensus_scoreboard": _summarize_dual_consensus_rows(rows),
            "anti_loss_veto_counts_by_reason": veto_counts,
            "by_symbol": by_symbol,
            "recent_signals": recent,
        }

    def compact_summary(self) -> dict[str, Any]:
        """Compact summary embedded into GET /api/shadow/status."""
        st = self.status(limit_recent=0)
        ov = st["overall"]
        l1 = st["level1_filtered_scoreboard"]["overall"]
        htf = st["htf_selective_scoreboard"]["overall"]
        return {
            "status": STATUS_LABEL,
            "module": st["module"],
            "supported_intervals": st["supported_intervals"],
            "tau": st["tau"],
            "level2_inversion_enabled": ANTI_LOSS_LEVEL2_INVERSION_ENABLED,
            "n": ov["n"],
            "hit_rate": ov["hit_rate"],
            "wilson_lcb_95": ov["wilson_lcb_95"],
            "ev_85": ov["ev_85"],
            "ev_88": ov["ev_88"],
            "avg_observed_slippage_bps": ov["avg_observed_slippage_bps"],
            "pending": ov["pending"],
            "abstained": ov["abstained"],
            "level1_filtered": {
                "n": l1["n"],
                "hit_rate": l1["hit_rate"],
                "wilson_lcb_95": l1["wilson_lcb_95"],
                "ev_85": l1["ev_85"],
                "vetoed": l1["vetoed"],
            },
            "htf_selective": {
                "n": htf["n"],
                "hit_rate": htf["hit_rate"],
                "wilson_lcb_95": htf["wilson_lcb_95"],
                "ev_85": htf["ev_85"],
            },
            "anti_loss_veto_counts_by_reason": st["anti_loss_veto_counts_by_reason"],
            "by_interval": {
                iv: {
                    "n": st["by_interval"][iv]["n"],
                    "hit_rate": st["by_interval"][iv]["hit_rate"],
                    "wilson_lcb_95": st["by_interval"][iv]["wilson_lcb_95"],
                    "ev_85": st["by_interval"][iv]["ev_85"],
                    "ev_88": st["by_interval"][iv]["ev_88"],
                    "open_to_close_hit_rate": st["by_interval"][iv]["open_to_close_hit_rate"],
                    "avg_observed_slippage_bps": st["by_interval"][iv]["avg_observed_slippage_bps"],
                    "CALL": {
                        "n": st["by_interval"][iv]["by_direction"]["CALL"]["n"],
                        "hit_rate": st["by_interval"][iv]["by_direction"]["CALL"]["hit_rate"],
                    },
                    "PUT": {
                        "n": st["by_interval"][iv]["by_direction"]["PUT"]["n"],
                        "hit_rate": st["by_interval"][iv]["by_direction"]["PUT"]["hit_rate"],
                    },
                }
                for iv in SUPPORTED_INTERVALS
            },
            "DECISION": DECISION,
            "REAL_ORDERS": REAL_ORDERS,
        }

    summary = compact_summary
