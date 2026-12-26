"""Testes de integridade, causalidade e regressao — Ciclo 4 (TITAN VISION AI)."""

from __future__ import annotations

import numpy as np
import pytest

from app.engine_pipeline import evaluate_integrated_engines
from app.signal_selector import (
    FORBIDDEN_OUTCOME_FEATURES,
    OPPORTUNITY_TAGS,
    PROSPECTIVE_CYCLE4_FIELDS,
    PROSPECTIVE_REQUIRED_FIELDS,
    SIGNAL_STATES,
    CausalMetaLabeler,
    build_prospective_observation_record,
    classify_signal_state,
)
from app.stratified_calibration import StratifiedPlattCalibrator, select_best_calibrator
from app.triple_barrier import (
    LABEL_AMBIGUOUS,
    LABEL_DRAW,
    LABEL_INVALID,
    LABEL_LOSS,
    LABEL_TIMEOUT,
    LABEL_WIN,
    build_barrier_snapshot,
    causal_entry_volatility,
    multi_candle_binary_labels,
    triple_barrier_labels,
)


def _synth_series(n: int = 80, bar_ms: int = 60_000, seed: int = 42):
    rng = np.random.default_rng(seed)
    t = 1_700_000_000_000 + np.arange(n, dtype=np.int64) * bar_ms
    steps = rng.normal(0.0, 0.001, size=n)
    c = 100.0 * np.exp(np.cumsum(steps))
    o = np.roll(c, 1)
    o[0] = c[0]
    spread = np.abs(rng.normal(0.0005, 0.0002, size=n)) * c
    h = np.maximum(o, c) + spread
    l = np.minimum(o, c) - spread
    return t, o, h, l, c


def test_multi_candle_horizons_exact_and_no_mixing():
    bar_ms = 60_000
    t = 1_700_000_000_000 + np.arange(10, dtype=np.int64) * bar_ms
    # Preco sobe em t+1, cai em t+2, empata em t+3, sobe forte em t+5
    c = np.array([100.0, 102.0, 98.0, 100.0, 99.0, 105.0, 104.0, 103.0, 102.0, 101.0])
    o = c.copy()
    h = c + 0.5
    l = c - 0.5

    r1 = multi_candle_binary_labels(t, o, h, l, c, horizon=1, bar_ms=bar_ms)
    r2 = multi_candle_binary_labels(t, o, h, l, c, horizon=2, bar_ms=bar_ms)
    r3 = multi_candle_binary_labels(t, o, h, l, c, horizon=3, bar_ms=bar_ms)
    r5 = multi_candle_binary_labels(t, o, h, l, c, horizon=5, bar_ms=bar_ms)

    assert r1["labels"][0] == LABEL_WIN and r1["y"][0] == 1.0
    assert r2["labels"][0] == LABEL_LOSS and r2["y"][0] == 0.0
    assert r3["labels"][0] == LABEL_DRAW and r3["y"][0] == -1.0
    assert r5["labels"][0] == LABEL_WIN and r5["y"][0] == 1.0
    # Ultimas H barras devem ser INVALID
    assert r5["labels"][5] == LABEL_INVALID and np.isnan(r5["y"][5])


def test_multi_candle_gap_out_of_order_and_invalid_candle_isolation():
    bar_ms = 60_000
    t = 1_700_000_000_000 + np.arange(12, dtype=np.int64) * bar_ms
    c = np.linspace(100.0, 111.0, 12)
    o = c.copy()
    h = c + 0.2
    l = c - 0.2

    # Insere gap entre indice 4 e 5
    t_gap = t.copy()
    t_gap[5:] += bar_ms * 3
    res_gap = multi_candle_binary_labels(t_gap, o, h, l, c, horizon=3, bar_ms=bar_ms)
    # Indices 2, 3, 4 cruzam o gap [4 -> 5] -> devem ser INVALID
    assert res_gap["labels"][2] == LABEL_INVALID
    assert res_gap["labels"][3] == LABEL_INVALID
    assert res_gap["labels"][4] == LABEL_INVALID
    # Indice 0..1 (termina em 3..4) e indice 5 (5..8) sao validos
    assert res_gap["labels"][1] == LABEL_WIN
    assert res_gap["labels"][5] == LABEL_WIN

    # Dados fora de ordem
    t_ooo = t.copy()
    t_ooo[6] = t_ooo[5] - bar_ms
    res_ooo = multi_candle_binary_labels(t_ooo, o, h, l, c, horizon=2, bar_ms=bar_ms)
    assert res_ooo["labels"][4] == LABEL_INVALID
    assert res_ooo["labels"][5] == LABEL_INVALID

    # Candle geometricamente invalido (high < low) e NaN
    h_bad = h.copy()
    h_bad[7] = l[7] - 1.0
    o_bad = o.copy()
    o_bad[2] = np.nan
    res_bad = multi_candle_binary_labels(t, o_bad, h_bad, l, c, horizon=2, bar_ms=bar_ms)
    assert res_bad["labels"][0] == LABEL_INVALID
    assert res_bad["labels"][2] == LABEL_INVALID
    assert res_bad["labels"][5] == LABEL_INVALID
    assert res_bad["labels"][7] == LABEL_INVALID


def test_triple_barrier_upper_lower_timeout_draw_and_conservative_ambiguous():
    bar_ms = 60_000
    n = 30
    t = 1_700_000_000_000 + np.arange(n, dtype=np.int64) * bar_ms
    c = np.full(n, 100.0)
    o = np.full(n, 100.0)
    h = np.full(n, 100.5)
    l = np.full(n, 99.5)
    # Volatilidade causal em regime constante = 1.0 / 100.0 = 0.01 (1%)
    # Com upper_mult=1.0, lower_mult=1.0 => upper=101.0, lower=99.0

    # Caso 1 (i=10): toca upper em k=1
    h[11] = 101.2
    l[11] = 99.8

    # Caso 2 (i=13): toca lower em k=2
    h[14] = 100.2
    l[14] = 99.8
    h[15] = 100.2
    l[15] = 98.5

    # Caso 3 (i=17): toca AMBAS no mesmo candle k=1 -> obrigatoriamente AMBIGUOUS
    h[18] = 102.0
    l[18] = 98.0

    # Caso 4 (i=20): nenhuma barreira tocada em H=3, mas fecha em 100.3 -> TIMEOUT
    for k in (21, 22, 23):
        h[k] = 100.4
        l[k] = 99.6
    c[23] = 100.3
    o[23] = 100.0

    # Caso 5 (i=24): nenhuma barreira tocada em H=3 e fecha exatamente em 100.0 -> DRAW
    c[24] = 100.0
    for k in (25, 26, 27):
        o[k] = 100.0
        c[k] = 100.0
        h[k] = 100.2
        l[k] = 99.8

    tb = triple_barrier_labels(
        t, o, h, l, c,
        horizon=3,
        bar_ms=bar_ms,
        upper_mult=1.0,
        lower_mult=1.0,
        vol_window=10,
        vol_min_periods=5,
    )

    assert tb["labels"][10] == LABEL_WIN and tb["y_tb"][10] == 1.0 and tb["touch_offset"][10] == 1
    assert tb["labels"][13] == LABEL_LOSS and tb["y_tb"][13] == 0.0 and tb["touch_offset"][13] == 2
    assert tb["labels"][17] == LABEL_AMBIGUOUS and np.isnan(tb["y_tb"][17]) and tb["touch_offset"][17] == 1
    assert tb["labels"][20] == LABEL_TIMEOUT and np.isnan(tb["y_tb"][20]) and tb["vertical_dir"][20] == 1
    # Separacao estrita de metricas: mesmo sendo TIMEOUT no Triple Barrier, a expiracao binaria em t+3 foi UP (1.0)
    assert tb["y_binary_expiry"][20] == 1.0
    assert tb["labels"][24] == LABEL_DRAW and tb["y_tb"][24] == -1.0


def test_triple_barrier_asymmetric_multipliers_and_strict_causality():
    bar_ms = 60_000
    t, o, h, l, c = _synth_series(n=50, bar_ms=bar_ms, seed=7)

    # Teste de causalidade estrita: mutar barras > 25 NAO altera entry_vol[<=25]
    vol_a = causal_entry_volatility(t, o, h, l, c, bar_ms=bar_ms, window=15, min_periods=5)
    c_mut = c.copy()
    h_mut = h.copy()
    l_mut = l.copy()
    o_mut = o.copy()
    c_mut[26:] *= 1.5
    o_mut[26:] *= 1.5
    h_mut[26:] *= 1.6
    l_mut[26:] *= 1.4
    vol_b = causal_entry_volatility(t, o_mut, h_mut, l_mut, c_mut, bar_ms=bar_ms, window=15, min_periods=5)
    np.testing.assert_allclose(vol_a[:26], vol_b[:26], equal_nan=True)

    # Barreiras assimetricas: upper_mult=1.5 > lower_mult=0.75 => distancia superior > inferior
    tb_asym = triple_barrier_labels(
        t, o, h, l, c,
        horizon=5,
        bar_ms=bar_ms,
        upper_mult=1.5,
        lower_mult=0.75,
        vol_window=15,
        vol_min_periods=5,
    )
    valid_idx = np.where(tb_asym["valid_mask"])[0]
    assert len(valid_idx) > 10
    i0 = valid_idx[0]
    assert (tb_asym["upper_price"][i0] - c[i0]) > (c[i0] - tb_asym["lower_price"][i0])


def test_meta_labeler_blocks_cycle4_future_barrier_and_expiry_leakage():
    rng = np.random.default_rng(123)
    X = rng.normal(size=(120, 3))
    p = rng.uniform(0.3, 0.7, size=120)
    y = rng.integers(0, 2, size=120).astype(float)

    for forbidden in (
        "triple_barrier_label",
        "barrier_outcome",
        "expiry_candle",
        "expiry_close",
        "future_win",
        "future_loss",
        "vertical_outcome",
        "horizon_outcome",
    ):
        assert forbidden in FORBIDDEN_OUTCOME_FEATURES
        ml = CausalMetaLabeler(min_samples=40)
        with pytest.raises(ValueError, match="Feature proibida"):
            ml.fit(X, p, y, feature_names=["vol", "hmm_p0", forbidden])


def test_select_best_calibrator_prefers_global_when_stratified_overfits():
    rng = np.random.default_rng(99)
    n_tr, n_val = 1000, 500
    raw_tr = rng.uniform(0.35, 0.65, size=n_tr)
    y_tr = (rng.uniform(size=n_tr) < raw_tr).astype(float)
    # Estratos ruidosos sem efeito real -> calibrador estratificado tende a ter mais variancia
    strata_tr = np.array([f"S{i % 4}" for i in range(n_tr)], dtype=object)

    raw_val = rng.uniform(0.35, 0.65, size=n_val)
    y_val = (rng.uniform(size=n_val) < raw_val).astype(float)
    strata_val = np.array([f"S{i % 4}" for i in range(n_val)], dtype=object)

    cal, meta = select_best_calibrator(
        raw_tr, y_tr, strata_tr, raw_val, y_val, strata_val,
        shrinkage_grid=(300.0, 600.0),
        min_stratum_samples=150,
        min_brier_gain=1e-4,
    )
    assert isinstance(cal, StratifiedPlattCalibrator)
    assert meta["selected_mode"] == "global_platt"


def test_signal_selector_cycle4_tags_and_12_field_observation_schema():
    # Mantem os 8 estados do Ciclo 3 e adiciona tags granulares do Ciclo 4
    assert len(SIGNAL_STATES) == 8
    assert len(OPPORTUNITY_TAGS) == 12

    no_edge = classify_signal_state(prob_up=0.62, horizon=3, horizon_has_edge=False)
    assert no_edge["allow"] is False and no_edge["decision"] == "AGUARDAR"
    assert "HORIZONTE_SEM_VANTAGEM" in no_edge["quality_tags"]

    neg_ev = classify_signal_state(prob_up=0.62, horizon=2, expected_value=-0.05)
    assert neg_ev["allow"] is False and neg_ev["decision"] == "AGUARDAR"
    assert "OPORTUNIDADE_SEM_EV_POSITIVO" in neg_ev["quality_tags"]

    noisy = classify_signal_state(prob_up=0.62, excessive_noise=True)
    assert noisy["allow"] is False and noisy["decision"] == "AGUARDAR"
    assert "RUIDO_EXCESSIVO" in noisy["quality_tags"]

    strong = classify_signal_state(
        prob_up=0.65,
        regime_label="TREND_LOW_VOL",
        horizon=3,
        horizon_has_edge=True,
        expected_value=0.12,
        trend_confirmed=True,
    )
    assert strong["allow"] is True and strong["state"] == "OPORTUNIDADE_VALIDA"
    assert "SINAL_FORTE" in strong["quality_tags"]
    assert "TENDENCIA_CONFIRMADA" in strong["quality_tags"]

    barriers = build_barrier_snapshot(entry_close=100.0, entry_vol=0.005, horizon=3, upper_mult=1.0, lower_mult=1.0)
    rec = build_prospective_observation_record(
        timestamp_ms=1_700_000_000_000,
        symbol="BTCUSDT.OTC",
        timeframe="M1",
        predicted_direction="COMPRA",
        calibrated_probability=0.58,
        triggered_engines=("1_trend", "7_market_regime_hmm"),
        decision_reasons=("ALL_CAUSAL_CHECKS_PASSED",),
        reference_candle={"open_time_ms": 1_700_000_000_000, "open": 100.0, "high": 100.5, "low": 99.8, "close": 100.2, "complete": True},
        horizon_outcome=None,
        latency_ms=14.2,
        data_integrity_ok=True,
        signal_state="OPORTUNIDADE_VALIDA",
        horizon=3,
        barriers=barriers,
    )
    assert rec["mode"] == "observation_only"
    assert rec["real_order_executed"] is False
    assert rec["live_collection_enabled"] is False
    for f in PROSPECTIVE_REQUIRED_FIELDS:
        assert f in rec
    for f in PROSPECTIVE_CYCLE4_FIELDS:
        assert f in rec
    assert rec["barriers"]["valid"] is True and rec["horizon"] == 3


def test_engine_pipeline_cycle4_regression_compatibility():
    t, o, h, l, c = _synth_series(n=40, bar_ms=60_000, seed=11)
    barriers = build_barrier_snapshot(entry_close=float(c[-1]), entry_vol=0.002, horizon=3)
    out = evaluate_integrated_engines(
        timeframe="M1",
        open_time_ms=t,
        open_=o,
        high=h,
        low=l,
        close=c,
        ai_prob_up=0.61,
        horizon=3,
        barriers=barriers,
        horizon_has_edge=False,
        expected_value=-0.04,
    )
    assert out["decision"] == "AGUARDAR"
    assert out["allow"] is False
    assert out["trace"]["horizon"] == 3
    assert out["trace"]["barriers"]["valid"] is True
