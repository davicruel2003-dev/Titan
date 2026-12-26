"""Testes unitarios e de integracao para Frente B — Inteligencia Preditiva."""

from __future__ import annotations

import numpy as np
import pytest

from app.broker_evidence_manifest import verify_minimal_frozen_baseline_profile
from app.front_b_predictive_intelligence import (
    DECISION_ABSTAIN,
    DECISION_CANDIDATE,
    HOLDOUT_STATUS,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARTINGALE_POLICY,
    OPERATIONAL_DECISION,
    PRE_REGISTERED_ABSTENTION_GRID,
    REAL_ORDERS,
    REGIME_ADVERSE,
    REGIME_FAVORABLE,
    REGIME_NEUTRAL,
    SYNTHETIC_DATA,
    AbstentionPolicy,
    CausalLossRegimeDetector,
    LossRegimeConfig,
    SelectiveAbstentionGate,
    UncertaintyCalibrator,
    aggregate_m1_to_timeframe,
    build_directional_targets,
    compute_calibration_metrics,
    evaluate_asset_timeframe,
    load_dev_m1_csv,
    verify_loss_regime_anti_leakage,
)
from app.prospective_validation_protocol import DEV_CUT_INDEX, DEV_CUTOFF_MS


def _make_deterministic_ohlcv(n_m1: int = 1800, seed: int = 42) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    t0 = 1794405600000
    t = t0 + np.arange(n_m1, dtype=np.int64) * 60_000
    rets = rng.normal(0.0, 0.0008, size=n_m1)
    c = 1.1000 * np.exp(np.cumsum(rets))
    o = np.concatenate(([1.1000], c[:-1]))
    spread = np.abs(rng.normal(0.0003, 0.00015, size=n_m1))
    h = np.maximum(o, c) + spread
    l = np.minimum(o, c) - spread
    v = rng.uniform(500.0, 3000.0, size=n_m1)
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v}


def test_guardrails_and_minimal_frozen_baseline_intact() -> None:
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert HOLDOUT_STATUS == "FROZEN_AND_UNTOUCHED"
    assert LIVE_COLLECTION_ENABLED is False
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE_POLICY == "1.0x_HARD_BLOCKED"
    assert OPERATIONAL_DECISION == "AGUARDAR"

    baseline_check = verify_minimal_frozen_baseline_profile()
    assert baseline_check["passed"] is True
    assert baseline_check["default_profile"] == "MINIMAL_FROZEN_BASELINE"


@pytest.mark.parametrize("timeframe", ["M1", "M5", "M15"])
def test_loss_regime_anti_leakage_strict_zero_diff(timeframe: str) -> None:
    m1 = _make_deterministic_ohlcv(n_m1=4500, seed=77)
    tf_data = aggregate_m1_to_timeframe(m1, timeframe)
    n = len(tf_data["c"])
    rng = np.random.default_rng(123)
    losses = rng.choice([0.0, 1.0], size=n, p=[0.48, 0.52])

    res = verify_loss_regime_anti_leakage(
        tf_data["o"],
        tf_data["h"],
        tf_data["l"],
        tf_data["c"],
        losses,
        seed=2026,
    )
    assert res["passed"] is True
    assert res["max_diff"] == 0.0
    assert res["regime_mismatches"] == 0


def test_uncertainty_calibrator_bounds_and_metrics() -> None:
    rng = np.random.default_rng(99)
    n = 600
    raw = np.clip(rng.normal(0.5, 0.22, size=n), 0.02, 0.98)
    # Overconfident raw probabilities: true prob is shrunk toward 0.5
    true_p = 0.5 + 0.3 * (raw - 0.5)
    y = (rng.uniform(0.0, 1.0, size=n) < true_p).astype(float)

    cal = UncertaintyCalibrator(n_bins=8, laplace_strength=20.0)
    cal.fit(raw[:400], y[:400])
    out = cal.predict_with_uncertainty(raw[400:])

    p_cal = out["p_cal"]
    p_lcb = out["p_lcb_95"]
    p_ucb = out["p_ucb_95"]
    p_std = out["p_std"]

    assert np.all((p_cal > 0.0) & (p_cal < 1.0))
    assert np.all((p_lcb > 0.0) & (p_lcb <= p_cal))
    assert np.all((p_ucb >= p_cal) & (p_ucb < 1.0))
    assert np.all(p_std > 0.0)

    m_raw = compute_calibration_metrics(y[400:], raw[400:])
    m_temp = compute_calibration_metrics(y[400:], cal.predict_method(raw[400:], method="temperature"))
    m_sel = compute_calibration_metrics(y[400:], p_cal, p_lcb=p_lcb, p_ucb=p_ucb)

    assert m_temp["ece"] < m_raw["ece"]
    assert m_temp["brier"] < m_raw["brier"]
    assert m_sel["n"] == 200
    assert m_sel["brier"] is not None and m_sel["log_loss"] is not None


def test_causal_loss_regime_detector_warmup_cusum_and_vol_shock() -> None:
    m1 = _make_deterministic_ohlcv(n_m1=250, seed=11)
    # Inject a long loss streak + CUSUM shift starting at bar 90
    losses = np.zeros(250, dtype=float)
    losses[90:115] = 1.0

    # Inject a volatility shock at bar 180
    c = m1["c"].copy()
    h = m1["h"].copy()
    l = m1["l"].copy()
    c[180] = c[179] * 1.08
    h[180] = c[180] * 1.01
    l[180] = c[179] * 0.99

    cfg = LossRegimeConfig(warmup_bars=60, horizon=1, max_loss_streak=5, cusum_adverse_threshold=2.0)
    det = CausalLossRegimeDetector(config=cfg)
    out = det.evaluate_series(m1["o"], h, l, c, losses)

    # Fail-closed during warmup
    assert all(r == REGIME_ADVERSE for r in out["regimes"][:60])
    assert all("INSUFFICIENT_WARMUP" in rs for rs in out["reasons"][:60])

    # Before loss burst (bar 85), with 0% resolved losses, should not be adverse due to losses
    assert out["regimes"][85] in (REGIME_FAVORABLE, REGIME_NEUTRAL)

    # After 6 consecutive resolved losses (at bar 96), must trigger ADVERSE_LOSS_REGIME
    assert out["regimes"][96] == REGIME_ADVERSE
    assert "LOSS_STREAK_BREACH" in out["reasons"][96]
    assert out["cusum_loss"][115] >= cfg.cusum_adverse_threshold
    assert "CUSUM_LOSS_SHIFT" in out["reasons"][115]

    # At volatility shock bar 180, vol_z must spike and trigger ADVERSE_LOSS_REGIME
    assert out["vol_z"][180] >= cfg.vol_shock_z
    assert out["regimes"][180] == REGIME_ADVERSE
    assert "VOLATILITY_SHOCK" in out["reasons"][180]


def test_selective_abstention_gate_fail_closed() -> None:
    policy = AbstentionPolicy(
        name="STRICT_TEST",
        block_adverse_regime=True,
        require_favorable_only=False,
        min_p_lcb=0.52,
        max_p_std=0.08,
        min_warmup_bars=60,
    )
    gate = SelectiveAbstentionGate(policy)

    # Adverse regime -> abstain
    d_adv = gate.decide_single(
        p_up_cal=0.65, p_up_lcb_95=0.58, p_up_ucb_95=0.72, p_std=0.03, regime=REGIME_ADVERSE, bar_index=100
    )
    assert d_adv["decision"] == DECISION_ABSTAIN
    assert "ADVERSE_LOSS_REGIME" in d_adv["reasons"]
    assert d_adv["real_orders"] == 0

    # High uncertainty -> abstain
    d_unc = gate.decide_single(
        p_up_cal=0.65, p_up_lcb_95=0.53, p_up_ucb_95=0.77, p_std=0.12, regime=REGIME_FAVORABLE, bar_index=100
    )
    assert d_unc["decision"] == DECISION_ABSTAIN
    assert "HIGH_EPISTEMIC_UNCERTAINTY" in d_unc["reasons"]

    # Warmup -> abstain
    d_warm = gate.decide_single(
        p_up_cal=0.65, p_up_lcb_95=0.58, p_up_ucb_95=0.72, p_std=0.03, regime=REGIME_FAVORABLE, bar_index=10
    )
    assert d_warm["decision"] == DECISION_ABSTAIN
    assert "INSUFFICIENT_WARMUP" in d_warm["reasons"]

    # Non-finite -> abstain
    d_nan = gate.decide_single(
        p_up_cal=float("nan"), p_up_lcb_95=0.5, p_up_ucb_95=0.6, p_std=0.02, regime=REGIME_FAVORABLE, bar_index=100
    )
    assert d_nan["decision"] == DECISION_ABSTAIN
    assert "INVALID_INPUT" in d_nan["reasons"]

    # Valid favorable candidate -> OPERATE_CANDIDATE (still REAL_ORDERS=0)
    d_ok = gate.decide_single(
        p_up_cal=0.62, p_up_lcb_95=0.56, p_up_ucb_95=0.68, p_std=0.03, regime=REGIME_FAVORABLE, bar_index=100
    )
    assert d_ok["decision"] == DECISION_CANDIDATE
    assert d_ok["abstain"] is False
    assert d_ok["direction"] == "UP"
    assert d_ok["real_orders"] == 0


def test_dev_loader_enforces_hard_cutoff(tmp_path) -> None:
    p = tmp_path / "dummy.csv"
    lines = ["t,o,h,l,c,v"]
    # 5 rows before cutoff, 3 rows at/after cutoff
    for i in range(5):
        ts = DEV_CUTOFF_MS - (5 - i) * 60_000
        lines.append(f"{ts},1.1,1.2,1.0,1.15,100")
    for i in range(3):
        ts = DEV_CUTOFF_MS + i * 60_000
        lines.append(f"{ts},1.1,1.2,1.0,1.15,100")
    p.write_text("\n".join(lines), encoding="utf-8")

    # Even if caller passes a higher cutoff, loader must hard-cap at DEV_CUTOFF_MS
    data = load_dev_m1_csv(p, max_rows=DEV_CUT_INDEX + 10_000, cutoff_ms=DEV_CUTOFF_MS + 999_999_999)
    assert len(data["t"]) == 5
    assert int(np.max(data["t"])) < DEV_CUTOFF_MS


def test_end_to_end_pipeline_determinism_and_coverage_collapse_guard() -> None:
    m1 = _make_deterministic_ohlcv(n_m1=1600, seed=314)
    r1 = evaluate_asset_timeframe("SYNTH_UNIT_TEST", "M1", m1, n_folds=3, n_boot=100, seed=101)
    r2 = evaluate_asset_timeframe("SYNTH_UNIT_TEST", "M1", m1, n_folds=3, n_boot=100, seed=101)

    r1.pop("_oos_arrays", None)
    r2.pop("_oos_arrays", None)
    assert r1 == r2
    assert r1["loss_regime"]["anti_leakage"]["passed"] is True
    assert r1["loss_regime"]["anti_leakage"]["max_diff"] == 0.0

    # Strict breakeven policy on pure random walk must abstain / collapse
    strict = next(p for p in r1["abstention_policies"] if p["policy"] == "STRICT_BREAKEVEN_LCB_0.5556")
    assert strict["coverage_collapsed"] is True
    assert strict["p_value"] == 1.0
    assert len(r1["abstention_policies"]) == len(PRE_REGISTERED_ABSTENTION_GRID)
