"""24/7 Autonomous Shadow Champion-vs-Challenger Auto-Optimizer (Zero Cost, Zero Leakage).

Design & Governance Invariants:
- shadow_only = True
- predictive_influence_authorized = False
- can_override_operational_contract = False
- can_change_decision_from_aguardar = False
- DECISION = "AGUARDAR", REAL_ORDERS = 0, synthetic_data = False, cost = "R$ 0"
- Strict domain isolation: CRYPTO_SPOT, XGLOBAL_OTC, TITAN_STORE NEVER mix.
- Strict asset isolation: every asset's time series is split, calibrated, and evaluated
  without cross-asset contamination, across ALL real assets (no 1-asset or 10-asset cap).
- Purged chronological walk-forward split (60% train / purge gap / 40% OOS):
  probability calibration (temperature scaling) is fit STRICTLY on the train split and
  never sees purge or out-of-sample candles.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import sqlite3
import threading
import time
from statistics import NormalDist
from typing import Any

from .safety import REAL_ORDERS

DECISION = "AGUARDAR"
SHADOW_UP = "SHADOW_UP"
SHADOW_DOWN = "SHADOW_DOWN"
SHADOW_ABSTAIN = "SHADOW_ABSTAIN"

MIN_HISTORY = 12
LOOKBACK = 60
PURGE_GAP_BARS = 5
TRAIN_RATIO = 0.60
MIN_SERIES_CANDLES = 30
MIN_DOMAIN_CANDLES = 120
MIN_OOS_DIRECTIONAL_N = 40
ANTI_REPEAT_NEW_CANDLES = 200
AUTO_OPT_INTERVAL_MS = 10 * 60 * 1000
AUTO_OPT_NEW_CANDLES = 50
DEFAULT_MAX_CANDIDATES = 12
CYCLE_TIME_BUDGET_S = 1.5
# Absolute ceiling for one cycle when guaranteed fair slices (every timeframe with
# closed candles + the per-asset slice) need to finish their minimum evaluation
# after the soft budget expired. Keeps the off-loop cycle strictly bounded.
CYCLE_HARD_CAP_S = 2.5
MIN_SLICE_EVALUATIONS = 1
MIN_ASSETS_PER_CYCLE = 2
ASSET_SLICE_RESERVE_FRACTION = 0.25

PROB_SHRINKAGE_GRID: tuple[float, ...] = (0.35, 0.50, 0.65, 0.80, 1.0)
MIN_CONFIDENCE_GRID: tuple[float, ...] = (0.53, 0.56, 0.59, 0.62, 0.66)
REGIME_FILTER_GRID: tuple[str, ...] = (
    "none",
    "skip_low_vol_chop",
    "trend_aligned_only",
    "mean_reversion_extremes",
)
MAX_CONSECUTIVE_LOSSES_GRID: tuple[int, ...] = (2, 3, 4)
COOLDOWN_BARS_GRID: tuple[int, ...] = (2, 4, 6)
SIGNAL_MODE_GRID: tuple[str, ...] = (
    "baseline",
    "momentum_ema",
    "mean_reversion_rsi",
    "hybrid_regime",
    "mean_reversion_exhaustion",
    "mtf_aligned",
)
# Challenger-only mode, appended to the catalog AFTER the legacy stride ordering so
# every pre-existing candidate keeps its exact catalog position.
WICK_REJECTION_SIGNAL_MODE = "wick_rejection_exhaustion"
MIN_WICK_RATIO_GRID: tuple[float, ...] = (0.35, 0.45, 0.55)
PLATT_SIGNAL_MODES = frozenset({"mean_reversion_exhaustion", "mtf_aligned"})
PAYOUT_85 = 0.85
# Economic gate (shadow labeling only; does not change promotion or operational decisions).
# Binary payout breakeven: WR* = 1 / (1 + payout). At 85% payout this is 1/1.85 ≈ 0.540540...
DEFAULT_ECONOMIC_PAYOUT = PAYOUT_85
MIN_ECONOMIC_OOS_N = 100
ECONOMIC_GATE_ALPHA = 0.05
VALIDATION_STATUS_UNVALIDATED = "CANDIDATE_UNVALIDATED"
VALIDATION_STATUS_ECONOMIC = "ECONOMICALLY_VALIDATED"
REASON_BELOW_BREAKEVEN_LCB = "BELOW_BREAKEVEN_LCB"
REASON_INSUFFICIENT_ECONOMIC_SAMPLE = "INSUFFICIENT_ECONOMIC_SAMPLE"
REASON_BELOW_MULTIPLE_TESTING_LCB = "BELOW_MULTIPLE_TESTING_LCB"
REASON_ECONOMIC_GATE_PASS = "ECONOMIC_GATE_PASS"
MULTIPLE_TESTING_METHOD = "SIDAK_TWO_SIDED_WILSON"
_NORMAL = NormalDist()

_TEMPERATURE_GRID: tuple[float, ...] = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)

BASELINE_CONFIG: dict[str, Any] = {
    "signal_mode": "baseline",
    "prob_shrinkage": 1.0,
    "min_confidence": 0.52,
    "regime_filter": "none",
    "max_consecutive_losses": 3,
    "cooldown_bars": 2,
}

OPTIMIZER_SCHEMA = """
CREATE TABLE IF NOT EXISTS shadow_optimizer_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  domain TEXT NOT NULL,
  scope TEXT NOT NULL DEFAULT 'DOMAIN',
  symbol TEXT NOT NULL DEFAULT '',
  config_hash TEXT NOT NULL,
  config_json TEXT NOT NULL,
  status TEXT NOT NULL,
  reason TEXT NOT NULL,
  train_n INTEGER NOT NULL,
  oos_n INTEGER NOT NULL,
  oos_directional_n INTEGER NOT NULL,
  oos_hit_rate REAL,
  oos_brier REAL,
  oos_ece REAL,
  oos_abstain_rate REAL,
  oos_anti_loss_triggers INTEGER NOT NULL DEFAULT 0,
  domain_candle_count INTEGER NOT NULL DEFAULT 0,
  cycle_latency_ms REAL NOT NULL DEFAULT 0.0,
  created_at_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shadow_opt_runs_lookup
  ON shadow_optimizer_runs (domain, scope, symbol, config_hash, created_at_ms DESC);

CREATE TABLE IF NOT EXISTS shadow_champions (
  domain TEXT PRIMARY KEY,
  config_hash TEXT NOT NULL,
  config_json TEXT NOT NULL,
  oos_brier REAL,
  oos_ece REAL,
  oos_hit_rate REAL,
  oos_directional_n INTEGER NOT NULL,
  oos_abstain_rate REAL,
  oos_anti_loss_triggers INTEGER NOT NULL DEFAULT 0,
  domain_candle_count INTEGER NOT NULL DEFAULT 0,
  updated_at_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS shadow_asset_champions (
  domain TEXT NOT NULL,
  symbol TEXT NOT NULL,
  config_hash TEXT NOT NULL,
  config_json TEXT NOT NULL,
  oos_brier REAL,
  oos_ece REAL,
  oos_hit_rate REAL,
  oos_directional_n INTEGER NOT NULL,
  oos_abstain_rate REAL,
  oos_anti_loss_triggers INTEGER NOT NULL DEFAULT 0,
  asset_candle_count INTEGER NOT NULL DEFAULT 0,
  updated_at_ms INTEGER NOT NULL,
  PRIMARY KEY (domain, symbol)
);

CREATE TABLE IF NOT EXISTS shadow_timeframe_champions (
  domain TEXT NOT NULL,
  interval TEXT NOT NULL,
  config_hash TEXT NOT NULL,
  config_json TEXT NOT NULL,
  oos_brier REAL,
  oos_ece REAL,
  oos_hit_rate REAL,
  oos_directional_n INTEGER NOT NULL,
  oos_hits INTEGER,
  oos_wilson_lcb_95 REAL,
  oos_ev_at_85_payout REAL,
  oos_abstain_rate REAL,
  oos_anti_loss_triggers INTEGER NOT NULL DEFAULT 0,
  candle_count INTEGER NOT NULL DEFAULT 0,
  updated_at_ms INTEGER NOT NULL,
  PRIMARY KEY (domain, interval)
);

CREATE TABLE IF NOT EXISTS shadow_optimizer_schedule (
  key TEXT PRIMARY KEY,
  cursor INTEGER NOT NULL DEFAULT 0,
  updated_at_ms INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS shadow_champion_live_scorecard (
  domain TEXT NOT NULL,
  scope TEXT NOT NULL,
  scope_key TEXT NOT NULL,
  config_hash TEXT NOT NULL,
  promoted_at_ms INTEGER NOT NULL,
  live_hits INTEGER NOT NULL DEFAULT 0,
  live_losses INTEGER NOT NULL DEFAULT 0,
  live_total INTEGER NOT NULL DEFAULT 0,
  live_hit_rate REAL,
  live_wilson_lcb_95 REAL,
  live_wilson_ucb_95 REAL,
  live_ev_at_85_payout REAL,
  demoted INTEGER NOT NULL DEFAULT 0,
  demoted_reason TEXT,
  demoted_at_ms INTEGER,
  updated_at_ms INTEGER NOT NULL,
  PRIMARY KEY (domain, scope, scope_key, config_hash)
);
"""

LIVE_DEMOTION_MIN_N = 20
LIVE_DEMOTION_MAX_HIT_RATE = 0.50
LIVE_DEMOTION_BREAKEVEN_UCB = 1.0 / (1.0 + PAYOUT_85)


def safety_flags() -> dict[str, Any]:
    return {
        "shadow_only": True,
        "predictive_influence_authorized": False,
        "can_override_operational_contract": False,
        "can_change_decision_from_aguardar": False,
        "DECISION": DECISION,
        "decision": DECISION,
        "REAL_ORDERS": REAL_ORDERS,
        "real_orders": REAL_ORDERS,
        "synthetic_data": False,
        "cost": "R$ 0",
    }


def config_hash(cfg: dict[str, Any]) -> str:
    canonical = json.dumps(cfg, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _clamp_prob(p: float) -> float:
    return max(1e-4, min(1.0 - 1e-4, float(p)))


def _logit(p: float) -> float:
    pc = _clamp_prob(p)
    return math.log(pc / (1.0 - pc))


def _sigmoid(x: float) -> float:
    xc = max(-12.0, min(12.0, float(x)))
    return 1.0 / (1.0 + math.exp(-xc))



def wilson_lcb_95(hits: int, n: int, z: float = 1.959963984540054) -> float | None:
    if n <= 0:
        return None
    p = hits / n
    denom = 1.0 + (z * z) / n
    center = p + (z * z) / (2.0 * n)
    margin = z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)
    return max(0.0, (center - margin) / denom)


def wilson_ucb_95(hits: int, n: int, z: float = 1.959963984540054) -> float | None:
    if n <= 0:
        return None
    p = hits / n
    denom = 1.0 + (z * z) / n
    center = p + (z * z) / (2.0 * n)
    margin = z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)
    return min(1.0, (center + margin) / denom)


def ev_at_85_payout(hit_rate: float | None) -> float | None:
    if hit_rate is None:
        return None
    return float(hit_rate) * PAYOUT_85 - (1.0 - float(hit_rate))


def breakeven_hit_rate(payout: float = DEFAULT_ECONOMIC_PAYOUT) -> float:
    """Hit-rate that zeros EV for a binary contract with the given payout.

    payout is the net profit fraction on a win (0.85 = 85%). A loss forfeits 1 unit.
    EV = payout * WR - (1 - WR) = 0  =>  WR = 1 / (1 + payout).
    """
    p = float(payout)
    if p <= 0.0:
        return 1.0
    return 1.0 / (1.0 + p)


def sidak_familywise_z(trials: int, alpha: float = ECONOMIC_GATE_ALPHA) -> float:
    """Two-sided Šidák z controlling family-wise error rate `alpha` over `trials` tests.

    Šidák (independent tests): alpha_sidak = 1 - (1 - alpha) ** (1 / m)
    z = Phi^{-1}(1 - alpha_sidak / 2)

    Bonferroni alternative (slightly more conservative): alpha_bonf = alpha / m.
    When m = 1, Šidák recovers the usual two-sided 95% z (~1.95996).
    """
    m = max(1, int(trials))
    a = min(max(float(alpha), 1e-16), 1.0 - 1e-16)
    alpha_sidak = 1.0 - (1.0 - a) ** (1.0 / m)
    alpha_sidak = min(max(alpha_sidak, 1e-16), 1.0 - 1e-16)
    return float(_NORMAL.inv_cdf(1.0 - alpha_sidak / 2.0))


def bonferroni_familywise_z(trials: int, alpha: float = ECONOMIC_GATE_ALPHA) -> float:
    """Two-sided Bonferroni z: alpha_bonf = alpha / m. Documented companion to Šidák."""
    m = max(1, int(trials))
    a = min(max(float(alpha), 1e-16), 1.0 - 1e-16)
    alpha_bonf = min(max(a / m, 1e-16), 1.0 - 1e-16)
    return float(_NORMAL.inv_cdf(1.0 - alpha_bonf / 2.0))


def resolve_oos_hits(hits: int | None, hit_rate: float | None, n: int) -> int | None:
    if hits is not None:
        return max(0, min(int(hits), int(n))) if n > 0 else int(hits)
    if hit_rate is not None and n > 0:
        return max(0, min(int(round(float(hit_rate) * n)), int(n)))
    return None


def annotate_champion_economic_gate(
    *,
    hits: int | None,
    n: int,
    hit_rate: float | None,
    trials: int,
    stored_wilson: float | None = None,
    payout: float = DEFAULT_ECONOMIC_PAYOUT,
    min_n: int = MIN_ECONOMIC_OOS_N,
) -> dict[str, Any]:
    """Shadow-only economic labels for one champion. Never mutates promotion state."""
    n = int(n or 0)
    trials = max(1, int(trials or 1))
    be = breakeven_hit_rate(payout)
    resolved_hits = resolve_oos_hits(hits, hit_rate, n)
    lcb = stored_wilson
    if lcb is None and resolved_hits is not None and n > 0:
        lcb = wilson_lcb_95(resolved_hits, n)
    z_adj = sidak_familywise_z(trials)
    lcb_adj = None
    if resolved_hits is not None and n > 0:
        lcb_adj = wilson_lcb_95(resolved_hits, n, z=z_adj)
    economically_validated = bool(
        n >= int(min_n) and lcb is not None and float(lcb) >= be
    )
    multiple_testing_adjusted_pass = bool(
        n >= int(min_n) and lcb_adj is not None and float(lcb_adj) >= be
    )
    if n < int(min_n):
        label_reason = REASON_INSUFFICIENT_ECONOMIC_SAMPLE
    elif lcb is None or float(lcb) < be:
        label_reason = REASON_BELOW_BREAKEVEN_LCB
    elif not multiple_testing_adjusted_pass:
        label_reason = REASON_BELOW_MULTIPLE_TESTING_LCB
    else:
        label_reason = REASON_ECONOMIC_GATE_PASS
    return {
        "oos_hits": resolved_hits,
        "oos_wilson_lcb_95": lcb,
        "wilson_lcb_95": lcb,
        "breakeven_hit_rate": be,
        "economic_payout": float(payout),
        "min_economic_oos_n": int(min_n),
        "economically_validated": economically_validated,
        "multiple_testing_trials": trials,
        "multiple_testing_method": MULTIPLE_TESTING_METHOD,
        "multiple_testing_z": z_adj,
        "oos_wilson_lcb_95_multiple_testing": lcb_adj,
        "multiple_testing_adjusted_lcb_95": lcb_adj,
        "multiple_testing_adjusted_pass": multiple_testing_adjusted_pass,
        "validation_status": (
            VALIDATION_STATUS_ECONOMIC if economically_validated else VALIDATION_STATUS_UNVALIDATED
        ),
        "economic_gate_reason": label_reason,
        "below_breakeven_lcb": bool(lcb is None or float(lcb) < be),
    }


def _interval_ms(interval: str) -> int:
    raw = str(interval or "1m").strip().lower()
    units = {"s": 1_000, "m": 60_000, "h": 3_600_000, "d": 86_400_000}
    if raw and raw[-1] in units:
        try:
            return max(1_000, int(raw[:-1]) * units[raw[-1]])
        except ValueError:
            return 60_000
    return 60_000


def fit_platt(scores: list[float], labels: list[float]) -> tuple[float, float]:
    """Platt scaling (a, b) fit strictly on the provided train scores."""
    if len(scores) < 20 or len(set(labels)) < 2:
        return 1.0, 0.0
    a, b = 0.0, 0.0
    lr = 0.1
    l2 = 1.0
    n = len(scores)
    clipped = [max(-5.0, min(5.0, float(s))) for s in scores]
    for _ in range(120):
        ga = 0.0
        gb = 0.0
        for s, y in zip(clipped, labels):
            p = _sigmoid(a * s + b)
            err = p - y
            ga += err * s
            gb += err
        a -= lr * (ga / n + l2 * a / n)
        b -= lr * (gb / n)
    return float(a), float(b)


def apply_platt(score: float, a: float, b: float, prob_shrinkage: float) -> float:
    z = a * max(-5.0, min(5.0, float(score))) + b
    p = _sigmoid(z)
    return _clamp_prob(0.5 + float(prob_shrinkage) * (p - 0.5))


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = max(0.0, min(1.0, q)) * (len(ordered) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac

def classify_causal_context(closes: list[float]) -> tuple[str, str]:
    """Purely causal regime + volatility bucket using ONLY closes up to current bar.

    Returns (regime, volatility_bucket):
      - regime in {"TREND_UP", "TREND_DOWN", "LOW_VOL_CHOP", "RANGING", "HIGH_VOL_EXTREME"}
      - volatility_bucket in {"LOW", "MEDIUM", "HIGH"}
    """
    n = len(closes)
    if n < MIN_HISTORY:
        return "RANGING", "MEDIUM"
    window = closes[-LOOKBACK:]
    rets = [window[i] - window[i - 1] for i in range(1, len(window))]
    abs_rets = [abs(r) for r in rets]
    mean_abs = sum(abs_rets) / max(1, len(abs_rets))
    if mean_abs <= 0.0:
        return "LOW_VOL_CHOP", "LOW"

    recent_abs = sum(abs_rets[-5:]) / max(1, min(5, len(abs_rets)))
    vol_ratio = recent_abs / mean_abs
    if vol_ratio < 0.72:
        vol_bucket = "LOW"
    elif vol_ratio > 1.35:
        vol_bucket = "HIGH"
    else:
        vol_bucket = "MEDIUM"

    net_move = window[-1] - window[max(0, len(window) - 10)]
    path_len = sum(abs_rets[-9:]) if len(abs_rets) >= 9 else sum(abs_rets)
    efficiency = abs(net_move) / path_len if path_len > 0 else 0.0

    if vol_bucket == "LOW" and efficiency < 0.30:
        return "LOW_VOL_CHOP", vol_bucket
    if vol_bucket == "HIGH" and efficiency < 0.35:
        return "HIGH_VOL_EXTREME", vol_bucket
    if efficiency >= 0.42:
        return ("TREND_UP" if net_move > 0 else "TREND_DOWN"), vol_bucket
    return "RANGING", vol_bucket


def _precompute_series_features(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Precompute purely causal per-bar features ONCE per asset series."""
    n = len(candles)
    closes = [float(c["close"]) for c in candles]
    opens = [float(c.get("open", c["close"])) for c in candles]
    highs = [float(c.get("high", c["close"])) for c in candles]
    lows = [float(c.get("low", c["close"])) for c in candles]
    feats: list[dict[str, Any]] = []
    streak_dir = 0
    streak_len = 0

    ema_fast = closes[0] if closes else 0.0
    ema_slow = closes[0] if closes else 0.0
    alpha_fast = 2.0 / (5.0 + 1.0)
    alpha_slow = 2.0 / (15.0 + 1.0)

    for i in range(n):
        c = closes[i]
        bar_dir = 1 if closes[i] > opens[i] else (-1 if closes[i] < opens[i] else 0)
        if bar_dir == 0:
            streak_dir = 0
            streak_len = 0
        elif bar_dir == streak_dir:
            streak_len += 1
        else:
            streak_dir = bar_dir
            streak_len = 1
        if i == 0:
            ema_fast = c
            ema_slow = c
        else:
            ema_fast = alpha_fast * c + (1.0 - alpha_fast) * ema_fast
            ema_slow = alpha_slow * c + (1.0 - alpha_slow) * ema_slow

        if i < MIN_HISTORY - 1:
            feats.append({"ready": False})
            continue

        start = max(0, i - LOOKBACK)
        sub = closes[start : i + 1]
        rets = [sub[j] - sub[j - 1] for j in range(1, len(sub))]
        scale = sum(abs(r) for r in rets) / max(1, len(rets))
        if scale <= 0.0:
            feats.append({"ready": False})
            continue

        mom3 = sum(rets[-3:]) / scale
        rev5 = -(sub[-1] - sub[-6]) / scale
        baseline_score = 0.6 * mom3 + 0.4 * rev5

        ema_spread = (ema_fast - ema_slow) / scale
        mom_ema_score = 0.65 * ema_spread + 0.35 * mom3

        rsi_rets = rets[-14:]
        gains = sum(r for r in rsi_rets if r > 0.0) / max(1, len(rsi_rets))
        losses = sum(-r for r in rsi_rets if r < 0.0) / max(1, len(rsi_rets))
        if losses <= 0.0 and gains <= 0.0:
            rsi = 50.0
        elif losses <= 0.0:
            rsi = 100.0
        else:
            rs = gains / losses
            rsi = 100.0 - (100.0 / (1.0 + rs))
        rsi_rev_score = ((50.0 - rsi) / 18.0) * 0.6 + rev5 * 0.4

        regime, vol_bucket = classify_causal_context(sub)
        if regime in ("TREND_UP", "TREND_DOWN"):
            hybrid_score = mom_ema_score
        elif regime == "HIGH_VOL_EXTREME":
            hybrid_score = rsi_rev_score
        else:
            hybrid_score = 0.5 * baseline_score + 0.5 * rsi_rev_score

        outcome: str | None = None
        if i + 1 < n:
            nxt = closes[i + 1]
            if nxt > c:
                outcome = "UP"
            elif nxt < c:
                outcome = "DOWN"
            else:
                outcome = "TIE"

        rsi7_rets = rets[-7:]
        g7 = sum(r for r in rsi7_rets if r > 0.0) / max(1, len(rsi7_rets))
        l7 = sum(-r for r in rsi7_rets if r < 0.0) / max(1, len(rsi7_rets))
        if l7 <= 0.0 and g7 <= 0.0:
            rsi7 = 50.0
        elif l7 <= 0.0:
            rsi7 = 100.0
        else:
            rsi7 = 100.0 - (100.0 / (1.0 + g7 / l7))

        win20 = closes[max(0, i - 19) : i + 1]
        mu20 = sum(win20) / max(1, len(win20))
        var20 = sum((x - mu20) ** 2 for x in win20) / max(1, len(win20))
        sd20 = math.sqrt(var20)
        bb_z = (closes[i] - mu20) / sd20 if sd20 > 1e-12 else 0.0

        rng = highs[i] - lows[i]
        upper_wick = highs[i] - max(opens[i], closes[i])
        lower_wick = min(opens[i], closes[i]) - lows[i]
        if rng > 1e-12:
            upper_wick_ratio = upper_wick / rng
            lower_wick_ratio = lower_wick / rng
        else:
            upper_wick_ratio = 0.0
            lower_wick_ratio = 0.0

        exhaustion_score = (50.0 - rsi7) / 25.0 - 0.65 * max(-3.0, min(3.0, bb_z))
        if streak_len >= 2:
            exhaustion_score += -0.45 * streak_dir * min(streak_len, 4) / 2.0
        if lower_wick_ratio >= 0.45:
            exhaustion_score += 0.5
        if upper_wick_ratio >= 0.45:
            exhaustion_score -= 0.5

        interval = str(candles[i].get("interval") or "1m")
        open_time_ms = int(candles[i].get("open_time_ms") or 0)
        basis_close_ms = open_time_ms + _interval_ms(interval)

        feats.append(
            {
                "ready": True,
                "interval": interval,
                "open_time_ms": open_time_ms,
                "basis_close_ms": basis_close_ms,
                "exhaustion_score": exhaustion_score,
                "exhaustion_p": _sigmoid(max(-6.0, min(6.0, exhaustion_score)) / 2.0),
                "streak_len": streak_len,
                "streak_dir": streak_dir,
                "htf5_dir": 0,
                "htf15_dir": 0,
                "htf5_available": False,
                "htf15_available": False,
                "baseline_p": _sigmoid(max(-6.0, min(6.0, baseline_score)) / 2.0),
                "momentum_ema_p": _sigmoid(max(-6.0, min(6.0, mom_ema_score)) / 2.0),
                "mean_reversion_rsi_p": _sigmoid(max(-6.0, min(6.0, rsi_rev_score)) / 2.0),
                "hybrid_regime_p": _sigmoid(max(-6.0, min(6.0, hybrid_score)) / 2.0),
                "regime": regime,
                "vol_bucket": vol_bucket,
                "rsi": rsi,
                "rsi7": rsi7,
                "bb_z": bb_z,
                "upper_wick_ratio": upper_wick_ratio,
                "lower_wick_ratio": lower_wick_ratio,
                "outcome": outcome,
            }
        )
    return feats


def wick_rejection_direction(feat: dict[str, Any], min_wick_ratio: float) -> str | None:
    """Strictly causal wick-rejection exhaustion signal on the CLOSED signal candle.

    Requires BOTH overextension AND a rejection wick confirmation:
      - CALL (SHADOW_UP): oversold/down-exhaustion (RSI7 <= 30, Bollinger z <= -1.5, or
        >= 3 consecutive down candles) AND lower_wick_ratio >= min_wick_ratio.
      - PUT (SHADOW_DOWN): overbought/up-exhaustion (RSI7 >= 70, Bollinger z >= +1.5, or
        >= 3 consecutive up candles) AND upper_wick_ratio >= min_wick_ratio.
    Uses only features of the current closed candle. Returns None => abstain.
    """
    if not feat.get("ready"):
        return None
    rsi7 = float(feat.get("rsi7", 50.0))
    bb_z = float(feat.get("bb_z", 0.0))
    streak_len = int(feat.get("streak_len", 0) or 0)
    streak_dir = int(feat.get("streak_dir", 0) or 0)
    upper = float(feat.get("upper_wick_ratio", 0.0) or 0.0)
    lower = float(feat.get("lower_wick_ratio", 0.0) or 0.0)
    thr = float(min_wick_ratio)

    down_exhaustion = rsi7 <= 30.0 or bb_z <= -1.5 or (streak_dir < 0 and streak_len >= 3)
    up_exhaustion = rsi7 >= 70.0 or bb_z >= 1.5 or (streak_dir > 0 and streak_len >= 3)
    call = down_exhaustion and lower >= thr
    put = up_exhaustion and upper >= thr
    if call and not put:
        return SHADOW_UP
    if put and not call:
        return SHADOW_DOWN
    return None


def _raw_score_for_mode(feat: dict[str, Any], signal_mode: str) -> float:
    if signal_mode in ("mean_reversion_exhaustion", WICK_REJECTION_SIGNAL_MODE):
        return float(feat.get("exhaustion_score") or 0.0)
    return _logit(_raw_prob_for_mode(feat, signal_mode))


def _mtf_gate_abstain(feat: dict[str, Any], direction: str) -> bool:
    """Causal HTF alignment gate. True means abstain.

    1m requires both closed 5m and 15m trends aligned with the 1m direction.
    5m requires closed 15m alignment. 15m has no higher fuel timeframe, so abstains.
    Missing HTF context abstains (never invents alignment).
    """
    interval = str(feat.get("interval") or "1m")
    pdir = 1 if direction == SHADOW_UP else -1
    if interval == "1m":
        if not feat.get("htf5_available") or not feat.get("htf15_available"):
            return True
        return not (int(feat.get("htf5_dir") or 0) == pdir and int(feat.get("htf15_dir") or 0) == pdir)
    if interval == "5m":
        if not feat.get("htf15_available"):
            return True
        return int(feat.get("htf15_dir") or 0) != pdir
    return True


def _raw_prob_for_mode(feat: dict[str, Any], signal_mode: str) -> float:
    if signal_mode in ("mean_reversion_exhaustion", WICK_REJECTION_SIGNAL_MODE):
        return float(feat.get("exhaustion_p") or 0.5)
    if signal_mode == "momentum_ema":
        return float(feat["momentum_ema_p"])
    if signal_mode == "mean_reversion_rsi":
        return float(feat["mean_reversion_rsi_p"])
    if signal_mode == "hybrid_regime":
        return float(feat["hybrid_regime_p"])
    return float(feat["baseline_p"])


def fit_train_temperature(
    train_pairs: list[tuple[float, float]],
    prob_shrinkage: float,
) -> float:
    """Fit 1D temperature strictly on train split (p_raw, y in {0,1}) to minimize Brier."""
    if not train_pairs:
        return 1.0
    best_temp = 1.0
    best_brier = float("inf")
    for temp in _TEMPERATURE_GRID:
        total = 0.0
        for p_raw, y in train_pairs:
            p_t = _sigmoid(_logit(p_raw) / temp)
            p_cal = 0.5 + prob_shrinkage * (p_t - 0.5)
            diff = p_cal - y
            total += diff * diff
        brier = total / len(train_pairs)
        if brier < best_brier - 1e-12:
            best_brier = brier
            best_temp = temp
    return best_temp


def _apply_calibration(p_raw: float, temp: float, prob_shrinkage: float) -> float:
    p_t = _sigmoid(_logit(p_raw) / temp)
    return _clamp_prob(0.5 + prob_shrinkage * (p_t - 0.5))


def _passes_regime_filter(feat: dict[str, Any], regime_filter: str, direction: str) -> bool:
    regime = feat["regime"]
    if regime_filter == "none":
        return True
    if regime_filter == "skip_low_vol_chop":
        return regime != "LOW_VOL_CHOP"
    if regime_filter == "trend_aligned_only":
        if regime == "TREND_UP":
            return direction == SHADOW_UP
        if regime == "TREND_DOWN":
            return direction == SHADOW_DOWN
        return False
    if regime_filter == "mean_reversion_extremes":
        rsi = float(feat["rsi"])
        if direction == SHADOW_UP:
            return rsi <= 42.0 or regime == "HIGH_VOL_EXTREME"
        if direction == SHADOW_DOWN:
            return rsi >= 58.0 or regime == "HIGH_VOL_EXTREME"
        return False
    return True


def _compute_brier_ece(samples: list[tuple[float, float]]) -> tuple[float | None, float | None]:
    if not samples:
        return None, None
    n = len(samples)
    brier = sum((p - y) ** 2 for p, y in samples) / n
    bins: dict[int, list[tuple[float, float]]] = {}
    for p, y in samples:
        bins.setdefault(min(9, max(0, int(p * 10))), []).append((p, y))
    ece = sum(
        abs(sum(p for p, _ in b) / len(b) - sum(y for _, y in b) / len(b)) * len(b)
        for b in bins.values()
    ) / n
    return brier, ece


def _split_bounds(n: int) -> tuple[int, int]:
    """Chronological split bounds: train uses indices [0, train_end-1], OOS uses [oos_start, n-2]."""
    train_end = int(n * TRAIN_RATIO)
    purge = min(PURGE_GAP_BARS, max(2, n // 20))
    oos_start = train_end + purge
    return train_end, oos_start



def _htf_trend_lookup(candles: list[dict[str, Any]], interval: str) -> list[tuple[int, int]]:
    """Return (close_time_ms, trend_dir) using only that HTF candle and earlier HTF candles."""
    if not candles:
        return []
    closes = [float(c["close"]) for c in candles]
    step = _interval_ms(interval)
    e9 = closes[0]
    e21 = closes[0]
    a9 = 2.0 / 10.0
    a21 = 2.0 / 22.0
    out: list[tuple[int, int]] = []
    for i, c in enumerate(candles):
        px = closes[i]
        if i == 0:
            e9 = px
            e21 = px
        else:
            e9 = a9 * px + (1.0 - a9) * e9
            e21 = a21 * px + (1.0 - a21) * e21
        if i < 21:
            tdir = 0
        else:
            spread = (e9 - e21) / max(px, 1e-12) * 10_000.0
            if spread > 1.5 and px > e9:
                tdir = 1
            elif spread < -1.5 and px < e9:
                tdir = -1
            else:
                tdir = 0
        close_ms = int(c["open_time_ms"]) + step
        out.append((close_ms, tdir))
    return out


def _causal_htf_dir(lookup: list[tuple[int, int]], basis_close_ms: int) -> tuple[int, bool]:
    best = -1
    lo, hi = 0, len(lookup) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if lookup[mid][0] <= basis_close_ms:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    if best < 0:
        return 0, False
    return lookup[best][1], True


def attach_causal_htf(
    feats: list[dict[str, Any]],
    *,
    interval: str,
    htf5: list[dict[str, Any]] | None,
    htf15: list[dict[str, Any]] | None,
) -> None:
    """Attach higher-timeframe trend using ONLY HTF candles already closed at the basis close."""
    look5 = _htf_trend_lookup(htf5 or [], "5m") if interval == "1m" else []
    look15 = _htf_trend_lookup(htf15 or [], "15m") if interval in ("1m", "5m") else []
    for f in feats:
        if not f.get("ready"):
            continue
        basis = int(f.get("basis_close_ms") or 0)
        if interval == "1m":
            d5, ok5 = _causal_htf_dir(look5, basis)
            d15, ok15 = _causal_htf_dir(look15, basis)
            f["htf5_dir"] = d5
            f["htf5_available"] = ok5
            f["htf15_dir"] = d15
            f["htf15_available"] = ok15
        elif interval == "5m":
            d15, ok15 = _causal_htf_dir(look15, basis)
            f["htf15_dir"] = d15
            f["htf15_available"] = ok15


def evaluate_candidate_walkforward(
    series_features: dict[str, list[dict[str, Any]]],
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """Purged chronological walk-forward evaluation across one domain's assets (or 1 asset).

    Zero leakage guarantee:
      - Calibration temperature is fit STRICTLY on train_pairs where bar index + 1 < train_end.
      - OOS evaluation runs ONLY on indices >= oos_start = train_end + purge_gap.
      - Anti-loss consecutive-loss cooldown state is tracked strictly per asset series.
    """
    signal_mode = str(cfg["signal_mode"])
    prob_shrinkage = float(cfg["prob_shrinkage"])
    min_confidence = float(cfg["min_confidence"])
    regime_filter = str(cfg["regime_filter"])
    max_consec_losses = int(cfg["max_consecutive_losses"])
    cooldown_bars = int(cfg["cooldown_bars"])

    train_n = 0
    oos_n = 0
    oos_directional_n = 0
    oos_hits = 0
    oos_abstains = 0
    oos_anti_loss_triggers = 0
    oos_calib_samples: list[tuple[float, float]] = []
    fitted_temps: dict[str, float] = {}

    for series_id, feats in sorted(series_features.items()):
        n = len(feats)
        if n < MIN_SERIES_CANDLES:
            continue
        train_end, oos_start = _split_bounds(n)
        if train_end <= MIN_HISTORY or oos_start >= n - 1:
            continue

        # 1. Fit calibration STRICTLY on train split (target index i + 1 < train_end)
        train_pairs: list[tuple[float, float]] = []
        train_scores: list[float] = []
        train_labels: list[float] = []
        train_abs_scores: list[float] = []
        for i in range(MIN_HISTORY - 1, train_end - 1):
            f = feats[i]
            if not f.get("ready"):
                continue
            outcome = f.get("outcome")
            if outcome not in ("UP", "DOWN"):
                continue
            p_raw = _raw_prob_for_mode(f, signal_mode)
            train_pairs.append((p_raw, 1.0 if outcome == "UP" else 0.0))
            score = _raw_score_for_mode(f, signal_mode)
            train_scores.append(score)
            train_labels.append(1.0 if outcome == "UP" else 0.0)
            train_abs_scores.append(abs(score))
        train_n += len(train_pairs)
        fitted_temp = fit_train_temperature(train_pairs, prob_shrinkage)
        fitted_temps[series_id] = fitted_temp
        platt_a, platt_b = fit_platt(train_scores, train_labels)
        exhaustion_thr = _quantile(train_abs_scores, 0.72) if signal_mode == "mean_reversion_exhaustion" else 0.0

        # 2. Evaluate strictly on untouched OOS split (index >= oos_start)
        consec_losses = 0
        cooldown_remaining = 0
        for i in range(oos_start, n - 1):
            f = feats[i]
            if not f.get("ready"):
                continue
            outcome = f.get("outcome")
            if outcome not in ("UP", "DOWN", "TIE"):
                continue
            oos_n += 1
            p_raw = _raw_prob_for_mode(f, signal_mode)
            if signal_mode in PLATT_SIGNAL_MODES:
                score = _raw_score_for_mode(f, signal_mode)
                p_cal = apply_platt(score, platt_a, platt_b, prob_shrinkage)
                if signal_mode == "mean_reversion_exhaustion":
                    direction = SHADOW_UP if score > 0 else SHADOW_DOWN
                else:
                    direction = SHADOW_UP if p_cal >= 0.5 else SHADOW_DOWN
            else:
                p_cal = _apply_calibration(p_raw, fitted_temp, prob_shrinkage)
                direction = SHADOW_UP if p_cal >= 0.5 else SHADOW_DOWN
            conf = max(p_cal, 1.0 - p_cal)

            if signal_mode == "mean_reversion_exhaustion" and abs(float(f.get("exhaustion_score") or 0.0)) < exhaustion_thr:
                oos_abstains += 1
                continue
            wick_forced_abstain = False
            if signal_mode == WICK_REJECTION_SIGNAL_MODE:
                wick_dir = wick_rejection_direction(f, float(cfg.get("min_wick_ratio", 0.45)))
                if wick_dir is None:
                    wick_forced_abstain = True
                else:
                    direction = wick_dir
            if wick_forced_abstain:
                oos_abstains += 1
                continue
            if signal_mode == "mtf_aligned":
                base_dir = SHADOW_UP if float(f.get("baseline_p") or 0.5) >= 0.5 else SHADOW_DOWN
                direction = base_dir
                if abs(float(f.get("baseline_p") or 0.5) - 0.5) < 0.02 or _mtf_gate_abstain(f, direction):
                    oos_abstains += 1
                    continue
            if conf < min_confidence:
                oos_abstains += 1
                continue
            if not _passes_regime_filter(f, regime_filter, direction):
                oos_abstains += 1
                continue
            if cooldown_remaining > 0:
                cooldown_remaining -= 1
                oos_anti_loss_triggers += 1
                oos_abstains += 1
                continue

            if outcome == "TIE":
                continue

            y = 1.0 if outcome == "UP" else 0.0
            oos_calib_samples.append((p_cal, y))
            oos_directional_n += 1
            hit = (direction == SHADOW_UP and outcome == "UP") or (
                direction == SHADOW_DOWN and outcome == "DOWN"
            )
            if hit:
                oos_hits += 1
                consec_losses = 0
            else:
                consec_losses += 1
                if consec_losses >= max_consec_losses:
                    cooldown_remaining = cooldown_bars
                    consec_losses = 0

    oos_brier, oos_ece = _compute_brier_ece(oos_calib_samples)
    oos_hit_rate = (oos_hits / oos_directional_n) if oos_directional_n > 0 else None
    oos_abstain_rate = (oos_abstains / oos_n) if oos_n > 0 else None
    oos_wilson = wilson_lcb_95(oos_hits, oos_directional_n) if oos_directional_n > 0 else None
    oos_ev = ev_at_85_payout(oos_hit_rate)

    return {
        "train_n": train_n,
        "oos_n": oos_n,
        "oos_directional_n": oos_directional_n,
        "oos_hits": oos_hits,
        "oos_hit_rate": oos_hit_rate,
        "oos_brier": oos_brier,
        "oos_ece": oos_ece,
        "oos_abstain_rate": oos_abstain_rate,
        "oos_anti_loss_triggers": oos_anti_loss_triggers,
        "oos_wilson_lcb_95": oos_wilson,
        "oos_ev_at_85_payout": oos_ev,
        "fitted_temperatures": fitted_temps,
    }


def check_promotion_gate(
    challenger: dict[str, Any],
    champion: dict[str, Any] | None,
    *,
    min_oos_directional_n: int = MIN_OOS_DIRECTIONAL_N,
) -> tuple[bool, str]:
    """Strict anti-overfitting / anti-regression promotion gate."""
    dir_n = int(challenger.get("oos_directional_n") or 0)
    brier = challenger.get("oos_brier")
    ece = challenger.get("oos_ece")
    hit_rate = challenger.get("oos_hit_rate")

    if dir_n < min_oos_directional_n or brier is None or ece is None or hit_rate is None:
        return False, f"INSUFFICIENT_OOS_DIRECTIONAL_SAMPLE ({dir_n} < {min_oos_directional_n})"

    if champion is None:
        return True, "INITIAL_CHAMPION_SEEDED"

    c_brier = champion.get("oos_brier")
    c_ece = champion.get("oos_ece")
    c_hit = champion.get("oos_hit_rate")
    if c_brier is None or c_ece is None or c_hit is None:
        return True, "REPLACED_INCOMPLETE_CHAMPION"

    rule_brier = (
        brier < c_brier - 0.002
        and ece <= c_ece + 0.005
        and hit_rate >= c_hit - 0.005
    )
    rule_ece = (
        ece < c_ece - 0.010
        and brier <= c_brier
        and hit_rate >= c_hit
    )
    if rule_brier and rule_ece:
        return True, "PROMOTED_BRIER_AND_ECE_OOS_GAIN"
    if rule_brier:
        return True, "PROMOTED_BRIER_OOS_GAIN"
    if rule_ece:
        return True, "PROMOTED_ECE_OOS_GAIN"
    if hit_rate < c_hit - 0.005:
        return False, "HIT_RATE_REGRESSION"
    if brier > c_brier and ece > c_ece:
        return False, "BRIER_AND_ECE_REGRESSION"
    return False, "NO_OOS_IMPROVEMENT"


def _build_candidate_catalog() -> list[dict[str, Any]]:
    """Deterministic, well-spaced candidate catalog covering the full search space."""
    all_cfgs: list[dict[str, Any]] = []
    for signal_mode, regime_filter, prob_shrinkage, min_confidence, max_losses, cooldown in itertools.product(
        SIGNAL_MODE_GRID,
        REGIME_FILTER_GRID,
        PROB_SHRINKAGE_GRID,
        MIN_CONFIDENCE_GRID,
        MAX_CONSECUTIVE_LOSSES_GRID,
        COOLDOWN_BARS_GRID,
    ):
        all_cfgs.append(
            {
                "signal_mode": signal_mode,
                "prob_shrinkage": prob_shrinkage,
                "min_confidence": min_confidence,
                "regime_filter": regime_filter,
                "max_consecutive_losses": max_losses,
                "cooldown_bars": cooldown,
            }
        )
    # Deterministic stride ordering so every batch of 12 explores diverse modes, regimes, shrinkage & thresholds
    n = len(all_cfgs)
    stride = 197  # coprime with 3600 (3600 = 2^4 * 3^2 * 5^2; 197 is prime)
    ordered = [all_cfgs[(i * stride) % n] for i in range(n)]
    wick_cfgs: list[dict[str, Any]] = []
    for min_wick_ratio, regime_filter, prob_shrinkage, min_confidence, max_losses, cooldown in itertools.product(
        MIN_WICK_RATIO_GRID,
        REGIME_FILTER_GRID,
        PROB_SHRINKAGE_GRID,
        MIN_CONFIDENCE_GRID,
        MAX_CONSECUTIVE_LOSSES_GRID,
        COOLDOWN_BARS_GRID,
    ):
        wick_cfgs.append(
            {
                "signal_mode": WICK_REJECTION_SIGNAL_MODE,
                "min_wick_ratio": min_wick_ratio,
                "prob_shrinkage": prob_shrinkage,
                "min_confidence": min_confidence,
                "regime_filter": regime_filter,
                "max_consecutive_losses": max_losses,
                "cooldown_bars": cooldown,
            }
        )
    m = len(wick_cfgs)
    wick_stride = 197 if math.gcd(197, m) == 1 else 1
    ordered.extend(wick_cfgs[(i * wick_stride) % m] for i in range(m))
    return ordered


CANDIDATE_CATALOG: list[dict[str, Any]] = _build_candidate_catalog()


class ShadowAutoOptimizer:
    """24/7 Shadow-Only Champion-vs-Challenger Auto-Optimizer backed by SQLite WAL."""

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock) -> None:
        self._conn = conn
        self._lock = lock
        with self._lock:
            self._conn.executescript(OPTIMIZER_SCHEMA)
            self._migrate_optimizer_columns()
            self._conn.commit()
        self.last_cycle_latency_ms: float | None = None


    def _migrate_optimizer_columns(self) -> None:
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(shadow_optimizer_runs)").fetchall()}
        additions = {
            "interval": "TEXT NOT NULL DEFAULT ''",
            "oos_hits": "INTEGER",
            "oos_wilson_lcb_95": "REAL",
            "oos_ev_at_85_payout": "REAL",
        }
        for name, decl in additions.items():
            if name not in cols:
                self._conn.execute(f"ALTER TABLE shadow_optimizer_runs ADD COLUMN {name} {decl}")

    def _get_timeframe_champion(self, domain: str, interval: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM shadow_timeframe_champions WHERE domain=? AND interval=?",
            (domain, interval),
        ).fetchone()
        return dict(row) if row else None

    def _upsert_timeframe_champion(
        self,
        domain: str,
        interval: str,
        cfg: dict[str, Any],
        cfg_h: str,
        metrics: dict[str, Any],
        candle_count: int,
        now_ms: int,
    ) -> None:
        self._conn.execute(
            """INSERT INTO shadow_timeframe_champions (
                 domain, interval, config_hash, config_json, oos_brier, oos_ece, oos_hit_rate,
                 oos_directional_n, oos_hits, oos_wilson_lcb_95, oos_ev_at_85_payout,
                 oos_abstain_rate, oos_anti_loss_triggers, candle_count, updated_at_ms
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(domain, interval) DO UPDATE SET
                 config_hash=excluded.config_hash,
                 config_json=excluded.config_json,
                 oos_brier=excluded.oos_brier,
                 oos_ece=excluded.oos_ece,
                 oos_hit_rate=excluded.oos_hit_rate,
                 oos_directional_n=excluded.oos_directional_n,
                 oos_hits=excluded.oos_hits,
                 oos_wilson_lcb_95=excluded.oos_wilson_lcb_95,
                 oos_ev_at_85_payout=excluded.oos_ev_at_85_payout,
                 oos_abstain_rate=excluded.oos_abstain_rate,
                 oos_anti_loss_triggers=excluded.oos_anti_loss_triggers,
                 candle_count=excluded.candle_count,
                 updated_at_ms=excluded.updated_at_ms""",
            (
                domain,
                interval,
                cfg_h,
                json.dumps(cfg, sort_keys=True),
                metrics["oos_brier"],
                metrics["oos_ece"],
                metrics["oos_hit_rate"],
                int(metrics["oos_directional_n"]),
                int(metrics.get("oos_hits") or 0),
                metrics.get("oos_wilson_lcb_95"),
                metrics.get("oos_ev_at_85_payout"),
                metrics["oos_abstain_rate"],
                int(metrics["oos_anti_loss_triggers"]),
                int(candle_count),
                int(now_ms),
            ),
        )
        self._init_live_scorecard(domain, "TIMEFRAME", interval, cfg_h, now_ms)

    def _domain_last_run_info(self, domain: str) -> tuple[int | None, int]:
        row = self._conn.execute(
            """SELECT created_at_ms, domain_candle_count FROM shadow_optimizer_runs
               WHERE domain=? AND scope='DOMAIN' ORDER BY id DESC LIMIT 1""",
            (domain,),
        ).fetchone()
        if not row:
            return None, 0
        return int(row["created_at_ms"]), int(row["domain_candle_count"])

    def _should_skip_config(
        self,
        domain: str,
        scope: str,
        symbol: str,
        cfg_hash: str,
        current_candle_count: int,
    ) -> bool:
        row = self._conn.execute(
            """SELECT domain_candle_count FROM shadow_optimizer_runs
               WHERE domain=? AND scope=? AND symbol=? AND config_hash=?
               ORDER BY id DESC LIMIT 1""",
            (domain, scope, symbol, cfg_hash),
        ).fetchone()
        if not row:
            return False
        prev_candles = int(row["domain_candle_count"])
        return (current_candle_count - prev_candles) < ANTI_REPEAT_NEW_CANDLES

    def _get_domain_champion(self, domain: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM shadow_champions WHERE domain=?",
            (domain,),
        ).fetchone()
        return dict(row) if row else None

    def _get_asset_champion(self, domain: str, symbol: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM shadow_asset_champions WHERE domain=? AND symbol=?",
            (domain, symbol),
        ).fetchone()
        return dict(row) if row else None

    def _record_run(
        self,
        *,
        domain: str,
        scope: str,
        symbol: str,
        cfg: dict[str, Any],
        cfg_h: str,
        status: str,
        reason: str,
        metrics: dict[str, Any],
        candle_count: int,
        latency_ms: float,
        now_ms: int,
    ) -> None:
        self._conn.execute(
            """INSERT INTO shadow_optimizer_runs (
                 domain, scope, symbol, config_hash, config_json, status, reason,
                 train_n, oos_n, oos_directional_n, oos_hit_rate, oos_brier, oos_ece,
                 oos_abstain_rate, oos_anti_loss_triggers, domain_candle_count,
                 cycle_latency_ms, created_at_ms, interval, oos_hits,
                 oos_wilson_lcb_95, oos_ev_at_85_payout
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                domain,
                scope,
                symbol,
                cfg_h,
                json.dumps(cfg, sort_keys=True),
                status,
                reason,
                int(metrics["train_n"]),
                int(metrics["oos_n"]),
                int(metrics["oos_directional_n"]),
                metrics["oos_hit_rate"],
                metrics["oos_brier"],
                metrics["oos_ece"],
                metrics["oos_abstain_rate"],
                int(metrics["oos_anti_loss_triggers"]),
                int(candle_count),
                round(float(latency_ms), 3),
                int(now_ms),
                symbol if scope == "TIMEFRAME" else "",
                int(metrics.get("oos_hits") or 0),
                metrics.get("oos_wilson_lcb_95"),
                metrics.get("oos_ev_at_85_payout"),
            ),
        )

    def _upsert_domain_champion(
        self,
        domain: str,
        cfg: dict[str, Any],
        cfg_h: str,
        metrics: dict[str, Any],
        candle_count: int,
        now_ms: int,
    ) -> None:
        self._conn.execute(
            """INSERT INTO shadow_champions (
                 domain, config_hash, config_json, oos_brier, oos_ece, oos_hit_rate,
                 oos_directional_n, oos_abstain_rate, oos_anti_loss_triggers,
                 domain_candle_count, updated_at_ms
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(domain) DO UPDATE SET
                 config_hash=excluded.config_hash,
                 config_json=excluded.config_json,
                 oos_brier=excluded.oos_brier,
                 oos_ece=excluded.oos_ece,
                 oos_hit_rate=excluded.oos_hit_rate,
                 oos_directional_n=excluded.oos_directional_n,
                 oos_abstain_rate=excluded.oos_abstain_rate,
                 oos_anti_loss_triggers=excluded.oos_anti_loss_triggers,
                 domain_candle_count=excluded.domain_candle_count,
                 updated_at_ms=excluded.updated_at_ms""",
            (
                domain,
                cfg_h,
                json.dumps(cfg, sort_keys=True),
                metrics["oos_brier"],
                metrics["oos_ece"],
                metrics["oos_hit_rate"],
                int(metrics["oos_directional_n"]),
                metrics["oos_abstain_rate"],
                int(metrics["oos_anti_loss_triggers"]),
                int(candle_count),
                int(now_ms),
            ),
        )
        self._init_live_scorecard(domain, "DOMAIN", "*", cfg_h, now_ms)

    def _upsert_asset_champion(
        self,
        domain: str,
        symbol: str,
        cfg: dict[str, Any],
        cfg_h: str,
        metrics: dict[str, Any],
        candle_count: int,
        now_ms: int,
    ) -> None:
        self._conn.execute(
            """INSERT INTO shadow_asset_champions (
                 domain, symbol, config_hash, config_json, oos_brier, oos_ece, oos_hit_rate,
                 oos_directional_n, oos_abstain_rate, oos_anti_loss_triggers,
                 asset_candle_count, updated_at_ms
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(domain, symbol) DO UPDATE SET
                 config_hash=excluded.config_hash,
                 config_json=excluded.config_json,
                 oos_brier=excluded.oos_brier,
                 oos_ece=excluded.oos_ece,
                 oos_hit_rate=excluded.oos_hit_rate,
                 oos_directional_n=excluded.oos_directional_n,
                 oos_abstain_rate=excluded.oos_abstain_rate,
                 oos_anti_loss_triggers=excluded.oos_anti_loss_triggers,
                 asset_candle_count=excluded.asset_candle_count,
                 updated_at_ms=excluded.updated_at_ms""",
            (
                domain,
                symbol,
                cfg_h,
                json.dumps(cfg, sort_keys=True),
                metrics["oos_brier"],
                metrics["oos_ece"],
                metrics["oos_hit_rate"],
                int(metrics["oos_directional_n"]),
                metrics["oos_abstain_rate"],
                int(metrics["oos_anti_loss_triggers"]),
                int(candle_count),
                int(now_ms),
            ),
        )
        self._init_live_scorecard(domain, "ASSET", symbol, cfg_h, now_ms)

    def _init_live_scorecard(
        self,
        domain: str,
        scope: str,
        scope_key: str,
        cfg_h: str,
        promoted_at_ms: int,
    ) -> None:
        self._conn.execute(
            """INSERT INTO shadow_champion_live_scorecard (
                 domain, scope, scope_key, config_hash, promoted_at_ms,
                 live_hits, live_losses, live_total, live_hit_rate,
                 live_wilson_lcb_95, live_wilson_ucb_95, live_ev_at_85_payout,
                 demoted, demoted_reason, demoted_at_ms, updated_at_ms
               ) VALUES (?,?,?,?,?,0,0,0,NULL,NULL,NULL,NULL,0,NULL,NULL,?)
               ON CONFLICT(domain, scope, scope_key, config_hash) DO UPDATE SET
                 promoted_at_ms=excluded.promoted_at_ms,
                 demoted=0,
                 demoted_reason=NULL,
                 demoted_at_ms=NULL,
                 updated_at_ms=excluded.updated_at_ms""",
            (domain, scope, scope_key, cfg_h, int(promoted_at_ms), int(promoted_at_ms)),
        )

    def record_live_outcome(
        self,
        *,
        domain: str,
        symbol: str,
        interval: str,
        hit: int,
        scored_at_ms: int,
    ) -> list[dict[str, Any]]:
        """Record a post-promotion live directional outcome for active champions and auto-demote on degradation."""
        demoted_events: list[dict[str, Any]] = []
        with self._lock:
            targets: list[tuple[str, str, dict[str, Any] | None]] = [
                ("DOMAIN", "*", self._get_domain_champion(domain)),
                ("TIMEFRAME", interval, self._get_timeframe_champion(domain, interval)),
                ("ASSET", symbol, self._get_asset_champion(domain, symbol)),
            ]
            for scope, scope_key, champ in targets:
                if champ is None:
                    continue
                cfg_h = str(champ["config_hash"])
                promoted_at = int(champ.get("updated_at_ms") or 0)
                if int(scored_at_ms) < promoted_at:
                    continue
                row = self._conn.execute(
                    """SELECT * FROM shadow_champion_live_scorecard
                       WHERE domain=? AND scope=? AND scope_key=? AND config_hash=?""",
                    (domain, scope, scope_key, cfg_h),
                ).fetchone()
                if row is None:
                    self._init_live_scorecard(domain, scope, scope_key, cfg_h, promoted_at)
                    live_hits, live_losses, live_total = 0, 0, 0
                    already_demoted = 0
                else:
                    live_hits = int(row["live_hits"] or 0)
                    live_losses = int(row["live_losses"] or 0)
                    live_total = int(row["live_total"] or 0)
                    already_demoted = int(row["demoted"] or 0)
                if already_demoted:
                    continue
                live_hits += 1 if int(hit) == 1 else 0
                live_losses += 0 if int(hit) == 1 else 1
                live_total += 1
                hr = live_hits / live_total
                lcb = wilson_lcb_95(live_hits, live_total)
                ucb = wilson_ucb_95(live_hits, live_total)
                ev85 = ev_at_85_payout(hr)
                demoted = 0
                demoted_reason: str | None = None
                demoted_at: int | None = None
                if live_total >= LIVE_DEMOTION_MIN_N:
                    if hr < LIVE_DEMOTION_MAX_HIT_RATE:
                        demoted = 1
                        demoted_reason = f"LIVE_HIT_RATE_BELOW_50PCT ({hr:.4f} on n={live_total})"
                        demoted_at = int(scored_at_ms)
                    elif ucb is not None and ucb < LIVE_DEMOTION_BREAKEVEN_UCB:
                        demoted = 1
                        demoted_reason = f"LIVE_WILSON_UCB_BELOW_BREAKEVEN ({ucb:.4f} < {LIVE_DEMOTION_BREAKEVEN_UCB:.4f} on n={live_total})"
                        demoted_at = int(scored_at_ms)
                self._conn.execute(
                    """UPDATE shadow_champion_live_scorecard
                       SET live_hits=?, live_losses=?, live_total=?, live_hit_rate=?,
                           live_wilson_lcb_95=?, live_wilson_ucb_95=?, live_ev_at_85_payout=?,
                           demoted=?, demoted_reason=?, demoted_at_ms=?, updated_at_ms=?
                       WHERE domain=? AND scope=? AND scope_key=? AND config_hash=?""",
                    (
                        live_hits, live_losses, live_total, hr,
                        lcb, ucb, ev85,
                        demoted, demoted_reason, demoted_at, int(scored_at_ms),
                        domain, scope, scope_key, cfg_h,
                    ),
                )
                if demoted:
                    if scope == "DOMAIN":
                        self._conn.execute("DELETE FROM shadow_champions WHERE domain=? AND config_hash=?", (domain, cfg_h))
                    elif scope == "TIMEFRAME":
                        self._conn.execute(
                            "DELETE FROM shadow_timeframe_champions WHERE domain=? AND interval=? AND config_hash=?",
                            (domain, scope_key, cfg_h),
                        )
                    elif scope == "ASSET":
                        self._conn.execute(
                            "DELETE FROM shadow_asset_champions WHERE domain=? AND symbol=? AND config_hash=?",
                            (domain, scope_key, cfg_h),
                        )
                    demoted_events.append(
                        {
                            "domain": domain,
                            "scope": scope,
                            "scope_key": scope_key,
                            "config_hash": cfg_h,
                            "live_hits": live_hits,
                            "live_losses": live_losses,
                            "live_total": live_total,
                            "live_hit_rate": hr,
                            "live_wilson_lcb_95": lcb,
                            "live_wilson_ucb_95": ucb,
                            "live_ev_at_85_payout": ev85,
                            "reason": demoted_reason,
                            "demoted_at_ms": demoted_at,
                        }
                    )
        return demoted_events

    def live_scorecards(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM shadow_champion_live_scorecard ORDER BY updated_at_ms DESC"
            ).fetchall()
        active = [dict(r) for r in rows if not int(r["demoted"] or 0)]
        demoted = [dict(r) for r in rows if int(r["demoted"] or 0)]
        return {
            "active_scorecards": active,
            "demoted_champions": demoted,
            "demoted_count": len(demoted),
            "demotion_policy": {
                "min_n": LIVE_DEMOTION_MIN_N,
                "max_hit_rate": LIVE_DEMOTION_MAX_HIT_RATE,
                "breakeven_wilson_ucb_95": round(LIVE_DEMOTION_BREAKEVEN_UCB, 6),
                "fallback_action": "DEMOTE_AND_ABSTAIN",
            },
        }

    def _optimize_scope(
        self,
        *,
        domain: str,
        scope: str,
        symbol: str,
        series_features: dict[str, list[dict[str, Any]]],
        candle_count: int,
        max_candidates: int,
        now_ms: int,
        deadline: float,
        min_evaluations: int = 0,
        hard_deadline: float | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        evaluated = 0
        promoted = 0
        discarded = 0
        skipped_repeat = 0

        with self._lock:
            if scope == "DOMAIN":
                champ = self._get_domain_champion(domain)
            elif scope == "TIMEFRAME":
                champ = self._get_timeframe_champion(domain, symbol)
            else:
                champ = self._get_asset_champion(domain, symbol)
            base_hash = config_hash(BASELINE_CONFIG)
            base_exists = self._conn.execute(
                """SELECT 1 FROM shadow_optimizer_runs
                   WHERE domain=? AND scope=? AND symbol=? AND config_hash=? LIMIT 1""",
                (domain, scope, symbol, base_hash),
            ).fetchone()

        # Always seed BASELINE first if never evaluated for this domain/asset
        if not base_exists:
            base_metrics = evaluate_candidate_walkforward(series_features, BASELINE_CONFIG)
            lat_ms = (time.perf_counter() - t0) * 1000.0
            has_sample = (
                int(base_metrics["oos_directional_n"]) >= MIN_OOS_DIRECTIONAL_N
                and base_metrics["oos_brier"] is not None
                and base_metrics["oos_ece"] is not None
            )
            reason = (
                "BASELINE_EVALUATED"
                if has_sample
                else f"BASELINE_INSUFFICIENT_OOS_SAMPLE ({base_metrics['oos_directional_n']} < {MIN_OOS_DIRECTIONAL_N})"
            )
            with self._lock:
                self._record_run(
                    domain=domain,
                    scope=scope,
                    symbol=symbol,
                    cfg=BASELINE_CONFIG,
                    cfg_h=base_hash,
                    status="BASELINE",
                    reason=reason,
                    metrics=base_metrics,
                    candle_count=candle_count,
                    latency_ms=lat_ms,
                    now_ms=now_ms,
                )
                if champ is None and has_sample:
                    if scope == "DOMAIN":
                        self._upsert_domain_champion(domain, BASELINE_CONFIG, base_hash, base_metrics, candle_count, now_ms)
                        champ = self._get_domain_champion(domain)
                    elif scope == "TIMEFRAME":
                        self._upsert_timeframe_champion(domain, symbol, BASELINE_CONFIG, base_hash, base_metrics, candle_count, now_ms)
                        champ = self._get_timeframe_champion(domain, symbol)
                    else:
                        self._upsert_asset_champion(domain, symbol, BASELINE_CONFIG, base_hash, base_metrics, candle_count, now_ms)
                        champ = self._get_asset_champion(domain, symbol)
                self._conn.commit()
            evaluated += 1

        # Determine cursor offset so successive cycles explore new candidates deterministically
        with self._lock:
            run_count = int(
                self._conn.execute(
                    "SELECT COUNT(*) AS n FROM shadow_optimizer_runs WHERE domain=? AND scope=? AND symbol=?",
                    (domain, scope, symbol),
                ).fetchone()["n"]
            )

        catalog_len = len(CANDIDATE_CATALOG)
        checked = 0
        idx = run_count % catalog_len
        while evaluated < max_candidates and checked < catalog_len:
            now_perf = time.perf_counter()
            if hard_deadline is not None and now_perf >= hard_deadline:
                break
            if now_perf >= deadline and evaluated >= min_evaluations:
                break
            cfg = CANDIDATE_CATALOG[idx]
            idx = (idx + 1) % catalog_len
            checked += 1
            cfg_h = config_hash(cfg)

            with self._lock:
                if self._should_skip_config(domain, scope, symbol, cfg_h, candle_count):
                    skipped_repeat += 1
                    continue

            c_t0 = time.perf_counter()
            metrics = evaluate_candidate_walkforward(series_features, cfg)
            c_lat_ms = (time.perf_counter() - c_t0) * 1000.0
            ok, reason = check_promotion_gate(metrics, champ, min_oos_directional_n=MIN_OOS_DIRECTIONAL_N)
            status = "CHAMPION" if ok else "DISCARDED"

            with self._lock:
                self._record_run(
                    domain=domain,
                    scope=scope,
                    symbol=symbol,
                    cfg=cfg,
                    cfg_h=cfg_h,
                    status=status,
                    reason=reason,
                    metrics=metrics,
                    candle_count=candle_count,
                    latency_ms=c_lat_ms,
                    now_ms=now_ms,
                )
                if ok:
                    if scope == "DOMAIN":
                        self._upsert_domain_champion(domain, cfg, cfg_h, metrics, candle_count, now_ms)
                        champ = self._get_domain_champion(domain)
                    elif scope == "TIMEFRAME":
                        self._upsert_timeframe_champion(domain, symbol, cfg, cfg_h, metrics, candle_count, now_ms)
                        champ = self._get_timeframe_champion(domain, symbol)
                    else:
                        self._upsert_asset_champion(domain, symbol, cfg, cfg_h, metrics, candle_count, now_ms)
                        champ = self._get_asset_champion(domain, symbol)
                    promoted += 1
                else:
                    discarded += 1
                self._conn.commit()
            evaluated += 1

        return {
            "domain": domain,
            "scope": scope,
            "symbol": symbol,
            "candles": candle_count,
            "evaluated": evaluated,
            "promoted": promoted,
            "discarded": discarded,
            "skipped_repeat": skipped_repeat,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        }

    def _rotation_cursor(self, key: str, advance: bool = True) -> int:
        """Read and (optionally) advance a persisted round-robin cursor (survives restarts)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT cursor FROM shadow_optimizer_schedule WHERE key=?", (key,)
            ).fetchone()
            cur = int(row["cursor"]) if row else 0
            if not advance:
                return cur
            self._conn.execute(
                """INSERT INTO shadow_optimizer_schedule (key, cursor, updated_at_ms) VALUES (?,?,?)
                   ON CONFLICT(key) DO UPDATE SET cursor=excluded.cursor, updated_at_ms=excluded.updated_at_ms""",
                (key, cur + 1, int(time.time() * 1000)),
            )
            self._conn.commit()
        return cur

    def _advance_rotation_cursor(self, key: str, step: int) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO shadow_optimizer_schedule (key, cursor, updated_at_ms) VALUES (?,?,?)
                   ON CONFLICT(key) DO UPDATE SET cursor=cursor+excluded.cursor, updated_at_ms=excluded.updated_at_ms""",
                (key, max(1, int(step)), int(time.time() * 1000)),
            )
            self._conn.commit()

    def run_cycle_for_series(
        self,
        series: dict[tuple[str, str, str], list[dict[str, Any]]],
        *,
        domain_filter: str | None = None,
        max_candidates: int = DEFAULT_MAX_CANDIDATES,
        force: bool = False,
        now_ms: int | None = None,
        time_budget_s: float = CYCLE_TIME_BUDGET_S,
    ) -> dict[str, Any]:
        """Run one bounded Champion-vs-Challenger cycle strictly per domain AND per asset.

        Covers ALL real assets in every domain (zero 1-asset or 10-asset cap).
        """
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        t_start = time.perf_counter()
        deadline = t_start + max(0.2, float(time_budget_s))

        # Group strictly by domain; never mix domains
        by_domain: dict[str, dict[tuple[str, str], list[dict[str, Any]]]] = {}
        for (sym, domain, interval), candles in sorted(series.items()):
            if domain_filter and domain != domain_filter:
                continue
            by_domain.setdefault(domain, {})[(sym, interval)] = candles

        domain_reports: dict[str, Any] = {}
        asset_reports: dict[str, Any] = {}

        for domain, domain_series in sorted(by_domain.items()):
            domain_candles = sum(len(c) for c in domain_series.values())
            if domain_candles < MIN_DOMAIN_CANDLES:
                domain_reports[domain] = {
                    "skipped": True,
                    "reason": f"INSUFFICIENT_DOMAIN_CANDLES ({domain_candles} < {MIN_DOMAIN_CANDLES})",
                    "candles": domain_candles,
                    "assets_count": len({s for s, _ in domain_series}),
                }
                continue

            if not force:
                with self._lock:
                    last_ms, last_candles = self._domain_last_run_info(domain)
                if last_ms is not None:
                    elapsed_ms = now_ms - last_ms
                    new_candles = domain_candles - last_candles
                    if elapsed_ms < AUTO_OPT_INTERVAL_MS and new_candles < AUTO_OPT_NEW_CANDLES:
                        domain_reports[domain] = {
                            "skipped": True,
                            "reason": "COOLDOWN_AND_NEW_CANDLE_THRESHOLD_NOT_MET",
                            "candles": domain_candles,
                            "new_candles": new_candles,
                            "elapsed_ms": elapsed_ms,
                        }
                        continue

            # Precompute purely causal features ONCE per asset+timeframe series.
            # Series of different intervals are never concatenated.
            by_tf_feats: dict[str, dict[str, list[dict[str, Any]]]] = {}
            by_tf_candles: dict[str, int] = {}
            by_asset_tf_feats: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = {}
            raw_by_symbol_tf: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for (sym, interval), candles in sorted(domain_series.items()):
                raw_by_symbol_tf[(sym, interval)] = candles

            for (sym, interval), candles in sorted(domain_series.items()):
                sid = f"{sym}:{interval}"
                feats = _precompute_series_features(candles)
                attach_causal_htf(
                    feats,
                    interval=interval,
                    htf5=raw_by_symbol_tf.get((sym, "5m")),
                    htf15=raw_by_symbol_tf.get((sym, "15m")),
                )
                by_tf_feats.setdefault(interval, {})[sid] = feats
                by_tf_candles[interval] = by_tf_candles.get(interval, 0) + len(candles)
                by_asset_tf_feats.setdefault((sym, interval), {})[sid] = feats

            # Fair scheduling (fixes live 5m / per-asset starvation):
            # slices = [DOMAIN] + timeframes (duration order) + [ASSETS]. Each cycle a
            # persisted round-robin cursor rotates which slice runs first, every slice gets
            # a fair share of the remaining soft budget, and every slice is guaranteed its
            # minimum evaluation (bounded by CYCLE_HARD_CAP_S) even if the soft budget expired.
            domain_interval = "1m" if "1m" in by_tf_feats else sorted(by_tf_feats)[0]
            tf_order_all = sorted(by_tf_feats, key=lambda iv: (_interval_ms(iv), iv))
            eligible_tfs = [iv for iv in tf_order_all if by_tf_candles[iv] >= MIN_DOMAIN_CANDLES]
            eligible_assets = [
                key for key in sorted(by_asset_tf_feats, key=lambda k: (k[0], _interval_ms(k[1]), k[1]))
                if sum(len(v) for v in by_asset_tf_feats[key].values()) >= MIN_DOMAIN_CANDLES
            ]

            slices: list[tuple[str, str]] = [("DOMAIN", domain_interval)]
            slices += [("TIMEFRAME", iv) for iv in eligible_tfs]
            if eligible_assets:
                slices.append(("ASSETS", ""))
            cursor = self._rotation_cursor(f"slice:{domain}")
            offset = cursor % len(slices)
            rotated = slices[offset:] + slices[:offset]

            budget_s = max(0.2, float(time_budget_s))
            hard_deadline = t_start + max(budget_s, CYCLE_HARD_CAP_S)
            soft_deadline = deadline

            def _fair_share(remaining_slices: int, reserve_s: float) -> float:
                now_perf = time.perf_counter()
                avail = max(0.0, soft_deadline - now_perf - reserve_s)
                return now_perf + avail / max(1, remaining_slices)

            timeframe_reports: dict[str, Any] = {}
            for interval in tf_order_all:
                tf_count = by_tf_candles[interval]
                if tf_count < MIN_DOMAIN_CANDLES:
                    timeframe_reports[f"{domain}:{interval}"] = {
                        "skipped": True,
                        "reason": f"INSUFFICIENT_TIMEFRAME_CANDLES ({tf_count} < {MIN_DOMAIN_CANDLES})",
                        "domain": domain,
                        "interval": interval,
                        "candles": tf_count,
                    }

            asset_cursor = self._rotation_cursor(f"asset:{domain}", advance=False) if eligible_assets else 0
            schedule_log: list[str] = []
            for pos, (kind, ident) in enumerate(rotated):
                remaining_slices = len(rotated) - pos
                later_has_assets = any(k == "ASSETS" for k, _ in rotated[pos + 1:])
                reserve = (
                    ASSET_SLICE_RESERVE_FRACTION * budget_s
                    if later_has_assets
                    else 0.0
                )
                if kind == "DOMAIN":
                    domain_reports[domain] = self._optimize_scope(
                        domain=domain,
                        scope="DOMAIN",
                        symbol="",
                        series_features=by_tf_feats[domain_interval],
                        candle_count=by_tf_candles[domain_interval],
                        max_candidates=max(1, int(max_candidates)),
                        now_ms=now_ms,
                        deadline=min(soft_deadline, _fair_share(remaining_slices, reserve)),
                        min_evaluations=MIN_SLICE_EVALUATIONS,
                        hard_deadline=hard_deadline,
                    )
                    domain_reports[domain]["interval"] = domain_interval
                    schedule_log.append(f"DOMAIN:{domain_interval}")
                elif kind == "TIMEFRAME":
                    interval = ident
                    timeframe_reports[f"{domain}:{interval}"] = self._optimize_scope(
                        domain=domain,
                        scope="TIMEFRAME",
                        symbol=interval,
                        series_features=by_tf_feats[interval],
                        candle_count=by_tf_candles[interval],
                        max_candidates=max(2, min(8, int(max_candidates))),
                        now_ms=now_ms,
                        deadline=min(soft_deadline, _fair_share(remaining_slices, reserve)),
                        min_evaluations=MIN_SLICE_EVALUATIONS,
                        hard_deadline=hard_deadline,
                    )
                    timeframe_reports[f"{domain}:{interval}"]["interval"] = interval
                    schedule_log.append(f"TIMEFRAME:{interval}")
                else:
                    # Per-asset optimization, strictly one timeframe per evaluation (no cross-timeframe pooling).
                    per_asset_budget = max(2, min(6, int(max_candidates) // 2))
                    n_assets = len(eligible_assets)
                    a_off = asset_cursor % n_assets
                    rotated_assets = eligible_assets[a_off:] + eligible_assets[:a_off]
                    guaranteed_assets = min(MIN_ASSETS_PER_CYCLE, n_assets)
                    assets_done = 0
                    for sym, interval in rotated_assets:
                        now_perf = time.perf_counter()
                        if now_perf >= hard_deadline:
                            break
                        if now_perf >= soft_deadline and assets_done >= guaranteed_assets:
                            break
                        feats_map = by_asset_tf_feats[(sym, interval)]
                        acount = sum(len(v) for v in feats_map.values())
                        asset_key = f"{domain}:{sym}" if interval == "1m" else f"{domain}:{sym}:{interval}"
                        # Legacy asset champion key remains domain:symbol for 1m.
                        # Non-1m assets keep symbol|interval so 1m and 5m champions cannot overwrite each other.
                        asset_symbol = sym if interval == "1m" else f"{sym}|{interval}"
                        left = max(1, guaranteed_assets - assets_done)
                        asset_reports[asset_key] = self._optimize_scope(
                            domain=domain,
                            scope="ASSET",
                            symbol=asset_symbol,
                            series_features=feats_map,
                            candle_count=acount,
                            max_candidates=per_asset_budget,
                            now_ms=now_ms,
                            deadline=min(soft_deadline, _fair_share(left, 0.0)) if assets_done < guaranteed_assets else soft_deadline,
                            min_evaluations=MIN_SLICE_EVALUATIONS if assets_done < guaranteed_assets else 0,
                            hard_deadline=hard_deadline,
                        )
                        asset_reports[asset_key]["interval"] = interval
                        assets_done += 1
                        schedule_log.append(f"ASSET:{asset_key}")
                    # Advance by the number of assets actually served so the next cycle
                    # resumes right after the last evaluated asset (full coverage, no overlap).
                    self._advance_rotation_cursor(f"asset:{domain}", assets_done)
            if domain not in domain_reports:
                domain_reports[domain] = {"skipped": False, "domain": domain}
            domain_reports[domain]["timeframes"] = timeframe_reports
            domain_reports[domain]["schedule"] = {
                "rotation_cursor": cursor,
                "slice_order": schedule_log,
                "asset_rotation_cursor": asset_cursor,
                "fair_round_robin": True,
            }

        total_latency_ms = round((time.perf_counter() - t_start) * 1000.0, 3)
        self.last_cycle_latency_ms = total_latency_ms
        return {
            **safety_flags(),
            "ran_at_ms": now_ms,
            "cycle_latency_ms": total_latency_ms,
            "domains": domain_reports,
            "assets": asset_reports,
        }

    def maybe_run_auto_cycle(
        self,
        series: dict[tuple[str, str, str], list[dict[str, Any]]],
        *,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        return self.run_cycle_for_series(
            series,
            max_candidates=DEFAULT_MAX_CANDIDATES,
            force=False,
            now_ms=now_ms,
        )

    def _champion_wilson_ev(
        self, domain: str, scope: str, symbol: str, champ: dict[str, Any]
    ) -> tuple[int | None, float | None, float | None]:
        """Wilson LCB 95% + EV @85% for a champion, from its recorded OOS run.

        Falls back to hits derived from the stored hit_rate * directional_n when the
        ledger row predates the oos_hits column. Read-only.
        """
        n = int(champ.get("oos_directional_n") or 0)
        hit_rate = champ.get("oos_hit_rate")
        row = self._conn.execute(
            """SELECT oos_hits, oos_directional_n, oos_wilson_lcb_95, oos_ev_at_85_payout
               FROM shadow_optimizer_runs
               WHERE domain=? AND scope=? AND symbol=? AND config_hash=?
               ORDER BY id DESC LIMIT 1""",
            (domain, scope, symbol, champ["config_hash"]),
        ).fetchone()
        hits: int | None = None
        wilson: float | None = None
        if row is not None and row["oos_hits"] is not None:
            hits = int(row["oos_hits"])
            wilson = row["oos_wilson_lcb_95"]
        elif hit_rate is not None and n > 0:
            hits = int(round(float(hit_rate) * n))
        if wilson is None and hits is not None and n > 0:
            wilson = wilson_lcb_95(hits, n)
        ev = ev_at_85_payout(float(hit_rate)) if hit_rate is not None else None
        return hits, wilson, ev

    def status(
        self,
        series: dict[tuple[str, str, str], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            totals = self._conn.execute(
                """SELECT
                     COUNT(*) AS total,
                     SUM(CASE WHEN status='CHAMPION' THEN 1 ELSE 0 END) AS accepted,
                     SUM(CASE WHEN status='DISCARDED' THEN 1 ELSE 0 END) AS discarded,
                     SUM(CASE WHEN status='BASELINE' THEN 1 ELSE 0 END) AS baseline,
                     MAX(created_at_ms) AS last_run_at_ms
                   FROM shadow_optimizer_runs"""
            ).fetchone()
            domain_champs = self._conn.execute(
                "SELECT * FROM shadow_champions ORDER BY domain"
            ).fetchall()
            asset_champs = self._conn.execute(
                "SELECT * FROM shadow_asset_champions ORDER BY domain, symbol"
            ).fetchall()
            tf_champs = self._conn.execute(
                "SELECT * FROM shadow_timeframe_champions ORDER BY domain, interval"
            ).fetchall()
            baselines = self._conn.execute(
                """SELECT domain, scope, symbol, oos_brier, oos_ece, oos_hit_rate, oos_directional_n
                   FROM shadow_optimizer_runs
                   WHERE status='BASELINE'
                   ORDER BY id ASC"""
            ).fetchall()
            per_domain_counts = self._conn.execute(
                """SELECT domain,
                     COUNT(*) AS total,
                     SUM(CASE WHEN status='CHAMPION' THEN 1 ELSE 0 END) AS accepted,
                     SUM(CASE WHEN status='DISCARDED' THEN 1 ELSE 0 END) AS discarded
                   FROM shadow_optimizer_runs
                   WHERE scope='DOMAIN'
                   GROUP BY domain"""
            ).fetchall()
            recent = self._conn.execute(
                """SELECT id, domain, scope, symbol, config_hash, status, reason,
                          oos_directional_n, oos_hits, oos_hit_rate, oos_brier, oos_ece,
                          oos_wilson_lcb_95, oos_abstain_rate, oos_anti_loss_triggers,
                          cycle_latency_ms, created_at_ms
                   FROM shadow_optimizer_runs
                   ORDER BY id DESC LIMIT 12"""
            ).fetchall()
            trial_rows = self._conn.execute(
                """SELECT domain, scope, symbol, COUNT(DISTINCT config_hash) AS trials
                   FROM shadow_optimizer_runs
                   GROUP BY domain, scope, symbol"""
            ).fetchall()

        baseline_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
        for b in baselines:
            k = (b["domain"], b["scope"], b["symbol"])
            if k not in baseline_by_key:
                baseline_by_key[k] = dict(b)

        counts_by_domain = {r["domain"]: dict(r) for r in per_domain_counts}
        trials_by_scope = {
            (r["domain"], r["scope"], r["symbol"]): int(r["trials"] or 0) for r in trial_rows
        }

        def _trials(domain: str, scope: str, symbol: str) -> int:
            return max(1, int(trials_by_scope.get((domain, scope, symbol), 1)))

        def _delta(champ_row: dict[str, Any], base_row: dict[str, Any] | None) -> dict[str, Any] | None:
            if not base_row:
                return None
            out: dict[str, Any] = {}
            for field in ("oos_brier", "oos_ece", "oos_hit_rate"):
                cv = champ_row.get(field)
                bv = base_row.get(field)
                out[field] = round(float(cv) - float(bv), 6) if (cv is not None and bv is not None) else None
            return out

        champions_by_domain: dict[str, Any] = {}
        opportunities: list[str] = []
        for row in domain_champs:
            d = dict(row)
            dom = d["domain"]
            base = baseline_by_key.get((dom, "DOMAIN", ""))
            delta = _delta(d, base)
            c_stats = counts_by_domain.get(dom, {"total": 0, "accepted": 0, "discarded": 0})
            d_hits, d_wilson, d_ev = self._champion_wilson_ev(dom, "DOMAIN", "", d)
            gate = annotate_champion_economic_gate(
                hits=d_hits,
                n=int(d["oos_directional_n"] or 0),
                hit_rate=d["oos_hit_rate"],
                trials=_trials(dom, "DOMAIN", ""),
                stored_wilson=d_wilson,
            )
            champions_by_domain[dom] = {
                "oos_hits": gate["oos_hits"] if gate["oos_hits"] is not None else d_hits,
                "oos_wilson_lcb_95": gate["oos_wilson_lcb_95"],
                "wilson_lcb_95": gate["wilson_lcb_95"],
                "oos_ev_at_85_payout": d_ev,
                "ev_at_85_payout": d_ev,
                "config_hash": d["config_hash"],
                "config": json.loads(d["config_json"]),
                "oos_brier": d["oos_brier"],
                "oos_ece": d["oos_ece"],
                "oos_hit_rate": d["oos_hit_rate"],
                "oos_directional_n": d["oos_directional_n"],
                "oos_abstain_rate": d["oos_abstain_rate"],
                "oos_anti_loss_triggers": d["oos_anti_loss_triggers"],
                "domain_candle_count": d["domain_candle_count"],
                "updated_at_ms": d["updated_at_ms"],
                "baseline_oos": base,
                "oos_delta_vs_baseline": delta,
                "runs_total": int(c_stats["total"]),
                "runs_accepted": int(c_stats["accepted"] or 0),
                "runs_discarded": int(c_stats["discarded"] or 0),
                **{k: gate[k] for k in gate if k not in ("oos_hits", "oos_wilson_lcb_95", "wilson_lcb_95")},
            }
            if d["oos_hit_rate"] is not None and float(d["oos_hit_rate"]) < 0.52:
                opportunities.append(
                    f"[{dom}] Hit-rate OOS sombra ({float(d['oos_hit_rate']) * 100:.2f}%) abaixo de 52%: continuar explorando filtros de regime e calibração (somente sombra)."
                )
            if d["oos_ece"] is not None and float(d["oos_ece"]) > 0.08:
                opportunities.append(
                    f"[{dom}] ECE OOS sombra ({float(d['oos_ece']):.4f}) acima de 0.08: testar maior shrinkage de probabilidade."
                )

        champions_by_asset: dict[str, Any] = {}
        for row in asset_champs:
            d = dict(row)
            key = f"{d['domain']}:{d['symbol']}"
            base = baseline_by_key.get((d["domain"], "ASSET", d["symbol"]))
            a_hits, a_wilson, a_ev = self._champion_wilson_ev(d["domain"], "ASSET", d["symbol"], d)
            gate = annotate_champion_economic_gate(
                hits=a_hits,
                n=int(d["oos_directional_n"] or 0),
                hit_rate=d["oos_hit_rate"],
                trials=_trials(d["domain"], "ASSET", d["symbol"]),
                stored_wilson=a_wilson,
            )
            champions_by_asset[key] = {
                "domain": d["domain"],
                "symbol": d["symbol"],
                "config_hash": d["config_hash"],
                "config": json.loads(d["config_json"]),
                "oos_brier": d["oos_brier"],
                "oos_ece": d["oos_ece"],
                "oos_hit_rate": d["oos_hit_rate"],
                "oos_directional_n": d["oos_directional_n"],
                "oos_hits": gate["oos_hits"],
                "oos_wilson_lcb_95": gate["oos_wilson_lcb_95"],
                "wilson_lcb_95": gate["wilson_lcb_95"],
                "oos_ev_at_85_payout": a_ev,
                "ev_at_85_payout": a_ev,
                "oos_abstain_rate": d["oos_abstain_rate"],
                "oos_anti_loss_triggers": d["oos_anti_loss_triggers"],
                "asset_candle_count": d["asset_candle_count"],
                "updated_at_ms": d["updated_at_ms"],
                "oos_delta_vs_baseline": _delta(d, base),
                **{k: gate[k] for k in gate if k not in ("oos_hits", "oos_wilson_lcb_95", "wilson_lcb_95")},
            }

        champions_by_timeframe: dict[str, Any] = {}
        for row in tf_champs:
            d = dict(row)
            key = f"{d['domain']}:{d['interval']}"
            t_hits, t_wilson, t_ev = self._champion_wilson_ev(d["domain"], "TIMEFRAME", d["interval"], d)
            stored_wilson = d["oos_wilson_lcb_95"] if d["oos_wilson_lcb_95"] is not None else t_wilson
            gate = annotate_champion_economic_gate(
                hits=d["oos_hits"] if d["oos_hits"] is not None else t_hits,
                n=int(d["oos_directional_n"] or 0),
                hit_rate=d["oos_hit_rate"],
                trials=_trials(d["domain"], "TIMEFRAME", d["interval"]),
                stored_wilson=stored_wilson,
            )
            champions_by_timeframe[key] = {
                "domain": d["domain"],
                "interval": d["interval"],
                "config_hash": d["config_hash"],
                "config": json.loads(d["config_json"]),
                "oos_brier": d["oos_brier"],
                "oos_ece": d["oos_ece"],
                "oos_hit_rate": d["oos_hit_rate"],
                "oos_directional_n": d["oos_directional_n"],
                "oos_hits": gate["oos_hits"] if gate["oos_hits"] is not None else d["oos_hits"],
                "oos_wilson_lcb_95": gate["oos_wilson_lcb_95"],
                "wilson_lcb_95": gate["wilson_lcb_95"],
                "oos_ev_at_85_payout": d["oos_ev_at_85_payout"] if d["oos_ev_at_85_payout"] is not None else t_ev,
                "oos_abstain_rate": d["oos_abstain_rate"],
                "abstain_rate": d["oos_abstain_rate"],
                "oos_anti_loss_triggers": d["oos_anti_loss_triggers"],
                "candle_count": d["candle_count"],
                "updated_at_ms": d["updated_at_ms"],
                **{k: gate[k] for k in gate if k not in ("oos_hits", "oos_wilson_lcb_95", "wilson_lcb_95")},
            }

        if series:
            dom_candles: dict[str, int] = {}
            for (_, dom, _), candles in series.items():
                dom_candles[dom] = dom_candles.get(dom, 0) + len(candles)
            for dom, cnt in sorted(dom_candles.items()):
                if cnt < MIN_DOMAIN_CANDLES:
                    opportunities.append(
                        f"[{dom}] Apenas {cnt}/{MIN_DOMAIN_CANDLES} candles reais fechados: acumulando amostra para iniciar otimização OOS."
                    )

        labeled_recent: list[dict[str, Any]] = []
        for raw in recent:
            item = dict(raw)
            n_run = int(item.get("oos_directional_n") or 0)
            run_gate = annotate_champion_economic_gate(
                hits=item.get("oos_hits"),
                n=n_run,
                hit_rate=item.get("oos_hit_rate"),
                trials=_trials(item["domain"], item["scope"], item["symbol"]),
                stored_wilson=item.get("oos_wilson_lcb_95"),
            )
            # Labeling only: stored status/reason of the promotion ledger stay unchanged.
            item["oos_wilson_lcb_95"] = run_gate["oos_wilson_lcb_95"]
            item["breakeven_hit_rate"] = run_gate["breakeven_hit_rate"]
            item["economically_validated"] = run_gate["economically_validated"]
            item["multiple_testing_trials"] = run_gate["multiple_testing_trials"]
            item["oos_wilson_lcb_95_multiple_testing"] = run_gate["oos_wilson_lcb_95_multiple_testing"]
            item["multiple_testing_adjusted_pass"] = run_gate["multiple_testing_adjusted_pass"]
            item["validation_status"] = run_gate["validation_status"]
            item["economic_gate_reason"] = run_gate["economic_gate_reason"]
            labeled_recent.append(item)

        all_champions = (
            list(champions_by_domain.values())
            + list(champions_by_asset.values())
            + list(champions_by_timeframe.values())
        )
        be = breakeven_hit_rate()
        economic_gate = {
            "champions_total": len(all_champions),
            "economically_validated": sum(1 for c in all_champions if c.get("economically_validated") is True),
            "multiple_testing_pass": sum(
                1 for c in all_champions if c.get("multiple_testing_adjusted_pass") is True
            ),
            "breakeven": be,
            "payout": DEFAULT_ECONOMIC_PAYOUT,
            "min_oos_directional_n": MIN_ECONOMIC_OOS_N,
            "multiple_testing_method": MULTIPLE_TESTING_METHOD,
            "unvalidated": sum(
                1 for c in all_champions if c.get("validation_status") == VALIDATION_STATUS_UNVALIDATED
            ),
            "below_breakeven_lcb": sum(
                1 for c in all_champions if c.get("economic_gate_reason") == REASON_BELOW_BREAKEVEN_LCB
            ),
            "shadow_only": True,
            "promotion_behavior_unchanged": True,
        }

        return {
            **safety_flags(),
            "active": True,
            "min_domain_candles": MIN_DOMAIN_CANDLES,
            "min_oos_directional_n": MIN_OOS_DIRECTIONAL_N,
            "anti_repeat_new_candles": ANTI_REPEAT_NEW_CANDLES,
            "auto_interval_ms": AUTO_OPT_INTERVAL_MS,
            "auto_new_candles_threshold": AUTO_OPT_NEW_CANDLES,
            "all_assets_enabled": True,
            "asset_cap": None,
            "total_runs": int(totals["total"] or 0),
            "accepted_count": int(totals["accepted"] or 0),
            "discarded_count": int(totals["discarded"] or 0),
            "baseline_count": int(totals["baseline"] or 0),
            "last_run_at_ms": totals["last_run_at_ms"],
            "last_cycle_latency_ms": self.last_cycle_latency_ms,
            "champions_by_domain": champions_by_domain,
            "champions_by_asset": champions_by_asset,
            "champions_by_timeframe": champions_by_timeframe,
            "economic_gate": economic_gate,
            "timeframe_isolation": True,
            "signal_modes": [*SIGNAL_MODE_GRID, WICK_REJECTION_SIGNAL_MODE],
            "live_scorecard": self.live_scorecards(),
            "top_improvement_opportunities": opportunities,
            "recent_runs": labeled_recent,
        }
