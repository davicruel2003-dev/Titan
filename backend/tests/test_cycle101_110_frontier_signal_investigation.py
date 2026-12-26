"""Testes unitarios determinísticos dos Ciclos 101-110 — Investigacao de Fronteira.

Cobre:
- Frente 1: estratificacao ex-ante por decis (bordas train-only, BH/FDR + Bonferroni, sem lookahead).
- Frente 2: acoplamento causal inter-ativos (lag_k >= 1 obrigatorio, rejeicao de k=0, anti-leakage +25% == 0.0).
- Frente 3: modelo causal de 3 classes (UP/DOWN/NO_EDGE), simplex, curva EV80 x cobertura e guarda anti-colapso.
- Travas de seguranca e gate de reabertura em union_obs.json mantendo BLOCKED_AGUARDAR.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from app.frontier_signal_investigation import (
    FRONTIER_MODE,
    LIVE_EXECUTION,
    MIN_OPERATIONAL_COVERAGE,
    MIN_OPERATIONAL_SAMPLES,
    REAL_ORDERS,
    ThreeClassNoEdgeModel,
    aggregate_decile_hypotheses,
    apply_multiple_testing_corrections,
    assign_ex_ante_deciles,
    build_strictly_causal_cross_asset_features,
    compute_train_only_decile_edges,
    evaluate_cross_asset_coupling_wf,
    evaluate_three_class_and_drift_curve,
    evaluate_volatility_decile_stratification,
    moving_block_bootstrap_ev_lcb,
    verify_cross_asset_anti_leakage,
)
from app.research_reopening_gate import evaluate_from_reconciliation_report
from app.settlement_verification import SettlementReconciler


def _make_ohlc(n: int = 600, seed: int = 101) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    ret = rng.normal(0.0, 0.0015, size=n)
    close = 100.0 * np.exp(np.cumsum(ret))
    open_ = np.empty(n, dtype=float)
    open_[0] = 100.0
    open_[1:] = close[:-1]
    spread = np.abs(rng.normal(0.0005, 0.0002, size=n)) * close
    high = np.maximum(open_, close) + spread
    low = np.maximum(1e-6, np.minimum(open_, close) - spread)
    ts = np.arange(n, dtype=np.int64) * 60_000 + 1_700_000_000_000
    return ts, open_, high, low, close


def test_guardrail_constants_are_fail_closed() -> None:
    assert FRONTIER_MODE == "OFFLINE_DIAGNOSTIC_ONLY"
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert MIN_OPERATIONAL_COVERAGE == pytest.approx(0.01)
    assert MIN_OPERATIONAL_SAMPLES == 30


def test_train_only_decile_edges_and_ex_ante_assignment() -> None:
    train_scores = np.linspace(0.0, 1.0, 1000)
    edges = compute_train_only_decile_edges(train_scores, n_deciles=10)
    assert len(edges) == 11
    assert np.isneginf(edges[0]) and np.isposinf(edges[-1])
    test_scores = np.array([-5.0, 0.05, 0.55, 0.99, 50.0])
    dec = assign_ex_ante_deciles(test_scores, edges)
    assert dec.tolist() == [1, 1, 6, 10, 10]


def test_multiple_testing_bh_and_bonferroni() -> None:
    p_vals = [0.001, 0.02, 0.50, 0.90]
    corr = apply_multiple_testing_corrections(p_vals, alpha=0.05)
    assert len(corr) == 4
    assert corr[0]["q_bh"] == pytest.approx(0.004)
    assert corr[0]["p_bonferroni"] == pytest.approx(0.004)
    assert corr[0]["bh_significant"] is True
    assert corr[1]["q_bh"] == pytest.approx(0.04)
    assert corr[1]["bonferroni_significant"] is False
    assert corr[2]["bh_significant"] is False


def test_front1_volatility_decile_stratification_runs_causally() -> None:
    _, o, h, l, c = _make_ohlc(n=600, seed=101)
    res = evaluate_volatility_decile_stratification(
        o, h, l, c, target_vol="expansion", n_folds=3, purge=10, embargo=10, n_boot=80, seed=101
    )
    assert res["real_orders"] == 0
    assert res["live_execution"] == "DISABLED"
    assert res["experimental_profile"] == "MINIMAL_FROZEN_BASELINE"
    assert len(res["deciles"]) == 10
    assert sum(d["n"] for d in res["deciles"]) == res["n_total"]
    agg = aggregate_decile_hypotheses(res["deciles"], alpha=0.05)
    assert agg["n_hypotheses"] == 10
    assert agg["verdict"] in {"AGUARDAR", "CANDIDATE_OFFLINE_REVIEW"}


def test_front2_rejects_contemporaneous_k0_and_passes_anti_leakage() -> None:
    ts, o1, h1, l1, c1 = _make_ohlc(n=400, seed=104)
    _, o2, h2, l2, c2 = _make_ohlc(n=400, seed=105)
    _, o3, h3, l3, c3 = _make_ohlc(n=400, seed=106)
    close_map = {"A": c1, "B": c2, "C": c3}
    high_map = {"A": h1, "B": h2, "C": h3}
    low_map = {"A": l1, "B": l2, "C": l3}

    with pytest.raises(ValueError):
        build_strictly_causal_cross_asset_features(
            target_symbol="A", timestamps_ms=ts, close_by_symbol=close_map, lag_k=0
        )
    with pytest.raises(ValueError):
        build_strictly_causal_cross_asset_features(
            target_symbol="A", timestamps_ms=ts, close_by_symbol=close_map, lag_k=False  # type: ignore[arg-type]
        )

    anti = verify_cross_asset_anti_leakage(
        target_symbol="A",
        timestamps_ms=ts,
        close_by_symbol=close_map,
        high_by_symbol=high_map,
        low_by_symbol=low_map,
        lag_k=1,
        perturb_tail=100,
        perturb_factor=1.25,
    )
    assert anti["max_diff"] == 0.0
    assert anti["anti_leakage_passed"] is True


def test_front2_cross_asset_wf_returns_deltas() -> None:
    ts, o1, h1, l1, c1 = _make_ohlc(n=500, seed=201)
    _, o2, h2, l2, c2 = _make_ohlc(n=500, seed=202)
    _, o3, h3, l3, c3 = _make_ohlc(n=500, seed=203)
    res = evaluate_cross_asset_coupling_wf(
        target_symbol="A",
        timestamps_ms=ts,
        o=o1, h=h1, l=l1, c=c1,
        close_by_symbol={"A": c1, "B": c2, "C": c3},
        high_by_symbol={"A": h1, "B": h2, "C": h3},
        low_by_symbol={"A": l1, "B": l2, "C": l3},
        lag_k=1, n_folds=3, purge=10, embargo=10, n_boot=80, seed=104,
    )
    assert res["real_orders"] == 0
    assert res["n_peers"] == 2
    assert res["n_dir"] > 0
    assert "delta_auc" in res and "delta_bss" in res and "delta_ev80" in res
    assert "delta_vol_auc" in res["volatility_coupling"]


def test_front3_three_class_simplex_and_curve_guard() -> None:
    _, o, h, l, c = _make_ohlc(n=600, seed=303)
    rng = np.random.default_rng(303)
    X_tr = rng.normal(0.0, 1.0, size=(300, 5))
    r_tr = rng.normal(0.0, 0.002, size=300)
    m3 = ThreeClassNoEdgeModel(no_edge_quantile=0.30).fit(X_tr, r_tr)
    probs = m3.predict_proba(X_tr[:20])
    assert probs.shape == (20, 3)
    assert np.all(probs >= 0.0) and np.all(probs <= 1.0)
    assert np.allclose(probs.sum(axis=1), 1.0, atol=1e-6)

    res = evaluate_three_class_and_drift_curve(
        o, h, l, c, n_folds=3, purge=10, embargo=10, min_coverage=0.01, n_boot=80, seed=106
    )
    assert res["real_orders"] == 0
    assert set(res["curves"].keys()) == {"binary_baseline", "three_class_no_edge", "regime_drift_filter"}
    # Verify coverage-collapse guard is strictly enforced on any tiny-sample point
    for pts in res["curves"].values():
        for pt in pts:
            if pt["coverage"] < 0.01 or pt["n"] < MIN_OPERATIONAL_SAMPLES:
                assert pt["coverage_collapsed"] is True
                assert pt["status"] == "REJECTED_COVERAGE_COLLAPSE"


def test_moving_block_bootstrap_exact_binomial_prevents_small_n_false_positive() -> None:
    # 19/25 = 76% has exact binomial p-value ~0.0286 against 55.56% breakeven (never < 0.01)
    hits = np.array([1] * 19 + [0] * 6, dtype=int)
    boot = moving_block_bootstrap_ev_lcb(hits, payout=0.80, block_size=8, n_boot=200, seed=106)
    assert boot["p_value"] >= 0.02


def test_reopening_gate_on_union_obs_remains_blocked_aguardar() -> None:
    union_path = Path("/workspace/gb70-audit/union_obs.json")
    if not union_path.exists():
        pytest.skip("Local union_obs.json artifact not present on remote CI runner")
    union_obs = json.loads(union_path.read_text(encoding="utf-8"))
    report = SettlementReconciler().reconcile(union_obs, receipts=[])
    gate = evaluate_from_reconciliation_report(
        report,
        source_name="XGLOBAL_OTC_PUBLIC_FEED",
        provenance_sha256_valid=True,
        holdout_frozen_intact=True,
        synthetic_data_present=False,
    )
    assert gate["decision"] == "AGUARDAR"
    assert gate["can_reopen_directional_research"] is False
    assert gate["real_orders"] == 0
    assert "RECONCILED_RECEIPT_COUNT_BELOW_MINIMUM" in gate["blocking_reasons"]
