"""Testes automatizados e de regressão para os Ciclos 36-50 do TITAN VISION AI."""
from __future__ import annotations

import numpy as np
import pytest

from app.engine_pipeline import diagnose_abstention_coverage, evaluate_smart_abstention
from app.market_data_infra import (
    VOLUME_SEMANTICS_STATUS,
    XGLOBAL_OFFICIAL_TICK_API_DOCUMENTED,
    DeterministicQuoteTestSimulator,
    ExperimentalDataCollector,
    build_raw_event_envelope,
    canonical_payload_sha256,
    extract_ohlcv_microstructure_proxies,
    extract_quote_microstructure,
)
from app.prospective_observation import (
    HOLDOUT_STATUS,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION_MODE,
    REAL_ORDERS_LIMIT,
    ProspectiveEvaluationWindow,
)
from app.quote_tick_contract import parse_quote_tick
from app.settlement_sync_audit import CandleSyncGuard, audit_settlement_reference
from app.stratified_calibration import HierarchicalShrinkageCalibrator
from app.volatility_engine import (
    PREDICTION_KIND,
    VOLATILITY_TARGET_NAMES,
    VolatilityForecastModel,
    build_causal_volatility_features,
    build_volatility_targets,
    evaluate_volatility_predictions,
)


def test_cycle36_38_collector_rejects_synthetic_by_default_and_preserves_immutability():
    assert XGLOBAL_OFFICIAL_TICK_API_DOCUMENTED is False
    assert VOLUME_SEMANTICS_STATUS == "UNKNOWN_DO_NOT_INFER_TRADED_VOLUME"

    sim = DeterministicQuoteTestSimulator(symbol="EURUSD.OTC")
    envelopes = sim.generate_envelopes(count=3)
    assert all(e.is_synthetic_test_only for e in envelopes)

    strict_collector = ExperimentalDataCollector(allow_synthetic_for_tests=False)
    with pytest.raises(ValueError, match="SYNTHETIC_EVENTS_PROHIBITED"):
        strict_collector.ingest(envelopes[0])

    raw = {"symbol": "EURUSD.OTC", "bid": 1.1, "ask": 1.1002}
    h1 = canonical_payload_sha256(raw)
    env = build_raw_event_envelope(
        raw,
        symbol="EURUSD.OTC",
        source_id="test_src",
        event_kind="quote.tick",
        sequence=1,
        provider_time_ms=1_700_000_000_000,
        received_at_ms=1_700_000_000_020,
    )
    raw["bid"] = 999.0
    assert env.raw_payload["bid"] == 1.1
    assert env.payload_sha256 == h1
    assert env.latency_ms == 20


def test_cycle38_collector_detects_duplicates_gaps_regression_and_disconnects():
    sim = DeterministicQuoteTestSimulator(symbol="BTCUSDT.OTC")
    envs = sim.generate_envelopes(count=5, step_ms=1_000, latency_ms=25)
    col = ExperimentalDataCollector(max_gap_ms=2_500, allow_synthetic_for_tests=True)

    assert col.ingest(envs[0])["accepted"] is True
    dup = col.ingest(envs[0])
    assert dup["accepted"] is False and dup["status"] == "DUPLICATE"

    gap_res = col.ingest(envs[3])
    assert gap_res["accepted"] is True
    gap_kinds = {g["kind"] for g in gap_res["gaps"]}
    assert "SEQUENCE_GAP" in gap_kinds and "TIME_GAP" in gap_kinds

    ooo = col.ingest(envs[1])
    assert ooo["accepted"] is False and ooo["status"] == "DUPLICATE_OR_OUT_OF_ORDER"

    col.record_disconnect(at_ms=1_700_000_005_000, reason="WS_TIMEOUT", reconnected_at_ms=1_700_000_012_000)
    summary = col.integrity_summary()
    assert summary["accepted_count"] == 2
    assert summary["duplicate_or_rejected_count"] == 2
    assert summary["gap_count"] == 2
    assert summary["disconnect_count"] == 1
    assert summary["latency"]["p50_ms"] == 25.0
    assert summary["guardrails"]["REAL_ORDERS"] == 0
    assert summary["guardrails"]["LIVE_COLLECTION_ENABLED"] is False


def test_cycle39_quote_microstructure_and_ohlcv_causality():
    sim = DeterministicQuoteTestSimulator(symbol="EURUSD.OTC")
    envs = sim.generate_envelopes(count=8, step_ms=500)
    ticks = [parse_quote_tick(e.raw_payload) for e in envs]
    ms_q = extract_quote_microstructure(ticks)
    assert ms_q["available"] is True
    assert ms_q["volume_semantics"] == VOLUME_SEMANTICS_STATUS
    assert ms_q["order_book_depth_available"] is False
    assert ms_q["tick_rate_hz"] > 0

    rng = np.random.default_rng(7)
    n = 120
    c = 100.0 + np.cumsum(rng.normal(0, 0.2, size=n))
    o = np.roll(c, 1); o[0] = c[0]
    h = np.maximum(o, c) + np.abs(rng.normal(0, 0.1, size=n))
    l = np.minimum(o, c) - np.abs(rng.normal(0, 0.1, size=n))

    X1, names = extract_ohlcv_microstructure_proxies(o, h, l, c)
    assert X1.shape == (n, len(names))
    c2, o2, h2, l2 = c.copy(), o.copy(), h.copy(), l.copy()
    c2[80:] *= 1.5; o2[80:] *= 1.5; h2[80:] *= 1.5; l2[80:] *= 1.5
    X2, _ = extract_ohlcv_microstructure_proxies(o2, h2, l2, c2)
    assert np.allclose(X1[:80], X2[:80], atol=0.0)


def test_cycle43_settlement_reference_audit_flags_mid_candle_and_unaligned_due():
    obs = [
        {
            "id": 1, "symbol": "EURUSD.OTC", "timeframe": "5m", "horizon": 1,
            "direction": "COMPRA", "bucket_ms": 1_797_783_900_000,
            "decided_at_ms": 1_797_783_967_374, "due_at_ms": 1_797_784_267_374,
            "settled_at_ms": 1_797_784_309_607, "entry_close": 1.1000, "exit_close": 1.1010,
            "result": "WIN", "hypothetical_pnl": 0.8,
        },
        {
            "id": 2, "symbol": "EURUSD.OTC", "timeframe": "1m", "horizon": 1,
            "direction": "VENDA", "bucket_ms": 1_797_784_200_000,
            "decided_at_ms": 1_797_784_200_000, "due_at_ms": 1_797_784_260_000,
            "settled_at_ms": 1_797_784_260_100, "entry_close": 1.1000, "exit_close": 1.1000,
            "result": "EMPATE", "hypothetical_pnl": 0.0,
        },
    ]
    rep = audit_settlement_reference(obs)
    assert rep["total_observations"] == 2
    assert rep["wins"] == 1 and rep["ties"] == 1
    assert rep["mid_candle_entries"] == 1
    assert rep["unaligned_due_times"] == 1
    assert rep["settlement_direction_mismatches"] == 0
    assert rep["tie_rule_violations"] == 0
    assert rep["broker_settlement_receipt_verified"] is False


def test_cycle44_candle_sync_guard_blocks_all_fault_classes():
    guard = CandleSyncGuard(max_feed_delay_ms=5_000, max_entry_offset_ms=2_000, min_contiguous_after_reconnect=3)
    t0 = (1_797_000_000_000 // 900_000) * 900_000

    r_inc = guard.ingest_candle(symbol="EURUSD.OTC", timeframe="1m", open_time_ms=t0, o=1.1, h=1.2, l=1.0, c=1.15, is_closed=False, received_at_ms=t0 + 60_100)
    assert r_inc["accepted"] is False and r_inc["reason"] == "INCOMPLETE_CANDLE"

    r_del = guard.ingest_candle(symbol="EURUSD.OTC", timeframe="1m", open_time_ms=t0, o=1.1, h=1.2, l=1.0, c=1.15, is_closed=True, received_at_ms=t0 + 60_000 + 8_000)
    assert r_del["accepted"] is False and r_del["reason"] == "FEED_DELAY_EXCEEDED"

    r_ok = guard.ingest_candle(symbol="EURUSD.OTC", timeframe="1m", open_time_ms=t0, o=1.1, h=1.2, l=1.0, c=1.15, is_closed=True, received_at_ms=t0 + 60_500)
    assert r_ok["accepted"] is True

    r_dup = guard.ingest_candle(symbol="EURUSD.OTC", timeframe="1m", open_time_ms=t0, o=1.1, h=1.2, l=1.0, c=1.15, is_closed=True, received_at_ms=t0 + 60_600)
    assert r_dup["accepted"] is False and r_dup["reason"] == "DUPLICATE_CANDLE"
    r_conf = guard.ingest_candle(symbol="EURUSD.OTC", timeframe="1m", open_time_ms=t0, o=1.1, h=1.2, l=1.0, c=1.16, is_closed=True, received_at_ms=t0 + 60_600)
    assert r_conf["accepted"] is False and r_conf["reason"] == "CONFLICTING_DUPLICATE_CANDLE"

    r_ooo = guard.ingest_candle(symbol="EURUSD.OTC", timeframe="1m", open_time_ms=t0 - 60_000, o=1.1, h=1.2, l=1.0, c=1.15, is_closed=True, received_at_ms=t0 + 500)
    assert r_ooo["accepted"] is False and r_ooo["reason"] == "OUT_OF_ORDER_UPDATE"

    r_gap = guard.ingest_candle(symbol="EURUSD.OTC", timeframe="1m", open_time_ms=t0 + 180_000, o=1.1, h=1.2, l=1.0, c=1.15, is_closed=True, received_at_ms=t0 + 240_500)
    assert r_gap["accepted"] is False and r_gap["reason"] == "CANDLE_GAP_DETECTED"
    r_w1 = guard.ingest_candle(symbol="EURUSD.OTC", timeframe="1m", open_time_ms=t0 + 240_000, o=1.1, h=1.2, l=1.0, c=1.15, is_closed=True, received_at_ms=t0 + 300_500)
    assert r_w1["accepted"] is False and r_w1["reason"] == "POST_RECONNECT_WARMUP"
    r_w2 = guard.ingest_candle(symbol="EURUSD.OTC", timeframe="1m", open_time_ms=t0 + 300_000, o=1.1, h=1.2, l=1.0, c=1.15, is_closed=True, received_at_ms=t0 + 360_500)
    assert r_w2["accepted"] is True

    for tf, iv in (("1m", 60_000), ("5m", 300_000), ("15m", 900_000)):
        close_ms = t0 + iv
        assert guard.validate_entry_and_expiry(timeframe=tf, candle_open_ms=t0, decided_at_ms=close_ms - 5_000, due_at_ms=close_ms + iv)["reason"] == "MID_CANDLE_ENTRY_BEFORE_CLOSE"
        assert guard.validate_entry_and_expiry(timeframe=tf, candle_open_ms=t0, decided_at_ms=close_ms + 10_000, due_at_ms=close_ms + iv)["reason"] == "LATE_MID_CANDLE_ENTRY"
        assert guard.validate_entry_and_expiry(timeframe=tf, candle_open_ms=t0, decided_at_ms=close_ms + 200, due_at_ms=close_ms + iv + 374)["reason"] == "WRONG_EXPIRY_ALIGNMENT"
        assert guard.validate_entry_and_expiry(timeframe=tf, candle_open_ms=t0, decided_at_ms=close_ms + 200, due_at_ms=close_ms + iv)["valid"] is True


def test_cycle45_volatility_engine_causal_and_non_directional():
    assert PREDICTION_KIND == "VOLATILITY_NON_DIRECTIONAL"
    rng = np.random.default_rng(123)
    n = 300
    scales = np.where((np.arange(n) // 50) % 2 == 0, 0.001, 0.006)
    rets = rng.normal(0.0, scales)
    c = 100.0 * np.exp(np.cumsum(rets))
    o = np.roll(c, 1); o[0] = c[0]
    h = np.maximum(o, c) * (1.0 + np.abs(rng.normal(0, scales)))
    l = np.minimum(o, c) * (1.0 - np.abs(rng.normal(0, scales)))

    X1, names = build_causal_volatility_features(o, h, l, c)
    assert X1.shape == (n, len(names))
    c_p, o_p, h_p, l_p = c.copy(), o.copy(), h.copy(), l.copy()
    c_p[200:] *= 2.0; o_p[200:] *= 2.0; h_p[200:] *= 2.0; l_p[200:] *= 2.0
    X2, _ = build_causal_volatility_features(o_p, h_p, l_p, c_p)
    assert np.allclose(X1[:200], X2[:200], atol=0.0)

    targets = build_volatility_targets(h, l, c, horizon=5)
    assert set(targets.keys()) == set(VOLATILITY_TARGET_NAMES)
    m = VolatilityForecastModel(target_name="expansion").fit(X1[:200], targets["expansion"][:200])
    probs = m.predict_proba(X1[200:])
    ev = evaluate_volatility_predictions(targets["expansion"][200:], probs)
    assert ev["prediction_kind"] == PREDICTION_KIND
    assert ev["n"] > 0 and 0.0 <= ev["brier"] <= 1.0


def test_cycle46_smart_abstention_uncertainty_divergence_volatility_and_coverage():
    res = evaluate_smart_abstention(
        prob_up=0.62,
        bars_available=100,
        model_uncertainty=0.35,
        engine_divergence_score=0.40,
        volatility_instability=True,
        coverage_ratio=0.005,
    )
    assert res["should_abstain"] is True
    assert res["decision"] == "AGUARDAR"
    assert "LOW_CONFIDENCE" in res["triggers"]
    assert "ENGINE_DIVERGENCE" in res["triggers"]
    assert "UNFAVORABLE_REGIME" in res["triggers"]
    assert res["coverage_warning"] == "COVERAGE_COLLAPSE_WARNING"

    diag = diagnose_abstention_coverage(total_opportunities=10_000, called_trades=50, wins=35)
    assert diag["coverage_collapse"] is True
    assert diag["warning"] == "COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK"


def test_cycle47_hierarchical_shrinkage_calibrator_regularizes_small_strata():
    rng = np.random.default_rng(99)
    n = 400
    raw_p = rng.uniform(0.35, 0.65, size=n)
    y = (rng.uniform(0, 1, size=n) < 0.5).astype(float)
    assets = ["EURUSD.OTC"] * n
    tfs = ["M5"] * n
    regs = ["RANGING"] * (n - 5) + ["HIGH_VOL"] * 5
    hrs = [12] * n

    cal = HierarchicalShrinkageCalibrator(prior_strength=200.0, min_stratum_samples=30)
    cal.fit(raw_p, y, assets=assets, timeframes=tfs, regimes=regs, hours=hrs)
    pred = cal.predict(raw_p, assets=assets, timeframes=tfs, regimes=regs, hours=hrs)
    assert pred.shape == (n,)
    assert np.all((pred > 0.0) & (pred < 1.0))
    assert ("ATFR", "EURUSD.OTC", "M5", "HIGH_VOL") not in cal._strata_params


def test_cycle49_prospective_window_freezes_model_and_enforces_guardrails():
    assert REAL_ORDERS_LIMIT == 0
    assert LIVE_EXECUTION_MODE == "DISABLED"
    assert HOLDOUT_STATUS == "FROZEN_AND_UNTOUCHED"
    assert LIVE_COLLECTION_ENABLED is False

    with pytest.raises(ValueError, match="AUTHORIZATION_REFERENCE_REQUIRED"):
        ProspectiveEvaluationWindow(
            window_id="win-01",
            model_version_hash="sha256:abc123",
            external_collection_authorized=True,
            authorization_reference=None,
        )

    win = ProspectiveEvaluationWindow(window_id="win-01", model_version_hash="sha256:abc123")
    rec = win.record_decision(
        model_version_hash="sha256:abc123",
        symbol="EURUSD.OTC",
        timeframe="5m",
        decided_at_ms=1_797_783_900_000,
        decision="AGUARDAR",
        probability_up=0.51,
        abstention_reasons=["NO_STATISTICAL_EDGE"],
    )
    assert rec["real_orders"] == 0

    with pytest.raises(ValueError, match="MODEL_MUTATION_FORBIDDEN"):
        win.record_decision(
            model_version_hash="sha256:mutated",
            symbol="EURUSD.OTC",
            timeframe="5m",
            decided_at_ms=1_797_784_200_000,
            decision="COMPRA",
            probability_up=0.58,
        )

    win.settle_decision(1, outcome="ABSTAINED", settled_at_ms=1_797_784_200_000)
    summ = win.summary()
    assert summ["abstained"] == 1
    assert summ["guardrails"]["REAL_ORDERS"] == 0
    assert summ["guardrails"]["LIVE_COLLECTION_ENABLED"] is False
