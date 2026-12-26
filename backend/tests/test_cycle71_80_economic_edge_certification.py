"""Testes automatizados dos Ciclos 71–80 (Auditoria de Liquidação, Regime, Cross-Asset, Conformal e Gate)."""
from __future__ import annotations

import numpy as np
import pytest

from app.settlement_sync_audit import SettlementDivergenceAuditor
from app.regime_intelligence import (
    BayesianOnlineChangePointDetector,
    SimplifiedCausalHMM,
    RegimeDurationSurvival,
)
from app.cross_asset_latency import (
    CrossAssetCausalCoupler,
    LatencyAsymmetryAuditor,
    compute_causal_ohlcv_microstructure,
)
from app.probabilistic_forecast import (
    TemporalSplitConformal3Class,
    compute_ev_lower_confidence_bound,
    evaluate_economic_selection,
)


def test_settlement_divergence_auditor_flags_sync_error_and_missing_receipt():
    auditor = SettlementDivergenceAuditor(max_entry_offset_ms=2_000)
    # Mid-candle decision (decided before candle close) and no broker receipt
    rec = auditor.audit_record(
        symbol="EURUSD.OTC",
        timeframe="5m",
        candle_open_ms=1797783900000,
        decided_at_ms=1797784018514,
        due_at_ms=1797784318514,
        settled_at_ms=1797784320213,
        observed_feed_price=0.9677,
        closed_candle_close=0.9680,
        theoretical_entry_price=0.9677,
        expiry_price=0.9707,
        recorded_outcome="LOSS",
        broker_receipt_outcome=None,
    )
    assert rec.audit_category == "SYNC_ERROR"
    assert rec.broker_receipt_status == "BROKER_RECEIPT_MISSING"
    assert rec.ohlcv_equals_contractual_settlement_assumed is False
    assert rec.entry_offset_ms < 0
    summary = auditor.summarize([rec], cycle53_fix_cutoff_ms=1798243200000)
    assert summary["broker_receipt_missing_count"] == 1
    assert summary["all_sync_losses_pre_cycle53"] is True
    assert summary["ohlcv_assumed_equal_contractual_settlement"] is False


def test_bocpd_is_strictly_causal_and_reliability_only():
    rng = np.random.default_rng(75)
    series = np.concatenate([rng.normal(0.0, 1.0, 150), rng.normal(4.0, 2.0, 100)])
    series_pert = series.copy()
    series_pert[200:] *= 1.25  # +25% future perturbation

    b1 = BayesianOnlineChangePointDetector().evaluate_series(series)
    b2 = BayesianOnlineChangePointDetector().evaluate_series(series_pert)
    assert float(np.max(np.abs(b1["change_point_prob"][:200] - b2["change_point_prob"][:200]))) == 0.0

    det = BayesianOnlineChangePointDetector()
    st = det.update(0.1)
    assert st.usage_policy == "RELIABILITY_CONTROL_ONLY_NOT_REVERSAL_SIGNAL"
    assert isinstance(st.reliability_veto, bool)


def test_simplified_hmm_causal_forward_only_and_kaplan_meier_censored():
    rng = np.random.default_rng(76)
    vol = np.abs(rng.normal(0.002, 0.001, 300))
    drift = np.abs(rng.normal(0.001, 0.0005, 300))
    vol_pert = vol.copy()
    drift_pert = drift.copy()
    vol_pert[220:] *= 1.25
    drift_pert[220:] *= 1.25

    with pytest.raises(ValueError):
        SimplifiedCausalHMM(n_states=5)

    hmm = SimplifiedCausalHMM(n_states=3).fit(vol[:150], drift[:150])
    out1 = hmm.filter_causal(vol, drift)
    out2 = hmm.filter_causal(vol_pert, drift_pert)
    assert float(np.max(np.abs(out1["posteriors"][:220] - out2["posteriors"][:220]))) == 0.0

    # Right-censored Kaplan-Meier
    seq = np.array([0, 0, 0, 1, 1, 2, 2, 2, 2], dtype=int)
    durs, obs = RegimeDurationSurvival.extract_episodes(seq)
    assert list(durs) == [3, 2, 4]
    assert list(obs) == [True, True, False]  # last ongoing regime is right-censored
    km = RegimeDurationSurvival().fit(durs, obs)
    assert km.survival_at(1) == 1.0
    assert 0.0 < km.survival_at(3) < 1.0
    assert km.summary()["n_censored"] == 1


def test_cross_asset_prohibits_k0_and_is_strictly_causal():
    with pytest.raises(ValueError):
        CrossAssetCausalCoupler(lag_k=0)

    n = 120
    ts = np.arange(n, dtype=np.int64) * 60_000
    rng = np.random.default_rng(77)
    a = 100.0 + np.cumsum(rng.normal(0, 0.2, n))
    b = 50.0 + np.cumsum(rng.normal(0, 0.1, n))
    b_pert = b.copy()
    b_pert[90:] *= 1.25

    ca1 = CrossAssetCausalCoupler(lag_k=1)
    f1 = ca1.build_lagged_features(target_symbol="A", timestamps_ms=ts, close_by_symbol={"A": a, "B": b}, interval_ms=60_000)["features"]
    f2 = ca1.build_lagged_features(target_symbol="A", timestamps_ms=ts, close_by_symbol={"A": a, "B": b_pert}, interval_ms=60_000)["features"]
    assert float(np.max(np.abs(f1[:90] - f2[:90]))) == 0.0

    ca2 = CrossAssetCausalCoupler(lag_k=2)
    f_k2 = ca2.build_lagged_features(target_symbol="A", timestamps_ms=ts, close_by_symbol={"A": a, "B": b}, interval_ms=60_000)
    assert f_k2["lag_k"] == 2 and f_k2["aligned_timestamps"] is True

    perm = CrossAssetCausalCoupler.temporal_permutation_baseline(f1, seed=77)
    assert perm.shape == f1.shape


def test_latency_auditor_and_ohlcv_microstructure_anti_leakage():
    schema = LatencyAsymmetryAuditor.audit_csv_schema_for_arrival_time(["t", "o", "h", "l", "c", "v"])
    assert schema["arrival_time_available"] is False
    assert "DO_NOT_FABRICATE" in str(schema["limitation"])

    rng = np.random.default_rng(78)
    n = 150
    o = 100.0 + np.cumsum(rng.normal(0, 0.1, n))
    c = o + rng.normal(0, 0.08, n)
    h = np.maximum(o, c) + np.abs(rng.normal(0, 0.05, n))
    l = np.minimum(o, c) - np.abs(rng.normal(0, 0.05, n))

    o2, h2, l2, c2 = o.copy(), h.copy(), l.copy(), c.copy()
    o2[100:] *= 1.25; h2[100:] *= 1.25; l2[100:] *= 1.25; c2[100:] *= 1.25

    m1 = compute_causal_ohlcv_microstructure(o, h, l, c)
    m2 = compute_causal_ohlcv_microstructure(o2, h2, l2, c2)
    assert m1["order_book_reconstructible"] is False
    assert float(np.max(np.abs(m1["features"][:100] - m2["features"][:100]))) == 0.0


def test_temporal_conformal_and_7_condition_economic_gate():
    probs_cal = np.array([[0.1, 0.1, 0.8], [0.7, 0.2, 0.1], [0.2, 0.6, 0.2], [0.1, 0.2, 0.7]] * 10, dtype=float)
    y_cal = np.array([2, 0, 1, 2] * 10, dtype=int)
    conf = TemporalSplitConformal3Class(alpha=0.20).calibrate(probs_cal, y_cal)
    preds = conf.predict_sets(np.array([[0.05, 0.05, 0.90], [0.34, 0.33, 0.33]], dtype=float))
    assert preds[0]["action"] == "COMPRA"
    assert preds[1]["action"] == "AGUARDAR"

    lcb = compute_ev_lower_confidence_bound(np.array([-1.0, 0.8, -1.0, 0.8, -1.0]))
    assert lcb["lcb"] < 0.0

    # Gate blocks if any of the 7 conditions fails
    blocked = evaluate_economic_selection(
        data_integrity_ok=True,
        candle_closed=True,
        sync_valid=True,
        calibration_ece=0.01,
        ev_lcb=-0.05,
        coverage=0.50,
        external_validation_survived=False,
        candidate_direction="COMPRA",
    )
    assert blocked["decision"] == "AGUARDAR"
    assert "5_positive_net_ev_lcb" in blocked["failed_conditions"]
    assert "7_external_validation_survived" in blocked["failed_conditions"]

    passed = evaluate_economic_selection(
        data_integrity_ok=True,
        candle_closed=True,
        sync_valid=True,
        calibration_ece=0.01,
        ev_lcb=0.03,
        coverage=0.25,
        external_validation_survived=True,
        candidate_direction="VENDA",
    )
    assert passed["decision"] == "VENDA"
    assert passed["auto_approved_live"] is False
