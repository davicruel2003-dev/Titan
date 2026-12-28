"""GB-176: causal 1m Anti-Loss Level 1 lock VETO_HIGH_OPEN_GAP_GT_2BP (max 5-bar open gap > 2.0 bps)."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

from app.chart_exhaustion_shadow import (
    ANTI_LOSS_LEVEL2_INVERSION_ENABLED,
    ANTILOSS_1M_MAX_OPEN_GAP_5BAR_BPS,
    VETO_HIGH_OPEN_GAP_GT_2BP,
    VETO_SHORT_AMPLITUDE_LT_6BP,
    VETO_TAKER_ALIGNED_BREAKOUT,
    ChartExhaustionShadowTracker,
    compute_causal_anti_loss_diagnostics,
    evaluate_explainable_anti_loss,
    predict_shadow_chart_signal,
)


def _continuous_candles(n: int, *, start_ms: int = 1_700_000_000_000) -> list[dict[str, Any]]:
    """Candles with O[k] == C[k-1] (zero open gap) and healthy amplitude."""
    rows: list[dict[str, Any]] = []
    p = 100.0
    for i in range(n):
        wave = 0.20 if i % 2 == 0 else -0.20
        o = p
        c = p + wave
        rows.append(
            {
                "open_time_ms": start_ms + i * 60_000,
                "open": o,
                "high": max(o, c) + 0.06,
                "low": min(o, c) - 0.06,
                "close": c,
                "volume": 100.0,
            }
        )
        p = c
    return rows


def _with_gap(candles: list[dict[str, Any]], k: int, gap_bps: float) -> list[dict[str, Any]]:
    """Shift open of bar k so |O[k]-C[k-1]|/C[k-1]*1e4 == gap_bps (later bars untouched)."""
    out = [dict(c) for c in candles]
    prev_c = float(out[k - 1]["close"])
    new_o = prev_c * (1.0 + gap_bps / 10_000.0)
    out[k]["open"] = new_o
    out[k]["high"] = max(float(out[k]["high"]), new_o)
    out[k]["low"] = min(float(out[k]["low"]), new_o)
    return out


def _expected_max_gap(candles: list[dict[str, Any]], t: int) -> float:
    vals = []
    for k in range(max(1, t - 4), t + 1):
        prev_c = float(candles[k - 1]["close"])
        vals.append(abs(float(candles[k]["open"]) - prev_c) / prev_c * 10_000.0)
    return max(vals) if vals else 0.0


def _clean_diag(gap: float | None) -> dict[str, Any]:
    d: dict[str, Any] = {
        "atr_bps": 9.0,
        "body_ratio": 0.40,
        "rng_atr": 1.0,
        "htf_trend_slope": 0.3,
        "taker_aligned_with_candle": 0.05,
    }
    if gap is not None:
        d["max_open_gap_5bar_bps"] = gap
    return d


def test_gap_diagnostic_matches_formula_and_window() -> None:
    candles = _continuous_candles(40)
    candles = _with_gap(candles, 30, 3.5)
    diags = compute_causal_anti_loss_diagnostics(candles)
    for t in range(len(candles)):
        assert diags[t]["max_open_gap_5bar_bps"] == pytest_approx(_expected_max_gap(candles, t))
    # Gap at bar 30 is seen at t in [30..34], not at t=35 (window [31..35]) nor before 30.
    assert diags[29]["max_open_gap_5bar_bps"] == pytest_approx(0.0)
    for t in range(30, 35):
        assert diags[t]["max_open_gap_5bar_bps"] == pytest_approx(3.5)
    assert diags[35]["max_open_gap_5bar_bps"] == pytest_approx(0.0)


def pytest_approx(v: float) -> Any:
    import pytest

    return pytest.approx(v, abs=1e-9)


def test_veto_fires_when_gap_above_2bp_on_1m() -> None:
    candles = _with_gap(_continuous_candles(360), 359, 3.0)
    t = len(candles) - 1
    diag = compute_causal_anti_loss_diagnostics(candles)[t]
    assert diag["max_open_gap_5bar_bps"] > 2.0
    res = evaluate_explainable_anti_loss(interval="1m", direction="CALL", diagnostics=diag)
    assert res["anti_loss_allowed"] is False
    assert res["anti_loss_veto_reason"] == VETO_HIGH_OPEN_GAP_GT_2BP
    res_put = evaluate_explainable_anti_loss(interval="1m", direction="PUT", diagnostics=diag)
    assert res_put["anti_loss_veto_reason"] == VETO_HIGH_OPEN_GAP_GT_2BP

    # Gap inside the 5-bar window (k = t-3) also vetoes.
    candles2 = _with_gap(_continuous_candles(40), 36, 2.5)
    diag2 = compute_causal_anti_loss_diagnostics(candles2)[39]
    assert diag2["max_open_gap_5bar_bps"] == pytest_approx(2.5)
    assert (
        evaluate_explainable_anti_loss(interval="1m", direction="CALL", diagnostics=diag2)[
            "anti_loss_veto_reason"
        ]
        == VETO_HIGH_OPEN_GAP_GT_2BP
    )

    # End-to-end prediction path carries the diagnostic and the veto.
    pred = predict_shadow_chart_signal(candles, interval="1m")
    assert pred["anti_loss_diagnostics"]["max_open_gap_5bar_bps"] == pytest_approx(3.0)
    assert pred["direction"] in ("CALL", "PUT")
    assert pred["anti_loss_allowed"] is False
    assert pred["anti_loss_veto_reason"] == VETO_HIGH_OPEN_GAP_GT_2BP
    assert pred["level1_direction"] == "ABSTAIN"


def test_no_veto_when_gap_at_or_below_2bp_on_1m() -> None:
    for gap in (0.0, 1.0, 2.0):
        candles = _with_gap(_continuous_candles(40), 38, gap) if gap else _continuous_candles(40)
        diag = compute_causal_anti_loss_diagnostics(candles)[39]
        assert diag["max_open_gap_5bar_bps"] <= 2.0 + 1e-9
        res = evaluate_explainable_anti_loss(interval="1m", direction="CALL", diagnostics=diag)
        assert res["anti_loss_allowed"] is True
        assert res["anti_loss_veto_reason"] is None

    res_eq = evaluate_explainable_anti_loss(interval="1m", direction="PUT", diagnostics=_clean_diag(2.0))
    assert res_eq["anti_loss_allowed"] is True
    # Legacy callers without the diagnostic keep previous behavior.
    res_legacy = evaluate_explainable_anti_loss(interval="1m", direction="CALL", diagnostics=_clean_diag(None))
    assert res_legacy["anti_loss_allowed"] is True
    # 15m is not affected by the 1m gap lock.
    res_15 = evaluate_explainable_anti_loss(
        interval="15m", direction="CALL", diagnostics={**_clean_diag(9.0), "er14": 0.1, "vr4": 0.9}
    )
    assert res_15["anti_loss_veto_reason"] != VETO_HIGH_OPEN_GAP_GT_2BP


def test_existing_1m_rules_keep_priority_and_stay_intact() -> None:
    res_amp = evaluate_explainable_anti_loss(
        interval="1m", direction="CALL", diagnostics={**_clean_diag(5.0), "atr_bps": 4.0}
    )
    assert res_amp["anti_loss_veto_reason"] == VETO_SHORT_AMPLITUDE_LT_6BP
    res_brk = evaluate_explainable_anti_loss(
        interval="1m",
        direction="PUT",
        diagnostics={**_clean_diag(5.0), "body_ratio": 0.72, "taker_aligned_with_candle": 0.48},
    )
    assert res_brk["anti_loss_veto_reason"] == VETO_TAKER_ALIGNED_BREAKOUT


def test_strict_causality_future_bar_does_not_change_decision_at_t() -> None:
    base = _continuous_candles(60)
    t = 45
    prefix = base[: t + 1]
    d_t = compute_causal_anti_loss_diagnostics(prefix)[t]
    pred_t = predict_shadow_chart_signal(prefix, interval="1m")

    # Append / alter bar t+1 (and beyond) with an extreme open gap and prices.
    extended = [dict(c) for c in base]
    extended = _with_gap(extended, t + 1, 80.0)
    for i in range(t + 1, len(extended)):
        extended[i]["open"] = float(extended[i]["open"]) * 1.5
        extended[i]["close"] = float(extended[i]["close"]) * 0.7
        extended[i]["high"] = max(extended[i]["open"], extended[i]["close"]) * 1.1
        extended[i]["low"] = min(extended[i]["open"], extended[i]["close"]) * 0.9

    d_full = compute_causal_anti_loss_diagnostics(extended)
    assert d_full[t]["max_open_gap_5bar_bps"] == d_t["max_open_gap_5bar_bps"]
    for k, v in d_t.items():
        assert d_full[t][k] == v

    # Decision at t computed on candles[:t+1] is identical regardless of future bars.
    pred_t_again = predict_shadow_chart_signal([dict(c) for c in extended[: t + 1]], interval="1m")
    assert pred_t_again["anti_loss_allowed"] == pred_t["anti_loss_allowed"]
    assert pred_t_again["anti_loss_veto_reason"] == pred_t["anti_loss_veto_reason"]
    assert pred_t_again["direction"] == pred_t["direction"]

    res_a = evaluate_explainable_anti_loss(interval="1m", direction="CALL", diagnostics=d_t)
    res_b = evaluate_explainable_anti_loss(interval="1m", direction="CALL", diagnostics=d_full[t])
    assert res_a == res_b

    # Sanity: the future gap at t+1 IS visible at t+1 (the lock itself works forward).
    assert d_full[t + 1]["max_open_gap_5bar_bps"] > 2.0


def test_policy_exposes_rule_threshold_and_guardrails(tmp_path: Path) -> None:
    conn = sqlite3.connect(str(tmp_path / "shadow_learning.db"))
    conn.row_factory = sqlite3.Row
    tracker = ChartExhaustionShadowTracker(conn, threading.RLock())
    st = tracker.status()
    policy = st["anti_loss_policy"]
    assert VETO_HIGH_OPEN_GAP_GT_2BP in policy["rules"]["1m"]
    assert VETO_SHORT_AMPLITUDE_LT_6BP in policy["rules"]["1m"]
    assert VETO_TAKER_ALIGNED_BREAKOUT in policy["rules"]["1m"]
    assert VETO_HIGH_OPEN_GAP_GT_2BP not in policy["rules"]["15m"]
    assert policy["thresholds"]["1m_max_open_gap_5bar_bps"] == 2.0
    assert ANTILOSS_1M_MAX_OPEN_GAP_5BAR_BPS == 2.0
    assert policy["level2_inversion_enabled"] is False
    assert ANTI_LOSS_LEVEL2_INVERSION_ENABLED is False
    assert st["DECISION"] == "AGUARDAR"
    assert st["REAL_ORDERS"] == 0
    assert VETO_HIGH_OPEN_GAP_GT_2BP in st["anti_loss_veto_counts_by_reason"]
    conn.close()
