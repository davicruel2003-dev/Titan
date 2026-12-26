"""Testes de integração, causalidade e regressão — Ciclos 61–70 (TITAN VISION AI)."""

from __future__ import annotations

import math
import numpy as np
import pytest

from app.candles import Candle, check_integrity
from app.consensus_optimizer import evaluate_coverage_tradeoff, evaluate_principled_consensus
from app.engine_pipeline import (
    ENGINE_DEPENDENCY_GRAPH,
    audit_14_engine_graph,
    compute_experimental_hmm_params,
    evaluate_integrated_engines,
)
from app.loss_analyzer import (
    CYCLE67_LOSS_CATEGORIES,
    build_ex_ante_loss_risk_context,
    classify_loss_verifiable,
)
from app.market_pattern_engine import MARKET_PATTERN_NAMES, market_pattern_matrix
from app.mtf_confluence import mtf_confluence_matrix
from app.probabilistic_forecast import CausalProbabilisticForecaster, compute_net_ev
from app.service import Hub
from app.store import Store


def _make_ohlc(n: int = 120, bar_ms: int = 60_000, seed: int = 7) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.int64) * bar_ms + 1_700_000_100_000
    rets = rng.normal(0.0, 0.0012, size=n)
    c = 100.0 * np.exp(np.cumsum(rets))
    o = np.empty(n, dtype=float)
    o[0] = 100.0
    o[1:] = c[:-1]
    spread = np.abs(rng.normal(0.05, 0.02, size=n))
    h = np.maximum(o, c) + spread
    l = np.minimum(o, c) - spread
    return t, o, h, l, c


def test_cycle61_14_engine_graph_audit_complete():
    graph = audit_14_engine_graph()
    assert graph["total_engines"] == 14
    assert set(graph["dependencies"].keys()) == set(ENGINE_DEPENDENCY_GRAPH.keys())
    assert set(graph["runtime_map"].keys()) == set(ENGINE_DEPENDENCY_GRAPH.keys())
    for eng, info in graph["runtime_map"].items():
        assert info["causal"] is True
        assert "runtime_status" in info


def test_cycle62_experimental_engines_wired_causal_and_fail_closed():
    t, o, h, l, c = _make_ohlc(120)
    hmm_p = compute_experimental_hmm_params(c)
    assert hmm_p is not None

    # Causal ex-ante loss context OK (no block)
    loss_ctx_ok = build_ex_ante_loss_risk_context([], symbol="EURUSD.OTC", timeframe="1m", now_ms=int(t[-1] + 60_000))
    assert loss_ctx_ok["causal_ex_ante"] is True
    assert loss_ctx_ok["block"] is False

    res = evaluate_integrated_engines(
        timeframe="M1",
        open_time_ms=t,
        open_=o,
        high=h,
        low=l,
        close=c,
        ai_prob_up=0.62,
        meta_label_score=0.60,
        bar_ms=60_000,
        candle_complete=True,
        feed_delay_ms=0,
        horizon=1,
        expected_value=0.116,
        experimental_engines_enabled=True,
        loss_risk_context=loss_ctx_ok,
    )
    stages = res["trace"]["stages"]
    assert "7_market_regime_hmm" in stages
    assert stages["7_market_regime_hmm"]["experimental"] is True
    assert stages["7_market_regime_hmm"]["auto_approved"] is False
    assert "13_loss_analyzer" in stages
    assert stages["13_loss_analyzer"]["causal_ex_ante"] is True

    # Fail-closed when non-causal loss context is passed
    bad_ctx = {"causal_ex_ante": False, "block": False}
    res_bad = evaluate_integrated_engines(
        timeframe="M1",
        open_time_ms=t,
        open_=o,
        high=h,
        low=l,
        close=c,
        ai_prob_up=0.62,
        experimental_engines_enabled=True,
        loss_risk_context=bad_ctx,
    )
    assert res_bad["decision"] == "AGUARDAR"
    assert res_bad["allow"] is False
    assert res_bad["reason"] == "LOSS_RISK_CONTEXT_INVALID"

    # Fail-closed when ex-ante loss cluster triggers block
    block_ctx = {"causal_ex_ante": True, "block": True, "reason": "EX_ANTE_LOSS_CLUSTER_VETO", "prior_settled_count": 12}
    res_blk = evaluate_integrated_engines(
        timeframe="M1",
        open_time_ms=t,
        open_=o,
        high=h,
        low=l,
        close=c,
        ai_prob_up=0.62,
        experimental_engines_enabled=True,
        loss_risk_context=block_ctx,
    )
    assert res_blk["decision"] == "AGUARDAR"
    assert res_blk["allow"] is False
    assert res_blk["reason"] == "EX_ANTE_LOSS_CLUSTER_VETO"


def test_cycle62_service_runtime_wires_hmm_meta_and_loss_context(tmp_path):
    store = Store(tmp_path / "c62_svc.db")
    hub = Hub(store)
    t, o, h, l, c = _make_ohlc(60, bar_ms=300_000)
    frames = [
        check_integrity(
            Candle(
                symbol="EURUSD.OTC",
                interval="5m",
                open_time_ms=int(t[i]),
                open=float(o[i]),
                high=float(h[i]),
                low=float(l[i]),
                close=float(c[i]),
                volume=10.0,
                source="LIVE_WS",
                received_at_ms=int(t[i] + 300_000),
            )
        )
        for i in range(len(t))
    ]
    hub._frames = lambda sym, iv: frames if iv == "5m" else []
    dec = {
        "symbol": "EURUSD.OTC",
        "signal": "COMPRA",
        "p_up": 0.65,
        "p_down": 0.35,
        "horizon": 1,
        "due_at_ms": int(t[-1] + 600_000),
    }
    out = hub._enrich_decision_with_integrated_engines(
        symbol="EURUSD.OTC",
        interval="5m",
        frames=frames,
        decision=dec,
        spec={"timeframe": "5m"},
        decided_at_ms=int(t[-1] + 300_000),
    )
    stages_exec = set(out["engine_pipeline_audit"]["stages_executed"])
    assert "7_market_regime_hmm" in stages_exec
    assert "13_loss_analyzer" in stages_exec


def test_cycle64_market_pattern_engine_9_patterns_strictly_causal():
    t, o, h, l, c = _make_ohlc(250, bar_ms=60_000, seed=64)
    mat_orig = market_pattern_matrix(t, o, h, l, c, bar_ms=60_000)
    assert mat_orig.shape == (250, 9)
    assert len(MARKET_PATTERN_NAMES) == 9

    # Perturb last 60 bars by +25%: all bars before index 190 MUST have max_diff == 0.0
    o2, h2, l2, c2 = o.copy(), h.copy(), l.copy(), c.copy()
    o2[-60:] *= 1.25
    h2[-60:] *= 1.25
    l2[-60:] *= 1.25
    c2[-60:] *= 1.25
    mat_pert = market_pattern_matrix(t, o2, h2, l2, c2, bar_ms=60_000)

    ok = np.isfinite(mat_orig[:-60]) & np.isfinite(mat_pert[:-60])
    assert np.any(ok)
    assert float(np.max(np.abs(mat_orig[:-60][ok] - mat_pert[:-60][ok]))) == 0.0


def test_cycle65_mtf_confluence_strictly_closed_htf_zero_lookahead():
    t, o, h, l, c = _make_ohlc(400, bar_ms=60_000, seed=65)
    m_orig = mtf_confluence_matrix(t, o, h, l, c)
    # Perturb last 50 M1 bars (including any currently forming M5/M15 bar)
    o2, h2, l2, c2 = o.copy(), h.copy(), l.copy(), c.copy()
    o2[-50:] *= 1.25
    h2[-50:] *= 1.25
    l2[-50:] *= 1.25
    c2[-50:] *= 1.25
    m_pert = mtf_confluence_matrix(t, o2, h2, l2, c2)
    ok = np.isfinite(m_orig[:-50]) & np.isfinite(m_pert[:-50])
    assert np.any(ok)
    assert float(np.max(np.abs(m_orig[:-50][ok] - m_pert[:-50][ok]))) == 0.0


def test_cycle66_probabilistic_forecaster_simplex_and_ev_economics():
    rng = np.random.default_rng(66)
    X = rng.normal(size=(300, 5))
    ret_next = rng.normal(0.0, 0.001, size=300)
    ret_next[::40] = 0.0  # include exact ties
    fc = CausalProbabilisticForecaster(l2_c=0.1, min_move_bps=1.0).fit(X[:200], ret_next[:200])
    pm = fc.predict_proba_matrix(X[200:])
    s = pm["p_up"] + pm["p_down"] + pm["p_tie"]
    assert float(np.max(np.abs(s - 1.0))) < 1e-12
    assert np.all((pm["uncertainty"] >= 0.0) & (pm["uncertainty"] <= 1.0))
    assert np.all((pm["p_insufficient_move"] >= 0.0) & (pm["p_insufficient_move"] <= 1.0))

    # Economic proof: p_up=0.54 > 0.50 still has NEGATIVE net EV at 80% payout (breakeven=55.56%)
    ev_54 = compute_net_ev(0.54, 0.46, 0.0, "COMPRA", payout=0.80, cost_rate=0.0)
    assert math.isclose(ev_54, -0.028, abs_tol=1e-9)
    assert ev_54 < 0.0


def test_cycle67_loss_categories_facts_vs_hypotheses_and_causal_filter():
    assert len(CYCLE67_LOSS_CATEGORIES) == 10
    cls_sync = classify_loss_verifiable({"due_at_ms": 1700000123456, "bar_ms": 300_000})
    assert cls_sync["category"] == "erro_de_sincronizacao"
    assert len(cls_sync["fatos_observados"]) >= 1
    assert cls_sync["ex_ante_detectable"] is True

    cls_fbo = classify_loss_verifiable({"false_breakout_up": 1.0})
    assert cls_fbo["category"] == "falso_rompimento"
    assert len(cls_fbo["fatos_observados"]) >= 1
    assert len(cls_fbo["hipoteses"]) >= 1

    # Strictly ignores future observations (settled_at_ms > now_ms)
    obs = [
        {"symbol": "EURUSD.OTC", "timeframe": "5m", "settled_at_ms": 1000, "result": "LOSS"},
        {"symbol": "EURUSD.OTC", "timeframe": "5m", "settled_at_ms": 9999, "result": "LOSS"},
    ]
    ctx = build_ex_ante_loss_risk_context(obs, symbol="EURUSD.OTC", timeframe="5m", now_ms=5000)
    assert ctx["prior_settled_count"] == 1
    assert ctx["recent_loss_count"] == 1


def test_cycle68_principled_consensus_and_coverage_collapse_detection():
    # High probability (0.54) but negative EV -> AGUARDAR
    c1 = evaluate_principled_consensus(p_up=0.54, p_down=0.46, p_tie=0.0, payout=0.80)
    assert c1["decision"] == "AGUARDAR"
    assert "NON_POSITIVE_NET_EV" in c1["vetoes"]

    # Positive EV + clean data + aligned MTF -> COMPRA
    c2 = evaluate_principled_consensus(
        p_up=0.62,
        p_down=0.38,
        p_tie=0.0,
        candles_valid=True,
        sync_guard_ok=True,
        mtf_confluence_score=0.30,
        regime_label="TREND_LOW_VOL",
        vol_instability_prob=0.20,
        p_insufficient_move=0.10,
        payout=0.80,
    )
    assert c2["decision"] == "COMPRA"
    assert c2["allow"] is True

    # Coverage collapse flag triggers when selected sample is tiny
    p = np.full(1000, 0.51)
    p[:5] = 0.65
    y = np.zeros(1000, dtype=int)
    y[:5] = 1
    rows = evaluate_coverage_tradeoff(p, y, thresholds=(0.60,))
    assert rows[0]["n_signals"] == 5
    assert rows[0]["win_rate"] == 1.0
    assert rows[0]["coverage_collapse_flag"] is True
    assert rows[0]["warning"] == "COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK"
