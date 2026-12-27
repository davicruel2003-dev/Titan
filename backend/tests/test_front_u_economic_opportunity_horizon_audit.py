"""Testes automatizados da Frente U — Auditoria de Oportunidades Economicamente Viáveis, Horizontes e Custos."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from app.front_t_incremental_predictive_audit import (
    BASELINE_FEATURE_NAMES,
    DEV_CUTOFF_MS,
    SUPPORTED_DOMAINS,
    assemble_matrix,
    extract_all_causal_features,
    purged_walk_forward_oos_predictions,
)
from app.front_u_economic_opportunity_horizon_audit import (
    BINANCE_FUTURES_TAKER_ENTRY_BPS,
    BINANCE_FUTURES_TAKER_EXIT_BPS,
    DELAYS_BARS,
    FRONT_U_LOCK_STATE,
    FUTURE_DESCRIPTIVE_METRICS_CATALOG,
    HORIZONS_MINUTES,
    PREREGISTERED_BARRIERS,
    build_domain_cost_model_catalog,
    build_existing_regime_masks,
    compute_horizon_magnitude_and_excursion,
    evaluate_asymmetric_barrier_oos,
    verify_front_u_zero_future_leakage,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_unit_fixture_ohlcv(n: int = 420, seed: int = 20261226) -> dict[str, np.ndarray]:
    """Fixture sintética determinística exclusivamente para testes unitários de código (nunca evidência real)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float64) * 60_000.0 + 1_704_067_200_000.0
    close_ts = t + 59_999.0
    rets = rng.normal(0.0, 0.0014, size=n)
    c = 100.0 * np.exp(np.cumsum(rets))
    o = np.concatenate([[100.0], c[:-1]])
    span = np.abs(rng.normal(0.0009, 0.0003, size=n)) * c
    h = np.maximum(o, c) + span
    l = np.maximum(1e-6, np.minimum(o, c) - span)
    v = rng.uniform(50.0, 500.0, size=n)
    spread_bps = rng.uniform(0.05, 0.4, size=n)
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


def test_front_u_locks_and_decision_aguardar():
    assert FRONT_U_LOCK_STATE["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert FRONT_U_LOCK_STATE["PAID_MANDATORY_DEPENDENCY"] is False
    assert FRONT_U_LOCK_STATE["REAL_ORDERS"] == 0
    assert FRONT_U_LOCK_STATE["LIVE_EXECUTION"] == "DISABLED"
    assert FRONT_U_LOCK_STATE["LIVE_COLLECTION_ENABLED"] is False
    assert FRONT_U_LOCK_STATE["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert FRONT_U_LOCK_STATE["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert FRONT_U_LOCK_STATE["SYNTHETIC_DATA"] == "PROHIBITED"
    assert FRONT_U_LOCK_STATE["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert FRONT_U_LOCK_STATE["predictive_influence_authorized"] is False
    assert FRONT_U_LOCK_STATE["can_override_operational_contract"] is False
    assert FRONT_U_LOCK_STATE["can_change_decision_from_aguardar"] is False
    assert FRONT_U_LOCK_STATE["DECISION"] == "AGUARDAR"


def test_eight_horizons_and_three_delays_declared():
    names = [h for h, _ in HORIZONS_MINUTES]
    mins = [m for _, m in HORIZONS_MINUTES]
    assert names == ["M1", "M2", "M3", "M5", "M10", "M15", "M30", "H1"]
    assert mins == [1, 2, 3, 5, 10, 15, 30, 60]
    assert DELAYS_BARS == (0, 1, 2)
    assert DEV_CUTOFF_MS == 1797021420000


def test_cost_models_separate_known_estimated_unknown_and_never_zero_slippage():
    catalog = build_domain_cost_model_catalog()
    assert set(catalog.keys()) == set(SUPPORTED_DOMAINS)

    fut = catalog["CRYPTO_FUTURES"]
    assert fut["components"]["entry_fee_bps"]["classification"] == "KNOWN"
    assert fut["components"]["entry_fee_bps"]["value"] == BINANCE_FUTURES_TAKER_ENTRY_BPS
    assert fut["components"]["exit_fee_bps"]["classification"] == "KNOWN"
    assert fut["components"]["exit_fee_bps"]["value"] == BINANCE_FUTURES_TAKER_EXIT_BPS
    assert fut["components"]["spread_l1_bps"]["classification"] == "KNOWN"
    assert fut["components"]["slippage_bps"]["classification"] == "UNKNOWN"
    assert fut["components"]["slippage_bps"]["value"] is None
    assert fut["components"]["funding_rate_bps"]["classification"] == "ESTIMATED"
    assert fut["total_cost_completeness"] == "PARTIALLY_KNOWN"
    assert fut["can_declare_full_economic_viability_without_slippage"] is False

    for blocked in ("CRYPTO_SPOT", "FX_SPOT", "CONVENTIONAL_OTHER", "XGLOBAL_OTC"):
        assert catalog[blocked]["total_cost_completeness"] == "DATA_BLOCKED"
        assert catalog[blocked]["can_declare_full_economic_viability_without_slippage"] is False


def test_front_u_zero_future_leakage_adversarial_perturbation():
    fixture = _make_unit_fixture_ohlcv(n=360, seed=42)
    chk = verify_front_u_zero_future_leakage(fixture, horizon_bars=15, expected_step_ms=60_000)
    assert chk["passed"] is True
    assert chk["max_abs_diff"] == 0.0
    assert chk["feature_max_abs_diff"] == 0.0
    assert chk["regime_max_abs_diff"] == 0.0


def test_horizon_magnitude_mfe_mae_and_delay_sensitivity():
    fixture = _make_unit_fixture_ohlcv(n=420, seed=7)
    feats = extract_all_causal_features(
        fixture["t"], fixture["close_ts"], fixture["o"], fixture["h"],
        fixture["l"], fixture["c"], fixture["v"], fixture["spread_bps"],
    )
    Xb = assemble_matrix(feats, BASELINE_FEATURE_NAMES)
    c = fixture["c"]

    for h_bars in (1, 5, 15, 60):
        for delay in DELAYS_BARS:
            shift = delay + h_bars
            y_ret = np.full(len(c), np.nan)
            y_ret[:-shift] = (c[shift:] - c[delay : len(c) - h_bars]) / c[delay : len(c) - h_bars] * 10_000.0
            preds, oos = purged_walk_forward_oos_predictions(Xb, y_ret, n_folds=5, purge=max(3, h_bars), embargo=max(5, h_bars))
            valid = oos & np.isfinite(preds) & np.isfinite(y_ret)
            sig = np.where(preds >= 0.0, 1.0, -1.0)
            res = compute_horizon_magnitude_and_excursion(fixture, h_bars, delay=delay, signal_side=sig, valid_mask=valid)
            assert res["status"] == "EVALUATED"
            assert res["known_cost_floor_bps"]["slippage_status"] == "UNKNOWN"
            sc = res["signal_conditioned"]
            assert sc["mfe_bps"]["median"] >= 0.0
            assert sc["mae_bps"]["median"] >= 0.0
            assert 1.0 <= sc["bars_to_mfe_median"] <= float(h_bars)
            assert sc["net_ev_bps"] < sc["gross_ev_bps"]
            assert sc["net_ev_10bps_sensitivity"] < sc["net_ev_bps"]


def test_asymmetric_barrier_conservative_intrabar_tie_prefers_sl():
    # Barra M1 com ambos TP (+25 bps) e SL (-25 bps) tocados simultaneamente -> conservador deve registrar SL
    n = 60
    c = np.full(n, 100.0, dtype=np.float64)
    h = np.full(n, 100.5, dtype=np.float64)  # +50 bps
    l = np.full(n, 99.5, dtype=np.float64)   # -50 bps
    sp = np.full(n, 0.1, dtype=np.float64)
    data = {"c": c, "h": h, "l": l, "spread_bps": sp}
    sig = np.ones(n, dtype=np.float64)
    valid = np.ones(n, dtype=bool)

    res = evaluate_asymmetric_barrier_oos(data, sig, valid, horizon_bars=5, tp_bps=20.0, sl_bps=10.0, delay=0)
    assert res["status"] == "EVALUATED"
    assert res["hit_sl"] == res["n_oos"]
    assert res["hit_tp"] == 0
    assert res["p_hit_tp_before_sl"] == 0.0
    assert res["net_ev_bps"] < -10.0


def test_preregistered_barriers_and_existing_regimes_no_new_indicators():
    assert len(PREREGISTERED_BARRIERS) == 5
    fixture = _make_unit_fixture_ohlcv(n=300, seed=19)
    feats = extract_all_causal_features(
        fixture["t"], fixture["close_ts"], fixture["o"], fixture["h"],
        fixture["l"], fixture["c"], fixture["v"], fixture["spread_bps"],
    )
    masks = build_existing_regime_masks(feats)
    expected_regimes = {
        "R_CHOP",
        "R_TREND",
        "R_HIGH_VOL",
        "R_LOW_VOL",
        "R_WIDE_SPREAD",
        "R_TIGHT_SPREAD",
        "R_REGIME_SHIFT",
        "R_PERSISTENCE",
        "R_DATA_DISCONTINUITY",
        "INT_TREND_AND_TIGHT_SPREAD",
        "INT_HIGH_VOL_AND_TIGHT_SPREAD",
    }
    assert set(masks.keys()) == expected_regimes
    for arr in masks.values():
        assert len(arr) == len(fixture["c"])
        assert arr.dtype == np.bool_


def test_future_descriptive_metrics_are_non_operational():
    assert len(FUTURE_DESCRIPTIVE_METRICS_CATALOG) >= 5
    for m in FUTURE_DESCRIPTIVE_METRICS_CATALOG:
        assert m["operational_signal"] is False
        assert m["can_trigger_order"] is False


def test_protected_repo_files_sha256_intact_front_u():
    expected = {
        "backend/app/http_auth.py": "12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e",
        "render.yaml": "f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46",
        "backend/requirements.txt": "be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e",
    }
    for rel, exp_hash in expected.items():
        actual = hashlib.sha256((REPO_ROOT / rel).read_bytes()).hexdigest()
        assert actual == exp_hash, f"Hash alterado em {rel}"
