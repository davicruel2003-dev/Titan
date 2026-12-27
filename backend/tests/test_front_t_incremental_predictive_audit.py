"""Testes automatizados da Frente T — Auditoria de Valor Incremental, Diagnóstico WIN/LOSS e Abstenção."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from app.front_t_incremental_predictive_audit import (
    BASELINE_FEATURE_NAMES,
    DEV_CUTOFF_MS,
    FEATURE_SPEC_CATALOG,
    FRONT_T_LOCK_STATE,
    INCREMENTAL_FEATURE_SETS,
    INDIVIDUAL_VISUAL_COMPONENTS,
    SUPPORTED_DOMAINS,
    SUPPORTED_TIMEFRAMES,
    aggregate_ohlcv_causal,
    apply_bh_fdr_and_bonferroni,
    assemble_matrix,
    compute_redundancy_against_baseline,
    diagnose_oos_win_loss_with_contexts,
    diagnose_union_observations_readonly,
    evaluate_abstention_filters,
    evaluate_oos_pnl_series,
    extract_all_causal_features,
    moving_block_bootstrap_ci,
    purged_walk_forward_oos_predictions,
    verify_zero_future_leakage,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_test_fixture_ohlcv(n: int = 360, seed: int = 20261226) -> dict[str, np.ndarray]:
    """Fixture sintética identificada exclusivamente para testes unitários determinísticos (nunca evidência real)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float64) * 60_000.0 + 1_704_067_200_000.0
    close_ts = t + 59_999.0
    rets = rng.normal(0.0, 0.0012, size=n)
    c = 100.0 * np.exp(np.cumsum(rets))
    o = np.concatenate([[100.0], c[:-1]])
    span = np.abs(rng.normal(0.0008, 0.0003, size=n)) * c
    h = np.maximum(o, c) + span
    l = np.maximum(1e-6, np.minimum(o, c) - span)
    v = rng.uniform(50.0, 500.0, size=n)
    spread_bps = rng.uniform(0.1, 1.2, size=n)
    return {
        "t": t,
        "close_ts": close_ts,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "v": v,
        "spread_bps": spread_bps,
    }


def test_front_t_locks_and_decision_aguardar():
    assert FRONT_T_LOCK_STATE["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert FRONT_T_LOCK_STATE["PAID_MANDATORY_DEPENDENCY"] is False
    assert FRONT_T_LOCK_STATE["REAL_ORDERS"] == 0
    assert FRONT_T_LOCK_STATE["LIVE_EXECUTION"] == "DISABLED"
    assert FRONT_T_LOCK_STATE["LIVE_COLLECTION_ENABLED"] is False
    assert FRONT_T_LOCK_STATE["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert FRONT_T_LOCK_STATE["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert FRONT_T_LOCK_STATE["SYNTHETIC_DATA"] == "PROHIBITED"
    assert FRONT_T_LOCK_STATE["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert FRONT_T_LOCK_STATE["predictive_influence_authorized"] is False
    assert FRONT_T_LOCK_STATE["can_override_operational_contract"] is False
    assert FRONT_T_LOCK_STATE["can_change_decision_from_aguardar"] is False
    assert FRONT_T_LOCK_STATE["DECISION"] == "AGUARDAR"


def test_feature_catalog_completeness_and_causal_metadata():
    names = {spec["name"] for spec in FEATURE_SPEC_CATALOG}
    assert len(FEATURE_SPEC_CATALOG) == 37
    assert len(names) == 37
    for spec in FEATURE_SPEC_CATALOG:
        assert spec["math_definition"].strip()
        assert spec["available_at"] == "close_ts[t]"
        assert spec["causal_justification"].strip()

    assert len(INCREMENTAL_FEATURE_SETS) == 10
    assert len(INDIVIDUAL_VISUAL_COMPONENTS) == 12
    for cols in INCREMENTAL_FEATURE_SETS.values():
        for col in cols:
            assert col in names
    for cols in INDIVIDUAL_VISUAL_COMPONENTS.values():
        for col in cols:
            assert col in names


def test_zero_future_leakage_adversarial_perturbation():
    fixture = _make_test_fixture_ohlcv(n=300, seed=42)
    chk = verify_zero_future_leakage(fixture, expected_step_ms=60_000)
    assert chk["zero_leakage"] is True
    assert chk["max_abs_diff"] == 0.0
    assert chk["n_features_checked"] == 37


def test_causal_aggregation_m1_m5_m15_preserves_zero_leakage():
    fixture = _make_test_fixture_ohlcv(n=900, seed=7)
    for tf_name, bars, step_ms in (("M1", 1, 60_000), ("M5", 5, 300_000), ("M15", 15, 900_000)):
        assert tf_name in SUPPORTED_TIMEFRAMES
        agg = aggregate_ohlcv_causal(fixture, bars)
        assert len(agg["c"]) == 900 // bars
        chk = verify_zero_future_leakage(agg, expected_step_ms=step_ms)
        assert chk["zero_leakage"] is True
        assert chk["max_abs_diff"] == 0.0


def test_redundancy_analysis_detects_high_collinearity_and_orthogonality():
    fixture = _make_test_fixture_ohlcv(n=1440, seed=99)
    feats = extract_all_causal_features(
        fixture["t"], fixture["close_ts"], fixture["o"], fixture["h"],
        fixture["l"], fixture["c"], fixture["v"], fixture["spread_bps"],
    )
    Xb = assemble_matrix(feats, BASELINE_FEATURE_NAMES)
    valid = np.all(np.isfinite(Xb), axis=1) & np.isfinite(feats["r1_dist_ema9_bps"]) & np.isfinite(feats["temp_hour_sin"])

    red_ema9 = compute_redundancy_against_baseline(feats, ["r1_dist_ema9_bps"], valid)
    assert red_ema9["mean_r2_explained_by_baseline"] > 0.70
    assert red_ema9["redundancy_classification"] == "HIGH_REDUNDANCY"

    red_temp = compute_redundancy_against_baseline(feats, ["temp_hour_sin", "temp_hour_cos"], valid)
    assert red_temp["mean_r2_explained_by_baseline"] < 0.30


def test_purged_walk_forward_and_multiple_testing_correction():
    fixture = _make_test_fixture_ohlcv(n=360, seed=123)
    feats = extract_all_causal_features(
        fixture["t"], fixture["close_ts"], fixture["o"], fixture["h"],
        fixture["l"], fixture["c"], fixture["v"], fixture["spread_bps"],
    )
    Xb = assemble_matrix(feats, BASELINE_FEATURE_NAMES)
    c = fixture["c"]
    y_ret = np.full(len(c), np.nan)
    y_ret[:-1] = ((c[1:] - c[:-1]) / c[:-1]) * 10_000.0
    cost = fixture["spread_bps"] + 8.0

    preds, oos = purged_walk_forward_oos_predictions(Xb, y_ret)
    ev = evaluate_oos_pnl_series(preds, y_ret, cost, oos)
    assert ev["n_oos"] >= 100
    assert ev["net_ev_lcb_95"] < ev["net_ev_ucb_95"]

    bh, bonf = apply_bh_fdr_and_bonferroni([0.001, 0.02, 0.50, 0.80], alpha=0.05)
    assert bh == [True, True, False, False]
    assert bonf == [True, False, False, False]


def test_oos_win_loss_diagnosis_and_abstention_filters_track_wins_discarded_vs_losses_avoided():
    fixture = _make_test_fixture_ohlcv(n=360, seed=321)
    feats = extract_all_causal_features(
        fixture["t"], fixture["close_ts"], fixture["o"], fixture["h"],
        fixture["l"], fixture["c"], fixture["v"], fixture["spread_bps"],
    )
    Xb = assemble_matrix(feats, BASELINE_FEATURE_NAMES)
    c = fixture["c"]
    y_ret = np.full(len(c), np.nan)
    y_ret[:-1] = ((c[1:] - c[:-1]) / c[:-1]) * 10_000.0
    cost = fixture["spread_bps"] + 8.0

    preds, oos = purged_walk_forward_oos_predictions(Xb, y_ret)
    diag = diagnose_oos_win_loss_with_contexts(
        feats, preds, y_ret, cost, oos,
        symbol="FIXTURE", timeframe="M1", period="FIXTURE", delay=0,
    )
    assert sum(diag["counts"].values()) == len(c)
    assert diag["counts"]["UNSETTLED"] == 1
    assert diag["loss_context_agg"]["total_directional_losses"] == diag["counts"]["LOSS_DIRECTIONAL"]

    abst = evaluate_abstention_filters(feats, preds, y_ret, cost, oos)
    assert len(abst) == 6
    for row in abst:
        assert 0.0 <= row["coverage"] <= 1.0
        assert row["wins_discarded_gross"] >= 0
        assert row["losses_avoided_gross"] >= 0
        assert row["n_emitted"] + row["n_abstained"] == row["n_total"]


def test_union_obs_diagnosis_never_classifies_unsettled_as_loss(tmp_path: Path):
    sample = [
        {"id": 1, "decided_at_ms": 1000, "bucket_ms": 900, "symbol": "A.OTC", "timeframe": "5m", "direction": "COMPRA", "stage": "VETOED_META", "regime_state": "STABLE", "result": "WIN", "settled_at_ms": 2000, "due_at_ms": 1900, "entry_close": 10.0, "exit_close": 11.0, "hypothetical_pnl": 0.8},
        {"id": 2, "decided_at_ms": 1000, "bucket_ms": 900, "symbol": "A.OTC", "timeframe": "5m", "direction": "VENDA", "stage": "VETOED_CERT", "regime_state": "STABLE", "cert_expectancy": -0.1, "result": "LOSS", "settled_at_ms": 2000, "due_at_ms": 1900, "entry_close": 10.0, "exit_close": 11.0, "hypothetical_pnl": -1.0},
        {"id": 3, "decided_at_ms": 1000, "bucket_ms": 900, "symbol": "A.OTC", "timeframe": "5m", "direction": "VENDA", "stage": "VETOED_META", "regime_state": "STABLE", "result": "EMPATE", "settled_at_ms": 2000, "due_at_ms": 1900, "entry_close": 10.0, "exit_close": 10.0, "hypothetical_pnl": 0.0},
        {"id": 4, "decided_at_ms": 1000, "bucket_ms": 900, "symbol": "A.OTC", "timeframe": "5m", "direction": "VENDA", "stage": "VETOED_META", "regime_state": "STABLE", "result": None, "settled_at_ms": None, "due_at_ms": 1900, "entry_close": 10.0, "exit_close": None, "hypothetical_pnl": None},
    ]
    fp = tmp_path / "union_fixture.json"
    fp.write_text(json.dumps(sample), encoding="utf-8")

    out = diagnose_union_observations_readonly(fp)
    assert out["total_observations"] == 4
    assert out["counts"] == {
        "WIN": 1,
        "LOSS": 1,
        "TIE": 1,
        "UNSETTLED_PENDING": 1,
        "INSUFFICIENT_DATA": 0,
    }
    assert out["unknown_classified_as_loss"] == 0
    assert out["unsettled_records"][0]["classified_as_loss"] is False
    assert out["loss_records"][0]["ohlcv_visual_context_status"] == "INSUFFICIENT_CONTEXT_DATA_NO_OHLCV_ATTACHED"


def test_five_domains_and_three_timeframes_declared():
    assert set(SUPPORTED_DOMAINS) == {
        "CRYPTO_FUTURES",
        "CRYPTO_SPOT",
        "FX_SPOT",
        "CONVENTIONAL_OTHER",
        "XGLOBAL_OTC",
    }
    assert SUPPORTED_TIMEFRAMES == ("M1", "M5", "M15")
    assert DEV_CUTOFF_MS == 1797021420000


def test_protected_repo_files_sha256_intact():
    expected = {
        "backend/app/http_auth.py": "12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e",
        "render.yaml": "f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46",
        "backend/requirements.txt": "be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e",
    }
    for rel, exp_hash in expected.items():
        actual = hashlib.sha256((REPO_ROOT / rel).read_bytes()).hexdigest()
        assert actual == exp_hash, f"Hash alterado em {rel}"


def test_bootstrap_ci_is_deterministic():
    arr = np.linspace(-2.0, 2.0, 100)
    a = moving_block_bootstrap_ci(arr, seed=20261226)
    b = moving_block_bootstrap_ci(arr, seed=20261226)
    assert a == b
