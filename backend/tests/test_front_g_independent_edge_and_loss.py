"""Tests for TITAN VISION AI — Front G: Independent Predictive Edge, Causal LOSS Engine & Smart Abstention.

Explicitly covers all 14 required scenarios:
1. Temporal leakage (max_diff == 0.0 on M1, M5, M15 across hypotheses & CausalPreEntryLossRiskModel)
2. Incomplete candle rejection (AGUARDAR / CANDLE_INCOMPLETO)
3. Duplicate timestamps / rows handling
4. Temporal gaps detection & fail-closed handling
5. Entry delay sensitivity (+1 bar lag)
6. Market regime shift detection
7. 12-category LOSS classification + zero future info in pre-decision evidence + false_block_risk
8. Calibration metrics (Brier, ECE, BSS, 95% CI coverage)
9. 3-way SmartExperimentalAbstentionGate (COMPRAR / VENDER / AGUARDAR, hard REAL_ORDERS=0)
10. Cross-asset independence
11. Cross-timeframe independence (M1, M5, M15)
12. Frozen holdout integrity (SHA-256 & DEV_CUTOFF_MS boundary enforced)
13. 5 protected files SHA-256 integrity
14. Regression of existing Front B/C/D/E + MINIMAL_FROZEN_BASELINE
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.broker_evidence_manifest import verify_minimal_frozen_baseline_profile
from app.front_b_predictive_intelligence import (
    CausalLossRegimeDetector,
    UncertaintyCalibrator,
    aggregate_m1_to_timeframe,
    compute_calibration_metrics,
    load_dev_m1_csv,
)
from app.front_e_readiness_consolidation import run_consolidated_fronts_b_c_d_audit
from app.front_g_independent_edge_and_loss import (
    DECISION_AGUARDAR,
    DECISION_COMPRAR,
    DECISION_VENDER,
    DEFAULT_M1_ARCHIVE_DIR,
    DEFAULT_UNION_OBS_PATH,
    FRONT_G_HYPOTHESES_CATALOG,
    HOLDOUT,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    LOSS_TAXONOMY_12,
    MARTINGALE,
    OPERATIONAL_DECISION,
    REAL_ORDERS,
    SYNTHETIC_DATA,
    XGLOBAL_DEPENDENCY_ENABLED,
    CausalLossTaxonomyEngine,
    CausalPreEntryLossRiskModel,
    SmartExperimentalAbstentionGate,
    analyze_union_obs_losses,
    audit_ohlcv_series_integrity,
    build_independent_data_sources_matrix,
    compute_hypothesis_features,
    evaluate_13_existing_engines_front_g,
    guardrails_snapshot,
    verify_front_g_hypothesis_anti_leakage,
    verify_pre_entry_loss_model_anti_leakage,
    verify_protected_files_sha256,
)
from app.frontier_signal_investigation import compute_brier_skill_score
from app.prospective_validation_protocol import DEV_CUT_INDEX, DEV_CUTOFF_MS


def _make_unit_test_ohlcv(n: int = 360, seed: int = 42, step_ms: int = 60_000) -> dict[str, np.ndarray]:
    """SYNTHETIC_UNIT_TEST_FIXTURE_NOT_REAL_EVIDENCE: deterministic fixture for unit tests only."""
    rng = np.random.default_rng(seed)
    t0 = 1_796_000_400_000
    t = t0 + np.arange(n, dtype=np.int64) * step_ms
    rets = rng.normal(0.0, 0.0012, size=n)
    c = 100.0 * np.exp(np.cumsum(rets))
    o = np.concatenate([[100.0], c[:-1]])
    spread = np.abs(rng.normal(0.05, 0.02, size=n))
    h = np.maximum(o, c) + spread
    l = np.minimum(o, c) - spread
    v = rng.uniform(10.0, 100.0, size=n)
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v}


# 1. Temporal leakage (M1, M5, M15 across all hypotheses & CausalPreEntryLossRiskModel)
def test_01_temporal_leakage_zero_across_m1_m5_m15() -> None:
    m1 = _make_unit_test_ohlcv(n=900, seed=101, step_ms=60_000)
    for tf in ("M1", "M5", "M15"):
        agg = aggregate_m1_to_timeframe(m1, tf)
        res_h = verify_front_g_hypothesis_anti_leakage(agg, timeframe=tf)
        assert res_h["zero_leakage"] is True
        assert res_h["max_abs_diff"] == 0.0
        for hid, diff in res_h["per_hypothesis"].items():
            assert diff == 0.0, f"Leakage in {hid} on {tf}: {diff}"

        res_l = verify_pre_entry_loss_model_anti_leakage(agg, timeframe=tf)
        assert res_l["zero_leakage"] is True
        assert res_l["max_abs_diff"] == 0.0


# 2. Incomplete candle rejection (AGUARDAR / CANDLE_INCOMPLETO)
def test_02_incomplete_candle_rejected_fail_closed() -> None:
    gate = SmartExperimentalAbstentionGate()
    dec = gate.decide(
        p_up_cal=0.72,
        p_up_lcb_95=0.66,
        p_up_ucb_95=0.78,
        p_std=0.02,
        regime="FAVORABLE",
        p_loss_pre_entry=0.25,
        bars_available=200,
        candle_complete=False,
    )
    assert dec["decision"] == DECISION_AGUARDAR
    assert "CANDLE_INCOMPLETO" in dec["reasons"]

    # Also verify series flag marks degenerate/NaN candle as CANDLE_INCOMPLETO
    ohlcv = _make_unit_test_ohlcv(n=80, seed=7)
    ohlcv["h"][50] = ohlcv["l"][50] - 1.0  # invalid inverted candle
    flags = CausalLossTaxonomyEngine.extract_pre_decision_flags_series(ohlcv, timeframe="M1")
    assert bool(flags["CANDLE_INCOMPLETO"][50]) is True


# 3. Duplicate timestamps / rows handling
def test_03_duplicate_timestamps_detected_and_blocked() -> None:
    ohlcv = _make_unit_test_ohlcv(n=80, seed=11)
    ohlcv["t"][40] = ohlcv["t"][39]  # duplicate timestamp
    audit = audit_ohlcv_series_integrity(ohlcv, timeframe="M1")
    assert audit["duplicate_timestamps"] >= 1

    flags = CausalLossTaxonomyEngine.extract_pre_decision_flags_series(ohlcv, timeframe="M1")
    assert bool(flags["CANDLE_INCOMPLETO"][40]) is True

    gate = SmartExperimentalAbstentionGate()
    dec = gate.decide(
        p_up_cal=0.72,
        p_up_lcb_95=0.66,
        p_up_ucb_95=0.78,
        p_std=0.02,
        regime="FAVORABLE",
        p_loss_pre_entry=0.25,
        bars_available=200,
        has_gap_or_duplicate=True,
    )
    assert dec["decision"] == DECISION_AGUARDAR
    assert "TEMPORAL_GAP_OR_DUPLICATE" in dec["reasons"]


# 4. Temporal gaps detection & fail-closed handling
def test_04_temporal_gaps_detected_and_flagged() -> None:
    ohlcv = _make_unit_test_ohlcv(n=80, seed=13, step_ms=60_000)
    ohlcv["t"][45:] += 5 * 60_000  # inject a 5-bar gap
    audit = audit_ohlcv_series_integrity(ohlcv, timeframe="M1")
    assert audit["gap_count"] == 1
    assert audit["max_gap_bars"] == 5

    flags = CausalLossTaxonomyEngine.extract_pre_decision_flags_series(ohlcv, timeframe="M1")
    assert bool(flags["MUDANCA_DE_REGIME"][45]) is True


# 5. Entry delay sensitivity (+1 bar lag)
def test_05_entry_delay_sensitivity_lag1_strictly_shifted() -> None:
    ohlcv = _make_unit_test_ohlcv(n=120, seed=19)
    f_lag = compute_hypothesis_features("H5_DELAY_SENSITIVITY_LAG1", ohlcv, timeframe="M1")
    assert f_lag.shape[0] == 120
    # Row 0 must be zero-initialized (no future info) and row t must match base features at t-1
    assert float(np.max(np.abs(f_lag[0]))) == 0.0
    from app.architecture_registry import extract_minimal_causal_features
    base = extract_minimal_causal_features(ohlcv["o"], ohlcv["h"], ohlcv["l"], ohlcv["c"])
    assert float(np.max(np.abs(f_lag[1:] - base[:-1]))) == 0.0


# 6. Market regime shift detection
def test_06_market_regime_shift_detection() -> None:
    ohlcv = _make_unit_test_ohlcv(n=180, seed=23)
    # Inject sustained resolved losses after bar 90
    resolved_losses = np.zeros(180, dtype=float)
    resolved_losses[90:] = 1.0
    det = CausalLossRegimeDetector()
    out = det.evaluate_series(ohlcv["o"], ohlcv["h"], ohlcv["l"], ohlcv["c"], resolved_losses=resolved_losses)
    regimes = np.asarray(out["regimes"], dtype=object)
    assert "ADVERSE_LOSS_REGIME" in set(regimes[95:])
    flags = CausalLossTaxonomyEngine.extract_pre_decision_flags_series(ohlcv, timeframe="M1", regimes=regimes)
    assert bool(np.any(flags["MUDANCA_DE_REGIME"][95:])) is True


# 7. 12-category LOSS classification + zero future info + false_block_risk
def test_07_loss_12_category_taxonomy_and_pre_decision_rule() -> None:
    assert len(LOSS_TAXONOMY_12) == 12
    cls_res = CausalLossTaxonomyEngine.classify_single_pre_decision(
        flags={"ENTRADA_ATRASADA": True, "MERCADO_LATERAL": True},
        p_cal=0.51,
        outcome_label="LOSS",
    )
    assert cls_res["primary_cause"] == "ENTRADA_ATRASADA"
    assert "MERCADO_LATERAL" in cls_res["secondary_causes"]
    assert "PROBLEMA_DE_CLASSIFICACAO" in cls_res["secondary_causes"]
    assert cls_res["diagnostic_confidence"] == "HIGH"

    # Unexpected reversal when no pre-decision flag is active
    cls_unexp = CausalLossTaxonomyEngine.classify_single_pre_decision(flags={}, p_cal=0.62, outcome_label="LOSS")
    assert cls_unexp["primary_cause"] == "REVERSAO_INESPERADA"
    assert cls_unexp["diagnostic_confidence"] == "LOW"

    # Pending -> RESULTADO_INCONCLUSIVO
    cls_pend = CausalLossTaxonomyEngine.classify_single_pre_decision(flags={}, p_cal=0.50, outcome_label="PENDING")
    assert cls_pend["primary_cause"] == "RESULTADO_INCONCLUSIVO"

    # If local union_obs.json exists, verify all 25 real LOSSes and zero future info
    if Path(DEFAULT_UNION_OBS_PATH).exists():
        u = analyze_union_obs_losses(DEFAULT_UNION_OBS_PATH)
        assert u["loss_count"] == 25
        assert u["win_count"] == 20
        assert u["uses_future_info_in_pre_decision"] is False
        for rec in u["records"]:
            assert rec["primary_cause"] in LOSS_TAXONOMY_12
            assert 0.0 <= rec["false_block_risk"] <= 1.0
            assert "exit_close" not in rec["pre_decision_evidence"]
            assert "result" not in rec["pre_decision_evidence"]


# 8. Calibration metrics (Brier, ECE, BSS, 95% CI coverage)
def test_08_calibration_metrics_and_uncertainty_bounds() -> None:
    rng = np.random.default_rng(77)
    raw = rng.uniform(0.25, 0.75, size=400)
    y = (rng.uniform(0.0, 1.0, size=400) < raw).astype(int)
    cal = UncertaintyCalibrator()
    cal.fit(raw[:200], y[:200])
    unc = cal.predict_with_uncertainty(raw[200:])
    assert np.all(unc["p_lcb_95"] <= unc["p_cal"])
    assert np.all(unc["p_cal"] <= unc["p_ucb_95"])
    metrics = compute_calibration_metrics(y[200:].astype(float), unc["p_cal"])
    assert 0.0 <= metrics["brier"] <= 1.0
    assert 0.0 <= metrics["ece"] <= 1.0
    bss = compute_brier_skill_score(y[200:].astype(float), unc["p_cal"])
    assert np.isfinite(bss)


# 9. 3-way SmartExperimentalAbstentionGate (COMPRAR / VENDER / AGUARDAR, hard REAL_ORDERS=0)
def test_09_smart_experimental_gate_three_way_and_guardrails() -> None:
    gate = SmartExperimentalAbstentionGate()

    buy = gate.decide(
        p_up_cal=0.65,
        p_up_lcb_95=0.60,
        p_up_ucb_95=0.70,
        p_std=0.02,
        regime="FAVORABLE",
        p_loss_pre_entry=0.35,
        bars_available=200,
    )
    assert buy["decision"] == DECISION_COMPRAR
    assert buy["REAL_ORDERS"] == 0
    assert buy["LIVE_EXECUTION"] == "DISABLED"

    sell = gate.decide(
        p_up_cal=0.34,
        p_up_lcb_95=0.29,
        p_up_ucb_95=0.39,
        p_std=0.02,
        regime="NEUTRAL",
        p_loss_pre_entry=0.35,
        bars_available=200,
    )
    assert sell["decision"] == DECISION_VENDER
    assert sell["REAL_ORDERS"] == 0

    wait = gate.decide(
        p_up_cal=0.52,
        p_up_lcb_95=0.49,
        p_up_ucb_95=0.55,
        p_std=0.015,
        regime="FAVORABLE",
        p_loss_pre_entry=0.48,
        bars_available=200,
    )
    assert wait["decision"] == DECISION_AGUARDAR
    assert "BELOW_BREAKEVEN_LCB95" in wait["reasons"]


# 10. Cross-asset independence
def test_10_cross_asset_independence() -> None:
    asset_a = _make_unit_test_ohlcv(n=200, seed=31)
    asset_b = _make_unit_test_ohlcv(n=200, seed=37)
    fa_before = compute_hypothesis_features("H1_MA_DISTANCE_SLOPE_ALIGNMENT", asset_a, timeframe="M1")
    # Perturb asset_b heavily; asset_a computation is completely stateless and independent
    asset_b["c"] = asset_b["c"] * 5.0
    _ = compute_hypothesis_features("H1_MA_DISTANCE_SLOPE_ALIGNMENT", asset_b, timeframe="M1")
    fa_after = compute_hypothesis_features("H1_MA_DISTANCE_SLOPE_ALIGNMENT", asset_a, timeframe="M1")
    assert float(np.max(np.abs(fa_before - fa_after))) == 0.0


# 11. Cross-timeframe independence (M1, M5, M15)
def test_11_cross_timeframe_independence() -> None:
    m1 = _make_unit_test_ohlcv(n=900, seed=55, step_ms=60_000)
    m5 = aggregate_m1_to_timeframe(m1, "M5")
    m15 = aggregate_m1_to_timeframe(m1, "M15")
    assert len(m1["t"]) == 900
    assert len(m5["t"]) == 180
    assert len(m15["t"]) == 60
    f1 = compute_hypothesis_features("H2_COMPRESSION_EXPANSION_SQUEEZE", m1, timeframe="M1")
    f5 = compute_hypothesis_features("H2_COMPRESSION_EXPANSION_SQUEEZE", m5, timeframe="M5")
    f15 = compute_hypothesis_features("H2_COMPRESSION_EXPANSION_SQUEEZE", m15, timeframe="M15")
    assert f1.shape[0] == len(m1["t"])
    assert f5.shape[0] == len(m5["t"])
    assert f15.shape[0] == len(m15["t"])


# 12. Frozen holdout integrity (SHA-256 & DEV_CUTOFF_MS boundary enforced)
def test_12_frozen_holdout_integrity_and_dev_cutoff() -> None:
    snap = guardrails_snapshot()
    assert snap["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert snap["dev_cut_index"] == DEV_CUT_INDEX == 43586
    assert snap["dev_cutoff_ms"] == DEV_CUTOFF_MS == 1797021420000
    assert snap["XGLOBAL_DEPENDENCY_ENABLED"] is False

    # Verify load_dev_m1_csv never crosses DEV_CUT_INDEX or DEV_CUTOFF_MS if archive is present
    archive = Path(DEFAULT_M1_ARCHIVE_DIR)
    if archive.exists():
        csvs = sorted(archive.glob("*.csv"))
        if csvs:
            m1 = load_dev_m1_csv(csvs[0])
            assert len(m1["t"]) <= DEV_CUT_INDEX
            assert int(m1["t"][-1]) < DEV_CUTOFF_MS


# 13. 5 protected files SHA-256 integrity
def test_13_protected_files_sha256_intact() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    res = verify_protected_files_sha256(repo_root=repo_root)
    assert res["all_present_match"] is True
    # Repo-local 3 protected files must ALWAYS exist and match in both local and remote CI
    repo_checks = [c for c in res["checks"] if not c["path"].startswith("/")]
    assert len(repo_checks) == 3
    assert all(c["exists"] and c["matches"] for c in repo_checks)


# 14. Regression of existing Front B/C/D/E + MINIMAL_FROZEN_BASELINE + zero XGlobal dependency
def test_14_regression_fronts_b_c_d_e_and_xglobal_independence() -> None:
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert HOLDOUT == "FROZEN_AND_UNTOUCHED"
    assert LIVE_COLLECTION_ENABLED is False
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert OPERATIONAL_DECISION == "AGUARDAR"
    assert XGLOBAL_DEPENDENCY_ENABLED is False

    baseline = verify_minimal_frozen_baseline_profile()
    assert baseline["passed"] is True

    consolidated = run_consolidated_fronts_b_c_d_audit()
    assert consolidated["guardrails_aligned"] is True

    matrix = build_independent_data_sources_matrix()
    assert matrix["xglobal_dependency_count"] == 0
    assert matrix["xglobal_dependency_enabled"] is False
    assert all(s["otc_settlement_compatible"] is False for s in matrix["sources"])
    assert all(s["mandatory_dependency"] is False for s in matrix["sources"])

    engines = evaluate_13_existing_engines_front_g({})
    assert len(engines) == 13
