"""Testes obrigatórios da Frente AE — Precisão Seletiva e Melhoria Comprovável.

Cobre integralmente a Seção 8:
- Testes unitários (filtros A–D, abstenção nunca = WIN, anti-dupla contagem, classificação, custos UNKNOWN)
- Testes de regressão (11 motores reutilizados sem duplicação, R1–R5 descritivos, 12 travas + AGUARDAR)
- Testes de qualidade dos candles (incompleto, atrasado, gap, duplicado, fora de ordem, stale, OHLC, timestamp)
- Testes de causalidade temporal (MAX_ABS_DIFF == 0.0, purge e embargo sem sobreposição)
- Testes de calibração e abstenção (ECE severo, baixa margem, BOCPD, instabilidade de previsão)
- Testes de concorrência (threads e asyncio determinísticos)
- Testes de integração ASGI (/healthz, /, /api/evidence-center, /api/safety, /api/domain-contract, /api/visual-layer, /ws)
- Testes de integridade de dados e reprodução determinística do experimento
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import os
import sys
from pathlib import Path

import numpy as np
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.front_ae_selective_accuracy import (  # noqa: E402
    DECISION,
    FRONT_AE_LOCK_STATE,
    UNOBSERVED_COSTS_TAXONOMY,
    DataQualityFilterConfig,
    UncertaintyFilterConfig,
    _summarize_config_metrics,
    build_purged_walk_forward_folds,
    classify_economic_viability,
    classify_selective_improvement,
    evaluate_data_quality_filter,
    evaluate_series_five_configurations,
    evaluate_structural_concordance_filter,
    evaluate_uncertainty_abstention_filter,
    get_front_ae_lock_state,
    inventory_reused_engines,
    verify_filter_temporal_causality,
)


def _make_clean_ohlcv(n: int = 360, *, bar_ms: int = 300_000, seed: int = 42) -> dict[str, np.ndarray]:
    """Série determinística apenas para testes unitários/de contrato (NUNCA evidência de mercado real)."""
    rng = np.random.default_rng(seed)
    t0 = 1_704_067_200_000
    open_ts = t0 + np.arange(n, dtype=np.int64) * bar_ms
    close_ts = open_ts + bar_ms - 1
    rets = rng.normal(0.0, 0.0018, size=n)
    close = 40_000.0 * np.exp(np.cumsum(rets))
    open_ = np.empty(n, dtype=np.float64)
    open_[0] = close[0]
    open_[1:] = close[:-1]
    spread = np.abs(rng.normal(0.0, 0.0008, size=n)) * close
    high = np.maximum(open_, close) + spread
    low = np.maximum(1.0, np.minimum(open_, close) - spread)
    volume = rng.uniform(10.0, 100.0, size=n)
    return {
        "open_ts": open_ts,
        "close_ts": close_ts,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "spread_bps": np.full(n, 0.05, dtype=np.float64),
        "funding_rate_bps": np.full(n, 1.0, dtype=np.float64),
    }


# ---------------------------------------------------------------------------
# 1. Governança, Regressão e Inventário dos 11 Motores
# ---------------------------------------------------------------------------

def test_twelve_permanent_locks_and_decision_aguardar():
    locks = get_front_ae_lock_state()
    assert locks["REAL_ORDERS"] == 0
    assert locks["LIVE_EXECUTION"] == "DISABLED"
    assert locks["LIVE_COLLECTION_ENABLED"] is False
    assert locks["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert locks["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert locks["PAID_MANDATORY_DEPENDENCY"] is False
    assert locks["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert locks["SYNTHETIC_DATA"] == "PROHIBITED"
    assert locks["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert locks["predictive_influence_authorized"] is False
    assert locks["can_override_operational_contract"] is False
    assert locks["can_change_decision_from_aguardar"] is False
    assert locks["DECISION"] == "AGUARDAR"
    assert DECISION == "AGUARDAR"
    # Mutating returned dict does not mutate module constant
    locks["REAL_ORDERS"] = 999
    assert FRONT_AE_LOCK_STATE["REAL_ORDERS"] == 0


def test_reused_engines_inventory_complete_and_non_duplicative():
    inv = inventory_reused_engines()
    assert len(inv) == 11
    names = {item["engine"] for item in inv}
    expected = {
        "Causal Core Features",
        "Stratified Calibration",
        "Explainable Abstention",
        "Consensus Optimizer",
        "Candle Quality Gate",
        "Settlement Verification",
        "BOCPD Risk Control",
        "Overlays Visuais R1–R5",
        "Scanner Visual",
        "Central de Evidências",
        "Contratos de Domínio e Governança",
    }
    assert names == expected
    assert all(item["duplicated"] is False for item in inv)
    assert all(len(item["reused_symbols"]) >= 1 for item in inv)


# ---------------------------------------------------------------------------
# 2. Testes de Qualidade dos Candles (Filtro A)
# ---------------------------------------------------------------------------

def test_data_quality_filter_abstain_on_all_defects():
    d = _make_clean_ohlcv(20, bar_ms=60_000)
    book_missing = np.zeros(20, dtype=bool)
    book_stale = np.zeros(20, dtype=bool)
    obs_age = np.zeros(20, dtype=np.float64)
    obs_lag = np.zeros(20, dtype=np.float64)
    invalid_ev = np.zeros(20, dtype=np.int64)

    # Inject every required defect type on distinct bars
    d["close"][2] = np.nan                              # incomplete non-finite
    d["high"][4] = d["low"][4] - 5.0                    # OHLC inconsistent
    d["close_ts"][6] = d["open_ts"][6]                  # incomplete candle (close <= open)
    d["close_ts"][8] = d["open_ts"][8] + 120_000        # timestamp divergence
    d["open_ts"][10] = d["open_ts"][9]                  # duplicate timestamp
    d["open_ts"][12] = d["open_ts"][11] - 60_000        # out-of-order
    d["open_ts"][14] = d["open_ts"][13] + 180_000       # temporal gap
    d["close_ts"][14] = d["open_ts"][14] + 59_999
    book_missing[15] = True                             # missing L1
    book_stale[16] = True                               # stale data
    obs_age[17] = 60_000.0                              # stale age
    obs_lag[18] = 30_000.0                              # delayed candle
    invalid_ev[19] = 3                                  # invalid events

    res = evaluate_data_quality_filter(
        open_ts=d["open_ts"],
        close_ts=d["close_ts"],
        open_=d["open"],
        high=d["high"],
        low=d["low"],
        close=d["close"],
        volume=d["volume"],
        config=DataQualityFilterConfig(expected_bar_ms=60_000),
        book_missing=book_missing,
        book_stale=book_stale,
        observation_age_ms=obs_age,
        effective_obs_lag_ms=obs_lag,
        bar_invalid_event_count=invalid_ev,
    )

    assert "ABSTAIN_DATA_QUALITY_INCOMPLETE_NONFINITE" in res["reasons"][2]
    assert "ABSTAIN_DATA_QUALITY_OHLC_INCONSISTENT" in res["reasons"][4]
    assert "ABSTAIN_DATA_QUALITY_INCOMPLETE_CANDLE" in res["reasons"][6]
    assert "ABSTAIN_DATA_QUALITY_TIMESTAMP_DIVERGENCE" in res["reasons"][8]
    assert "ABSTAIN_DATA_QUALITY_DUPLICATE_TIMESTAMP" in res["reasons"][10]
    assert "ABSTAIN_DATA_QUALITY_OUT_OF_ORDER" in res["reasons"][12]
    assert "ABSTAIN_DATA_QUALITY_TEMPORAL_GAP" in res["reasons"][14]
    assert "ABSTAIN_DATA_QUALITY_L1_MISSING" in res["reasons"][15]
    assert "ABSTAIN_DATA_QUALITY_STALE_DATA" in res["reasons"][16]
    assert "ABSTAIN_DATA_QUALITY_STALE_AGE" in res["reasons"][17]
    assert "ABSTAIN_DATA_QUALITY_DELAYED_CANDLE" in res["reasons"][18]
    assert "ABSTAIN_DATA_QUALITY_INVALID_EVENTS" in res["reasons"][19]
    for bad_idx in (2, 4, 6, 8, 10, 12, 14, 15, 16, 17, 18, 19):
        assert bool(res["valid_mask"][bad_idx]) is False
    # Clean bar remains valid
    assert bool(res["valid_mask"][1]) is True


# ---------------------------------------------------------------------------
# 3. Filtro B — Anti-Dupla Contagem e Overlays R1–R5 Descritivos
# ---------------------------------------------------------------------------

def test_structural_concordance_avoids_correlated_double_counting_and_keeps_r1_r5_descriptive():
    d = _make_clean_ohlcv(120, bar_ms=300_000)
    cand = np.ones(120, dtype=np.int8)
    res = evaluate_structural_concordance_filter(
        close=d["close"],
        high=d["high"],
        low=d["low"],
        candidate_direction=cand,
        htf_factor=4,
        min_orthogonal_votes=2,
    )
    assert res["overlays_r1_r5_descriptive_only"] is True
    assert res["predictive_influence_authorized"] is False
    # Exactly 3 orthogonal groups — never counting EMA9/EMA21/SMA50/slopes as 5 separate votes
    assert len(res["orthogonal_groups"]) == 3
    assert res["group_votes"].shape == (120, 3)
    assert set(np.unique(res["group_votes"]).tolist()).issubset({-1, 0, 1})
    # Warmup bars must abstain
    assert not np.any(res["allow_mask"][:55])


# ---------------------------------------------------------------------------
# 4. Filtro C — Calibração, Incerteza, BOCPD e Abstenção nunca = WIN
# ---------------------------------------------------------------------------

def test_uncertainty_filter_abstains_on_low_margin_ece_bocpd_and_flips():
    n = 60
    probs = np.full(n, 0.58, dtype=np.float64)
    probs[20] = 0.51  # low margin
    probs[30:37] = np.array([0.58, 0.42, 0.58, 0.42, 0.58, 0.42, 0.58])  # high flip instability
    rets = np.zeros(n, dtype=np.float64)
    cp = np.full(n, 0.05, dtype=np.float64)
    cp[45] = 0.60  # BOCPD changepoint spike
    rl = np.full(n, 25, dtype=np.int32)
    rl[46] = 2     # short unstable run

    res = evaluate_uncertainty_abstention_filter(
        calibrated_probs=probs,
        returns=rets,
        dev_ece=0.02,
        config=UncertaintyFilterConfig(),
        cp_probs=cp,
        run_lengths=rl,
    )
    assert bool(res["allow_mask"][20]) is False
    assert "ABSTAIN_UNCERTAINTY_LOW_MARGIN" in res["reasons"][20]
    assert bool(res["allow_mask"][36]) is False
    assert "ABSTAIN_FORECAST_INSTABILITY" in res["reasons"][36]
    assert bool(res["allow_mask"][45]) is False
    assert "ABSTAIN_REGIME_BOCPD_INSTABILITY" in res["reasons"][45]
    assert bool(res["allow_mask"][46]) is False
    assert "ABSTAIN_REGIME_BOCPD_INSTABILITY" in res["reasons"][46]

    # Severe DEV ECE alert abstains everything
    res_ece = evaluate_uncertainty_abstention_filter(
        calibrated_probs=np.full(n, 0.65),
        returns=rets,
        dev_ece=0.25,
        cp_probs=np.full(n, 0.01),
        run_lengths=np.full(n, 30, dtype=np.int32),
    )
    assert not np.any(res_ece["allow_mask"])
    assert res_ece["reason_counts"]["ABSTAIN_CALIBRATION_SEVERE_ECE_ALERT"] == n


def test_abstention_and_tie_are_never_counted_as_win():
    emitted = np.array([True, True, False, False, True, True] * 5, dtype=bool)
    wins = np.array([True, False, True, True, False, False] * 5, dtype=bool)
    losses = np.array([False, True, False, False, False, True] * 5, dtype=bool)
    ties = np.array([False, False, False, False, True, False] * 5, dtype=bool)
    unres = np.zeros(30, dtype=bool)
    gross = np.where(wins, 10.0, np.where(losses, -10.0, 0.0))
    net = gross - 8.0

    s = _summarize_config_metrics(
        emitted_mask=emitted,
        wins_mask=wins,
        losses_mask=losses,
        ties_mask=ties,
        unresolved_mask=unres,
        gross_ev_bps=gross,
        net_ev_bps=net,
    )
    assert s["total_opportunities"] == 30
    assert s["signals_emitted"] == 20
    assert s["abstentions"] == 10
    assert s["wins"] == 5
    assert s["losses"] == 10
    assert s["ties"] == 5
    assert abs(s["hit_rate"] - (5 / 15)) < 1e-6  # ties & abstentions NOT counted as WIN
    assert abs(s["win_rate_incl_ties"] - (5 / 20)) < 1e-6


# ---------------------------------------------------------------------------
# 5. Causalidade Temporal e Purge/Embargo
# ---------------------------------------------------------------------------

def test_temporal_causality_max_abs_diff_zero():
    d = _make_clean_ohlcv(260, bar_ms=300_000, seed=123)
    audit = verify_filter_temporal_causality(
        d["open_ts"], d["close_ts"], d["open"], d["high"], d["low"], d["close"], d["volume"],
        bar_ms=300_000,
        cutoff_idx=150,
    )
    assert audit["max_abs_diff"] == 0.0
    assert audit["zero_leakage_verified"] is True


def test_purged_walk_forward_folds_zero_overlap():
    folds = build_purged_walk_forward_folds(1500, n_folds=5, purge_bars=2, embargo_bars=12, min_dev_bars=300)
    assert len(folds) == 5
    prev_oos_end = -1
    for f in folds:
        assert f["dev_end"] + 2 + 12 <= f["oos_start"]
        assert f["purge_start"] == f["dev_end"]
        assert f["purge_end"] == f["dev_end"] + 2
        assert f["embargo_start"] == f["purge_end"]
        assert f["embargo_end"] == f["oos_start"]
        if prev_oos_end != -1:
            assert f["oos_start"] >= prev_oos_end
        prev_oos_end = f["oos_end"]


# ---------------------------------------------------------------------------
# 6. Classificação Formal (Seção 6) e Custos UNKNOWN
# ---------------------------------------------------------------------------

def test_classification_rules_all_four_outcomes():
    # COMPROVADA
    c_ok = classify_selective_improvement(
        signals_emitted=500,
        coverage=0.40,
        delta_hit_rate=0.03,
        delta_ci_lcb=0.01,
        delta_ci_ucb=0.05,
        bh_fdr_rejected=True,
        fold_deltas=[0.02, 0.03, 0.01, -0.01, 0.04],
        asset_deltas={"BTCUSDT": 0.02, "ETHUSDT": 0.03, "SOLUSDT": -0.01},
        regime_deltas={"TREND": 0.03, "RANGE": 0.02, "HIGH_VOL": -0.01},
        zero_leakage_verified=True,
    )
    assert c_ok["classification"] == "COMPROVADA"

    # NÃO COMPROVADA (fails BH/FDR & LCB)
    c_nc = classify_selective_improvement(
        signals_emitted=500,
        coverage=0.40,
        delta_hit_rate=0.005,
        delta_ci_lcb=-0.01,
        delta_ci_ucb=0.02,
        bh_fdr_rejected=False,
        fold_deltas=[0.01, -0.01, 0.01, 0.00, 0.01],
        asset_deltas={"BTCUSDT": 0.01, "ETHUSDT": -0.01, "SOLUSDT": 0.01},
        regime_deltas={"TREND": 0.01, "RANGE": 0.01},
        zero_leakage_verified=True,
    )
    assert c_nc["classification"] == "NÃO COMPROVADA"

    # INCONCLUSIVA (insufficient sample)
    c_inc = classify_selective_improvement(
        signals_emitted=25,
        coverage=0.02,
        delta_hit_rate=0.05,
        delta_ci_lcb=0.01,
        delta_ci_ucb=0.09,
        bh_fdr_rejected=True,
        fold_deltas=[0.05, 0.04],
        asset_deltas={"BTCUSDT": 0.05, "ETHUSDT": 0.04},
        regime_deltas={"TREND": 0.05, "RANGE": 0.04},
        zero_leakage_verified=True,
    )
    assert c_inc["classification"] == "INCONCLUSIVA"

    # REPROVADA (statistically worse than baseline)
    c_rep = classify_selective_improvement(
        signals_emitted=500,
        coverage=0.40,
        delta_hit_rate=-0.02,
        delta_ci_lcb=-0.03,
        delta_ci_ucb=-0.01,
        bh_fdr_rejected=False,
        fold_deltas=[-0.02, -0.02, -0.01],
        asset_deltas={"BTCUSDT": -0.02, "ETHUSDT": -0.02},
        regime_deltas={"TREND": -0.02, "RANGE": -0.02},
        zero_leakage_verified=True,
    )
    assert c_rep["classification"] == "REPROVADA"


def test_economic_viability_never_treats_unknown_costs_as_zero():
    e_neg = classify_economic_viability(ev_lcb_95_observed_bps=-8.2, net_ev_observed_bps=-7.9, signals_emitted=1000)
    assert e_neg["economic_verdict"] == "REPROVADA_ECONOMICAMENTE"
    assert e_neg["economically_approved"] is False
    assert e_neg["unknown_costs_treated_as_zero"] is False
    assert e_neg["unobserved_costs"] == UNOBSERVED_COSTS_TAXONOMY
    assert e_neg["operational_decision"] == "AGUARDAR"

    # Even if observed EV_LCB_95 > 0, unobserved costs stay UNKNOWN and operational decision stays AGUARDAR
    e_pos = classify_economic_viability(ev_lcb_95_observed_bps=2.5, net_ev_observed_bps=4.0, signals_emitted=1000)
    assert e_pos["economically_approved"] is False
    assert e_pos["unknown_costs_treated_as_zero"] is False
    assert e_pos["operational_decision"] == "AGUARDAR"


# ---------------------------------------------------------------------------
# 7. Reprodução Determinística e Concorrência (Threads + Asyncio)
# ---------------------------------------------------------------------------

def test_five_configurations_deterministic_and_thread_safe():
    d = _make_clean_ohlcv(700, bar_ms=300_000, seed=77)

    def _run_once():
        out = evaluate_series_five_configurations(
            symbol="BTCUSDT",
            timeframe="M5",
            bar_ms=300_000,
            open_ts=d["open_ts"],
            close_ts=d["close_ts"],
            open_=d["open"],
            high=d["high"],
            low=d["low"],
            close=d["close"],
            volume=d["volume"],
            spread_bps=d["spread_bps"],
            funding_rate_bps=d["funding_rate_bps"],
            n_folds=3,
            seed=20261227,
        )
        out.pop("_oos_arrays", None)
        return out

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        results = list(ex.map(lambda _: _run_once(), range(3)))

    assert results[0] == results[1] == results[2]
    assert set(results[0]["configs"].keys()) == {
        "C0_BASELINE",
        "C1_QUALITY",
        "C2_UNCERTAINTY",
        "C3_STRUCTURAL",
        "C4_COMBINED",
    }

    async def _run_async():
        return await asyncio.gather(
            asyncio.to_thread(_run_once),
            asyncio.to_thread(_run_once),
        )

    a0, a1 = asyncio.run(_run_async())
    assert a0 == a1 == results[0]


# ---------------------------------------------------------------------------
# 8. Integração ASGI (endpoints, PasswordGate, WebSocket /ws)
# ---------------------------------------------------------------------------

def test_asgi_endpoints_and_websocket_intact(tmp_path, monkeypatch):
    import base64
    from fastapi.testclient import TestClient
    from app.main import build_app
    from app.service import Hub
    from app.store import Store

    password = "front-ae-test-pass"
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("TITAN_KEEPALIVE_ENABLED", "False")
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)

    token = base64.b64encode(f"titan:{password}".encode()).decode()
    headers = {"Authorization": f"Basic {token}"}
    monkeypatch.setenv("APP_PASSWORD", password)
    app = build_app(Store(tmp_path / "front_ae.db"))

    with TestClient(app) as client:
        r_health = client.get("/healthz")
        assert r_health.status_code == 200

        assert client.get("/").status_code == 401
        assert client.get("/api/evidence-center").status_code == 401

        assert client.get("/", headers=headers).status_code == 200

        r_ev = client.get("/api/evidence-center", headers=headers)
        assert r_ev.status_code == 200
        assert "AGUARDAR" in str(r_ev.json())

        for ep in ("/api/safety", "/api/domain-contract", "/api/visual-layer"):
            r = client.get(ep, headers=headers)
            assert r.status_code == 200, f"Endpoint {ep} returned {r.status_code}"

        with client.websocket_connect("/ws", headers=headers) as ws:
            msg = ws.receive_json()
            assert msg.get("type") == "hello"
