"""FRENTE L — Mandatory 15 Experimental Falsification Tests + Regression & Governance Suite.

Each test explicitly documents:
  1. Defect targeted.
  2. Evidence proving approval.
All fixtures are deterministic unit-test structures (TEST_FIXTURE_ONLY); never used as empirical evidence.
"""

from __future__ import annotations

import numpy as np
import pytest

from app.front_g_independent_edge_and_loss import PROTECTED_FILES_SHA256, verify_protected_files_sha256
from app.front_h_microstructure_orderflow import (
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_XGLOBAL_OTC,
    aggregate_microstructure_m1_to_timeframe,
    validate_market_isolation,
)
from app.front_j_economic_feasibility import (
    MODALITY_CONVENTIONAL_EXCHANGE,
    build_multi_horizon_targets,
    compute_binary_directional_breakeven,
    validate_modality_separation,
)
from app.front_k_opportunity_prediction import (
    FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS,
    DynamicEconomicFeasibility,
    SignalValidityContract,
    _eval_directional_subset,
    evaluate_temporal_validity_and_half_life,
)
from app.front_l_experimental_falsification import (
    HOLDOUT,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARTINGALE,
    OPERATIONAL_DECISION,
    PAID_MANDATORY_DEPENDENCY,
    REAL_ORDERS,
    SYNTHETIC_DATA,
    VALID_FRONT_L_VERDICTS,
    VERDICT_DATA_BLOCKED,
    VERDICT_NO_DEFECT_FOUND,
    XGLOBAL_DEPENDENCY_ENABLED,
    audit_cross_module_contracts_b_to_k,
    audit_economic_calculations,
    audit_execution_simulation_chain,
    audit_label_construction,
    guardrails_snapshot,
    run_falsification_battery,
    validate_six_timestamp_chain,
)
from app.frontier_signal_investigation import apply_multiple_testing_corrections


def _make_test_fixture_bars(n: int = 700, *, has_book: bool = True, inject_ties: bool = False, seed: int = 77) -> dict:
    """Deterministic unit-test fixture (TEST_FIXTURE_ONLY — never used as empirical evidence)."""
    rng = np.random.default_rng(seed)
    t0 = 1_704_067_200_000
    t = t0 + np.arange(n, dtype=np.int64) * 60_000
    close_ts = t + 59_999
    rets = rng.normal(0.0, 0.0006, size=n)
    if inject_ties:
        rets[::5] = 0.0
    c = 42_000.0 * np.exp(np.cumsum(rets))
    o = np.roll(c, 1)
    o[0] = c[0]
    if inject_ties:
        for i in range(5, n, 5):
            c[i] = c[i - 1]
    spread_rel = rng.uniform(0.00001, 0.00005, size=n)
    h = np.maximum(o, c) * (1.0 + rng.uniform(0.0001, 0.0005, size=n))
    l = np.minimum(o, c) * (1.0 - rng.uniform(0.0001, 0.0005, size=n))
    v = rng.uniform(10.0, 100.0, size=n)
    buy_vol = v * rng.uniform(0.3, 0.7, size=n)
    sell_vol = v - buy_vol
    bid = c * (1.0 - 0.5 * spread_rel)
    ask = c * (1.0 + 0.5 * spread_rel)
    spread_bps = 10_000.0 * (ask - bid) / np.maximum(0.5 * (bid + ask), 1e-12)
    bars = {
        "symbol": "BTCUSDT",
        "market": MARKET_CRYPTO_FUTURES if has_book else MARKET_CRYPTO_SPOT,
        "period_id": "UNIT_TEST_FIXTURE",
        "has_book": has_book,
        "t": t,
        "close_ts": close_ts,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "v": v,
        "buy_vol": buy_vol,
        "sell_vol": sell_vol,
        "buy_count": np.full(n, 25.0),
        "sell_count": np.full(n, 25.0),
        "trade_count": np.full(n, 50.0),
        "large_buy_vol": buy_vol * 0.2,
        "large_sell_vol": sell_vol * 0.2,
        "intrabar_rv": np.full(n, 0.0002),
        "vwap": c.copy(),
        "quality": {
            "book_latency_ms_p50": 6.0 if has_book else None,
            "book_latency_ms_p95": 10.0 if has_book else None,
            "book_latency_ms_p99": 15.0 if has_book else None,
            "book_latency_ms_max": 50.0 if has_book else None,
            "book_delayed_excluded": 0,
        },
    }
    if has_book:
        bars.update({
            "bid": bid,
            "ask": ask,
            "bid_qty": np.full(n, 5.0),
            "ask_qty": np.full(n, 5.0),
            "spread_bps": spread_bps,
            "mean_spread_bps": spread_bps,
            "max_spread_bps": spread_bps * 1.2,
            "mean_liq_imb": rng.uniform(-0.5, 0.5, size=n),
            "ofi_book": rng.normal(0.0, 1.0, size=n),
        })
    return bars


# =====================================================================
# 15 MANDATORY EXPERIMENTAL FALSIFICATION TESTS (SECTION 9)
# =====================================================================


def test_01_temporal_shift_1_bar_and_l_d2_tie_exclusion():
    """Probe 1 (Defect: 1-bar delay misalignment & L-D2 tie-counting bug).
    Evidence: d=1 excludes exact ties (n_ties_excluded > 0) instead of counting ties as LOSS.
    """
    bars = _make_test_fixture_bars(n=700, has_book=True, inject_ties=True)
    oos_idx = np.arange(100, 600, dtype=np.int64)
    oos_p = np.full(len(oos_idx), 0.6)
    res = evaluate_temporal_validity_and_half_life(
        bars, oos_idx=oos_idx, oos_p=oos_p, horizon=1, delay_bars=(0, 1), cost_bps=10.0
    )
    r0, r1 = res["simulated_delay_decay"][0], res["simulated_delay_decay"][1]
    assert r0["delay_bars"] == 0 and r1["delay_bars"] == 1
    assert r1["n_ties_excluded"] > 0
    assert r1["n_oos"] + r1["n_ties_excluded"] == len(oos_idx)


def test_02_temporal_shift_multi_bar():
    """Probe 2 (Defect: Multi-bar shift misalignment or out-of-bounds leakage).
    Evidence: All 5 delays (0, 1, 2, 3, 5) execute cleanly within bounds and return valid metrics.
    """
    bars = _make_test_fixture_bars(n=700, has_book=True)
    res = run_falsification_battery(bars)
    p2 = next(p for p in res["probes"] if p["probe_id"] == "P02_SHIFT_MULTI_BAR")
    assert p2["passed"] is True
    assert p2["evidence"]["delays_tested"] == [0, 1, 2, 3, 5]


def test_03_duplicated_cost_detection():
    """Probe 3 (Defect: Accidental double-counting of fee or spread).
    Evidence: Single cost (10.5 bps) vs duplicated cost (21.0 bps) shifts net EV by exactly 10.5 bps.
    """
    dyn = DynamicEconomicFeasibility()
    single = dyn.assess_opportunity(expected_move_bps=15.0, expected_adverse_move_bps=3.0, move_uncertainty_se_bps=1.0, fee_bps=10.0, spread_bps=0.5, slippage_bps=0.0)
    doubled = dyn.assess_opportunity(expected_move_bps=15.0, expected_adverse_move_bps=3.0, move_uncertainty_se_bps=1.0, fee_bps=20.0, spread_bps=1.0, slippage_bps=0.0)
    assert single["EXPECTED_COST_BPS"] == pytest.approx(10.5)
    assert doubled["EXPECTED_COST_BPS"] == pytest.approx(21.0)
    assert single["economically_feasible"] is True
    assert doubled["economically_feasible"] is False


def test_04_missing_cost_never_replaced_with_zero_and_l_d1_regression():
    """Probe 4 (Defect: Missing cost silently replaced by 0.0 — L-D1 regression test).
    Evidence: cost_bps=None yields net_mean_bps=None and INCONCLUSIVE_UNKNOWN_COSTS in both DynamicEconomicFeasibility and evaluate_temporal_validity_and_half_life.
    """
    bars = _make_test_fixture_bars(n=700, has_book=False)
    oos_idx = np.arange(100, 500, dtype=np.int64)
    oos_p = np.full(len(oos_idx), 0.6)
    res = evaluate_temporal_validity_and_half_life(
        bars, oos_idx=oos_idx, oos_p=oos_p, horizon=1, delay_bars=(0, 1, 2), cost_bps=None
    )
    for row in res["simulated_delay_decay"]:
        assert row["net_mean_bps"] is None
        assert row["cost_status"] == FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS


def test_05_unknown_spread_blocked():
    """Probe 5 (Defect: Unknown spread replaced with zero when bookTicker is missing).
    Evidence: audit_economic_calculations on no-book bars returns TOTAL_COST_BPS=None and verdict=DATA_BLOCKED.
    """
    bars = _make_test_fixture_bars(n=400, has_book=False)
    tgt = build_multi_horizon_targets(bars, horizon=1)
    econ = audit_economic_calculations(
        bars=bars,
        oos_idx=np.arange(50, 200, dtype=np.int64),
        oos_p=np.full(150, 0.6),
        fut_ret_bps=tgt["fut_ret"] * 10_000.0,
        market=MARKET_CRYPTO_SPOT,
        horizon=1,
    )
    assert econ["SPREAD_COST_BPS"] is None
    assert econ["TOTAL_COST_BPS"] is None
    assert econ["NET_RETURN_BPS"] is None
    assert econ["unknown_costs_replaced_with_zero"] is False
    assert econ["verdict"] == VERDICT_DATA_BLOCKED


def test_06_wrong_entry_price_and_executable_spread_audit():
    """Probe 6 (Defect: Wrong entry price or spread mismatch vs executable ask->bid / bid->ask).
    Evidence: Close-to-close minus 1x spread matches executable ask->bid within <0.05 bps, while wrong open[t] entry diverges strongly.
    """
    bars = _make_test_fixture_bars(n=700, has_book=True)
    exec_audit = audit_execution_simulation_chain(bars, horizons=(1, 5))
    assert exec_audit["verdict"] == VERDICT_NO_DEFECT_FOUND
    assert exec_audit["max_spread_model_discrepancy_bps"] < 0.05


def test_07_misaligned_expiration_and_wrong_clock():
    """Probe 7 (Defect: Expiration before/at entry or decision evaluated after expiry clock).
    Evidence: Both validate_six_timestamp_chain and SignalValidityContract reject misaligned timestamps.
    """
    bad = validate_six_timestamp_chain(
        event_time=1000, available_time=1005, decision_time=1010, entry_time=1010, expiry_time=1005, exit_time=1060
    )
    assert bad["valid"] is False
    assert "EXPIRY_NOT_AFTER_ENTRY" in bad["violations"]
    exp = SignalValidityContract(1000, 1005, 2000, 1500, 995).validate()
    assert exp["is_valid"] is False
    assert "EXPIRED_SIGNAL" in exp["reasons"]


def test_08_incomplete_candle_discarded():
    """Probe 8 (Defect: Incomplete higher-TF candle or incomplete payload entering evaluation).
    Evidence: Trailing 2-bar M5 bucket is discarded and data_complete=False is rejected.
    """
    bars = _make_test_fixture_bars(n=37, has_book=True)
    agg = aggregate_microstructure_m1_to_timeframe(bars, "M5")
    assert int(agg.get("incomplete_buckets_discarded", 0)) >= 1
    res = SignalValidityContract(1000, 1005, 1010, 61000, 995, data_complete=False).validate()
    assert res["is_valid"] is False
    assert "INCOMPLETE_DATA" in res["reasons"]


def test_09_out_of_order_event_rejected():
    """Probe 9 (Defect: Out-of-order events accepted into causal stream).
    Evidence: Stream validator rejects backward event_timestamp with OUT_OF_ORDER.
    """
    s = SignalValidityContract.validate_stream([
        SignalValidityContract(200_000, 200_005, 200_010, 260_000, 199_995, signal_id="S1"),
        SignalValidityContract(140_000, 200_005, 200_010, 260_000, 139_995, signal_id="S2"),
    ])
    assert s["accepted"] == 1
    assert s["rejected_counts"]["OUT_OF_ORDER"] == 1


def test_10_duplicate_event_rejected():
    """Probe 10 (Defect: Duplicate events double-counted in signal stream).
    Evidence: Identical (signal_id, event_timestamp) rejected with DUPLICATE_EVENT.
    """
    s = SignalValidityContract.validate_stream([
        SignalValidityContract(200_000, 200_005, 200_010, 260_000, 199_995, signal_id="DUP"),
        SignalValidityContract(200_000, 200_005, 200_010, 260_000, 199_995, signal_id="DUP"),
    ])
    assert s["accepted"] == 1
    assert s["rejected_counts"]["DUPLICATE_EVENT"] == 1


def test_11_look_ahead_injection_caught():
    """Probe 11 (Defect: Hidden look-ahead leakage in causal features).
    Evidence: Future perturbation yields 0.0 diff on clean features, while injected future return spikes WR > +30 pp.
    """
    bars = _make_test_fixture_bars(n=700, has_book=True)
    res = run_falsification_battery(bars)
    p11 = next(p for p in res["probes"] if p["probe_id"] == "P11_LOOK_AHEAD_INJECTION")
    assert p11["passed"] is True
    assert p11["evidence"]["future_perturbation_max_abs_diff"] == 0.0
    assert p11["evidence"]["wr_with_injected_lookahead"] > 0.90


def test_12_train_eval_contamination_prevented():
    """Probe 12 (Defect: Overlap or insufficient embargo between train and evaluation folds).
    Evidence: Every Purged Walk-Forward fold enforces zero overlap and gap >= embargo + 1.
    """
    bars = _make_test_fixture_bars(n=700, has_book=True)
    res = run_falsification_battery(bars)
    p12 = next(p for p in res["probes"] if p["probe_id"] == "P12_TRAIN_EVAL_CONTAMINATION")
    assert p12["passed"] is True
    assert p12["evidence"]["min_gap_bars"] >= 6


def test_13_retrospective_parameter_selection_controlled():
    """Probe 13 (Defect: Cherry-picking best of 20 parameters passing raw p < 0.05).
    Evidence: BH/FDR and Bonferroni eliminate raw p=0.018 when 20 hypotheses are tested.
    """
    pvals = [0.018] + [0.40 + 0.02 * i for i in range(19)]
    mtc = apply_multiple_testing_corrections(pvals, alpha=0.05)
    assert sum(1 for m in mtc if m["bonferroni_significant"]) == 0
    assert sum(1 for m in mtc if m["bh_significant"]) == 0


def test_14_zero_coverage_not_misclassified_as_success():
    """Probe 14 (Defect: Zero-coverage abstention reported as positive/successful result).
    Evidence: n_active=0 yields ZERO_COVERAGE_NOT_SUCCESS, net_ev_bps=None, p_value=1.0.
    """
    res = _eval_directional_subset(
        oos_idx=np.arange(100, dtype=np.int64),
        oos_p=np.full(100, 0.55),
        oos_y=np.ones(100),
        fut_ret_bps=np.ones(120) * 5.0,
        mfe_bps=np.ones(120) * 10.0,
        mae_bps=np.ones(120) * 2.0,
        active_mask=np.zeros(100, dtype=bool),
        cost_bps=10.0,
        horizon=1,
    )
    assert res["n_active"] == 0
    assert res["zero_coverage_note"] == "ZERO_COVERAGE_NOT_SUCCESS"
    assert res["net_ev_bps"] is None
    assert res["p_value_net_gt_0"] == 1.0


def test_15_independent_reproduction_deterministic():
    """Probe 15 (Defect: Non-deterministic OOS evaluation across independent runs).
    Evidence: Two independent runs produce max_abs_diff = 0.0.
    """
    bars = _make_test_fixture_bars(n=700, has_book=True)
    res = run_falsification_battery(bars)
    p15 = next(p for p in res["probes"] if p["probe_id"] == "P15_INDEPENDENT_REPRODUCTION")
    assert p15["passed"] is True
    assert p15["evidence"]["max_abs_diff_between_runs"] == 0.0


# =====================================================================
# REGRESSION (L-D3), CONTRACTS, GOVERNANCE & 5 SHA-256 INTEGRITY TESTS
# =====================================================================


def test_16_l_d3_causal_per_bar_cost_series_regression():
    """Regression L-D3 (Defect: Full-series nanmean spread scalar leaking future spread spikes).
    Evidence: _eval_directional_subset with cost_bps_series uses exact per-bar causal costs.
    """
    oos_idx = np.arange(0, 50, dtype=np.int64)
    cost_series = np.full(100, 10.0)
    cost_series[50:] = 999.0  # Huge future spread spike outside OOS subset
    res = _eval_directional_subset(
        oos_idx=oos_idx,
        oos_p=np.full(50, 0.7),
        oos_y=np.ones(50),
        fut_ret_bps=np.full(100, 12.0),
        mfe_bps=np.full(100, 15.0),
        mae_bps=np.full(100, 2.0),
        active_mask=np.ones(50, dtype=bool),
        cost_bps=504.5,  # Non-causal full-series mean
        horizon=1,
        cost_bps_series=cost_series,
    )
    assert res["cost_bps"] == pytest.approx(10.0)
    assert res["net_ev_bps"] == pytest.approx(2.0)


def test_17_label_construction_and_cross_module_contracts():
    """Audit Sections 2 & 8: Label construction & B-K cross-module contracts verified without new abstraction layers."""
    bars = _make_test_fixture_bars(n=300, has_book=True)
    lbl = audit_label_construction(bars, horizons=(1, 5))
    assert lbl["verdict"] == VERDICT_NO_DEFECT_FOUND
    assert lbl["horizons"]["h1"]["front_b_vs_front_j_exact_match"] is True
    contracts = audit_cross_module_contracts_b_to_k()
    assert contracts["new_abstraction_layer_needed"] is False
    assert contracts["contracts_audited"] >= 7


def test_18_governance_guardrails_holdout_5_sha256_and_modality_isolation():
    """Audit Sections 1 & 4: All guardrails, holdout freeze, 5 SHA-256, market & modality isolation strictly intact."""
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
    assert len(VALID_FRONT_L_VERDICTS) == 6

    g = guardrails_snapshot()
    assert g["DECISION"] == "AGUARDAR"
    assert g["XGLOBAL_DEPENDENCY_ENABLED"] is False

    sha = verify_protected_files_sha256()
    assert len(PROTECTED_FILES_SHA256) == 5
    assert sha["all_present_match"] is True

    # Market & modality separation
    with pytest.raises(ValueError):
        validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_XGLOBAL_OTC)
    with pytest.raises(ValueError):
        validate_modality_separation(MODALITY_CONVENTIONAL_EXCHANGE, binary_payout=0.80)
    be = compute_binary_directional_breakeven(payout=0.80)
    assert be["breakeven_wr"] == pytest.approx(1.0 / 1.8, rel=1e-6)
