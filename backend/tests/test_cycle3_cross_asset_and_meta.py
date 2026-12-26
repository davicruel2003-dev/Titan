"""Testes automatizados do Ciclo 3 — Cross-Asset, Meta-Labeling, Calibração Estratificada, Seletor de 8 Estados e Schema Prospectivo."""

from __future__ import annotations

import numpy as np
import pytest

from app.cross_asset import CROSS_ASSET_NAMES, PEER_RELATIONS, XGLOBAL_ASSETS, cross_asset_matrix
from app.engine_pipeline import ENGINE_DEPENDENCY_GRAPH, evaluate_integrated_engines
from app.hmm import fit_hmm
from app.loss_analyzer import LOSS_CATEGORIES, classify_loss_causes
from app.signal_selector import (
    FORBIDDEN_OUTCOME_FEATURES,
    PROSPECTIVE_REQUIRED_FIELDS,
    SIGNAL_STATES,
    CausalMetaLabeler,
    build_prospective_observation_record,
    classify_signal_state,
)
from app.stratified_calibration import StratifiedPlattCalibrator, calibration_diagnostics


def _synthetic_ohlc(n: int = 80, start_ms: int = 1_796_000_000_000, bar_ms: int = 60_000, seed: int = 7):
    rng = np.random.default_rng(seed)
    t = start_ms + np.arange(n, dtype=np.int64) * bar_ms
    rets = rng.normal(0.0002, 0.002, size=n)
    c = 100.0 * np.exp(np.cumsum(rets))
    o = np.concatenate(([100.0], c[:-1]))
    h = np.maximum(o, c) * (1.0 + np.abs(rng.normal(0.0, 0.0008, size=n)))
    l = np.minimum(o, c) * (1.0 - np.abs(rng.normal(0.0, 0.0008, size=n)))
    return t, o, h, l, c


def test_cross_asset_strict_causality_and_no_future_leakage():
    """Mutar barra t+1 de peers jamais pode alterar features em <= t."""
    t, _, _, _, c_btc = _synthetic_ohlc(60, seed=1)
    _, _, _, _, c_eth = _synthetic_ohlc(60, seed=2)
    _, _, _, _, c_sol = _synthetic_ohlc(60, seed=3)

    peers_a = {
        "ETHUSDT.OTC": {"open_time_ms": t.copy(), "close": c_eth.copy()},
        "SOLUSDT.OTC": {"open_time_ms": t.copy(), "close": c_sol.copy()},
    }
    mat_a = cross_asset_matrix("BTCUSDT.OTC", t, c_btc, peers_a, bar_ms=60_000)

    # Mutar severamente o futuro (>= 40) nos peers
    c_eth_mut = c_eth.copy()
    c_sol_mut = c_sol.copy()
    c_eth_mut[40:] *= 3.5
    c_sol_mut[40:] *= 0.25
    peers_b = {
        "ETHUSDT.OTC": {"open_time_ms": t.copy(), "close": c_eth_mut},
        "SOLUSDT.OTC": {"open_time_ms": t.copy(), "close": c_sol_mut},
    }
    mat_b = cross_asset_matrix("BTCUSDT.OTC", t, c_btc, peers_b, bar_ms=60_000)

    assert mat_a.shape == (60, len(CROSS_ASSET_NAMES))
    np.testing.assert_allclose(mat_a[:40], mat_b[:40], equal_nan=True)


def test_cross_asset_ignores_unclosed_peer_and_isolates_gaps():
    """Candle peer incompleto (complete=False) e lacunas devem ser isolados."""
    t, _, _, _, c_eur = _synthetic_ohlc(40, seed=11)
    _, _, _, _, c_gbp = _synthetic_ohlc(40, seed=12)
    _, _, _, _, c_jpy = _synthetic_ohlc(40, seed=13)

    # Último candle de GBP ainda aberto
    comp = np.ones(40, dtype=bool)
    comp[-1] = False
    c_gbp_wild = c_gbp.copy()
    c_gbp_wild[-1] = c_gbp[-2] * 9.0

    peers_unclosed = {
        "GBPUSD.OTC": {"open_time_ms": t, "close": c_gbp_wild, "complete": comp},
        "USDJPY.OTC": {"open_time_ms": t, "close": c_jpy},
    }
    peers_truncated = {
        "GBPUSD.OTC": {"open_time_ms": t[:-1], "close": c_gbp[:-1]},
        "USDJPY.OTC": {"open_time_ms": t, "close": c_jpy},
    }
    m1 = cross_asset_matrix("EURUSD.OTC", t, c_eur, peers_unclosed, bar_ms=60_000)
    m2 = cross_asset_matrix("EURUSD.OTC", t, c_eur, peers_truncated, bar_ms=60_000)
    np.testing.assert_allclose(m1, m2, equal_nan=True)

    # Lacuna de 10 minutos no índice 20 -> retorno 1-barra na barra 20 deve ser NaN
    t_gap = t.copy()
    t_gap[20:] += 10 * 60_000
    m_gap = cross_asset_matrix("EURUSD.OTC", t_gap, c_eur, {"GBPUSD.OTC": {"open_time_ms": t_gap, "close": c_gbp}}, bar_ms=60_000)
    assert np.isnan(m_gap[20, 0])  # ca_rel_strength_1 isolado na lacuna


def test_cross_asset_covers_all_10_xglobal_pairs():
    assert len(XGLOBAL_ASSETS) == 10
    for sym in XGLOBAL_ASSETS:
        assert sym in PEER_RELATIONS
    assert PEER_RELATIONS["BTCUSDT.OTC"]["primary"][0] == "ETHUSDT.OTC"
    assert PEER_RELATIONS["BTCUSDT.OTC"]["secondary"][0] == "SOLUSDT.OTC"
    assert PEER_RELATIONS["EURUSD.OTC"]["primary"][0] == "GBPUSD.OTC"
    assert PEER_RELATIONS["EURUSD.OTC"]["secondary"] == ("USDJPY.OTC", -1.0)


def test_meta_labeler_forbids_outcome_leakage_and_predicts_bounded_probs():
    rng = np.random.default_rng(42)
    X = rng.normal(0.0, 1.0, size=(200, 4))
    p = rng.uniform(0.35, 0.65, size=200)
    y = rng.integers(0, 2, size=200).astype(float)

    ml = CausalMetaLabeler(min_samples=50)
    for bad in ("outcome", "win", "pnl", "settled_outcome"):
        assert bad in FORBIDDEN_OUTCOME_FEATURES
        with pytest.raises(ValueError, match="Feature proibida"):
            ml.fit(X, p, y, feature_names=("edge", bad, "vol", "corr"))

    ml.fit(X[:150], p[:150], y[:150], feature_names=("edge", "hmm_hv", "mtf", "corr"))
    assert ml.is_ready
    preds = ml.predict_correctness_prob(X[150:])
    assert preds.shape == (50,)
    assert np.all(np.isfinite(preds))
    assert np.all((preds >= 0.001) & (preds <= 0.999))


def test_stratified_calibration_bounded_and_diagnostics():
    rng = np.random.default_rng(99)
    n = 600
    raw = rng.uniform(0.15, 0.85, size=n)
    y = (rng.uniform(0.0, 1.0, size=n) < raw).astype(float)
    strata = np.where(np.arange(n) % 2 == 0, "TREND_LOW_VOL|S1", "SIDEWAYS_HIGH_VOL|S2")

    cal = StratifiedPlattCalibrator(min_stratum_samples=100, shrinkage_n=100.0)
    cal.fit(raw[:400], y[:400], strata=strata[:400])
    assert len(cal.fitted_strata) == 2

    out = cal.predict(raw[400:], strata=strata[400:])
    assert np.all(np.isfinite(out))
    assert np.all((out >= 0.001) & (out <= 0.999))

    # NaN de entrada permanece NaN (fail-closed)
    nan_out = cal.predict(np.array([np.nan, 0.6]), strata=["UNKNOWN", "TREND_LOW_VOL|S1"])
    assert np.isnan(nan_out[0])
    assert np.isfinite(nan_out[1])

    diag = calibration_diagnostics(y[400:], out, tau=0.55)
    assert diag["n"] == 200
    assert 0.0 <= diag["brier"] <= 1.0
    assert 0.0 <= diag["ece"] <= 1.0
    assert diag["auc"] is not None and diag["auc"] > 0.60


def test_signal_selector_covers_all_8_states_and_fails_closed():
    assert len(SIGNAL_STATES) == 8

    cases = [
        ("CANDLE_INCOMPLETO", dict(prob_up=0.70, candle_complete=False)),
        ("DADOS_ATRASADOS", dict(prob_up=0.70, feed_delay_ms=15_000, max_delay_ms=10_000)),
        ("DADOS_INSUFICIENTES", dict(prob_up=float("nan"), bars_available=100)),
        ("MERCADO_LATERAL", dict(prob_up=0.70, regime_label="SIDEWAYS_LOW_VOL")),
        ("SINAL_CONTRADITORIO", dict(prob_up=0.70, false_breakout_up=1.0)),
        ("MOVIMENTO_SEM_CONFIRMACAO", dict(prob_up=0.70, meta_label_score=0.40, min_meta_score=0.52)),
        ("OPORTUNIDADE_FRACA", dict(prob_up=0.52, min_prob_edge=0.0556)),
        ("OPORTUNIDADE_VALIDA", dict(prob_up=0.68, regime_label="TREND_LOW_VOL", meta_label_score=0.62)),
    ]
    for expected_state, kwargs in cases:
        res = classify_signal_state(**kwargs)
        assert res["state"] == expected_state
        if expected_state == "OPORTUNIDADE_VALIDA":
            assert res["allow"] is True
            assert res["decision"] == "COMPRA"
        else:
            assert res["allow"] is False
            assert res["decision"] == "AGUARDAR"


def test_prospective_observation_record_11_fields_and_no_live_execution():
    rec = build_prospective_observation_record(
        timestamp_ms=1_796_000_060_000,
        symbol="BTCUSDT.OTC",
        timeframe="1m",
        predicted_direction="AGUARDAR",
        calibrated_probability=0.512345,
        triggered_engines=["1_trend", "7_market_regime_hmm", "14_timeframe_guard"],
        decision_reasons=["OPORTUNIDADE_FRACA"],
        reference_candle={"open_time_ms": 1_796_000_000_000, "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5, "complete": True},
        horizon_outcome=None,
        latency_ms=18.4,
        data_integrity_ok=True,
        signal_state="OPORTUNIDADE_FRACA",
    )
    for field in PROSPECTIVE_REQUIRED_FIELDS:
        assert field in rec
    assert rec["mode"] == "observation_only"
    assert rec["real_order_executed"] is False
    assert rec["live_collection_enabled"] is False


@pytest.mark.parametrize("tf,bar_ms", [("1m", 60_000), ("5m", 300_000), ("15m", 900_000), ("30m", 1_800_000), ("1h", 3_600_000)])
def test_integrated_14_engine_pipeline_multi_timeframe_and_fail_closed(tf: str, bar_ms: int):
    assert len(ENGINE_DEPENDENCY_GRAPH) == 14
    t, o, h, l, c = _synthetic_ohlc(60, bar_ms=bar_ms, seed=21)
    hmm_p = fit_hmm(np.diff(np.log(c)), n_iter=6, seed=1)

    # Candle incompleto -> AGUARDAR / CANDLE_INCOMPLETO
    r_inc = evaluate_integrated_engines(
        timeframe=tf, open_time_ms=t, open_=o, high=h, low=l, close=c,
        ai_prob_up=0.72, hmm_params=hmm_p, bar_ms=bar_ms, candle_complete=False,
    )
    assert r_inc["decision"] == "AGUARDAR"
    assert r_inc["signal_state"] == "CANDLE_INCOMPLETO"

    # Atraso severo -> AGUARDAR / DADOS_ATRASADOS
    r_del = evaluate_integrated_engines(
        timeframe=tf, open_time_ms=t, open_=o, high=h, low=l, close=c,
        ai_prob_up=0.72, hmm_params=hmm_p, bar_ms=bar_ms, feed_delay_ms=25_000,
    )
    assert r_del["decision"] == "AGUARDAR"
    assert r_del["signal_state"] == "DADOS_ATRASADOS"

    # Divergência cross-asset -> AGUARDAR / SINAL_CONTRADITORIO
    r_ca = evaluate_integrated_engines(
        timeframe=tf, open_time_ms=t, open_=o, high=h, low=l, close=c,
        ai_prob_up=0.72, hmm_params=hmm_p, bar_ms=bar_ms,
        cross_asset_info={"ca_divergence_score": 3.2, "ca_group_confirmation": -0.8},
    )
    assert r_ca["decision"] == "AGUARDAR"
    assert r_ca["signal_state"] == "SINAL_CONTRADITORIO"


def test_loss_analyzer_11_categories_compatibility():
    assert len(LOSS_CATEGORIES) == 11
    obs = {
        "symbol": "BTCUSDT.OTC",
        "timeframe": "1m",
        "outcome": "loss",
        "late_settlement": True,
        "candle_complete": False,
        "regime": "SIDEWAYS_LOW_VOL",
    }
    causes = classify_loss_causes(obs)
    assert len(causes) >= 1
    assert all(c["category"] in LOSS_CATEGORIES for c in causes)
