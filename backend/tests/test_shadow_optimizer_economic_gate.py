"""Gate econômico do otimizador sombra: Wilson LCB, breakeven a 85% e múltiplos testes.

Somente rotulagem da camada sombra. Não altera promoção operacional nem remove campeões.
"""

from __future__ import annotations


import pytest


@pytest.fixture(autouse=True)
def _legacy_runtime_on_for_legacy_tests(monkeypatch):
    """Estes testes cobrem o preditor legado; em produção ele fica desligado."""
    monkeypatch.setattr("app.shadow_learning.LEGACY_SHADOW_PREDICTOR_RUNTIME", True)
    monkeypatch.setattr("app.shadow_learning.LEGACY_SHADOW_OPTIMIZER_RUNTIME", True)

import math
from pathlib import Path
from fastapi.testclient import TestClient

from app.http_auth import reset_lockouts
from app.main import build_app
from app.shadow_learning import DOMAIN_CRYPTO_SPOT, ShadowLearningEngine
from app.shadow_optimizer import (
    DEFAULT_ECONOMIC_PAYOUT,
    MIN_ECONOMIC_OOS_N,
    MIN_OOS_DIRECTIONAL_N,
    MULTIPLE_TESTING_METHOD,
    REASON_BELOW_BREAKEVEN_LCB,
    VALIDATION_STATUS_UNVALIDATED,
    annotate_champion_economic_gate,
    breakeven_hit_rate,
    check_promotion_gate,
    sidak_familywise_z,
    wilson_lcb_95,
)
from test_shadow_optimizer import NOW, _auth, _make_candles

Z95 = 1.959963984540054


def _independent_wilson_lcb(hits: int, n: int, z: float = Z95) -> float:
    """Fórmula de Wilson (limite inferior) reimplementada no teste, sem chamar o módulo."""
    p = hits / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = p + z2 / (2.0 * n)
    margin = z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)
    return max(0.0, (center - margin) / denom)


def test_wilson_lcb_matches_known_values():
    assert wilson_lcb_95(0, 0) is None
    # Valores de referência calculados pela fórmula independente.
    known = (
        (57, 100, 0.472154),
        (36, 56, 0.511939),
        (50, 100, 0.403832),
        (80, 100, 0.711169),
    )
    for hits, n, approx in known:
        got = wilson_lcb_95(hits, n)
        expected = _independent_wilson_lcb(hits, n)
        assert got is not None
        assert abs(got - expected) < 1e-12
        assert abs(got - approx) < 5e-4
        assert got < hits / n

    # Caso observado em produção: n=56, hit≈64,3% → LCB≈51,2% < breakeven 54,05%.
    lcb_btc = wilson_lcb_95(36, 56)
    assert lcb_btc is not None
    assert abs((36 / 56) - 0.642857) < 1e-5
    assert 0.510 < lcb_btc < 0.514
    assert lcb_btc < breakeven_hit_rate(0.85)


def test_breakeven_is_parametrizable_and_defaults_to_85_payout():
    be85 = breakeven_hit_rate()
    assert abs(be85 - (1.0 / 1.85)) < 1e-15
    assert abs(be85 - 0.5405405405405406) < 1e-12
    assert abs(breakeven_hit_rate(0.80) - (1.0 / 1.80)) < 1e-15
    assert DEFAULT_ECONOMIC_PAYOUT == 0.85


def test_small_n_champion_never_economically_validated():
    # n=56, hit alto: LCB ainda abaixo do breakeven e n < 100.
    small = annotate_champion_economic_gate(hits=36, n=56, hit_rate=36 / 56, trials=20)
    assert small["economically_validated"] is False
    assert small["validation_status"] == VALIDATION_STATUS_UNVALIDATED
    assert small["multiple_testing_adjusted_pass"] is False

    # Mesmo com LCB hipoteticamente alto, n=99 < mínimo 100 nunca valida.
    almost = annotate_champion_economic_gate(hits=90, n=99, hit_rate=90 / 99, trials=1)
    assert almost["oos_wilson_lcb_95"] is not None
    assert almost["oos_wilson_lcb_95"] > breakeven_hit_rate()
    assert almost["economically_validated"] is False
    assert almost["validation_status"] == VALIDATION_STATUS_UNVALIDATED

    # n=40 (mínimo de promoção atual) também permanece CANDIDATE_UNVALIDATED.
    promo_floor = annotate_champion_economic_gate(hits=30, n=40, hit_rate=0.75, trials=8)
    assert promo_floor["economically_validated"] is False
    assert promo_floor["validation_status"] == VALIDATION_STATUS_UNVALIDATED
    assert MIN_ECONOMIC_OOS_N == 100
    assert MIN_OOS_DIRECTIONAL_N == 40


def test_below_breakeven_lcb_is_label_only_and_does_not_change_promotion():
    labeled = annotate_champion_economic_gate(hits=105, n=180, hit_rate=105 / 180, trials=50)
    assert labeled["oos_wilson_lcb_95"] < labeled["breakeven_hit_rate"]
    assert labeled["economic_gate_reason"] == REASON_BELOW_BREAKEVEN_LCB
    assert labeled["economically_validated"] is False
    assert labeled["validation_status"] == VALIDATION_STATUS_UNVALIDATED

    champ = {"oos_brier": 0.250, "oos_ece": 0.080, "oos_hit_rate": 0.520, "oos_directional_n": 60}
    ok, reason = check_promotion_gate(
        {"oos_brier": 0.245, "oos_ece": 0.082, "oos_hit_rate": 0.518, "oos_directional_n": 55},
        champ,
    )
    assert ok
    assert "PROMOTED" in reason
    assert REASON_BELOW_BREAKEVEN_LCB not in reason


def test_multiple_testing_adjustment_is_stricter_than_unadjusted():
    z1 = sidak_familywise_z(1)
    z_many = sidak_familywise_z(20522)
    assert abs(z1 - Z95) < 1e-9
    assert z_many > z1

    hits, n = 70, 100
    unadj = wilson_lcb_95(hits, n)
    adj = wilson_lcb_95(hits, n, z=z_many)
    assert unadj is not None and adj is not None
    assert adj < unadj

    gate_one = annotate_champion_economic_gate(hits=hits, n=n, hit_rate=hits / n, trials=1)
    gate_many = annotate_champion_economic_gate(hits=hits, n=n, hit_rate=hits / n, trials=20522)
    assert gate_many["oos_wilson_lcb_95_multiple_testing"] < gate_one["oos_wilson_lcb_95"]
    assert gate_many["multiple_testing_z"] > gate_one["multiple_testing_z"]
    assert gate_many["multiple_testing_method"] == MULTIPLE_TESTING_METHOD
    # Ajuste mais rigoroso: se o não ajustado já falha o breakeven, o ajustado também falha.
    if gate_one["oos_wilson_lcb_95"] < gate_one["breakeven_hit_rate"]:
        assert gate_many["multiple_testing_adjusted_pass"] is False

    # Šidák recupera o z bilateral 95% quando há um único trial.
    assert abs(gate_one["oos_wilson_lcb_95_multiple_testing"] - gate_one["oos_wilson_lcb_95"]) < 1e-12


def test_status_and_endpoint_expose_economic_gate_fields(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass")
    monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    reset_lockouts()

    app = build_app()
    with TestClient(app) as client:
        engine: ShadowLearningEngine = app.state.shadow_learning
        engine.store_public_candles(
            _make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 220, seed=0.4, pattern="mean_rev"),
            now_ms=NOW,
        )
        engine.store_public_candles(
            _make_candles("ETHUSDT", DOMAIN_CRYPTO_SPOT, 220, seed=1.2, pattern="mean_rev"),
            now_ms=NOW,
        )
        opt = client.post(
            "/api/shadow/optimize",
            headers=_auth(),
            json={"domain": DOMAIN_CRYPTO_SPOT, "max_candidates": 10, "force": True},
        )
        assert opt.status_code == 200
        assert opt.json()["DECISION"] == "AGUARDAR"
        assert opt.json()["REAL_ORDERS"] == 0

        st_resp = client.get("/api/shadow/status", headers=_auth())
        assert st_resp.status_code == 200
        body = st_resp.json()
        assert body["DECISION"] == "AGUARDAR"
        assert body["REAL_ORDERS"] == 0
        opt_st = body["optimizer"]
        gate = opt_st["economic_gate"]
        for key in ("champions_total", "economically_validated", "multiple_testing_pass", "breakeven"):
            assert key in gate
        assert abs(gate["breakeven"] - breakeven_hit_rate()) < 1e-15
        assert gate["champions_total"] >= 1
        assert gate["economically_validated"] <= gate["champions_total"]
        assert gate["multiple_testing_pass"] <= gate["economically_validated"]

        champs = []
        champs.extend(opt_st["champions_by_domain"].values())
        champs.extend(opt_st["champions_by_asset"].values())
        champs.extend(opt_st["champions_by_timeframe"].values())
        assert champs
        required = (
            "oos_wilson_lcb_95",
            "breakeven_hit_rate",
            "economically_validated",
            "multiple_testing_trials",
            "oos_wilson_lcb_95_multiple_testing",
            "multiple_testing_adjusted_pass",
            "validation_status",
        )
        for champ in champs:
            for field in required:
                assert field in champ, field
            n = int(champ["oos_directional_n"] or 0)
            if n < MIN_ECONOMIC_OOS_N:
                assert champ["economically_validated"] is False
                assert champ["validation_status"] == VALIDATION_STATUS_UNVALIDATED
            if champ["economically_validated"] is True:
                assert champ["validation_status"] != VALIDATION_STATUS_UNVALIDATED
                assert champ["oos_wilson_lcb_95"] >= champ["breakeven_hit_rate"]
                assert n >= MIN_ECONOMIC_OOS_N
            else:
                assert champ["validation_status"] == VALIDATION_STATUS_UNVALIDATED
            if champ["oos_wilson_lcb_95"] is not None and champ["oos_wilson_lcb_95_multiple_testing"] is not None:
                assert champ["oos_wilson_lcb_95_multiple_testing"] <= champ["oos_wilson_lcb_95"] + 1e-12
            assert champ["multiple_testing_trials"] >= 1

        assert opt_st["recent_runs"]
        run = opt_st["recent_runs"][0]
        assert "status" in run and "reason" in run
        assert "economic_gate_reason" in run
        assert "validation_status" in run


def test_zero_lookahead_future_perturbation_train_split_max_diff_zero():
    """Perturbar candles OOS/futuros não altera o split de treino nem as temperaturas ajustadas."""
    from app.shadow_optimizer import _precompute_series_features, _split_bounds, evaluate_candidate_walkforward

    candles_a = _make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 220, seed=1.7)
    candles_b = [dict(c) for c in candles_a]
    train_end, oos_start = _split_bounds(len(candles_a))
    for i in range(oos_start, len(candles_b)):
        candles_b[i]["close"] = candles_b[i]["close"] * (1.8 if i % 2 == 0 else 0.55)
        candles_b[i]["high"] = max(candles_b[i]["open"], candles_b[i]["close"]) + 1.5
        candles_b[i]["low"] = max(0.1, min(candles_b[i]["open"], candles_b[i]["close"]) - 1.5)

    cfg = {
        "signal_mode": "hybrid_regime",
        "prob_shrinkage": 0.65,
        "min_confidence": 0.53,
        "regime_filter": "none",
        "max_consecutive_losses": 3,
        "cooldown_bars": 2,
    }
    res_a = evaluate_candidate_walkforward({"BTCUSDT:1m": _precompute_series_features(candles_a)}, cfg)
    res_b = evaluate_candidate_walkforward({"BTCUSDT:1m": _precompute_series_features(candles_b)}, cfg)
    max_diff = abs(float(res_a["train_n"]) - float(res_b["train_n"]))
    assert train_end < oos_start
    assert res_a["fitted_temperatures"] == res_b["fitted_temperatures"]
    assert max_diff == 0.0
