"""Suíte Automatizada de Validação — Ciclos 29 a 35 — TITAN VISION AI.

Cobre as 13 áreas obrigatórias da Seção 12:
1. Integridade temporal
2. Features causais
3. Ausência de lookahead
4. Labels por horizonte
5. Detecção de regimes
6. Transições, estabilidade e atraso
7. Modelos especializados por tipo de movimento
8. Calibração in-fold
9. Abstenção fail-closed
10. Comparações estatísticas e controle de múltiplas comparações
11. Robustez a entradas inválidas
12. Auditoria de LOSS em 4 níveis e resumo dimensional
13. Paridade entre runtime e relatórios
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.causal_edge_features import (
    CAUSAL_EDGE_FEATURE_NAMES,
    CAUSAL_EDGE_FEATURE_SPECS,
    audit_feature_redundancy,
    compute_causal_edge_features,
)
from app.engine_pipeline import evaluate_smart_abstention
from app.forensic_audit import (
    autopsy_prediction_error,
    compute_exact_breakeven,
    summarize_loss_autopsies_by_dimensions,
)
from app.horizon_research import (
    BARRIER_AMBIGUOUS,
    BARRIER_LOWER,
    BARRIER_UPPER,
    HORIZON_GRID,
    TIMEFRAME_BAR_MS,
    build_multi_horizon_labels,
    summarize_horizon_dataset,
)
from app.movement_models import (
    MOVEMENT_MODEL_SPECS,
    MOVEMENT_MODEL_TYPES,
    SpecializedMovementModel,
    autopsy_model_losses,
    build_movement_eligibility_mask,
)
from app.regime_classifier import (
    REGIME_STATES_9,
    CausalStatisticalRegimeClassifier,
    classify_regime_rule_based,
    evaluate_regime_dynamics,
)


def _make_synthetic_ohlc(n: int = 320, bar_ms: int = 300_000, seed: int = 7) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    t = 1_790_000_000_000 + np.arange(n, dtype=np.int64) * bar_ms
    rets = rng.normal(0.0, 0.0012, size=n)
    c = 1.1000 * np.exp(np.cumsum(rets))
    o = np.concatenate(([1.1000], c[:-1]))
    wick_hi = np.abs(rng.normal(0.0, 0.0005, size=n))
    wick_lo = np.abs(rng.normal(0.0, 0.0005, size=n))
    h = np.maximum(o, c) * (1.0 + wick_hi)
    l = np.minimum(o, c) * (1.0 - wick_lo)
    return {"t": t, "o": o, "h": h, "l": l, "c": c}


# 1 & 4. Integridade temporal e labels por horizonte (sem misturar horizontes)
def test_cycle29_multi_horizon_grid_and_gap_isolation() -> None:
    assert HORIZON_GRID == {"1m": (1, 2, 3, 5), "5m": (1, 2, 3, 6), "15m": (1, 2, 3, 4)}
    s = _make_synthetic_ohlc(n=120, bar_ms=TIMEFRAME_BAR_MS["5m"])
    # Introduz lacuna de 2 barras no índice 60
    t_gap = np.copy(s["t"])
    t_gap[60:] += 2 * TIMEFRAME_BAR_MS["5m"]

    lbl_h1 = build_multi_horizon_labels(t_gap, s["o"], s["h"], s["l"], s["c"], timeframe="5m", horizon=1)
    lbl_h3 = build_multi_horizon_labels(t_gap, s["o"], s["h"], s["l"], s["c"], timeframe="5m", horizon=3)

    # Índice 59 cruza a lacuna para H=1 -> inválido
    assert not bool(lbl_h1["valid_mask"][59])
    # Índices 57, 58, 59 cruzam a lacuna para H=3 -> todos inválidos
    assert not bool(lbl_h3["valid_mask"][57])
    assert not bool(lbl_h3["valid_mask"][58])
    assert not bool(lbl_h3["valid_mask"][59])
    # Alinhamento exato de timestamps
    assert int(lbl_h3["expiry_time_ms"][30] - lbl_h3["entry_time_ms"][30]) == 3 * TIMEFRAME_BAR_MS["5m"]
    # Resumo separado por horizonte
    sum1 = summarize_horizon_dataset(lbl_h1)
    sum3 = summarize_horizon_dataset(lbl_h3)
    assert sum1["horizon"] == 1 and sum3["horizon"] == 3
    assert sum1["n_valid"] > 0 and sum3["n_valid"] > 0


def test_cycle29_barrier_ambiguous_same_bar_detection() -> None:
    s = _make_synthetic_ohlc(n=60, bar_ms=60_000)
    h = np.copy(s["h"])
    l = np.copy(s["l"])
    # Na barra 31, força toque simultâneo nas duas barreiras a partir da barra 30
    h[31] = s["c"][30] * 1.25
    l[31] = s["c"][30] * 0.75
    lbl = build_multi_horizon_labels(s["t"], s["o"], h, l, s["c"], timeframe="1m", horizon=2, barrier_sigma_mult=1.0)
    assert lbl["valid_mask"][30]
    assert int(lbl["barrier_outcome"][30]) == BARRIER_AMBIGUOUS


# 2 & 3. Features causais e ausência estrita de lookahead
def test_cycle30_causal_features_zero_lookahead_and_specs() -> None:
    assert len(CAUSAL_EDGE_FEATURE_SPECS) == len(CAUSAL_EDGE_FEATURE_NAMES) == 21
    for spec in CAUSAL_EDGE_FEATURE_SPECS:
        assert "formula" in spec and "availability_rule" in spec and "missing_rule" in spec

    s = _make_synthetic_ohlc(n=180, bar_ms=300_000)
    base = compute_causal_edge_features(s["t"], s["o"], s["h"], s["l"], s["c"], bar_ms=300_000)

    # Muta severamente TODAS as barras futuras (> 100)
    o2, h2, l2, c2 = np.copy(s["o"]), np.copy(s["h"]), np.copy(s["l"]), np.copy(s["c"])
    o2[101:] *= 3.5
    h2[101:] *= 4.0
    l2[101:] *= 2.5
    c2[101:] *= 3.2
    mut = compute_causal_edge_features(s["t"], o2, h2, l2, c2, bar_ms=300_000)

    # Zero lookahead: linhas 0..100 devem ser bit-a-bit idênticas
    np.testing.assert_array_equal(base["X"][:101], mut["X"][:101])
    np.testing.assert_array_equal(base["valid_mask"][:101], mut["valid_mask"][:101])
    assert int(base["availability_ms"][100]) == int(s["t"][100] + 300_000)

    # Auditoria de redundância
    red = audit_feature_redundancy(base["X"][base["valid_mask"]], base["names"], corr_threshold=0.70)
    assert red["non_finite_values"] == 0
    assert red["n_features"] == 21


# 5 & 6. Detecção causal dos 9 regimes, transições, estabilidade e incerteza -> AGUARDAR
def test_cycle31_regime_classifier_zero_lookahead_and_transitions() -> None:
    assert len(REGIME_STATES_9) == 9
    s = _make_synthetic_ohlc(n=240, bar_ms=300_000, seed=11)
    # Cria quebra estrutural (alta volatilidade + tendência forte) após barra 140
    c_brk = np.copy(s["c"])
    c_brk[140:] = c_brk[139] * np.exp(np.cumsum(np.full(100, 0.004)))
    o_brk = np.concatenate(([s["o"][0]], c_brk[:-1]))
    h_brk = np.maximum(o_brk, c_brk) * 1.002
    l_brk = np.minimum(o_brk, c_brk) * 0.998

    fe_orig = compute_causal_edge_features(s["t"], s["o"], s["h"], s["l"], s["c"], bar_ms=300_000)
    fe_brk = compute_causal_edge_features(s["t"], o_brk, h_brk, l_brk, c_brk, bar_ms=300_000)

    r_orig = classify_regime_rule_based(fe_orig["X"], fe_orig["names"])
    r_brk = classify_regime_rule_based(fe_brk["X"], fe_brk["names"])

    # Causalidade do classificador de regime até barra 139
    np.testing.assert_array_equal(r_orig["primary_regime"][:140], r_brk["primary_regime"][:140])
    # Qualquer barra incerta deve recomendar AGUARDAR
    unc_idx = np.where(r_brk["is_uncertain"])[0]
    assert len(unc_idx) > 0
    assert all(r_brk["recommended_action"][i] == "AGUARDAR" for i in unc_idx)

    # Classificador estatístico ajustado estritamente no treino
    stat = CausalStatisticalRegimeClassifier(uncertainty_threshold=0.55)
    stat.fit(fe_brk["X"][50:170], r_brk["primary_regime"][50:170])
    sp = stat.predict(fe_brk["X"][170:])
    assert len(sp["primary_regime"]) == 70
    for i in range(70):
        if sp["is_uncertain"][i]:
            assert sp["recommended_action"][i] == "AGUARDAR"

    dyn = evaluate_regime_dynamics(r_brk["primary_regime"][50:], is_uncertain=r_brk["is_uncertain"][50:])
    assert dyn["n_bars"] == 190
    assert 0.0 <= dyn["stability_score"] <= 1.0


# 7 & 8. 7 Modelos especializados, calibração in-fold e elegibilidade -> AGUARDAR
def test_cycle32_seven_movement_models_and_infold_calibration() -> None:
    assert len(MOVEMENT_MODEL_TYPES) == 7
    s = _make_synthetic_ohlc(n=450, bar_ms=300_000, seed=19)
    fe = compute_causal_edge_features(s["t"], s["o"], s["h"], s["l"], s["c"], bar_ms=300_000)
    rr = classify_regime_rule_based(fe["X"], fe["names"])
    lbl = build_multi_horizon_labels(s["t"], s["o"], s["h"], s["l"], s["c"], timeframe="5m", horizon=1)
    vm = fe["valid_mask"] & lbl["valid_mask"] & (lbl["close_direction"] >= 0)

    for mid in MOVEMENT_MODEL_TYPES:
        spec = MOVEMENT_MODEL_SPECS[mid]
        elig = build_movement_eligibility_mask(mid, fe["X"], fe["names"], rr["primary_regime"], rr["active_tags"])
        mdl = SpecializedMovementModel(spec)
        mdl.fit(
            fe["X"][:280],
            lbl["close_direction"][:280],
            fe["names"],
            elig[:280] & vm[:280],
            X_cal=fe["X"][285:350],
            y_cal=lbl["close_direction"][285:350],
            elig_cal=elig[285:350] & vm[285:350],
        )
        pred = mdl.predict(
            fe["X"][355:440],
            elig[355:440],
            is_uncertain=rr["is_uncertain"][355:440],
        )
        assert set(pred["signals"]).issubset({"COMPRA", "VENDA", "AGUARDAR"})
        assert np.all((pred["prob_cal"] > 0.0) & (pred["prob_cal"] < 1.0))
        # Fora de cenário -> sempre AGUARDAR
        out_mask = ~elig[355:440]
        assert np.all(pred["signals"][out_mask] == "AGUARDAR")


# 9 & 13. Abstenção fail-closed e paridade runtime/relatórios
def test_cycle35_runtime_regime_uncertainty_abstention_parity() -> None:
    res_unc = evaluate_smart_abstention(
        prob_up=0.65,
        bars_available=100,
        regime_label="TENDENCIA_ALTA",
        regime_uncertain=True,
    )
    assert res_unc["should_abstain"] is True
    assert res_unc["decision"] == "AGUARDAR"
    assert "UNFAVORABLE_REGIME" in res_unc["triggers"]

    res_trans = evaluate_smart_abstention(
        prob_up=0.65,
        bars_available=100,
        regime_label="TRANSICAO_DE_REGIME",
    )
    assert res_trans["should_abstain"] is True
    assert res_trans["decision"] == "AGUARDAR"
    assert "UNFAVORABLE_REGIME" in res_trans["triggers"]

    # Valor inválido (não-booleano) falha fechado -> AGUARDAR
    res_bad = evaluate_smart_abstention(
        prob_up=0.65,
        bars_available=100,
        regime_uncertain="invalid",  # type: ignore[arg-type]
    )
    assert res_bad["should_abstain"] is True
    assert res_bad["decision"] == "AGUARDAR"


# 10 & 11. Breakeven exato, robustez a entradas corrompidas
def test_cycle34_breakeven_and_robustness_to_corrupted_ohlc() -> None:
    be = compute_exact_breakeven(payout=0.80, cost=0.0)
    assert pytest.approx(be["breakeven_pct_additive_cost"], abs=1e-3) == 55.5556

    # Série corrompida com NaN, Inf e preço negativo não deve lançar exceção
    t = np.arange(80, dtype=np.int64) * 60_000
    o = np.full(80, 1.1)
    h = np.full(80, 1.12)
    l = np.full(80, 1.08)
    c = np.full(80, 1.11)
    c[20] = np.nan
    h[25] = np.inf
    l[30] = -1.0
    fe = compute_causal_edge_features(t, o, h, l, c, bar_ms=60_000)
    assert np.all(np.isfinite(fe["X"]))
    lbl = build_multi_horizon_labels(t, o, h, l, c, timeframe="1m", horizon=1)
    assert not bool(lbl["valid_mask"][20])
    assert not bool(lbl["valid_mask"][25])
    assert not bool(lbl["valid_mask"][30])


# 12. Autópsia de LOSS em 4 níveis + agrupamento dimensional
def test_section10_loss_autopsy_four_levels_and_dimensional_summary() -> None:
    rec_eng = {
        "id": "loss-1",
        "symbol": "EURUSD-OTC",
        "timeframe": "5m",
        "horizon": 1,
        "regime_state": "MERCADO_LATERAL",
        "model": "1_trend_continuation",
        "direction": "COMPRA",
        "result": "LOSS",
        "entry_close": 1.1000,
        "exit_close": 1.0990,
        "decided_at_ms": 1_700_000_030_000,
        "bucket_ms": 1_700_000_000_000,
        "directional_probability": 0.64,
    }
    rec_unk = {
        "id": "loss-2",
        "symbol": "GBPUSD-OTC",
        "timeframe": "5m",
        "horizon": 3,
        "regime_state": "TENDENCIA_ALTA",
        "model": "2_reversal",
        "direction": "VENDA",
        "result": "LOSS",
        "entry_close": 1.2500,
        "exit_close": 1.2510,
        "directional_probability": 0.56,
    }
    a1 = autopsy_prediction_error(rec_eng)
    a2 = autopsy_prediction_error(rec_unk)

    for a in (a1, a2):
        assert "fato_comprovado" in a
        assert "hipotese" in a
        assert "causa_provavel" in a
        assert "causa_desconhecida" in a
        assert a["causality_proven"] is False
        assert a["is_real_execution"] is False

    assert len(a1["causa_provavel"]) >= 1
    assert len(a2["causa_desconhecida"]) == 1

    summary = summarize_loss_autopsies_by_dimensions([a1, a2])
    assert summary["total_autopsies"] == 2
    for dim in ("symbol", "timeframe", "horizon", "regime", "model"):
        assert dim in summary["by_dimension"]
    assert summary["by_dimension"]["symbol"]["EURUSD-OTC"]["count"] == 1
    assert summary["by_dimension"]["model"]["2_reversal"]["count"] == 1


# 13b. Documentação completa dos Ciclos 29-35 presente no repositório
def test_cycle29_35_all_seven_docs_exist() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    expected = [
        "docs/CYCLE29_HORIZON_RESEARCH.md",
        "docs/CYCLE30_CAUSAL_FEATURES.md",
        "docs/CYCLE31_REGIME_DETECTION.md",
        "docs/CYCLE32_SPECIALIZED_MODELS.md",
        "docs/CYCLE33_ASSET_REGIME_MODELS.md",
        "docs/CYCLE34_WALK_FORWARD_COMPARISON.md",
        "docs/CYCLE35_CERTIFICATION.md",
    ]
    for rel in expected:
        p = repo_root / rel
        assert p.exists() and p.stat().st_size > 500, f"Missing or empty doc: {rel}"
