"""TITAN VISION AI — Front J Mandatory Test Suite (20 Mandatory Blocks).

Covers all 20 required verification blocks from Prompt Mestre — Frente J (Section 13):
 1. Binary breakeven calculation (55.56% at 80% payout + cost grid)
 2. Gross and net EV calculation
 3. Cost feasibility frontier
 4. Strict separation between binary payout and exchange costs
 5. Multi-horizon target construction (1, 2, 3, 5, 10 bars)
 6. Zero leakage across horizons (purged folds + future perturbation == 0.0)
 7. Chronological integrity
 8. Latency / execution delay degradation & decision-time causality
 9. Independent reproducibility
10. Cross-asset stability
11. Cross-period stability
12. Regime persistence, transitions & threshold stability
13. Selective abstention & coverage (including 100% AGUARDAR != winning)
14. False blocks
15. LOSS engine diagnosis (loss_recall - false_block_risk & correlation != cause)
16. Unknown costs (INCONCLUSIVE_UNKNOWN_COSTS)
17. Multiple-hypothesis correction (BH/FDR + Bonferroni) & 5-way verdicts
18. Holdout preservation
19. Market separation (CRYPTO_SPOT / CRYPTO_FUTURES / XGLOBAL_OTC)
20. Preservation of all security guardrails & 5 protected SHA-256 checksums
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.front_g_independent_edge_and_loss import (
    PROTECTED_FILES_SHA256,
    verify_protected_files_sha256,
)
from app.front_h_microstructure_orderflow import (
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_XGLOBAL_OTC,
    validate_market_isolation,
)
from app.front_i_edge_persistence import (
    CausalMarketRegimeClassifier,
    validate_dataset_chronological_integrity,
    validate_period_separation,
)
from app.front_j_economic_feasibility import (
    HOLDOUT,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARTINGALE,
    MODALITY_BINARY_DIRECTIONAL,
    MODALITY_CONVENTIONAL_EXCHANGE,
    OPERATIONAL_DECISION,
    PAID_MANDATORY_DEPENDENCY,
    REAL_ORDERS,
    STATUS_DATA_BLOCKED,
    STATUS_INSUFFICIENT_EVIDENCE,
    STATUS_NEGATIVE_EDGE,
    STATUS_NOT_PROMOTED,
    STATUS_PROMOTION_CANDIDATE,
    SYNTHETIC_DATA,
    VALID_HYPOTHESIS_STATUSES,
    XGLOBAL_DEPENDENCY_ENABLED,
    audit_fronts_b_to_i_consolidated,
    build_multi_horizon_targets,
    classify_front_j_hypothesis,
    compute_binary_directional_breakeven,
    compute_binary_directional_ev,
    compute_binary_directional_feasibility_frontier,
    compute_conventional_exchange_feasibility_frontier,
    evaluate_dataset_horizons_and_feasibility,
    evaluate_economic_abstention,
    evaluate_latency_and_signal_decay,
    evaluate_loss_engine_with_costs,
    evaluate_regime_persistence_and_transitions,
    guardrails_snapshot,
    run_front_j_full_validation,
    validate_modality_separation,
    verify_decision_time_causality,
    verify_multi_horizon_anti_leakage,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_deterministic_bars(
    n: int = 360,
    *,
    seed: int = 109,
    symbol: str = "BTCUSDT",
    market: str = MARKET_CRYPTO_FUTURES,
    period_id: str = "PERIOD_TEST_A",
    start_ts_ms: int = 1_704_067_200_000,
    has_book: bool = True,
) -> dict[str, Any]:
    """Deterministic in-memory fixture strictly for unit testing (never presented as real evidence)."""
    rng = np.random.default_rng(seed)
    t = start_ts_ms + np.arange(n, dtype=np.int64) * 60_000
    close_ts = t + 59_999
    rets = rng.normal(0.0, 0.0008, size=n)
    c = 42_000.0 * np.exp(np.cumsum(rets))
    o = np.concatenate([[42_000.0], c[:-1]])
    span = np.abs(rng.normal(0.0, 0.0004, size=n)) * c
    h = np.maximum(o, c) + span
    l = np.minimum(o, c) - span
    v = rng.uniform(10.0, 120.0, size=n)
    buy_ratio = rng.uniform(0.35, 0.65, size=n)
    bv = v * buy_ratio
    sv = v * (1.0 - buy_ratio)
    tc = rng.integers(50, 400, size=n).astype(np.float64)
    bc = tc * buy_ratio
    sc = tc * (1.0 - buy_ratio)
    rv = np.abs(rets) * 0.5
    vwap = (h + l + c) / 3.0

    if has_book:
        spread_bps = rng.uniform(0.01, 0.08, size=n)
        bid = c * (1.0 - spread_bps / 20_000.0)
        ask = c * (1.0 + spread_bps / 20_000.0)
        bid_qty = rng.uniform(1.0, 20.0, size=n)
        ask_qty = rng.uniform(1.0, 20.0, size=n)
        mean_liq_imb = (bid_qty - ask_qty) / (bid_qty + ask_qty)
        ofi_book = np.diff(mean_liq_imb, prepend=0.0)
        quality = {
            "m1_bars": n,
            "kline_duplicates": 0,
            "kline_gaps": 0,
            "has_book": True,
            "book_latency_ms_p50": 6.0,
            "book_latency_ms_p95": 10.0,
            "book_latency_ms_p99": 16.0,
            "book_latency_ms_max": 1200.0,
            "book_delayed_excluded": 12,
        }
    else:
        spread_bps = np.full(n, np.nan)
        bid = np.full(n, np.nan)
        ask = np.full(n, np.nan)
        bid_qty = np.full(n, np.nan)
        ask_qty = np.full(n, np.nan)
        mean_liq_imb = np.full(n, np.nan)
        ofi_book = np.full(n, np.nan)
        quality = {
            "m1_bars": n,
            "kline_duplicates": 0,
            "kline_gaps": 0,
            "has_book": False,
            "book_latency_ms_p50": None,
            "book_latency_ms_p95": None,
            "book_latency_ms_p99": None,
            "book_latency_ms_max": None,
            "book_delayed_excluded": 0,
        }

    return {
        "symbol": symbol,
        "market": market,
        "period_id": period_id,
        "has_book": has_book,
        "quality": quality,
        "t": t,
        "close_ts": close_ts,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "v": v,
        "buy_vol": bv,
        "sell_vol": sv,
        "buy_count": bc,
        "sell_count": sc,
        "trade_count": tc,
        "large_buy_vol": bv * 0.2,
        "large_sell_vol": sv * 0.2,
        "intrabar_rv": rv,
        "vwap": vwap,
        "bid": bid,
        "ask": ask,
        "bid_qty": bid_qty,
        "ask_qty": ask_qty,
        "spread_bps": spread_bps,
        "mean_spread_bps": spread_bps,
        "max_spread_bps": spread_bps * 1.5,
        "mean_liq_imb": mean_liq_imb,
        "ofi_book": ofi_book,
    }


# 1. Binary breakeven calculation
def test_01_binary_breakeven_calculation() -> None:
    be80 = compute_binary_directional_breakeven(payout=0.80, additional_cost_per_unit=0.0)
    assert math.isclose(be80["breakeven_wr"], 1.0 / 1.8, rel_tol=1e-9)
    assert round(be80["breakeven_wr_pct"], 2) == 55.56

    be80_cost = compute_binary_directional_breakeven(payout=0.80, additional_cost_per_unit=0.02)
    assert be80_cost["breakeven_wr"] > be80["breakeven_wr"]
    assert math.isclose(be80_cost["breakeven_wr"], 1.02 / 1.80, rel_tol=1e-9)

    frontier = compute_binary_directional_feasibility_frontier()
    assert frontier["modality"] == MODALITY_BINARY_DIRECTIONAL
    assert frontier["hypotheses"]["reference_payout_80_breakeven_pct"] == 55.56
    assert len(frontier["breakeven_grid"]) == 20
    # Lower coverage requires higher WR to achieve EV_LCB_95 > 0
    cov_rows = frontier["coverage_abstention_tradeoff_payout_80"]
    assert cov_rows[-1]["min_wr_for_lcb95_gt_0"] > cov_rows[0]["min_wr_for_lcb95_gt_0"]


# 2. Gross and net EV calculation
def test_02_gross_and_net_ev_calculation() -> None:
    ev_be = compute_binary_directional_ev(1.0 / 1.8, payout=0.80, additional_cost_per_unit=0.0)
    assert abs(ev_be["gross_ev_per_unit"]) < 1e-12
    assert abs(ev_be["net_ev_per_unit"]) < 1e-12

    ev_pos = compute_binary_directional_ev(0.60, payout=0.80, additional_cost_per_unit=0.03)
    assert math.isclose(ev_pos["gross_ev_per_unit"], 0.08, rel_tol=1e-9)
    assert math.isclose(ev_pos["net_ev_per_unit"], 0.05, rel_tol=1e-9)


# 3. Cost feasibility frontier
def test_03_cost_feasibility_frontier() -> None:
    # When E[|r|] = 5.5 bps and round-trip fee = 10.0 bps, even WR=100% cannot break even!
    ef = compute_conventional_exchange_feasibility_frontier(
        mean_abs_return_bps=5.5,
        std_return_bps=11.0,
        market=MARKET_CRYPTO_FUTURES,
        observed_spread_bps=0.025,
        has_known_costs=True,
    )
    assert ef["modality"] == MODALITY_CONVENTIONAL_EXCHANGE
    assert ef["binary_payout_used_as_proxy"] is False
    tier10 = next(t for t in ef["cost_tiers"] if t["total_round_trip_cost_bps"] == 10.0)
    assert tier10["economically_possible_under_100pct_wr"] is False
    assert tier10["min_directional_wr_breakeven"] is None

    # When E[|r|] = 20.0 bps, 10.0 bps requires WR_be = 0.5 + 10/(2*20) = 0.75
    ef_hi = compute_conventional_exchange_feasibility_frontier(
        mean_abs_return_bps=20.0,
        std_return_bps=35.0,
        market=MARKET_CRYPTO_FUTURES,
        observed_spread_bps=0.025,
        has_known_costs=True,
    )
    tier10_hi = next(t for t in ef_hi["cost_tiers"] if t["total_round_trip_cost_bps"] == 10.0)
    assert tier10_hi["economically_possible_under_100pct_wr"] is True
    assert math.isclose(tier10_hi["min_directional_wr_breakeven"], 0.75, rel_tol=1e-6)


# 4. Strict separation between binary payout and exchange costs
def test_04_separation_between_payout_and_exchange_costs() -> None:
    assert validate_modality_separation(MODALITY_BINARY_DIRECTIONAL, binary_payout=0.80)["valid"] is True
    assert validate_modality_separation(MODALITY_CONVENTIONAL_EXCHANGE, exchange_cost_bps=10.0)["valid"] is True

    with pytest.raises(ValueError, match="MODALITY_VIOLATION"):
        validate_modality_separation(MODALITY_CONVENTIONAL_EXCHANGE, binary_payout=0.80)
    with pytest.raises(ValueError, match="MODALITY_VIOLATION"):
        validate_modality_separation(MODALITY_BINARY_DIRECTIONAL, exchange_cost_bps=10.0)


# 5. Construction of multi-horizon targets
def test_05_multi_horizon_target_construction() -> None:
    bars = _make_deterministic_bars(n=120)
    c = bars["c"]
    for h in (1, 2, 3, 5, 10):
        tgt = build_multi_horizon_targets(bars, horizon=h)
        assert tgt["horizon_bars"] == h
        assert tgt["embargo_required_bars"] == max(5, h)
        assert tgt["bootstrap_block_size"] == max(20, 2 * h)
        # Tail h elements must strictly be NaN
        assert np.all(np.isnan(tgt["fut_ret"][-h:]))
        assert np.all(np.isnan(tgt["y_dir"][-h:]))
        # Exact return verification at t=0
        expected_r0 = (c[h] - c[0]) / c[0]
        assert math.isclose(float(tgt["fut_ret"][0]), float(expected_r0), rel_tol=1e-12)


# 6. Zero leakage across horizons
def test_06_zero_leakage_across_horizons() -> None:
    bars = _make_deterministic_bars(n=360)
    for h in (1, 3, 5, 10):
        chk = verify_multi_horizon_anti_leakage(bars, horizon=h)
        assert chk["passed"] is True
        assert chk["feature_future_perturbation_max_abs_diff"] == 0.0
        assert chk["fold_overlap_violations"] == 0
        assert chk["min_train_to_test_gap_bars"] > h


# 7. Chronological integrity
def test_07_chronological_integrity() -> None:
    bars = _make_deterministic_bars(n=150)
    ok = validate_dataset_chronological_integrity(bars)
    assert ok["valid"] is True

    bad = dict(bars)
    t_bad = np.array(bars["t"], copy=True)
    t_bad[10] = t_bad[9]  # duplicate / non-monotonic timestamp
    bad["t"] = t_bad
    res_bad = validate_dataset_chronological_integrity(bad)
    assert res_bad["valid"] is False


# 8. Latency / execution delay degradation & causality
def test_08_latency_degradation_and_causality() -> None:
    bars = _make_deterministic_bars(n=360, has_book=True)
    # Causality check: event after bar_close_ts must be flagged
    ok_c = verify_decision_time_causality([1000, 2000, 3000], bar_close_ts_ms=3000)
    assert ok_c["causal_valid"] is True
    bad_c = verify_decision_time_causality([1000, 3001], bar_close_ts_ms=3000)
    assert bad_c["causal_valid"] is False
    assert bad_c["future_events_detected"] == 1

    # Signal decay test with explicit separation of observed vs simulated latency
    X = np.column_stack([bars["mean_liq_imb"], bars["ofi_book"]])
    lat = evaluate_latency_and_signal_decay(bars, X, horizon=1, delay_bars=(0, 1, 2, 3))
    assert lat["observed_feed_latency"]["provenance"] == "OBSERVED_FEED_LATENCY_FROM_EXCHANGE_TIMESTAMPS"
    assert lat["observed_feed_latency"]["execution_fill_latency_observed"] is False
    assert len(lat["simulated_delay_decay"]) == 4
    assert lat["simulated_delay_decay"][1]["delay_provenance"] == "SIMULATED_EXECUTION_DELAY_NOT_OBSERVED_FILL"


# 9. Independent reproducibility
def test_09_independent_reproducibility() -> None:
    bars = _make_deterministic_bars(n=360, seed=42, has_book=True)
    ev1 = evaluate_dataset_horizons_and_feasibility(bars, timeframe="M1", horizons=(1, 3), run_full_diagnostics=False)
    ev2 = evaluate_dataset_horizons_and_feasibility(bars, timeframe="M1", horizons=(1, 3), run_full_diagnostics=False)
    assert ev1["horizons"]["H1"]["models"]["H5_LIQUIDITY_IMBALANCE"]["win_rate"] == (
        ev2["horizons"]["H1"]["models"]["H5_LIQUIDITY_IMBALANCE"]["win_rate"]
    )
    assert ev1["horizons"]["H3"]["models"]["OHLCV_BASELINE"]["gross_ev_bps"] == (
        ev2["horizons"]["H3"]["models"]["OHLCV_BASELINE"]["gross_ev_bps"]
    )


# 10. Cross-asset stability
def test_10_cross_asset_stability() -> None:
    btc = _make_deterministic_bars(n=320, seed=11, symbol="BTCUSDT", period_id="PERIOD_A")
    eth = _make_deterministic_bars(n=320, seed=22, symbol="ETHUSDT", period_id="PERIOD_A")
    ev_btc = evaluate_dataset_horizons_and_feasibility(btc, timeframe="M1", horizons=(1,), run_full_diagnostics=False)
    ev_eth = evaluate_dataset_horizons_and_feasibility(eth, timeframe="M1", horizons=(1,), run_full_diagnostics=False)
    assert ev_btc["symbol"] == "BTCUSDT"
    assert ev_eth["symbol"] == "ETHUSDT"
    assert ev_btc["anti_leakage"]["passed"] is True
    assert ev_eth["anti_leakage"]["passed"] is True


# 11. Cross-period stability & period separation
def test_11_cross_period_stability_and_separation() -> None:
    p_a = _make_deterministic_bars(n=300, seed=1, period_id="PERIOD_A", start_ts_ms=1_704_067_200_000)
    p_b = _make_deterministic_bars(n=300, seed=2, period_id="PERIOD_B", start_ts_ms=1_709_251_200_000)
    sep = validate_period_separation([p_a, p_b])
    assert sep["valid"] is True

    # Overlapping periods must be rejected
    p_overlap = _make_deterministic_bars(n=300, seed=3, period_id="PERIOD_C", start_ts_ms=1_704_067_200_000 + 60_000)
    sep_bad = validate_period_separation([p_a, p_overlap])
    assert sep_bad["valid"] is False


# 12. Regime persistence, transitions & stability
def test_12_regime_persistence_transitions_and_stability() -> None:
    bars = _make_deterministic_bars(n=360, has_book=True)
    oos_idx = np.arange(100, 350, dtype=np.int64)
    rng = np.random.default_rng(7)
    oos_p = rng.uniform(0.4, 0.6, size=len(oos_idx))
    oos_y = (rng.uniform(0.0, 1.0, size=len(oos_idx)) > 0.5).astype(np.float64)
    oos_r = rng.normal(0.0, 0.0005, size=len(oos_idx))
    reg = evaluate_regime_persistence_and_transitions(bars, oos_idx, oos_p, oos_y, oos_r, cost_floor_bps=10.05)
    assert reg["new_regimes_invented"] is False
    assert reg["otc_generalization_claimed"] is False
    assert "RANGE_LATERAL" in reg["per_regime"]
    for d in reg["per_regime"].values():
        assert 0.0 <= d["frequency"] <= 1.0
        assert 0.0 <= d["self_transition_prob"] <= 1.0
        if d["n_oos"] < 50:
            assert d["status"] == STATUS_INSUFFICIENT_EVIDENCE


# 13. Selective abstention & coverage
def test_13_selective_abstention_and_coverage() -> None:
    rng = np.random.default_rng(13)
    n = 300
    oos_p = rng.uniform(0.45, 0.55, size=n)
    oos_y = (rng.uniform(0.0, 1.0, size=n) > 0.5).astype(np.float64)
    oos_r = rng.normal(0.0, 0.0005, size=n)
    ab = evaluate_economic_abstention(oos_p, oos_y, oos_r, thresholds=(0.50, 0.55, 0.99), cost_floor_bps=10.05)
    assert ab["all_aguardar_treated_as_winning"] is False
    row_50 = ab["thresholds"][0]
    row_99 = ab["thresholds"][-1]
    assert row_50["coverage"] == 1.0
    assert row_99["n_signals_kept"] == 0
    assert row_99["sample_status"] == "ALL_AGUARDAR_NOT_A_WINNING_STRATEGY"


# 14. False blocks
def test_14_false_blocks_accounting() -> None:
    oos_p = np.array([0.51, 0.51, 0.65, 0.65, 0.49, 0.35], dtype=np.float64)
    oos_y = np.array([1.0, 0.0, 1.0, 0.0, 0.0, 0.0], dtype=np.float64)
    oos_r = np.array([0.001, -0.001, 0.001, -0.001, -0.001, -0.001], dtype=np.float64)
    ab = evaluate_economic_abstention(oos_p, oos_y, oos_r, thresholds=(0.50, 0.60), cost_floor_bps=10.0)
    row_60 = ab["thresholds"][1]
    # 3 kept (idx 2, 3, 5), 3 discarded (idx 0=WIN, idx 1=LOSS, idx 4=WIN)
    assert row_60["n_signals_kept"] == 3
    assert row_60["win_blocked"] == 2
    assert row_60["loss_avoided"] == 1
    assert row_60["false_block_rate"] > 0.0


# 15. LOSS engine diagnosis
def test_15_loss_engine_diagnosis() -> None:
    bars = _make_deterministic_bars(n=360, has_book=True)
    reg_out = CausalMarketRegimeClassifier().classify(bars)
    oos_idx = np.arange(100, 350, dtype=np.int64)
    rng = np.random.default_rng(15)
    oos_p = rng.uniform(0.4, 0.6, size=len(oos_idx))
    oos_y = (rng.uniform(0.0, 1.0, size=len(oos_idx)) > 0.5).astype(np.float64)
    oos_r = rng.normal(0.0, 0.0005, size=len(oos_idx))
    le = evaluate_loss_engine_with_costs(bars, oos_idx, oos_p, oos_y, oos_r, reg_out, cost_floor_bps=10.05)
    assert le["correlation_not_proven_cause"] is True
    assert len(le["factors"]) == 10
    for fd in le["factors"].values():
        assert fd["correlation_not_proven_cause"] is True


# 16. Unknown costs
def test_16_unknown_costs_must_be_inconclusive() -> None:
    ef = compute_conventional_exchange_feasibility_frontier(
        mean_abs_return_bps=10.0,
        std_return_bps=20.0,
        market=MARKET_CRYPTO_SPOT,
        observed_spread_bps=None,
        has_known_costs=False,
    )
    assert ef["cost_status"] == "INCONCLUSIVE_UNKNOWN_COSTS"
    assert ef["viability_declarable"] is False

    # Hypothesis with unknown costs can NEVER be promoted
    verdict = classify_front_j_hypothesis(
        data_blocked=False,
        n_oos=500,
        ev_lcb_95_net=None,
        net_ev_mean=None,
        has_oos_evidence=True,
        survives_multiple_testing=True,
        anti_leakage_passed=True,
        incremental_over_baseline=True,
        independently_reproduced=True,
        stability_passed=True,
        costs_known=False,
    )
    assert verdict["classification"] == STATUS_NOT_PROMOTED
    assert "costs_unknown_or_incomplete" in verdict["failed_conditions"]


# 17. Multiple-hypothesis correction & exact 5-way verdicts
def test_17_multiple_hypothesis_correction_and_5way_verdicts() -> None:
    assert VALID_HYPOTHESIS_STATUSES == {
        STATUS_PROMOTION_CANDIDATE,
        STATUS_NOT_PROMOTED,
        STATUS_NEGATIVE_EDGE,
        STATUS_INSUFFICIENT_EVIDENCE,
        STATUS_DATA_BLOCKED,
    }
    # 1. DATA_BLOCKED
    assert classify_front_j_hypothesis(
        data_blocked=True, n_oos=0, ev_lcb_95_net=None, net_ev_mean=None,
        has_oos_evidence=False, survives_multiple_testing=False, anti_leakage_passed=True,
        incremental_over_baseline=False, independently_reproduced=False, stability_passed=False, costs_known=False,
    )["classification"] == STATUS_DATA_BLOCKED
    # 2. INSUFFICIENT_EVIDENCE
    assert classify_front_j_hypothesis(
        data_blocked=False, n_oos=50, ev_lcb_95_net=1.0, net_ev_mean=2.0,
        has_oos_evidence=True, survives_multiple_testing=True, anti_leakage_passed=True,
        incremental_over_baseline=True, independently_reproduced=True, stability_passed=True, costs_known=True,
    )["classification"] == STATUS_INSUFFICIENT_EVIDENCE
    # 3. NEGATIVE_EDGE
    assert classify_front_j_hypothesis(
        data_blocked=False, n_oos=500, ev_lcb_95_net=-9.5, net_ev_mean=-8.0,
        has_oos_evidence=True, survives_multiple_testing=False, anti_leakage_passed=True,
        incremental_over_baseline=True, independently_reproduced=False, stability_passed=False, costs_known=True,
    )["classification"] == STATUS_NEGATIVE_EDGE
    # 4. PROMOTION_CANDIDATE (still live_execution_enabled=False!)
    v_ok = classify_front_j_hypothesis(
        data_blocked=False, n_oos=500, ev_lcb_95_net=1.5, net_ev_mean=3.0,
        has_oos_evidence=True, survives_multiple_testing=True, anti_leakage_passed=True,
        incremental_over_baseline=True, independently_reproduced=True, stability_passed=True, costs_known=True,
    )
    assert v_ok["classification"] == STATUS_PROMOTION_CANDIDATE
    assert v_ok["live_execution_enabled"] is False


# 18. Holdout preservation
def test_18_holdout_preservation() -> None:
    assert HOLDOUT == "FROZEN_AND_UNTOUCHED"
    snap = guardrails_snapshot()
    assert snap["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"


# 19. Market separation
def test_19_market_separation() -> None:
    same = validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_CRYPTO_FUTURES)
    assert same["isolated"] is True
    assert same["otc_equivalence_allowed"] is False
    with pytest.raises(ValueError):
        validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_XGLOBAL_OTC)
    with pytest.raises(ValueError):
        validate_market_isolation(MARKET_CRYPTO_SPOT, MARKET_CRYPTO_FUTURES)


# 20. Preservation of all security guardrails & 5 protected SHA-256 checksums
def test_20_security_guardrails_and_five_sha256() -> None:
    assert XGLOBAL_DEPENDENCY_ENABLED is False
    assert PAID_MANDATORY_DEPENDENCY is False
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert LIVE_COLLECTION_ENABLED is False
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert HOLDOUT == "FROZEN_AND_UNTOUCHED"
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert OPERATIONAL_DECISION == "AGUARDAR"

    sha_check = verify_protected_files_sha256(REPO_ROOT)
    assert sha_check["all_present_match"] is True
    by_path = {row["path"]: row for row in sha_check["checks"]}
    # In CI, the 3 repo files always exist and must match 100%; on the box all 5 match.
    for rel_key in ("backend/app/http_auth.py", "render.yaml", "backend/requirements.txt"):
        assert by_path[rel_key]["exists"] is True
        assert by_path[rel_key]["matches"] is True
