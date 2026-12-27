"""TITAN VISION AI — Front I Mandatory 18-Block Test Suite.

Covers all 18 mandatory blocks from Prompt Mestre Front I (Section 13):
1. Chronological integrity
2. Zero future leakage (features + causal regime engine)
3. Strict market separation
4. Strict chronological period separation (anti-stitching & overlap guard)
5. Holdout preservation
6. Independent reproducibility of H5_LIQUIDITY_IMBALANCE
7. Cross-asset stability & non-generalization detection
8. Causal market regime stability & threshold perturbation
9. Unknown costs fail-closed handling
10. Selective abstention & 100% AGUARDAR warning
11. False blocks (WINs blocked) measurement
12. Incremental LOSS engine (10 factors & epistemic separation)
13. Multiple-hypothesis correction (BH/FDR + Bonferroni)
14. Missing data (NaN) detection
15. Duplicate timestamp detection
16. Out-of-order timestamp detection
17. Regression of existing Front B/G/H engines
18. Preservation of all security guardrails & 5 protected SHA-256 checksums
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.front_b_predictive_intelligence import CausalLossRegimeDetector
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
    CAUSAL_REGIME_CATEGORIES,
    DECISION_AGUARDAR,
    FRONT_I_MODE,
    HOLDOUT,
    INTERACTION_CATALOG,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    LOSS_FACTOR_SPECS,
    MARTINGALE,
    OPERATIONAL_DECISION,
    PAID_MANDATORY_DEPENDENCY,
    REAL_ORDERS,
    STATUS_INSUFFICIENT_EVIDENCE,
    STATUS_NEGATIVE_EDGE,
    STATUS_NOT_PROMOTED,
    STATUS_PROMOTED_CANDIDATE,
    SYNTHETIC_DATA,
    XGLOBAL_DEPENDENCY_ENABLED,
    CausalMarketRegimeClassifier,
    build_cost_sensitivity_report,
    classify_hypothesis_promotion,
    compute_h5_features_param,
    evaluate_front_i_loss_engine,
    evaluate_h5_persistence_on_dataset,
    evaluate_interactions_and_ablation,
    evaluate_regime_threshold_stability_and_baseline_comparison,
    evaluate_selective_abstention_gate,
    guardrails_snapshot,
    run_front_i_full_validation,
    validate_dataset_chronological_integrity,
    validate_period_separation,
    verify_regime_anti_leakage,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_deterministic_fixture_bars(
    *,
    n: int = 360,
    seed: int = 17,
    symbol: str = "BTCUSDT",
    market: str = MARKET_CRYPTO_FUTURES,
    period_id: str = "FIXTURE_PERIOD_A",
    start_ms: int = 1_704_067_200_000,
    has_book: bool = True,
) -> dict:
    """Deterministic unit-test fixture ONLY (never used for empirical claims)."""
    rng = np.random.default_rng(seed)
    t = start_ms + np.arange(n, dtype=np.int64) * 60_000
    close_ts = t + 59_999
    rets = rng.normal(0.0, 0.0008, size=n)
    c = 42_000.0 * np.exp(np.cumsum(rets))
    o = np.concatenate([[42_000.0], c[:-1]])
    spread_raw = np.abs(rng.normal(0.0003, 0.00015, size=n))
    h = np.maximum(o, c) * (1.0 + spread_raw)
    l = np.minimum(o, c) * (1.0 - spread_raw)
    buy_vol = rng.uniform(5.0, 50.0, size=n)
    sell_vol = rng.uniform(5.0, 50.0, size=n)
    v = buy_vol + sell_vol
    buy_count = rng.integers(20, 200, size=n).astype(np.float64)
    sell_count = rng.integers(20, 200, size=n).astype(np.float64)
    trade_count = buy_count + sell_count
    large_buy_vol = buy_vol * rng.uniform(0.1, 0.4, size=n)
    large_sell_vol = sell_vol * rng.uniform(0.1, 0.4, size=n)
    intrabar_rv = np.abs(rng.normal(0.0005, 0.0002, size=n)) + 1e-6
    vwap = (o + h + l + c) / 4.0

    bars = {
        "symbol": symbol,
        "market": market,
        "period_id": period_id,
        "dates": ["fixture-day-1"],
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
        "buy_count": buy_count,
        "sell_count": sell_count,
        "trade_count": trade_count,
        "large_buy_vol": large_buy_vol,
        "large_sell_vol": large_sell_vol,
        "intrabar_rv": intrabar_rv,
        "vwap": vwap,
        "quality": {"m1_bars": n, "trade_total_rows": int(np.sum(trade_count)), "has_book": has_book},
    }
    if has_book:
        bid_qty = rng.uniform(1.0, 30.0, size=n)
        ask_qty = rng.uniform(1.0, 30.0, size=n)
        bars["bid"] = c * (1.0 - 1e-5)
        bars["ask"] = c * (1.0 + 1e-5)
        bars["bid_qty"] = bid_qty
        bars["ask_qty"] = ask_qty
        bars["mean_liq_imb"] = (bid_qty - ask_qty) / (bid_qty + ask_qty)
        bars["ofi_book"] = rng.normal(0.0, 1.0, size=n)
        bars["spread_bps"] = rng.uniform(0.02, 0.35, size=n)
        bars["mean_spread_bps"] = bars["spread_bps"] * 1.02
        bars["max_spread_bps"] = bars["spread_bps"] * 1.4
    return bars


# 1. Chronological integrity
def test_01_chronological_integrity_valid_series():
    bars = _make_deterministic_fixture_bars(n=200)
    res = validate_dataset_chronological_integrity(bars)
    assert res["valid"] is True
    assert res["duplicates"] == 0
    assert res["out_of_order"] == 0
    assert res["gaps"] == 0
    assert res["missing_ohlcv"] == 0


# 2. Zero future leakage (causal regime engine + H5 features)
def test_02_zero_future_leakage_regime_and_h5():
    bars = _make_deterministic_fixture_bars(n=240, has_book=True)
    al = verify_regime_anti_leakage(bars)
    assert al["passed"] is True
    assert al["max_abs_diff"] == 0.0
    assert al["label_mismatches"] == 0

    # H5 parameter sweep must also have zero future leakage
    t_cut = 150
    pert = {k: (np.array(v, copy=True) if isinstance(v, np.ndarray) else v) for k, v in bars.items()}
    pert["bid_qty"][t_cut + 1 :] *= 3.5
    pert["mean_liq_imb"][t_cut + 1 :] = -0.99
    X0, _, _ = compute_h5_features_param(bars, z_window=20)
    X1, _, _ = compute_h5_features_param(pert, z_window=20)
    assert float(np.max(np.abs(X0[: t_cut + 1] - X1[: t_cut + 1]))) == 0.0


# 3. Strict market separation
def test_03_strict_market_separation():
    assert validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_CRYPTO_FUTURES)["isolated"] is True
    with pytest.raises(ValueError):
        validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_XGLOBAL_OTC)
    with pytest.raises(ValueError):
        validate_market_isolation(MARKET_CRYPTO_SPOT, MARKET_CRYPTO_FUTURES)


# 4. Strict period separation (rejects stitched periods and overlapping periods)
def test_04_strict_period_separation():
    ds_a = _make_deterministic_fixture_bars(n=120, period_id="PERIOD_A", start_ms=1_704_067_200_000)
    ds_b = _make_deterministic_fixture_bars(n=120, period_id="PERIOD_B", start_ms=1_709_251_200_000)
    ok = validate_period_separation([ds_a, ds_b])
    assert ok["valid"] is True

    # Overlapping periods must fail
    ds_ov = _make_deterministic_fixture_bars(n=120, period_id="PERIOD_OVERLAP", start_ms=1_704_067_200_000 + 60_000)
    bad_ov = validate_period_separation([ds_a, ds_ov])
    assert bad_ov["valid"] is False
    assert any("overlapping_periods" in v for v in bad_ov["violations"])

    # Artificially stitched period (>24h jump inside one series) must fail
    stitched = _make_deterministic_fixture_bars(n=120, period_id="STITCHED")
    stitched["t"][60:] += 5 * 86_400_000
    bad_st = validate_period_separation([stitched])
    assert bad_st["valid"] is False
    assert any("artificially_stitched_period" in v for v in bad_st["violations"])


# 5. Holdout preservation
def test_05_holdout_preserved_and_untouched():
    snap = guardrails_snapshot()
    assert snap["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    sha_res = verify_protected_files_sha256(REPO_ROOT)
    checks_by_path = {c["path"]: c for c in sha_res["checks"]}
    holdout_key = "/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json"
    assert holdout_key in checks_by_path
    if checks_by_path[holdout_key]["exists"]:
        assert checks_by_path[holdout_key]["matches"] is True


# 6. H5 reproducibility & DATA_BLOCKED when no bookTicker
def test_06_h5_reproducibility_and_data_blocked():
    bars_book = _make_deterministic_fixture_bars(n=360, seed=42, has_book=True)
    r1 = evaluate_h5_persistence_on_dataset(bars_book)
    r2 = evaluate_h5_persistence_on_dataset(bars_book)
    assert r1["status"] == "EVALUATED"
    assert r1["h5_default"]["win_rate"] == r2["h5_default"]["win_rate"]
    assert r1["h5_default"]["auc"] == r2["h5_default"]["auc"]
    assert len(r1["parameter_stability"]) == 9  # 3 windows x 3 C values

    bars_nobook = _make_deterministic_fixture_bars(n=360, seed=42, has_book=False)
    r_nb = evaluate_h5_persistence_on_dataset(bars_nobook)
    assert r_nb["status"] == "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK"
    assert r_nb["promotion_status"] == STATUS_INSUFFICIENT_EVIDENCE


# 7. Cross-asset stability & strict promotion rejection
def test_07_cross_asset_stability_required_for_promotion():
    res = classify_hypothesis_promotion(
        n_oos=2000,
        ev_lcb_95=0.05,
        net_mean_bps=1.2,
        cost_status="OBSERVED_SPREAD_PLUS_DOCUMENTED_FEE",
        bh_significant=True,
        bonferroni_significant=True,
        anti_leakage_passed=True,
        temporal_stable=True,
        cross_asset_stable=False,
        incremental_over_baseline=True,
        reproduced_independently=True,
    )
    assert res["promoted"] is False
    assert res["classification"] == STATUS_NOT_PROMOTED
    assert "failed_cross_asset_stability" in res["failed_criteria"]


# 8. Causal market regime stability & comparison vs Front B detector
def test_08_causal_regime_categories_and_stability():
    bars = _make_deterministic_fixture_bars(n=300, has_book=True)
    clf = CausalMarketRegimeClassifier()
    out = clf.classify(bars)
    assert set(out["flags"].keys()) == set(CAUSAL_REGIME_CATEGORIES)
    assert len(out["primary_regimes"]) == 300
    assert 0.0 <= out["mean_uncertainty"] <= 1.0

    stab = evaluate_regime_threshold_stability_and_baseline_comparison(bars)
    assert 0.0 <= stab["threshold_minus_15pct_agreement"] <= 1.0
    assert 0.0 <= stab["threshold_plus_15pct_agreement"] <= 1.0
    assert 0.0 <= stab["adverse_agreement_vs_front_b"] <= 1.0


# 9. Unknown costs fail-closed handling
def test_09_unknown_costs_never_promoted():
    bars_nb = _make_deterministic_fixture_bars(n=300, has_book=False, market=MARKET_CRYPTO_SPOT)
    idx = np.arange(50, 250, dtype=np.int64)
    p = np.full(len(idx), 0.6, dtype=np.float64)
    cs = build_cost_sensitivity_report(bars_nb, idx, p, MARKET_CRYPTO_SPOT)
    assert cs["cost_status"] == "INCONCLUSIVE_UNKNOWN_COSTS"
    assert cs["observed_spread_bps"] is None
    assert cs["scenarios"]["sim_maker_vip0_4bps_rt"]["kind"] == "COST_SIMULATION_NOT_OBSERVED"

    promo = classify_hypothesis_promotion(
        n_oos=500,
        ev_lcb_95=0.05,
        net_mean_bps=None,
        cost_status="INCONCLUSIVE_UNKNOWN_COSTS",
        bh_significant=True,
        bonferroni_significant=True,
        anti_leakage_passed=True,
        temporal_stable=True,
        cross_asset_stable=True,
        incremental_over_baseline=True,
        reproduced_independently=True,
    )
    assert promo["promoted"] is False
    assert "unknown_costs" in promo["failed_criteria"]


# 10. Selective abstention & 100% AGUARDAR warning
def test_10_selective_abstention_flags_100pct_aguardar():
    bars = _make_deterministic_fixture_bars(n=260, has_book=True)
    reg = CausalMarketRegimeClassifier().classify(bars)
    idx = np.arange(40, 240, dtype=np.int64)
    # Probabilities clustered at 0.505 -> high thresholds yield 100% AGUARDAR
    p = np.full(len(idx), 0.505, dtype=np.float64)
    y = (np.arange(len(idx)) % 2).astype(np.float64)
    gate = evaluate_selective_abstention_gate(bars, idx, p, y, reg, MARKET_CRYPTO_FUTURES)
    thr_60 = [r for r in gate["thresholds"] if abs(r["threshold"] - 0.60) < 1e-6][0]
    assert thr_60["coverage"] == 0.0
    assert thr_60["abstention_rate"] == 1.0
    assert thr_60["abstention_warning"] == "100%_AGUARDAR_NOT_AN_ASSERTIVENESS_IMPROVEMENT"
    assert thr_60["sample_status"] == STATUS_INSUFFICIENT_EVIDENCE


# 11. False blocks (WINs blocked) accurately measured
def test_11_false_blocks_measured_accurately():
    bars = _make_deterministic_fixture_bars(n=260, has_book=True)
    reg = CausalMarketRegimeClassifier().classify(bars)
    idx = np.arange(40, 240, dtype=np.int64)
    p = np.where(np.arange(len(idx)) < 100, 0.51, 0.57)
    y = np.ones(len(idx), dtype=np.float64)  # all up -> all predictions are WINs
    gate = evaluate_selective_abstention_gate(bars, idx, p, y, reg, MARKET_CRYPTO_FUTURES)
    thr_54 = [r for r in gate["thresholds"] if abs(r["threshold"] - 0.54) < 1e-6][0]
    assert thr_54["win_blocked"] == 100
    assert thr_54["false_block_rate"] == pytest.approx(0.5)


# 12. Incremental LOSS engine (10 factors & epistemic separation)
def test_12_loss_engine_10_factors_and_epistemic_classes():
    bars = _make_deterministic_fixture_bars(n=300, has_book=True)
    reg = CausalMarketRegimeClassifier().classify(bars)
    idx = np.arange(50, 280, dtype=np.int64)
    rng = np.random.default_rng(9)
    p = rng.uniform(0.45, 0.55, size=len(idx))
    y = rng.integers(0, 2, size=len(idx)).astype(np.float64)
    out = evaluate_front_i_loss_engine(bars, idx, p, y, reg)
    assert len(out["factors"]) == 10
    for spec in LOSS_FACTOR_SPECS:
        f = out["factors"][spec["id"]]
        assert f["epistemic_class"] in {"OBSERVED_CAUSE", "HYPOTHESIS", "INFERENCE"}
        assert "loss_recall_minus_false_block_risk" in f


# 13. Multiple-hypothesis correction & promotion statuses
def test_13_multiple_hypothesis_and_promotion_statuses():
    neg = classify_hypothesis_promotion(
        n_oos=500,
        ev_lcb_95=-0.08,
        net_mean_bps=-9.5,
        cost_status="OBSERVED_SPREAD_PLUS_DOCUMENTED_FEE",
        bh_significant=False,
        bonferroni_significant=False,
        anti_leakage_passed=True,
        temporal_stable=False,
        cross_asset_stable=False,
        incremental_over_baseline=True,
        reproduced_independently=True,
    )
    assert neg["classification"] == STATUS_NEGATIVE_EDGE
    assert neg["promoted"] is False

    insuf = classify_hypothesis_promotion(
        n_oos=20,
        ev_lcb_95=0.10,
        net_mean_bps=2.0,
        cost_status="OBSERVED_SPREAD_PLUS_DOCUMENTED_FEE",
        bh_significant=True,
        bonferroni_significant=True,
        anti_leakage_passed=True,
        temporal_stable=True,
        cross_asset_stable=True,
        incremental_over_baseline=True,
        reproduced_independently=True,
    )
    assert insuf["classification"] == STATUS_INSUFFICIENT_EVIDENCE
    assert insuf["promoted"] is False

    ok = classify_hypothesis_promotion(
        n_oos=500,
        ev_lcb_95=0.05,
        net_mean_bps=2.5,
        cost_status="OBSERVED_SPREAD_PLUS_DOCUMENTED_FEE",
        bh_significant=True,
        bonferroni_significant=True,
        anti_leakage_passed=True,
        temporal_stable=True,
        cross_asset_stable=True,
        incremental_over_baseline=True,
        reproduced_independently=True,
    )
    assert ok["classification"] == STATUS_PROMOTED_CANDIDATE
    assert ok["promoted"] is True


# 14. Missing data (NaN) detection
def test_14_missing_data_detected():
    bars = _make_deterministic_fixture_bars(n=100)
    bars["c"][15] = np.nan
    res = validate_dataset_chronological_integrity(bars)
    assert res["valid"] is False
    assert res["missing_ohlcv"] >= 1


# 15. Duplicate timestamp detection
def test_15_duplicate_timestamps_detected():
    bars = _make_deterministic_fixture_bars(n=100)
    bars["t"][25] = bars["t"][24]
    res = validate_dataset_chronological_integrity(bars)
    assert res["valid"] is False
    assert res["duplicates"] == 1


# 16. Out-of-order timestamp detection
def test_16_out_of_order_timestamps_detected():
    bars = _make_deterministic_fixture_bars(n=100)
    bars["t"][30] = bars["t"][29] - 60_000
    res = validate_dataset_chronological_integrity(bars)
    assert res["valid"] is False
    assert res["out_of_order"] >= 1


# 17. Regression of existing engines + end-to-end Front I orchestrator
def test_17_regression_existing_engines_and_front_i_orchestrator():
    ds_a = _make_deterministic_fixture_bars(n=360, seed=11, symbol="BTCUSDT", period_id="FIX_2024_01", start_ms=1_704_067_200_000, has_book=True)
    ds_b = _make_deterministic_fixture_bars(n=360, seed=22, symbol="BTCUSDT", period_id="FIX_2024_03", start_ms=1_709_251_200_000, has_book=True)
    # Existing Front B regime detector still runs cleanly
    fb = CausalLossRegimeDetector().evaluate_series(ds_a["o"], ds_a["h"], ds_a["l"], ds_a["c"])
    assert len(fb["regimes"]) == 360

    # Interactions & ablation cover all 8 required combos
    reg = CausalMarketRegimeClassifier().classify(ds_a)
    inter = evaluate_interactions_and_ablation(ds_a, reg)
    assert set(inter["interactions"].keys()) == {c["id"] for c in INTERACTION_CATALOG}

    # Full Front I orchestrator runs end-to-end cleanly
    full = run_front_i_full_validation([ds_a, ds_b], repo_root=REPO_ROOT, audit_paths={})
    assert full["summary"]["operational_decision"] == DECISION_AGUARDAR
    assert full["summary"]["all_anti_leakage_passed"] is True
    assert full["global_multiple_testing"]["total_hypotheses_tested"] > 0


# 18. Preservation of all security guardrails & 5 protected SHA-256 checksums
def test_18_all_security_guardrails_and_5_protected_sha256():
    assert FRONT_I_MODE == "OFFLINE_EDGE_PERSISTENCE_AND_GENERALIZATION_ONLY"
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

    sha_res = verify_protected_files_sha256(REPO_ROOT)
    # Verify all 3 repo-tracked protected files in CI and all 5 when workspace paths exist
    assert sha_res["all_present_match"] is True
    checks_by_path = {c["path"]: c for c in sha_res["checks"]}
    for rel in ("backend/app/http_auth.py", "render.yaml", "backend/requirements.txt"):
        assert checks_by_path[rel]["exists"] is True
        assert checks_by_path[rel]["matches"] is True
    assert len(PROTECTED_FILES_SHA256) == 5
