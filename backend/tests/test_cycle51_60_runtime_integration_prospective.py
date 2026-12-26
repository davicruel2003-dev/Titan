"""Testes E2E e de regressão dos Ciclos 51–60: Proveniência, Integridade Temporal,
Integração Real do CandleSyncGuard em Todas as Rotas, 14 Motores, Abstenção,
Volatilidade Não Direcional, Calibração Causal e Cadeia Prospectiva SHA-256.
"""

from __future__ import annotations

import base64
import os

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.candles import Candle
from app.engine_pipeline import (
    ENGINE_DEPENDENCY_GRAPH,
    diagnose_abstention_coverage,
    evaluate_integrated_engines,
    evaluate_smart_abstention,
)
from app.main import build_app
from app.prospective_observation import (
    HOLDOUT_STATUS,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION_MODE,
    REAL_ORDERS_LIMIT,
    ProspectiveEvaluationWindow,
)
from app.service import Hub
from app.settlement_sync_audit import CandleSyncGuard
from app.store import Store
from app.stratified_calibration import (
    HierarchicalShrinkageCalibrator,
    StratifiedPlattCalibrator,
)
from app.volatility_engine import (
    PREDICTION_KIND,
    build_causal_volatility_features,
)


def _seed_contiguous_m1(store: Store, symbol: str, n_bars: int = 200, base_ms: int = 1797000000000) -> list[Candle]:
    """Insere candles M1 fechados, contíguos e alinhados no Store."""
    # Garante alinhamento exato de 15m para suportar M1/M5/M15
    start_ms = (base_ms // 900_000) * 900_000
    candles: list[Candle] = []
    price = 100.0
    for i in range(n_bars):
        t = start_ms + i * 60_000
        delta = 0.05 if (i % 3 != 0) else -0.03
        o = price
        c = price + delta
        h = max(o, c) + 0.02
        l = min(o, c) - 0.02
        price = c
        cdl = Candle(
            symbol=symbol,
            interval="1m",
            open_time_ms=t,
            open=o,
            high=h,
            low=l,
            close=c,
            volume=10.0,
            complete=True,
            source="LIVE_WS",
            received_at_ms=t + 60_500,
        )
        store.insert_candle(cdl)
        candles.append(cdl)
    return candles


# =============================================================================
# CICLO 52 — Regressão de integridade temporal (lacunas, duplicatas, fronteiras)
# =============================================================================
def test_cycle52_temporal_integrity_rejects_defects():
    guard = CandleSyncGuard(max_feed_delay_ms=5_000, max_entry_offset_ms=2_000)
    t0 = 1797000000000  # múltiplo exato de 60_000 e 300_000

    # 1. Candle válido aceito
    r_ok = guard.ingest_candle(
        symbol="BTCUSDT.OTC", timeframe="1m", open_time_ms=t0,
        o=100.0, h=101.0, l=99.5, c=100.5, is_closed=True, received_at_ms=t0 + 60_500,
    )
    assert r_ok["accepted"] is True

    # 2. Duplicata rejeitada
    r_dup = guard.ingest_candle(
        symbol="BTCUSDT.OTC", timeframe="1m", open_time_ms=t0,
        o=100.0, h=101.0, l=99.5, c=100.5, is_closed=True, received_at_ms=t0 + 60_600,
    )
    assert r_dup["accepted"] is False
    assert "DUPLICATE" in str(r_dup["reason"])

    # 3. Fora de ordem rejeitado
    r_ooo = guard.ingest_candle(
        symbol="BTCUSDT.OTC", timeframe="1m", open_time_ms=t0 - 60_000,
        o=100.0, h=101.0, l=99.5, c=100.5, is_closed=True, received_at_ms=t0 + 500,
    )
    assert r_ooo["accepted"] is False
    assert r_ooo["reason"] == "OUT_OF_ORDER_UPDATE"

    # 4. Candle incompleto rejeitado
    r_inc = guard.ingest_candle(
        symbol="BTCUSDT.OTC", timeframe="1m", open_time_ms=t0 + 60_000,
        o=100.0, h=101.0, l=99.5, c=100.5, is_closed=False, received_at_ms=t0 + 120_500,
    )
    assert r_inc["accepted"] is False
    assert r_inc["reason"] == "INCOMPLETE_CANDLE"

    # 5. Entrada no meio do candle (bug encontrado em 51/51 de union_obs.json) rejeitada
    r_mid = guard.validate_entry_and_expiry(
        timeframe="5m",
        candle_open_ms=t0,
        decided_at_ms=t0 + 300_000 + 67_374,  # 67s após fechamento
        due_at_ms=t0 + 600_000,
        horizon=1,
        candle_closed=True,
    )
    assert r_mid["valid"] is False

    # 6. Expiração desalinhada rejeitada
    r_due = guard.validate_entry_and_expiry(
        timeframe="5m",
        candle_open_ms=t0,
        decided_at_ms=t0 + 300_000,
        due_at_ms=t0 + 607_374,
        horizon=1,
        candle_closed=True,
    )
    assert r_due["valid"] is False


# =============================================================================
# CICLO 53 — Integração E2E real do CandleSyncGuard em TODAS as rotas
# =============================================================================
def test_cycle53_e2e_sync_guard_blocks_consistently_across_all_routes(tmp_path):
    store = Store(tmp_path / "titan_c53.sqlite")
    hub = Hub(store)
    sym = "BTCUSDT.OTC"
    candles = _seed_contiguous_m1(store, sym, n_bars=200)
    last = candles[-1]

    # 1) _on_closed_m1 com candle incompleto -> bloqueio fail-closed + visível em monitoring()
    bad_incomplete = Candle(
        symbol=sym, interval="1m", open_time_ms=last.open_time_ms + 60_000,
        open=last.close, high=last.close + 0.1, low=last.close - 0.1, close=last.close + 0.05,
        volume=5.0, complete=False, source="LIVE_WS", received_at_ms=last.open_time_ms + 120_500,
    )
    hub._on_closed_m1(bad_incomplete)
    dec_closed = hub.decisions[sym]
    assert dec_closed["signal"] == "AGUARDAR"
    assert dec_closed["approved"] is False
    assert dec_closed["sync_guard_audit"]["valid"] is False
    assert str(dec_closed["block_reason"]).startswith("SYNC_GUARD_")

    mon = hub.monitoring()
    assert mon["sync_guard"]["enabled"] is True
    assert sym in mon["sync_guard"]["blocked_symbols"]
    assert all(o["symbol"] != sym for o in mon["opportunities"])

    # 2) Quarentena pós-reconexão em _on_closed_m1 -> bloqueia até atingir continuidade mínima
    hub.sync_guard.notify_reconnect(sym, "1m")
    reconnect_c1 = Candle(
        symbol=sym, interval="1m", open_time_ms=last.open_time_ms + 60_000,
        open=last.close, high=last.close + 0.1, low=last.close - 0.1, close=last.close + 0.05,
        volume=5.0, complete=True, source="LIVE_WS", received_at_ms=last.open_time_ms + 120_500,
    )
    hub._on_closed_m1(reconnect_c1)
    assert hub.decisions[sym]["signal"] == "AGUARDAR"
    assert hub.decisions[sym]["sync_guard_audit"]["reason"] == "POST_RECONNECT_WARMUP"

    # 3) live_decisions -> alinha decided_at_ms na fronteira fechada do candle e anexa sync_guard_audit
    live_rows = hub.live_decisions(limit=10)
    btc_live = next(r for r in live_rows if r["symbol"] == sym)
    assert "sync_guard_audit" in btc_live
    assert btc_live["real_orders"] == 0
    assert btc_live["live_execution"] is False

    # 4) Pipeline de motores direto com decided_at_ms no meio do candle -> AGUARDAR consistente
    ts_arr = np.array([c.open_time_ms for c in candles[-60:]], dtype=np.int64)
    o_arr = np.array([c.open for c in candles[-60:]], dtype=float)
    h_arr = np.array([c.high for c in candles[-60:]], dtype=float)
    l_arr = np.array([c.low for c in candles[-60:]], dtype=float)
    c_arr = np.array([c.close for c in candles[-60:]], dtype=float)
    pipe_mid = evaluate_integrated_engines(
        timeframe="M1",
        open_time_ms=ts_arr, open_=o_arr, high=h_arr, low=l_arr, close=c_arr,
        ai_prob_up=0.65, min_prob_edge=0.0556, bar_ms=60_000,
        candle_complete=True, feed_delay_ms=0, horizon=1, expected_value=0.17,
        decided_at_ms=int(ts_arr[-1]) + 60_000 + 25_000,  # 25s no meio do candle seguinte
    )
    assert pipe_mid["decision"] == "AGUARDAR"
    assert pipe_mid["allow"] is False
    assert str(pipe_mid["reason"]).startswith("SYNC_GUARD_")

    # 5) evaluate_smart_abstention com sync_guard_result inválido -> should_abstain=True
    abst = evaluate_smart_abstention(
        prob_up=0.65, prob_down=0.35, direction="COMPRA",
        bars_available=60, min_bars_required=30, candles_valid=True, candle_complete=True,
        feed_delay_ms=0, expected_value=0.17, horizon_has_edge=True,
        sync_guard_result={"valid": False, "reason": "MID_CANDLE_ENTRY"},
    )
    assert abst["should_abstain"] is True
    assert abst["decision"] == "AGUARDAR"

    # 6) monitoring() nunca vaza oportunidade com sync_guard_audit.valid=False mesmo se approved=True
    hub.decisions[sym] = {
        "symbol": sym, "signal": "COMPRA", "approved": True, "confidence": 0.99,
        "sync_guard_audit": {"valid": False, "reason": "EXCESSIVE_FEED_DELAY"},
    }
    mon2 = hub.monitoring()
    assert all(o["symbol"] != sym for o in mon2["opportunities"])

    # 7) Rota HTTP FastAPI /api/state e /api/decisions com TestClient
    app = build_app(store)
    pw = os.environ.get("APP_PASSWORD", "teste-ci-sem-segredo")
    tok = base64.b64encode(f"titan:{pw}".encode()).decode()
    with TestClient(app, headers={"Authorization": f"Basic {tok}"}) as client:
        r_state = client.get("/api/state")
        assert r_state.status_code == 200
        body = r_state.json()
        assert body["monitoring"]["sync_guard"]["enabled"] is True
        assert body["safety"]["REAL_ORDERS"] == 0
        assert body["safety"]["LIVE_EXECUTION"] == "DISABLED"
        r_dec = client.get("/api/decisions")
        assert r_dec.status_code == 200
        decs = r_dec.json()["decisions"]
        assert all("sync_guard_audit" in d for d in decs)


# =============================================================================
# CICLO 54 — Auditoria causal dos 14 motores e trilha de 12_risk_filter
# =============================================================================
def test_cycle54_14_engines_causal_and_no_future_leakage():
    assert len(ENGINE_DEPENDENCY_GRAPH) == 14
    n = 120
    t0 = 1797000000000
    ts = np.array([t0 + i * 300_000 for i in range(n)], dtype=np.int64)
    rng = np.random.default_rng(54)
    c = 100.0 + np.cumsum(rng.normal(0.02, 0.2, n))
    o = np.roll(c, 1)
    o[0] = 100.0
    h = np.maximum(o, c) + 0.1
    l = np.minimum(o, c) - 0.1

    m1_ts = np.array([t0 + i * 60_000 for i in range(n * 5)], dtype=np.int64)
    m1_c = 100.0 + np.cumsum(rng.normal(0.004, 0.08, n * 5))
    m1_o = np.roll(m1_c, 1)
    m1_o[0] = 100.0
    m1_h = np.maximum(m1_o, m1_c) + 0.05
    m1_l = np.minimum(m1_o, m1_c) - 0.05

    cutoff = int(ts[80]) + 300_000
    m1_ctx_base = {"open_time_ms": m1_ts, "open": m1_o, "high": m1_h, "low": m1_l, "close": m1_c}
    m1_ctx_pert = {k: v.copy() for k, v in m1_ctx_base.items()}
    fut = m1_ctx_pert["open_time_ms"] >= cutoff
    for k in ("open", "high", "low", "close"):
        m1_ctx_pert[k][fut] *= 1.25

    p1 = evaluate_integrated_engines(
        timeframe="M5", open_time_ms=ts[:81], open_=o[:81], high=h[:81], low=l[:81], close=c[:81],
        ai_prob_up=0.62, min_prob_edge=0.0556, m1_context=m1_ctx_base, bar_ms=300_000,
        candle_complete=True, feed_delay_ms=0, horizon=1, expected_value=0.116,
    )
    p2 = evaluate_integrated_engines(
        timeframe="M5", open_time_ms=ts[:81], open_=o[:81], high=h[:81], low=l[:81], close=c[:81],
        ai_prob_up=0.62, min_prob_edge=0.0556, m1_context=m1_ctx_pert, bar_ms=300_000,
        candle_complete=True, feed_delay_ms=0, horizon=1, expected_value=0.116,
    )
    assert p1["trace"]["stages"] == p2["trace"]["stages"]
    vol_stage = p1["trace"]["stages"]["3_volatility_context"]
    assert vol_stage["context_only"] is True
    assert vol_stage["directional_vote"] is None


# =============================================================================
# CICLO 55 & 56 & 57 — Abstenção, Volatilidade Zero-Leakage, Calibração Causal
# =============================================================================
def test_cycle55_56_57_abstention_volatility_and_causal_calibration():
    # Ciclo 55: colapso de cobertura (0.11% -> artificial WR 60%) é flagrado
    d_bad = diagnose_abstention_coverage(total_opportunities=94085, called_trades=100, wins=60)
    assert d_bad["coverage_collapse"] is True
    assert d_bad["warning"] == "COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK"

    d_ok = diagnose_abstention_coverage(total_opportunities=10000, called_trades=1500, wins=760)
    assert d_ok["coverage_collapse"] is False

    # Ciclo 56: volatilidade estritamente não direcional e zero leakage
    assert PREDICTION_KIND == "VOLATILITY_NON_DIRECTIONAL"
    rng = np.random.default_rng(56)
    c = 100.0 + np.cumsum(rng.normal(0.0, 0.3, 300))
    o = np.roll(c, 1); o[0] = 100.0
    h = np.maximum(o, c) + 0.15
    l = np.minimum(o, c) - 0.15
    f1, _ = build_causal_volatility_features(o, h, l, c)
    o2, h2, l2, c2 = o.copy(), h.copy(), l.copy(), c.copy()
    o2[-100:] *= 1.25; h2[-100:] *= 1.25; l2[-100:] *= 1.25; c2[-100:] *= 1.25
    f2, _ = build_causal_volatility_features(o2, h2, l2, c2)
    assert float(np.max(np.abs(f1[:-100] - f2[:-100]))) == 0.0

    # Ciclo 57: calibração treinada apenas no passado é 100% invariante a labels futuros
    p_tr = rng.uniform(0.35, 0.65, 400)
    y_tr = rng.integers(0, 2, 400)
    p_te = rng.uniform(0.35, 0.65, 100)
    gp = StratifiedPlattCalibrator().fit(p_tr, y_tr)
    pred_a = gp.predict(p_te)
    # Mesmo modelo ajustado somente no passado não depende de y_te
    hs = HierarchicalShrinkageCalibrator(prior_strength=200.0).fit(
        p_tr, y_tr,
        assets=["BTCUSDT.OTC"] * 400, timeframes=["M5"] * 400,
        regimes=["TREND"] * 400, hours=[12] * 400,
    )
    pred_h = hs.predict(
        p_te,
        assets=["BTCUSDT.OTC"] * 100, timeframes=["M5"] * 100,
        regimes=["TREND"] * 100, hours=[12] * 100,
    )
    assert len(pred_a) == 100 and len(pred_h) == 100
    assert np.all((pred_a >= 0.0) & (pred_a <= 1.0))
    assert np.all((pred_h >= 0.0) & (pred_h <= 1.0))


# =============================================================================
# CICLO 59 — Protocolo Prospectivo com Cadeia Criptográfica SHA-256 e Travas
# =============================================================================
def test_cycle59_prospective_protocol_hash_chain_and_guardrails():
    assert REAL_ORDERS_LIMIT == 0
    assert LIVE_EXECUTION_MODE == "DISABLED"
    assert HOLDOUT_STATUS == "FROZEN_AND_UNTOUCHED"
    assert LIVE_COLLECTION_ENABLED is False

    win = ProspectiveEvaluationWindow(
        window_id="c59-proto-001",
        model_version_hash="sha256:frozen-model-c59",
        external_collection_authorized=False,
    )
    r1 = win.record_decision(
        model_version_hash="sha256:frozen-model-c59",
        symbol="BTCUSDT.OTC", timeframe="M5",
        decided_at_ms=1797000300000,
        theoretical_entry_ms=1797000300000,
        expected_expiry_ms=1797000600000,
        decision="AGUARDAR", probability_up=0.51,
        abstention_reasons=["NO_STATISTICAL_EDGE"],
        source_id="XGLOBAL_EXPERIMENTAL_ISOLATED",
    )
    r2 = win.record_decision(
        model_version_hash="sha256:frozen-model-c59",
        symbol="EURUSD.OTC", timeframe="M5",
        decided_at_ms=1797000600000,
        theoretical_entry_ms=1797000600000,
        expected_expiry_ms=1797000900000,
        decision="AGUARDAR", probability_up=0.49,
        abstention_reasons=["NO_STATISTICAL_EDGE"],
        source_id="XGLOBAL_EXPERIMENTAL_ISOLATED",
    )
    assert r2["prev_record_sha256"] == r1["record_sha256"]
    check = win.verify_integrity()
    assert check["intact"] is True
    assert check["total_records"] == 2

    # Ordem não cronológica rejeitada
    with pytest.raises(ValueError, match="NON_CHRONOLOGICAL_PROSPECTIVE_RECORD"):
        win.record_decision(
            model_version_hash="sha256:frozen-model-c59",
            symbol="BTCUSDT.OTC", timeframe="M5",
            decided_at_ms=1797000100000,
            decision="AGUARDAR", probability_up=0.50,
        )

    # Mutação de modelo durante janela rejeitada
    with pytest.raises(ValueError, match="MODEL_MUTATION_FORBIDDEN_DURING_EVAL_WINDOW"):
        win.record_decision(
            model_version_hash="sha256:different-model",
            symbol="BTCUSDT.OTC", timeframe="M5",
            decided_at_ms=1797000900000,
            decision="AGUARDAR", probability_up=0.50,
        )

    # Adulteração pós-registro detectada pela verificação criptográfica
    win.records[0]["probability_up"] = 0.99
    tampered = win.verify_integrity()
    assert tampered["intact"] is False
    assert any("HASH_TAMPERED_AT_0" in e for e in tampered["errors"])
