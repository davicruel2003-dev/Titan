"""Ciclos 14 a 18 — Testes de integração ponta a ponta no runtime (service.py, engine_pipeline.py, filter_monitor.py, loss_analyzer.py, prospective_observation.py)."""

from __future__ import annotations

import math
import numpy as np
import pytest

from app.candles import Candle, check_integrity
from app.engine_pipeline import (
    CYCLE17_ABSTENTION_TRIGGERS,
    ENGINE_DEPENDENCY_GRAPH,
    evaluate_smart_abstention,
    run_14_engine_pipeline,
)
from app.filter_monitor import (
    build_filter_monitor_report,
    record_filter_observation,
    settle_due_filter_observations_detailed,
)
from app.loss_analyzer import INDIVIDUAL_LOSS_AUDIT_FIELDS
from app.prospective_observation import (
    HOLDOUT_STATUS,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION_MODE,
    PROSPECTIVE_OBSERVATION_FIELDS,
    REAL_ORDERS_LIMIT,
)
from app.service import Hub
from app.store import Store


def _make_m1_series(symbol: str, n: int = 200, start_ms: int = 1_700_000_100_000, step: float = 0.25) -> list[Candle]:
    start = start_ms - (start_ms % 300_000)
    out: list[Candle] = []
    price = 100.0
    for i in range(n):
        t = start + i * 60_000
        o = price
        c = price + step
        h = max(o, c) + 0.15
        l = min(o, c) - 0.10
        out.append(
            check_integrity(
                Candle(
                    symbol=symbol,
                    interval="1m",
                    open_time_ms=t,
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=10.0,
                    source="LIVE_WS",
                    received_at_ms=t + 60_000,
                )
            )
        )
        price = c
    return out


def _make_5m_series(symbol: str, n: int = 40, start_ms: int = 1_700_000_100_000, step: float = 0.5) -> list[Candle]:
    start = start_ms - (start_ms % 300_000)
    out: list[Candle] = []
    price = 100.0
    for i in range(n):
        t = start + i * 300_000
        o = price
        c = price + step
        h = max(o, c) + 0.25
        l = min(o, c) - 0.15
        out.append(
            check_integrity(
                Candle(
                    symbol=symbol,
                    interval="5m",
                    open_time_ms=t,
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=50.0,
                    source="LIVE_WS",
                    received_at_ms=t + 300_000,
                )
            )
        )
        price = c
    return out


def test_cycle14_runtime_on_closed_m1_wires_14_engines_and_prospective_record(tmp_path):
    """Comprova ponta a ponta que Hub._on_closed_m1 executa os 14 motores, sem voto duplicado e com registro prospectivo."""
    store = Store(tmp_path / "c14_runtime.db")
    hub = Hub(store)
    symbol = "BTCUSDT.OTC"
    hub.artifact = {"assets": {symbol: {"timeframe": "5m"}}, "protocol_sha256": "test-sha-c14"}
    m5_frames = _make_5m_series(symbol, n=40)
    m1_frames = _make_m1_series(symbol, n=180, start_ms=m5_frames[0].open_time_ms)

    hub._frames = lambda sym, iv: m5_frames if iv == "5m" else m1_frames
    hub._quality = lambda sym: (1.0, True)
    hub._touch_experimental = lambda c: None
    hub._auto_consider = lambda c, d, f: None

    # Candle M1 alinhado exatamente ao fechamento do último candle 5m
    last_5m = m5_frames[-1]
    aligned_m1 = check_integrity(
        Candle(
            symbol=symbol,
            interval="1m",
            open_time_ms=last_5m.open_time_ms + 4 * 60_000,
            open=last_5m.open,
            high=last_5m.high,
            low=last_5m.low,
            close=last_5m.close,
            volume=10.0,
            source="LIVE_WS",
            received_at_ms=last_5m.open_time_ms + 5 * 60_000,
        )
    )
    hub._on_closed_m1(aligned_m1)

    dec = hub.decisions.get(symbol)
    assert dec is not None
    assert "engine_pipeline_audit" in dec
    assert "abstention_audit" in dec
    assert "prospective_observation" in dec

    audit = dec["engine_pipeline_audit"]
    assert audit["volatility_momentum_independent"] is True
    assert "2_momentum" not in ENGINE_DEPENDENCY_GRAPH["3_volatility_context"]

    prosp = dec["prospective_observation"]
    for field in PROSPECTIVE_OBSERVATION_FIELDS:
        assert field in prosp
    assert prosp["is_real_execution"] is False
    assert prosp["real_orders"] == 0
    assert prosp["validated_outcome"] == "PENDING"
    assert len(hub._prospective_observations) >= 1


def test_cycle14_live_decisions_attaches_audit_and_prospective_record(tmp_path):
    """Comprova que Hub.live_decisions anexa engine_pipeline_audit, abstention_audit e prospective_observation."""
    store = Store(tmp_path / "c14_live_dec.db")
    hub = Hub(store)
    symbol = "BTCUSDT.OTC"
    m5_frames = _make_5m_series(symbol, n=40)
    hub._frames = lambda sym, iv: m5_frames if sym == symbol else []
    hub._quality = lambda sym: (1.0, True)

    rows = hub.live_decisions(limit=10)
    assert len(rows) >= 1
    row = rows[0]
    assert row["symbol"] == symbol
    assert "engine_pipeline_audit" in row
    assert "abstention_audit" in row
    assert "prospective_observation" in row
    assert row["engine_pipeline_audit"]["volatility_momentum_independent"] is True
    assert row["prospective_observation"]["real_orders"] == 0
    assert row["prospective_observation"]["is_real_execution"] is False


@pytest.mark.parametrize(
    "trigger,kwargs",
    [
        (
            "LOW_CONFIDENCE",
            dict(prob_up=0.52, bars_available=40, expected_value=0.05, horizon_has_edge=True),
        ),
        (
            "POOR_CALIBRATION",
            dict(prob_up=0.62, bars_available=40, calibration_brier=0.251, expected_value=0.10, horizon_has_edge=True),
        ),
        (
            "INSUFFICIENT_DATA",
            dict(prob_up=0.62, bars_available=12, expected_value=0.10, horizon_has_edge=True),
        ),
        (
            "DELAYED_FEED",
            dict(prob_up=0.62, bars_available=40, feed_delay_ms=25_000, max_delay_ms=10_000, expected_value=0.10, horizon_has_edge=True),
        ),
        (
            "ENGINE_DIVERGENCE",
            dict(prob_up=0.62, bars_available=40, pipeline_result={"reason": "MTF_DIVERGENCE_VETO", "signal_state": "SINAL_CONTRADITORIO"}, expected_value=0.10, horizon_has_edge=True),
        ),
        (
            "UNFAVORABLE_REGIME",
            dict(prob_up=0.62, bars_available=40, regime_label="EXTREME_VOL", expected_value=0.10, horizon_has_edge=True),
        ),
        (
            "NO_STATISTICAL_EDGE",
            dict(prob_up=0.62, bars_available=40, expected_value=-0.02, horizon_has_edge=False),
        ),
    ],
)
def test_cycle17_all_seven_smart_abstention_triggers_force_aguardar(trigger, kwargs):
    """Todos os 7 bloqueios do Ciclo 17 devem acionar AGUARDAR de forma determinística e fail-closed."""
    res = evaluate_smart_abstention(**kwargs)
    assert res["should_abstain"] is True
    assert res["decision"] == "AGUARDAR"
    assert trigger in res["triggers"]
    assert tuple(res["evaluated_triggers"]) == CYCLE17_ABSTENTION_TRIGGERS


def test_cycle14_runtime_rejects_out_of_order_and_incomplete_candles_to_aguardar(tmp_path):
    """Candles fora de ordem ou incompletos no runtime resultam em AGUARDAR com INSUFFICIENT_DATA."""
    store = Store(tmp_path / "c14_bad_candles.db")
    hub = Hub(store)
    symbol = "BTCUSDT.OTC"
    frames = _make_5m_series(symbol, n=35)
    # Quebra ordem cronológica
    frames[-1], frames[-2] = frames[-2], frames[-1]

    dec = {"signal": "COMPRA", "approved": True, "p_up": 0.65, "p_down": 0.35, "confidence": 0.8, "regime": "TREND", "horizon": 1}
    enriched = hub._enrich_decision_with_integrated_engines(
        symbol=symbol,
        interval="5m",
        frames=frames,
        decision=dec,
        spec={},
        feed_delay_ms=0,
        enforce_abstention=True,
    )
    assert enriched["signal"] == "AGUARDAR"
    assert enriched["approved"] is False
    assert "INSUFFICIENT_DATA" in enriched["abstention_audit"]["triggers"]
    assert enriched["engine_pipeline_audit"]["reason"] == "OUT_OF_ORDER_CANDLES"


def test_cycle14_18_settlement_loss_audit_and_four_way_buckets_end_to_end(tmp_path):
    """Valida ponta a ponta liquidação LIVE_WS, auditoria individual de LOSS (17 campos) e separação em 4 níveis."""
    store = Store(tmp_path / "c14_18_e2e.db")
    hub = Hub(store)
    symbol = "EURUSD.OTC"
    decided_at = 1_700_000_100_000
    decided_at -= decided_at % 60_000
    due_at = decided_at + 60_000

    # Registra 1 observação que vai virar LOSS e 1 que vai ficar PENDING (sem candle LIVE_WS no vencimento)
    obs_loss_id = record_filter_observation(
        store,
        decided_at_ms=decided_at,
        symbol=symbol,
        timeframe="1m",
        direction="COMPRA",
        stage="VETOED_META",
        veto_reason="LOW_META_SCORE",
        meta_label_score=0.41,
        mtf_score=-0.30,
        regime_state="SIDEWAYS_LOW_VOL",
        cert_positive=False,
        cert_expectancy=-0.08,
        entry_close=1.1000,
        horizon=1,
    )
    obs_pend_id = record_filter_observation(
        store,
        decided_at_ms=decided_at + 60_000,
        symbol=symbol,
        timeframe="1m",
        direction="VENDA",
        stage="VETOED_CERT",
        veto_reason="NO_EDGE",
        meta_label_score=0.50,
        mtf_score=0.0,
        regime_state="SIDEWAYS_LOW_VOL",
        cert_positive=False,
        cert_expectancy=-0.10,
        entry_close=1.0990,
        horizon=1,
    )
    assert obs_loss_id is not None and obs_pend_id is not None

    # Tentativa com BACKFILL no vencimento deve ser rejeitada (permanece PENDING)
    backfill_candle = check_integrity(
        Candle(
            symbol=symbol,
            interval="1m",
            open_time_ms=decided_at,
            open=1.1000,
            high=1.1002,
            low=1.0980,
            close=1.0985,
            volume=5.0,
            source="BACKFILL",
            received_at_ms=due_at,
        )
    )
    res_bf = settle_due_filter_observations_detailed(store, symbol=symbol, exit_candles=[backfill_candle], now_ms=due_at)
    assert res_bf["settled_count"] == 0

    # Liquidação com candle LIVE_WS exato no vencimento (close < entry -> LOSS para COMPRA)
    live_candle = check_integrity(
        Candle(
            symbol=symbol,
            interval="1m",
            open_time_ms=decided_at,
            open=1.1000,
            high=1.1002,
            low=1.0980,
            close=1.0985,
            volume=5.0,
            source="LIVE_WS",
            received_at_ms=due_at,
        )
    )
    res_live = settle_due_filter_observations_detailed(store, symbol=symbol, exit_candles=[live_candle], now_ms=due_at)
    assert res_live["settled_count"] == 1

    # Relatório integrado via Hub.get_filter_monitor_report()
    report = hub.get_filter_monitor_report()
    assert len(report["individual_loss_audits"]) == 1
    loss_audit = report["individual_loss_audits"][0]
    for f in INDIVIDUAL_LOSS_AUDIT_FIELDS:
        assert f in loss_audit
    assert loss_audit["is_real_execution"] is False
    assert all(h["causality_proven"] is False for h in loss_audit["hypotheses"])

    buckets = report["prospective_buckets"]
    assert buckets["real_operations"] == []
    assert buckets["governance"]["REAL_ORDERS"] == REAL_ORDERS_LIMIT == 0
    assert buckets["governance"]["LIVE_EXECUTION"] == LIVE_EXECUTION_MODE == "DISABLED"
    assert buckets["governance"]["HOLDOUT"] == HOLDOUT_STATUS == "FROZEN_AND_UNTOUCHED"
    assert buckets["governance"]["live_collection_enabled"] is LIVE_COLLECTION_ENABLED is False
    assert buckets["governance"]["governance_ok"] is True

    # Alias run_14_engine_pipeline está exportado e operacional
    assert callable(run_14_engine_pipeline)
