"""Suíte de auditoria independente e prontidão prospectiva (Ciclos 11–13 — TITAN VISION AI).

Cobre:
- Seção 4: dados incompletos, inconsistentes e contraditórios em loss_analyzer.py
- Seção 5: todos os 11 cenários obrigatórios de liquidação M1 LIVE_WS em filter_monitor.py
- Seção 6: persistência atômica, decision_id duplicado/booleano, concorrência, rollback e recuperação em store.py
- Seção 7: grafo dos 14 motores, não-duplicação volatilidade/momentum, ordem temporal e fail-closed em engine_pipeline.py
- Seção 10: contrato prospectivo de 12 campos e separação rigorosa em 4 níveis (REAL_ORDERS=0)
"""

from __future__ import annotations

import math
import shutil
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest

from app.engine_pipeline import ENGINE_DEPENDENCY_GRAPH, evaluate_integrated_engines
from app.filter_monitor import (
    record_filter_observation,
    settle_due_filter_observations_detailed,
)
from app.loss_analyzer import (
    INDIVIDUAL_LOSS_AUDIT_FIELDS,
    audit_individual_losses,
    build_individual_loss_audit,
)
from app.prospective_observation import (
    HOLDOUT_STATUS,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION_MODE,
    PROSPECTIVE_OBSERVATION_FIELDS,
    REAL_ORDERS_LIMIT,
    build_prospective_observation_record,
    separate_signal_and_execution_buckets,
)
from app.store import Store


def _candle(
    *,
    symbol: str = "BTCUSDT.OTC",
    interval: str = "1m",
    source: str = "LIVE_WS",
    complete: bool = True,
    integrity_ok: bool = True,
    open_time_ms: int = 1_700_000_060_000,
    received_at_ms: int = 1_700_000_121_000,
    close: float = 101.0,
    open_: float | None = 100.0,
    high: float | None = 102.0,
    low: float | None = 99.0,
):
    return SimpleNamespace(
        symbol=symbol,
        interval=interval,
        source=source,
        complete=complete,
        integrity_ok=integrity_ok,
        open_time_ms=open_time_ms,
        received_at_ms=received_at_ms,
        close=close,
        open=open_,
        high=high,
        low=low,
    )


def _insert_pending_obs(
    store: Store,
    *,
    symbol: str = "BTCUSDT.OTC",
    timeframe: str = "1m",
    direction: str = "COMPRA",
    entry_close: float = 100.0,
    decided_at_ms: int = 1_700_000_060_000,
) -> int:
    obs_id = record_filter_observation(
        store,
        symbol=symbol,
        timeframe=timeframe,
        stage="OBSERVATION_ONLY",
        direction=direction,
        entry_close=entry_close,
        decided_at_ms=decided_at_ms,
        veto_reason="",
        meta_label_score=0.62,
        regime_state="TREND_LOW_VOL",
        cert_positive=True,
        cert_expectancy=0.01,
        mtf_score=0.5,
        horizon=1,
    )
    assert obs_id is not None
    return int(obs_id)


# ---------------------------------------------------------------------------
# Seção 4 — Auditoria individual de LOSS com dados incompletos/contraditórios
# ---------------------------------------------------------------------------

def test_section4_loss_audit_incomplete_inconsistent_and_contradictory():
    # 1. Registro completamente incompleto (nunca fabrica valores)
    incomplete = build_individual_loss_audit({"confirmed_outcome": "LOSS"}).to_dict()
    for field in INDIVIDUAL_LOSS_AUDIT_FIELDS:
        assert field in incomplete
    assert incomplete["decision_id"] is None
    assert incomplete["entry_price"] is None
    assert incomplete["exit_price"] is None
    assert incomplete["symbol"] == "INDISPONIVEL"
    assert incomplete["is_real_execution"] is False
    assert all(h["causality_proven"] is False for h in incomplete["hypotheses"])

    # 2. Registro contraditório e inconsistente:
    #    - decision_id booleano
    #    - entry_price negativo, exit_price NaN
    #    - expiry < decision_time
    #    - tentativa de rotular decisão como execução real
    bad_rec = build_individual_loss_audit({
        "decision_id": True,
        "symbol": "EURUSD.OTC",
        "timeframe": "5m",
        "direction": "COMPRA",
        "entry_price": -1.10,
        "exit_price": float("nan"),
        "decision_time_ms": 1_700_000_300_000,
        "expiry_time_ms": 1_700_000_000_000,
        "settlement_time_ms": 1_700_000_100_000,
        "confirmed_outcome": "LOSS",
        "is_real_execution": True,
    }).to_dict()
    assert bad_rec["decision_id"] is None
    assert bad_rec["entry_price"] is None
    assert bad_rec["exit_price"] is None
    assert bad_rec["is_real_execution"] is False
    assert "INVALID_DECISION_ID_BOOLEAN" in bad_rec["data_inconsistencies"]
    assert "INVALID_ENTRY_PRICE" in bad_rec["data_inconsistencies"]
    assert "INVALID_EXIT_PRICE" in bad_rec["data_inconsistencies"]
    assert "EXPIRY_BEFORE_DECISION" in bad_rec["data_inconsistencies"]
    assert "SETTLEMENT_BEFORE_DECISION" in bad_rec["data_inconsistencies"]
    assert "DECISION_MISLABELED_AS_REAL_EXECUTION" in bad_rec["data_inconsistencies"]

    # 3. Contradição direcional: COMPRA com exit_price > entry_price marcado como LOSS
    contradictory = build_individual_loss_audit({
        "decision_id": 999,
        "symbol": "BTCUSDT.OTC",
        "timeframe": "1m",
        "direction": "COMPRA",
        "entry_price": 100.0,
        "exit_price": 105.0,
        "confirmed_outcome": "LOSS",
    }).to_dict()
    assert "OUTCOME_CONTRADICTS_PRICE_DIRECTION" in contradictory["data_inconsistencies"]

    # 4. audit_individual_losses ignora WIN/PENDING e preserva rastreamento individual
    batch = audit_individual_losses([
        {"decision_id": 1, "confirmed_outcome": "WIN"},
        {"decision_id": 2, "confirmed_outcome": "PENDING"},
        {"decision_id": 3, "symbol": "SOLUSDT.OTC", "timeframe": "15m", "direction": "VENDA", "entry_price": 100.0, "exit_price": 101.0, "confirmed_outcome": "LOSS"},
    ])
    assert batch["total_losses_audited"] == 1
    assert batch["records"][0]["decision_id"] == 3
    assert batch["records"][0]["is_real_execution"] is False


# ---------------------------------------------------------------------------
# Seção 5 — Todos os 11 cenários obrigatórios de liquidação M1 LIVE_WS
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "case_name,candles",
    [
        ("1_backfill", [_candle(source="BACKFILL")]),
        ("2_incomplete", [_candle(complete=False)]),
        ("3_delayed_late", [_candle(received_at_ms=1_700_000_120_000 + 180_000)]),
        ("4_wrong_symbol", [_candle(symbol="ETHUSDT.OTC")]),
        ("5_wrong_timestamp", [_candle(open_time_ms=1_700_000_000_000, received_at_ms=1_700_000_061_000)]),
        ("6_future_candle_after_expiry", [_candle(open_time_ms=1_700_000_120_000, received_at_ms=1_700_000_181_000)]),
        ("7_price_nan", [_candle(close=float("nan"))]),
        ("8_price_inf", [_candle(close=float("inf"))]),
        ("8b_price_neg_inf", [_candle(close=float("-inf"))]),
        ("9_price_zero", [_candle(close=0.0)]),
        ("9b_price_negative", [_candle(close=-5.0)]),
        ("9c_price_boolean", [_candle(close=True)]),  # type: ignore[arg-type]
        ("10_conflicting_timestamps", [_candle(close=101.0), _candle(close=99.5)]),
        ("11_missing_empty_data", []),
        ("12_partial_ohlc_nan", [_candle(open_=None, high=float("nan"), low=None)]),
        ("13_negative_timestamp", [_candle(open_time_ms=-60_000, received_at_ms=1_000)]),
    ],
)
def test_section5_all_11_live_ws_invariants_keep_pending(tmp_path, case_name, candles):
    store = Store(str(tmp_path / f"{case_name}.db"))
    try:
        obs_id = _insert_pending_obs(store)
        res = settle_due_filter_observations_detailed(
            store,
            symbol="BTCUSDT.OTC",
            exit_candles=candles,
            now_ms=1_700_000_240_000,
        )
        assert res["settled_count"] == 0, f"Cenário {case_name} não poderia liquidar!"
        assert obs_id in res["pending_reasons"]
        still_open = store.open_filter_observations(symbol="BTCUSDT.OTC")
        assert len(still_open) == 1
        assert still_open[0]["result"] is None
    finally:
        store.close()


def test_section5_invalid_entry_or_direction_stays_pending_without_crashing(tmp_path):
    store = Store(str(tmp_path / "invalid_obs.db"))
    try:
        # Insere observação com direção AGUARDAR diretamente para testar guarda defensiva
        with store._lock:
            store._conn.execute(
                """INSERT INTO filter_observations (
                    symbol, timeframe, stage, direction, entry_close, decided_at_ms, bucket_ms, horizon, due_at_ms
                ) VALUES (?,?,?,?,?,?,?,?,?)""",
                ("BTCUSDT.OTC", "1m", "OBSERVATION_ONLY", "AGUARDAR", 100.0, 1_700_000_060_000, 1_700_000_060_000, 1, 1_700_000_120_000),
            )
            store._conn.commit()
        res = settle_due_filter_observations_detailed(
            store,
            symbol="BTCUSDT.OTC",
            exit_candles=[_candle(close=101.0)],
            now_ms=1_700_000_240_000,
        )
        assert res["settled_count"] == 0
        assert "INVALID_DIRECTION" in res["pending_reasons"].values()
    finally:
        store.close()


# ---------------------------------------------------------------------------
# Seção 6 — Persistência atômica, concorrência, rollback e recuperação
# ---------------------------------------------------------------------------

def test_section6_store_boolean_decision_id_concurrency_rollback_and_recovery(tmp_path):
    db_path = tmp_path / "sec6.db"
    store = Store(str(db_path))
    try:
        store.ensure_account()
        acc = store.account()
        base_fields = {
            "balance": acc["balance"],
            "peak": acc["peak"],
            "stake": 10.0,
            "consecutive_losses": 0,
            "status": "ATIVO",
            "wins": 0,
            "losses": 0,
            "ties": 0,
            "hypothetical_payout": 0.80,
            "day_key": "2026-12-25",
            "day_pnl": 0.0,
            "reserved": 10.0,
            "exposure": 10.0,
            "last_was_loss": 0,
        }
        trade_base = {
            "symbol": "BTCUSDT.OTC",
            "direction": "COMPRA",
            "stake": 10.0,
            "payout_source": "HYPOTHETICAL_80",
            "payout_rate": 0.80,
            "opened_at_ms": 1_700_000_060_000,
            "horizon": 1,
            "entry_close": 100.0,
        }

        # 1. Rejeita decision_id booleano com rollback integral
        with pytest.raises(ValueError, match="booleano"):
            store.open_paper_trade_atomic({**trade_base, "decision_id": True}, base_fields, {"test": "bool"})
        assert store.account()["reserved"] == acc["reserved"]

        # 2. Concorrência multithread com mesmo decision_id: somente 1 abertura e 1 reserva
        def _try_open(_i: int):
            try:
                return store.open_paper_trade_atomic({**trade_base, "decision_id": 777}, base_fields, {"k": _i})
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(_try_open, range(6)))
        opened_ids = [r for r in results if r is not None]
        assert len(opened_ids) == 1
        assert store.account()["reserved"] == 10.0

        # 3. Liquidação única sob concorrência
        settled_fields = {**base_fields, "balance": acc["balance"] + 8.0, "wins": 1, "reserved": 0.0, "exposure": 0.0}
        def _try_settle(_i: int):
            try:
                store.settle_paper_trade_atomic(
                    opened_ids[0], "WIN", 8.0, acc["balance"] + 8.0, 1_700_000_120_000, settled_fields, {"s": _i}
                )
                return True
            except Exception:
                return False

        with ThreadPoolExecutor(max_workers=6) as pool:
            settle_res = list(pool.map(_try_settle, range(6)))
        assert sum(1 for x in settle_res if x) == 1

        # 4. Backup e recuperação após reinicialização
        backup_path = tmp_path / "sec6_backup.db"
        store.close()
        shutil.copy2(db_path, backup_path)
        recovered = Store(str(backup_path))
        try:
            rec_acc = recovered.account()
            assert rec_acc["wins"] == 1
            assert rec_acc["reserved"] == 0.0
            assert math.isclose(rec_acc["balance"], acc["balance"] + 8.0, rel_tol=1e-9)
        finally:
            recovered.close()
    finally:
        try:
            store.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Seção 7 — Auditoria dos 14 motores (fail-closed e não-duplicação)
# ---------------------------------------------------------------------------

def test_section7_engine_pipeline_invariants_and_out_of_order_guard():
    assert len(ENGINE_DEPENDENCY_GRAPH) == 14
    assert "2_momentum" not in ENGINE_DEPENDENCY_GRAPH["3_volatility_context"]

    # Candles vazios -> AGUARDAR
    res_empty = evaluate_integrated_engines(
        timeframe="5m",
        open_time_ms=np.array([], dtype=np.int64),
        open_=np.array([], dtype=float),
        high=np.array([], dtype=float),
        low=np.array([], dtype=float),
        close=np.array([], dtype=float),
        ai_prob_up=0.65,
    )
    assert res_empty["decision"] == "AGUARDAR"
    assert res_empty["reason"] == "INSUFFICIENT_CANDLES"

    # Candles fora de ordem temporal -> AGUARDAR (previne vazamento temporal)
    t_bad = np.array([1_700_000_000_000, 1_700_000_300_000, 1_700_000_120_000], dtype=np.int64)
    p = np.array([100.0, 101.0, 102.0], dtype=float)
    res_ooo = evaluate_integrated_engines(
        timeframe="5m",
        open_time_ms=t_bad,
        open_=p,
        high=p + 0.5,
        low=p - 0.5,
        close=p,
        ai_prob_up=0.65,
    )
    assert res_ooo["decision"] == "AGUARDAR"
    assert res_ooo["reason"] == "OUT_OF_ORDER_CANDLES"

    # meta_label_score booleano -> AGUARDAR
    t_ok = np.array([1_700_000_000_000, 1_700_000_300_000, 1_700_000_600_000], dtype=np.int64)
    res_bool = evaluate_integrated_engines(
        timeframe="5m",
        open_time_ms=t_ok,
        open_=p,
        high=p + 0.5,
        low=p - 0.5,
        close=p,
        ai_prob_up=0.65,
        meta_label_score=True,  # type: ignore[arg-type]
    )
    assert res_bool["decision"] == "AGUARDAR"
    assert res_bool["reason"] == "INVALID_META_LABEL_SCORE"


# ---------------------------------------------------------------------------
# Seção 10 — Ciclo 12: Contrato prospectivo de 12 campos + separação em 4 níveis
# ---------------------------------------------------------------------------

def test_section10_prospective_observation_contract_and_4way_separation():
    assert len(PROSPECTIVE_OBSERVATION_FIELDS) == 12
    assert LIVE_COLLECTION_ENABLED is False
    assert REAL_ORDERS_LIMIT == 0
    assert LIVE_EXECUTION_MODE == "DISABLED"
    assert HOLDOUT_STATUS == "FROZEN_AND_UNTOUCHED"

    obs = build_prospective_observation_record(
        decision_id="obs-1001",
        symbol="BTCUSDT.OTC",
        timeframe="15m",
        direction="COMPRA",
        probability=0.58,
        indicators={"rsi": 54.2, "atr_ratio": 1.1},
        model_version="titan-c12-draft",
        timestamp_ms=1_700_000_060_000,
        candle_source="LIVE_WS",
        integrity={"candle_complete": True, "integrity_ok": True},
        expected_expiry_ms=1_700_000_960_000,
        validated_outcome="PENDING",
        bucket="OBSERVED_SIGNAL",
    ).to_dict()
    for field in PROSPECTIVE_OBSERVATION_FIELDS:
        assert field in obs
    assert obs["is_real_execution"] is False
    assert obs["real_orders"] == 0

    # BACKFILL nunca pode gerar validated_outcome diferente de PENDING
    with pytest.raises(ValueError, match="LIVE_WS"):
        build_prospective_observation_record(
            decision_id="obs-1002",
            symbol="BTCUSDT.OTC",
            timeframe="15m",
            direction="COMPRA",
            probability=0.60,
            indicators={},
            model_version="titan-c12-draft",
            timestamp_ms=1_700_000_060_000,
            candle_source="BACKFILL",
            integrity={"candle_complete": True, "integrity_ok": True},
            expected_expiry_ms=1_700_000_960_000,
            validated_outcome="WIN",
        )

    blocked = build_prospective_observation_record(
        decision_id="blk-2001",
        symbol="EURUSD.OTC",
        timeframe="5m",
        direction="AGUARDAR",
        probability=0.505,
        indicators={},
        model_version="titan-c12-draft",
        timestamp_ms=1_700_000_060_000,
        candle_source="LIVE_WS",
        integrity={"candle_complete": True, "integrity_ok": True},
        expected_expiry_ms=1_700_000_360_000,
        bucket="BLOCKED_DECISION",
    ).to_dict()

    paper = build_prospective_observation_record(
        decision_id="pap-3001",
        symbol="USDJPY.OTC",
        timeframe="15m",
        direction="VENDA",
        probability=0.61,
        indicators={},
        model_version="titan-c12-draft",
        timestamp_ms=1_700_000_060_000,
        candle_source="LIVE_WS",
        integrity={"candle_complete": True, "integrity_ok": True},
        expected_expiry_ms=1_700_000_960_000,
        validated_outcome="WIN",
        bucket="PAPER_OPERATION",
    ).to_dict()

    sep = separate_signal_and_execution_buckets([obs, blocked, paper])
    assert sep["counts"] == {
        "observed_signals": 1,
        "blocked_decisions": 1,
        "paper_operations": 1,
        "real_operations": 0,
    }
    assert sep["governance"]["governance_ok"] is True
    assert sep["governance"]["REAL_ORDERS"] == 0
    assert sep["governance"]["live_collection_enabled"] is False

    # Injeção indevida de operação real aciona violação de governança
    sep_viol = separate_signal_and_execution_buckets([obs, {"decision_id": "real-1", "is_real_execution": True}])
    assert sep_viol["counts"]["real_operations"] == 1
    assert sep_viol["governance"]["governance_ok"] is False
    assert len(sep_viol["governance"]["violations"]) == 1
