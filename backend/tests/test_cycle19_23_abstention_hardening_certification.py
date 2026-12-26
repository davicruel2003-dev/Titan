"""Testes dos Ciclos 19, 20 e 23 — Bloqueio Efetivo em Todas as Rotas, Endurecimento e Certificação Prospectiva."""

from __future__ import annotations

import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.candles import Candle
from app.engine_pipeline import (
    CYCLE17_ABSTENTION_TRIGGERS,
    compute_directional_probability_and_ev80,
    evaluate_integrated_engines,
    evaluate_smart_abstention,
)
from app.loss_analyzer import INDIVIDUAL_LOSS_AUDIT_FIELDS, build_individual_loss_audit
from app.main import build_app
from app.prospective_observation import (
    HOLDOUT_STATUS,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION_MODE,
    PROSPECTIVE_CHAIN_LINKS,
    PROSPECTIVE_OBSERVATION_FIELDS,
    REAL_ORDERS_LIMIT,
    build_prospective_observation_record,
    separate_signal_and_execution_buckets,
    verify_prospective_chain_consistency,
)
from app.service import Hub
from app.store import Store


def _make_5m_series(symbol: str = "BTCUSDT.OTC", n: int = 40, base_ms: int = 1_700_000_100_000) -> list[Candle]:
    base_ms = base_ms - (base_ms % 300_000)
    out: list[Candle] = []
    price = 100.0
    for i in range(n):
        o = price
        c = price + (0.20 if i % 2 == 0 else -0.08)
        h = max(o, c) + 0.12
        l = min(o, c) - 0.12
        out.append(
            Candle(
                symbol=symbol,
                interval="5m",
                open_time_ms=base_ms + i * 300_000,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=10.0,
                complete=True,
                integrity_ok=True,
                source="LIVE_WS",
                received_at_ms=base_ms + (i + 1) * 300_000,
            )
        )
        price = c
    return out


# =====================================================================
# CICLO 19 — BLOQUEIO EFETIVO EM TODAS AS ROTAS (ZERO VAZAMENTO)
# =====================================================================

def test_cycle19_live_decisions_effectively_blocks_when_should_abstain_true(tmp_path):
    """Hub.live_decisions() nunca deve retornar COMPRA/VENDA quando abstention_audit.should_abstain=True."""
    store = Store(tmp_path / "c19_live.db")
    hub = Hub(store)
    symbol = "BTCUSDT.OTC"
    frames = _make_5m_series(symbol, n=40)
    hub._frames = lambda sym, iv: frames if sym == symbol else []
    hub._quality = lambda sym: (1.0, True)
    # Força calibração ruim no spec para garantir should_abstain=True mesmo se decide() propor direção
    hub.artifact = {
        "protocol_sha256": "c19-test",
        "assets": {symbol: {"timeframe": "5m", "brier": 0.28, "ece": 0.09, "approved": True}},
    }

    rows = hub.live_decisions(limit=10)
    assert len(rows) >= 1
    row = next(r for r in rows if r["symbol"] == symbol)
    assert row["abstention_audit"]["should_abstain"] is True
    assert row["signal"] == "AGUARDAR"
    assert row["approved"] is False
    assert row["abstention_enforced"] is True
    assert row["block_reason"] is not None
    assert row["abstention_reason"] == row["block_reason"]
    assert len(row["abstention_reasons"]) >= 1
    assert row["real_orders"] == 0
    assert row["live_execution"] is False
    assert row["prospective_observation"]["direction"] == "AGUARDAR"
    assert row["prospective_observation"]["bucket"] == "BLOCKED_DECISION"


def test_cycle19_enrich_cannot_be_bypassed_with_enforce_abstention_false(tmp_path):
    """Mesmo passando enforce_abstention=False, nenhum sinal COMPRA/VENDA pode vazar com should_abstain=True."""
    store = Store(tmp_path / "c19_nobypass.db")
    hub = Hub(store)
    frames = _make_5m_series("ETHUSDT.OTC", n=40)
    dec = {
        "symbol": "ETHUSDT.OTC",
        "signal": "COMPRA",
        "approved": True,
        "p_up": 0.52,
        "p_down": 0.48,
        "confidence": 0.70,
        "regime": "TREND",
        "horizon": 1,
    }
    enriched = hub._enrich_decision_with_integrated_engines(
        symbol="ETHUSDT.OTC",
        interval="5m",
        frames=frames,
        decision=dec,
        spec={"brier": 0.26},
        feed_delay_ms=0,
        enforce_abstention=False,
    )
    assert enriched["original_signal"] == "COMPRA"
    assert enriched["abstention_audit"]["should_abstain"] is True
    assert enriched["signal"] == "AGUARDAR"
    assert enriched["approved"] is False
    assert enriched["block_reason"] in CYCLE17_ABSTENTION_TRIGGERS
    assert enriched["real_orders"] == 0
    assert enriched["live_execution"] is False


def test_cycle19_identical_blocking_between_on_closed_m1_and_live_decisions(tmp_path, monkeypatch):
    """Hub._on_closed_m1() e Hub.live_decisions() devem ter comportamento de bloqueio idêntico em entradas equivalentes."""
    import app.service as svc_mod

    store = Store(tmp_path / "c19_parity.db")
    hub = Hub(store)
    symbol = "BTCUSDT.OTC"
    frames = _make_5m_series(symbol, n=40)
    hub._frames = lambda sym, iv: frames if sym == symbol else []
    hub._quality = lambda sym: (1.0, True)
    hub.artifact = {
        "protocol_sha256": "c19-parity",
        "assets": {symbol: {"timeframe": "5m", "brier": 0.27, "ece": 0.08, "approved": True}},
    }

    def fake_decide(*args, **kwargs):
        return {
            "symbol": symbol,
            "signal": "VENDA",
            "approved": True,
            "p_up": 0.42,
            "p_down": 0.58,
            "confidence": 0.75,
            "consensus": 0.8,
            "regime": "TREND",
            "horizon": 1,
            "justification": "sinal sintetico para teste de paridade",
            "votes": {},
        }

    monkeypatch.setattr(svc_mod, "decide", fake_decide)

    # 1) Via _on_closed_m1
    last_5m = frames[-1]
    m1_close = Candle(
        symbol=symbol,
        interval="1m",
        open_time_ms=last_5m.open_time_ms + 240_000,
        open=last_5m.open,
        high=last_5m.high,
        low=last_5m.low,
        close=last_5m.close,
        volume=1.0,
        complete=True,
        integrity_ok=True,
        source="LIVE_WS",
        received_at_ms=last_5m.open_time_ms + 300_000,
    )
    hub._on_closed_m1(m1_close)
    from_closed = dict(hub.decisions[symbol])

    # 2) Via live_decisions
    from_live = next(r for r in hub.live_decisions(limit=10) if r["symbol"] == symbol)

    assert from_closed["signal"] == "AGUARDAR"
    assert from_live["signal"] == "AGUARDAR"
    assert from_closed["approved"] is False
    assert from_live["approved"] is False
    assert from_closed["abstention_audit"]["should_abstain"] is True
    assert from_live["abstention_audit"]["should_abstain"] is True
    assert from_closed["block_reason"] == from_live["block_reason"]
    assert from_closed["abstention_reasons"] == from_live["abstention_reasons"]
    assert from_closed["real_orders"] == 0 and from_live["real_orders"] == 0
    # Monitoring opportunities não deve conter o sinal bloqueado
    assert hub.monitoring()["opportunities"] == []


# =====================================================================
# CICLO 20 — ENDURECIMENTO CONTRA 10 CLASSES DE ENTRADAS INVÁLIDAS + EV80
# =====================================================================

@pytest.mark.parametrize(
    "case_name,kwargs",
    [
        ("1_nan_prob", dict(prob_up=float("nan"), bars_available=40)),
        ("2_pos_inf_prob", dict(prob_up=float("inf"), bars_available=40)),
        ("2_neg_inf_prob", dict(prob_up=float("-inf"), bars_available=40)),
        ("3_bool_prob", dict(prob_up=True, bars_available=40)),
        ("3_bool_bars", dict(prob_up=0.65, bars_available=True)),
        ("4_invalid_str_prob", dict(prob_up="abc", bars_available=40)),
        ("4_empty_str_prob", dict(prob_up="", bars_available=40)),
        ("4_str_nan_prob", dict(prob_up="NaN", bars_available=40)),
        ("5_missing_none_prob", dict(prob_up=None, bars_available=40)),
        ("6_contradictory_sum_gt_1", dict(prob_up=0.70, prob_down=0.70, bars_available=40)),
        ("6_contradictory_compra_low_pup", dict(prob_up=0.35, prob_down=0.65, direction="COMPRA", bars_available=40)),
        ("6_contradictory_venda_low_pdown", dict(prob_up=0.65, prob_down=0.35, direction="VENDA", bars_available=40)),
        ("6_out_of_range_prob", dict(prob_up=1.25, bars_available=40)),
        ("7_negative_delay", dict(prob_up=0.65, bars_available=40, feed_delay_ms=-1)),
        ("7_nan_delay", dict(prob_up=0.65, bars_available=40, feed_delay_ms=float("nan"))),
        ("7_inf_delay", dict(prob_up=0.65, bars_available=40, feed_delay_ms=float("inf"))),
        ("7_bool_delay", dict(prob_up=0.65, bars_available=40, feed_delay_ms=False)),
        ("7_str_delay", dict(prob_up=0.65, bars_available=40, feed_delay_ms="late")),
        ("8_missing_calibration_required", dict(prob_up=0.65, bars_available=40, require_calibration=True)),
        ("8_nan_brier", dict(prob_up=0.65, bars_available=40, calibration_brier=float("nan"))),
        ("8_neg_brier", dict(prob_up=0.65, bars_available=40, calibration_brier=-0.1)),
        ("8_bool_ece", dict(prob_up=0.65, bars_available=40, calibration_ece=True)),
        ("8_str_ece", dict(prob_up=0.65, bars_available=40, calibration_ece="bad")),
        ("9_incomplete_candle", dict(prob_up=0.65, bars_available=40, candle_complete=False)),
        ("9_invalid_candles", dict(prob_up=0.65, bars_available=40, candles_valid=False)),
        ("10_invalid_ev_str", dict(prob_up=0.65, bars_available=40, expected_value="bad")),
        ("10_bool_ev", dict(prob_up=0.65, bars_available=40, expected_value=True)),
    ],
)
def test_cycle20_smart_abstention_handles_all_invalid_inputs_fail_closed(case_name, kwargs):
    """Nenhuma entrada inválida deve lançar exceção nem aprovar sinal."""
    res = evaluate_smart_abstention(**kwargs)
    assert res["should_abstain"] is True, f"{case_name} deveria abster"
    assert res["decision"] == "AGUARDAR", f"{case_name} deveria retornar AGUARDAR"
    assert len(res["triggers"]) >= 1


def test_cycle20_integrated_engines_rejects_bad_candles_timestamps_and_delay():
    """evaluate_integrated_engines falha fechado sem exceções em timestamps negativos/fora de ordem, OHLC inválido e atraso negativo."""
    base_ts = np.array([1_700_000_000_000 + i * 60_000 for i in range(5)], dtype=np.int64)
    o = np.array([100.0, 101.0, 102.0, 103.0, 104.0])
    h = np.array([101.0, 102.0, 103.0, 104.0, 105.0])
    l = np.array([99.0, 100.0, 101.0, 102.0, 103.0])
    c = np.array([100.5, 101.5, 102.5, 103.5, 104.5])

    # Timestamp negativo
    neg_ts = base_ts.copy()
    neg_ts[0] = -60_000
    r1 = evaluate_integrated_engines(timeframe="M1", open_time_ms=neg_ts, open_=o, high=h, low=l, close=c, ai_prob_up=0.65)
    assert r1["decision"] == "AGUARDAR" and r1["allow"] is False

    # OHLC geometria inválida (high < close)
    bad_h = h.copy()
    bad_h[2] = 90.0
    r2 = evaluate_integrated_engines(timeframe="M1", open_time_ms=base_ts, open_=o, high=bad_h, low=l, close=c, ai_prob_up=0.65)
    assert r2["decision"] == "AGUARDAR" and r2["allow"] is False and r2["reason"] == "INVALID_OHLC_GEOMETRY"

    # Atraso negativo / string inválida / NaN
    for bad_delay in (-5, "abc", float("nan"), True):
        r3 = evaluate_integrated_engines(
            timeframe="M1", open_time_ms=base_ts, open_=o, high=h, low=l, close=c,
            ai_prob_up=0.65, feed_delay_ms=bad_delay,
        )
        assert r3["decision"] == "AGUARDAR" and r3["allow"] is False

    # Probabilidade string inválida / horizon booleano
    r4 = evaluate_integrated_engines(timeframe="M1", open_time_ms=base_ts, open_=o, high=h, low=l, close=c, ai_prob_up="not-a-float")
    assert r4["decision"] == "AGUARDAR" and r4["allow"] is False
    r5 = evaluate_integrated_engines(timeframe="M1", open_time_ms=base_ts, open_=o, high=h, low=l, close=c, ai_prob_up=0.65, horizon=True)
    assert r5["decision"] == "AGUARDAR" and r5["allow"] is False


def test_cycle20_directional_probability_and_ev80_coherence_compra_and_venda():
    """Garante p_dir=p_up em COMPRA, p_dir=p_down em VENDA e EV80=0.80*p_dir-(1-p_dir)."""
    # COMPRA coerente
    c_ok = compute_directional_probability_and_ev80(p_up=0.62, p_down=0.38, direction="COMPRA")
    assert c_ok["valid"] is True
    assert c_ok["directional_probability"] == pytest.approx(0.62, abs=1e-6)
    assert c_ok["ev80"] == pytest.approx(0.62 * 0.80 - 0.38, abs=1e-6)

    # VENDA coerente (p_up=0.38, p_down=0.62 -> p_dir deve ser 0.62, NÃO 0.38!)
    v_ok = compute_directional_probability_and_ev80(p_up=0.38, p_down=0.62, direction="VENDA")
    assert v_ok["valid"] is True
    assert v_ok["directional_probability"] == pytest.approx(0.62, abs=1e-6)
    assert v_ok["ev80"] == pytest.approx(0.62 * 0.80 - 0.38, abs=1e-6)
    assert v_ok["ev80"] > 0.0

    # VENDA via evaluate_smart_abstention deve usar p_down=0.62 e aprovar quando todos filtros passam
    ab_v = evaluate_smart_abstention(
        prob_up=0.38,
        prob_down=0.62,
        direction="VENDA",
        bars_available=40,
        calibration_brier=0.22,
        calibration_ece=0.02,
        expected_value=v_ok["ev80"],
        horizon_has_edge=True,
    )
    assert ab_v["should_abstain"] is False
    assert ab_v["decision"] == "VENDA"
    assert ab_v["directional_probability"] == pytest.approx(0.62, abs=1e-6)
    assert ab_v["ev80"] == pytest.approx(0.116, abs=1e-6)

    # Contradição: VENDA com p_up=0.62, p_down=0.38 deve ser rejeitada
    v_bad = compute_directional_probability_and_ev80(p_up=0.62, p_down=0.38, direction="VENDA")
    assert v_bad["valid"] is False
    assert v_bad["error"] == "CONTRADICTORY_DIRECTION_PROBABILITY"


# =====================================================================
# CICLO 23 — CONSISTÊNCIA DE 8 ELOS DA CADEIA PROSPECTIVA E TRAVAS
# =====================================================================

def test_cycle23_prospective_chain_8_link_consistency_and_tamper_detection():
    """Valida os 8 elos ponta a ponta (LOSS -> auditoria de 17 campos -> 4 buckets -> real_operations=[])."""
    assert REAL_ORDERS_LIMIT == 0
    assert LIVE_EXECUTION_MODE == "DISABLED"
    assert HOLDOUT_STATUS == "FROZEN_AND_UNTOUCHED"
    assert LIVE_COLLECTION_ENABLED is False

    entry_candle = {
        "open_time_ms": 1_700_000_100_000,
        "open": 100.0,
        "high": 101.0,
        "low": 99.5,
        "close": 100.5,
        "complete": True,
        "integrity_ok": True,
        "source": "LIVE_WS",
    }
    expiry_candle = {
        "open_time_ms": 1_700_000_400_000,
        "open": 100.5,
        "high": 100.6,
        "low": 99.0,
        "close": 99.4,  # COMPRA com saída abaixo da entrada => LOSS
        "complete": True,
        "integrity_ok": True,
        "source": "LIVE_WS",
    }
    orig_dec = {"symbol": "EURUSD.OTC", "signal": "COMPRA", "p_up": 0.62, "p_down": 0.38}
    final_dec = {
        "symbol": "EURUSD.OTC",
        "signal": "COMPRA",
        "approved": True,
        "real_orders": 0,
        "live_execution": False,
        "block_reason": None,
    }
    abst_ok = {"should_abstain": False, "triggers": [], "primary_trigger": None}
    prosp = build_prospective_observation_record(
        decision_id="obs-c23-1",
        symbol="EURUSD.OTC",
        timeframe="5m",
        direction="COMPRA",
        probability=0.62,
        indicators={"p_up": 0.62, "p_down": 0.38, "ev80": 0.116},
        model_version="c23-cert",
        timestamp_ms=1_700_000_100_000,
        candle_source="LIVE_WS",
        integrity={"candle_complete": True, "integrity_ok": True},
        expected_expiry_ms=1_700_000_400_000,
        validated_outcome="LOSS",
        bucket="OBSERVED_SIGNAL",
    ).to_dict()

    loss_audit = build_individual_loss_audit(
        {
            "decision_id": "obs-c23-1",
            "symbol": "EURUSD.OTC",
            "timeframe": "5m",
            "direction": "COMPRA",
            "result": "LOSS",
            "entry_price": 100.5,
            "exit_price": 99.4,
            "decision_time_ms": 1_700_000_100_000,
            "expiry_time_ms": 1_700_000_400_000,
            "probability": 0.62,
            "candle_source": "LIVE_WS",
            "candle_complete": True,
            "integrity_ok": True,
        }
    ).to_dict()
    for f in INDIVIDUAL_LOSS_AUDIT_FIELDS:
        assert f in loss_audit

    check = verify_prospective_chain_consistency(
        original_decision=orig_dec,
        final_decision=final_dec,
        abstention_audit=abst_ok,
        prospective_observation=prosp,
        entry_candle=entry_candle,
        expiry_candle=expiry_candle,
        validated_outcome="LOSS",
        individual_loss_audit=loss_audit,
    )
    assert check["consistent"] is True
    assert check["violations"] == []
    assert tuple(check["checked_links"]) == PROSPECTIVE_CHAIN_LINKS

    # Separação em 4 buckets confirma zero operações reais
    buckets = separate_signal_and_execution_buckets([prosp])
    assert buckets["governance"]["governance_ok"] is True
    assert buckets["counts"]["real_operations"] == 0
    assert buckets["real_operations"] == []

    # Adulteração 1: bypass de abstenção (should_abstain=True mas signal=COMPRA)
    bad_bypass = verify_prospective_chain_consistency(
        original_decision=orig_dec,
        final_decision=final_dec,
        abstention_audit={"should_abstain": True, "triggers": ["POOR_CALIBRATION"], "primary_trigger": "POOR_CALIBRATION"},
        prospective_observation=prosp,
        entry_candle=entry_candle,
        expiry_candle=expiry_candle,
        validated_outcome="LOSS",
        individual_loss_audit=loss_audit,
    )
    assert bad_bypass["consistent"] is False
    assert "LINK2_ABSTENTION_BYPASS_SIGNAL_NOT_AGUARDAR" in bad_bypass["violations"]

    # Adulteração 2: marcar observação como operação real
    bad_real = dict(prosp)
    bad_real["is_real_execution"] = True
    check_real = verify_prospective_chain_consistency(
        original_decision=orig_dec,
        final_decision=final_dec,
        abstention_audit=abst_ok,
        prospective_observation=bad_real,
        entry_candle=entry_candle,
        expiry_candle=expiry_candle,
        validated_outcome="LOSS",
        individual_loss_audit=loss_audit,
    )
    assert check_real["consistent"] is False
    assert "LINK4_MARKED_AS_REAL_EXECUTION" in check_real["violations"]

    # Adulteração 3: resultado WIN quando preço caiu em COMPRA + expiry BACKFILL
    bad_exp = dict(expiry_candle)
    bad_exp["source"] = "BACKFILL"
    bad_prosp = dict(prosp)
    bad_prosp["validated_outcome"] = "WIN"
    check_price = verify_prospective_chain_consistency(
        original_decision=orig_dec,
        final_decision=final_dec,
        abstention_audit=abst_ok,
        prospective_observation=bad_prosp,
        entry_candle=entry_candle,
        expiry_candle=bad_exp,
        validated_outcome="WIN",
        individual_loss_audit=None,
    )
    assert check_price["consistent"] is False
    assert "LINK6_EXPIRY_NOT_LIVE_WS" in check_price["violations"]
    assert any(v.startswith("LINK7_OUTCOME_PRICE_MISMATCH") for v in check_price["violations"])
