"""Testes de integridade, auditoria de LOSS, observação exata e persistência (Ciclos 5–10)."""

from __future__ import annotations

import math
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from app.engine_pipeline import ENGINE_DEPENDENCY_GRAPH, evaluate_integrated_engines
from app.filter_monitor import (
    build_filter_monitor_report,
    record_filter_observation,
    settle_due_filter_observations,
    settle_due_filter_observations_detailed,
)
from app.loss_analyzer import (
    INDIVIDUAL_LOSS_AUDIT_FIELDS,
    SECTION6_FAILURE_HYPOTHESES,
    audit_individual_losses,
    build_individual_loss_audit,
)
from app.store import Store


def _make_m1_candle(
    *,
    symbol: str = "BTCUSDT.OTC",
    interval: str = "1m",
    open_time_ms: int = 1_797_000_000_000,
    open_p: float = 100.0,
    high_p: float | None = None,
    low_p: float | None = None,
    close_p: float = 100.5,
    source: str = "LIVE_WS",
    complete: bool = True,
    integrity_ok: bool = True,
    received_lag_ms: int = 500,
):
    close_at_ms = open_time_ms + 60_000
    if isinstance(close_p, (int, float)) and not isinstance(close_p, bool) and math.isfinite(close_p) and close_p > 0:
        if high_p is None:
            high_p = max(open_p, float(close_p)) + 0.5
        if low_p is None:
            low_p = max(0.01, min(open_p, float(close_p)) - 0.5)
    else:
        high_p = 101.0 if high_p is None else high_p
        low_p = 99.0 if low_p is None else low_p
    return SimpleNamespace(
        symbol=symbol,
        interval=interval,
        open_time_ms=open_time_ms,
        open=open_p,
        high=high_p,
        low=low_p,
        close=close_p,
        source=source,
        complete=complete,
        integrity_ok=integrity_ok,
        received_at_ms=close_at_ms + received_lag_ms,
    )


def test_individual_loss_audit_records_all_17_fields_and_never_declares_unproven_causality():
    obs = {
        "decision_id": 901,
        "symbol": "BTCUSDT.OTC",
        "timeframe": "1m",
        "direction": "COMPRA",
        "entry_close": 100.0,
        "exit_close": 99.2,
        "decided_at_ms": 1_797_000_000_000,
        "due_at_ms": 1_797_000_060_000,
        "settled_at_ms": 1_797_000_070_000,
        "candle_source": "LIVE_WS",
        "integrity_continuity": {
            "candle_complete": False,
            "integrity_ok": True,
            "data_gap": True,
            "out_of_order": True,
        },
        "feed_age_ms": 4_500,
        "market_regime": "SIDEWAYS_HIGH_VOL",
        "indicators_used": ["ema20", "rsi14", "atr14"],
        "engine_directions": {"trend": "COMPRA", "momentum": "VENDA"},
        "model_version": "titan-cycle5-test",
        "confirmed_outcome": "LOSS",
        "false_breakout": True,
        "prob_up": 0.68,
        "atr_ratio": 2.6,
    }
    audit = build_individual_loss_audit(obs)
    payload = audit.to_dict()

    for field in INDIVIDUAL_LOSS_AUDIT_FIELDS:
        assert field in payload, f"Campo obrigatório ausente: {field}"

    assert payload["decision_id"] == 901
    assert payload["symbol"] == "BTCUSDT.OTC"
    assert payload["timeframe"] == "1m"
    assert payload["direction"] == "COMPRA"
    assert payload["entry_price"] == 100.0
    assert payload["exit_price"] == 99.2
    assert payload["candle_source"] == "LIVE_WS"
    assert payload["confirmed_outcome"] == "LOSS"

    codes = {h["code"] for h in payload["hypotheses"]}
    assert codes == set(SECTION6_FAILURE_HYPOTHESES)
    assert all(h["causality_proven"] is False for h in payload["hypotheses"])
    assert all(bool(h["evidence"]) for h in payload["hypotheses"])


def test_individual_loss_audit_handles_missing_fields_without_fabrication():
    audit = build_individual_loss_audit({"id": 7, "symbol": "USDJPY.OTC", "result": "LOSS"})
    d = audit.to_dict()
    assert d["decision_id"] == 7
    assert d["entry_price"] is None
    assert d["exit_price"] is None
    assert d["feed_age_ms"] is None
    assert d["candle_source"] == "UNKNOWN"
    assert d["market_regime"] == "INDISPONIVEL"
    assert all(h["causality_proven"] is False for h in d["hypotheses"])

    summary = audit_individual_losses([
        {"id": 1, "symbol": "BTCUSDT.OTC", "timeframe": "1m", "result": "WIN"},
        {"id": 2, "symbol": "BTCUSDT.OTC", "timeframe": "1m", "result": "LOSS", "entry_close": 100.0, "exit_close": 99.5, "direction": "COMPRA"},
        {"id": 3, "symbol": "USDJPY.OTC", "timeframe": "5m", "result": "PENDING"},
    ])
    assert summary["total_losses_audited"] == 1
    assert summary["by_symbol"] == {"BTCUSDT.OTC": 1}
    assert summary["by_timeframe"] == {"1m": 1}


@pytest.mark.parametrize("timeframe,bar_ms", [("1m", 60_000), ("5m", 300_000), ("15m", 900_000)])
def test_observation_settles_only_with_exact_m1_live_ws_candle_and_never_uses_later_candle(tmp_path, timeframe, bar_ms):
    store = Store(tmp_path / f"obs_{timeframe}.db")
    try:
        decided_at = 1_797_000_000_000
        due_at = decided_at + bar_ms
        obs_id = record_filter_observation(
            store,
            decided_at_ms=decided_at,
            symbol="BTCUSDT.OTC",
            timeframe=timeframe,
            direction="COMPRA",
            stage="OBSERVATION_ONLY",
            veto_reason=None,
            meta_label_score=0.61,
            mtf_score=0.40,
            regime_state="TREND_LOW_VOL",
            cert_positive=False,
            cert_expectancy=-0.05,
            entry_close=100.0,
            horizon=1,
        )
        assert obs_id is not None

        later_candle = _make_m1_candle(open_time_ms=due_at, close_p=102.0)
        detail_later = settle_due_filter_observations_detailed(
            store,
            symbol="BTCUSDT.OTC",
            exit_candles=[later_candle],
            now_ms=due_at + 65_000,
            timeframe=timeframe,
        )
        assert detail_later["settled_count"] == 0
        assert detail_later["pending_reasons"][obs_id] == "MISSING_EXACT_LIVE_WS_CANDLE"
        assert len(store.open_filter_observations("BTCUSDT.OTC")) == 1

        exact_candle = _make_m1_candle(open_time_ms=due_at - 60_000, close_p=101.25)
        detail_exact = settle_due_filter_observations_detailed(
            store,
            symbol="BTCUSDT.OTC",
            exit_candles=[exact_candle],
            now_ms=due_at + 1_000,
            timeframe=timeframe,
        )
        assert detail_exact["settled_count"] == 1
        assert len(store.open_filter_observations("BTCUSDT.OTC")) == 0
        rows = store.filter_observations(limit=10)
        assert rows[0]["result"] == "WIN"
        assert rows[0]["exit_close"] == pytest.approx(101.25)
    finally:
        store.close()


def test_observation_rejects_backfill_incomplete_bad_ohlc_wrong_symbol_nonfinite_and_conflicting(tmp_path):
    store = Store(tmp_path / "obs_invariants.db")
    try:
        decided_at = 1_797_000_000_000
        due_at = decided_at + 60_000
        obs_id = record_filter_observation(
            store,
            decided_at_ms=decided_at,
            symbol="USDJPY.OTC",
            timeframe="1m",
            direction="VENDA",
            stage="OBSERVATION_ONLY",
            veto_reason=None,
            meta_label_score=0.58,
            mtf_score=-0.35,
            regime_state="TREND_LOW_VOL",
            cert_positive=False,
            cert_expectancy=-0.04,
            entry_close=150.0,
            horizon=1,
        )
        assert obs_id is not None

        bad_candles = [
            _make_m1_candle(symbol="USDJPY.OTC", open_time_ms=decided_at, source="BACKFILL", close_p=149.5),
            _make_m1_candle(symbol="USDJPY.OTC", open_time_ms=decided_at, complete=False, close_p=149.5),
            _make_m1_candle(symbol="USDJPY.OTC", open_time_ms=decided_at, integrity_ok=False, close_p=149.5),
            _make_m1_candle(symbol="USDJPY.OTC", open_time_ms=decided_at, open_p=150.0, high_p=149.0, low_p=148.0, close_p=149.5),
            _make_m1_candle(symbol="BTCUSDT.OTC", open_time_ms=decided_at, close_p=149.5),
            _make_m1_candle(symbol="USDJPY.OTC", open_time_ms=decided_at, close_p=math.nan),
            _make_m1_candle(symbol="USDJPY.OTC", open_time_ms=decided_at, close_p=-1.0),
            _make_m1_candle(symbol="USDJPY.OTC", open_time_ms=decided_at, close_p=True),
        ]
        detail_bad = settle_due_filter_observations_detailed(
            store,
            symbol="USDJPY.OTC",
            exit_candles=bad_candles,
            now_ms=due_at + 1_000,
        )
        assert detail_bad["settled_count"] == 0
        assert detail_bad["pending_reasons"][obs_id] == "MISSING_EXACT_LIVE_WS_CANDLE"
        assert len(detail_bad["rejected_candles"]) == len(bad_candles)

        c1 = _make_m1_candle(symbol="USDJPY.OTC", open_time_ms=decided_at, open_p=150.0, high_p=150.5, low_p=149.0, close_p=149.5)
        c2 = _make_m1_candle(symbol="USDJPY.OTC", open_time_ms=decided_at, open_p=150.0, high_p=150.5, low_p=149.0, close_p=149.8)
        detail_conflict = settle_due_filter_observations_detailed(
            store,
            symbol="USDJPY.OTC",
            exit_candles=[c1, c2],
            now_ms=due_at + 1_000,
        )
        assert detail_conflict["settled_count"] == 0
        assert detail_conflict["pending_reasons"][obs_id] == "CONFLICTING_TIMESTAMPS"

        report = build_filter_monitor_report(store)
        assert report["observation_metrics"]["is_real_execution"] is False
        assert report["observation_metrics"]["real_orders"] == 0
        assert report["executed_trade_metrics"]["real_orders"] == 0
        assert report["observation_metrics"]["observation_only"]["pending"] == 1
        assert report["executed_trade_metrics"]["paper_entered"]["trades"] == 0
    finally:
        store.close()


def test_volatility_engine_is_context_only_and_never_directional_vote():
    assert "3_volatility_context" in ENGINE_DEPENDENCY_GRAPH
    assert "2_momentum" not in ENGINE_DEPENDENCY_GRAPH["3_volatility_context"]
    assert "3_volatility_context" not in ENGINE_DEPENDENCY_GRAPH["2_momentum"]

    n = 40
    t = np.array([1_797_000_000_000 + i * 60_000 for i in range(n)], dtype=np.int64)
    o = np.array([100.0 + i * 0.05 for i in range(n)], dtype=np.float64)
    h = o + 0.3
    l = o - 0.2
    c = o + 0.1
    res = evaluate_integrated_engines(
        timeframe="1m",
        open_time_ms=t,
        open_=o,
        high=h,
        low=l,
        close=c,
        ai_prob_up=0.58,
        meta_label_score=0.60,
    )
    vol_stage = res["trace"]["stages"]["3_volatility_context"]
    assert "direction" not in vol_stage
    assert "vote" not in vol_stage


def _paper_account_fields(store: Store, **overrides) -> dict:
    acc = dict(store.account())
    acc.update(overrides)
    return acc


def test_persistence_atomic_rollback_duplicate_guard_concurrency_and_restart_recovery(tmp_path):
    db_path = tmp_path / "titan_persistence.db"
    store = Store(db_path)
    try:
        store.ensure_account()
        acc0 = store.account()
        stake = float(acc0["stake"])

        with pytest.raises(ValueError):
            store.open_paper_trade_atomic(
                {
                    "decision_id": 101,
                    "symbol": "BTCUSDT.OTC",
                    "direction": "COMPRA",
                    "stake": stake,
                    "payout_source": "HYPOTHETICAL_80",
                    "payout_rate": 0.80,
                    "opened_at_ms": 1_797_000_000_000,
                    "horizon": 1,
                    "entry_close": 100.0,
                },
                _paper_account_fields(store, reserved=stake, exposure=stake),
                {"bad": float("nan")},
                expected_account=acc0,
            )
        assert store.account()["reserved"] == acc0["reserved"]
        assert store.open_trades() == []

        open_results: list[str] = []
        open_lock = threading.Lock()
        barrier = threading.Barrier(6)

        def _worker_open():
            barrier.wait()
            try:
                tid = store.open_paper_trade_atomic(
                    {
                        "decision_id": 202,
                        "symbol": "BTCUSDT.OTC",
                        "direction": "COMPRA",
                        "stake": stake,
                        "payout_source": "HYPOTHETICAL_80",
                        "payout_rate": 0.80,
                        "opened_at_ms": 1_797_000_060_000,
                        "horizon": 1,
                        "entry_close": 100.0,
                    },
                    _paper_account_fields(store, reserved=stake, exposure=stake),
                    {"symbol": "BTCUSDT.OTC", "decision_id": 202},
                )
                with open_lock:
                    open_results.append(f"OK:{tid}")
            except RuntimeError:
                with open_lock:
                    open_results.append("DUP_BLOCKED")

        threads = [threading.Thread(target=_worker_open) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        ok_opens = [r for r in open_results if r.startswith("OK:")]
        assert len(ok_opens) == 1
        assert open_results.count("DUP_BLOCKED") == 5
        trade_id = int(ok_opens[0].split(":")[1])

        settle_results: list[str] = []
        settle_lock = threading.Lock()
        settle_barrier = threading.Barrier(6)
        acc_after_open = store.account()
        new_balance = float(acc_after_open["balance"]) + stake * 0.80

        def _worker_settle():
            settle_barrier.wait()
            try:
                store.settle_paper_trade_atomic(
                    trade_id,
                    "WIN",
                    stake * 0.80,
                    new_balance,
                    1_797_000_120_000,
                    _paper_account_fields(
                        store,
                        balance=new_balance,
                        peak=max(float(acc_after_open["peak"]), new_balance),
                        wins=int(acc_after_open["wins"]) + 1,
                        reserved=0.0,
                        exposure=0.0,
                    ),
                    {"trade_id": trade_id, "result": "WIN"},
                )
                with settle_lock:
                    settle_results.append("SETTLED")
            except RuntimeError:
                with settle_lock:
                    settle_results.append("ALREADY_SETTLED")

        s_threads = [threading.Thread(target=_worker_settle) for _ in range(6)]
        for t in s_threads:
            t.start()
        for t in s_threads:
            t.join()

        assert settle_results.count("SETTLED") == 1
        assert settle_results.count("ALREADY_SETTLED") == 5

        obs_id = record_filter_observation(
            store,
            decided_at_ms=1_797_000_000_000,
            symbol="BTCUSDT.OTC",
            timeframe="1m",
            direction="COMPRA",
            stage="OBSERVATION_ONLY",
            veto_reason=None,
            meta_label_score=0.60,
            mtf_score=0.35,
            regime_state="TREND_LOW_VOL",
            cert_positive=False,
            cert_expectancy=-0.02,
            entry_close=100.0,
            horizon=1,
        )
        assert obs_id is not None
        exact = _make_m1_candle(open_time_ms=1_797_000_000_000, close_p=101.0)
        obs_settled_counts: list[int] = []
        obs_lock = threading.Lock()
        obs_barrier = threading.Barrier(4)

        def _worker_obs():
            obs_barrier.wait()
            c = settle_due_filter_observations(
                store,
                symbol="BTCUSDT.OTC",
                exit_candles=[exact],
                now_ms=1_797_000_061_000,
            )
            with obs_lock:
                obs_settled_counts.append(c)

        o_threads = [threading.Thread(target=_worker_obs) for _ in range(4)]
        for t in o_threads:
            t.start()
        for t in o_threads:
            t.join()
        assert sum(obs_settled_counts) == 1

        backup_info = store.backup_to(tmp_path / "backup.sqlite3")
        assert backup_info["integrity"] == "ok"
        assert backup_info["size_bytes"] > 0
    finally:
        store.close()

    reopened = Store(db_path)
    try:
        acc_re = reopened.account()
        assert acc_re["wins"] == 1
        assert acc_re["reserved"] == 0.0
        assert reopened.open_trades() == []
        assert reopened.filter_observation_count() == 1
        obs_rows = reopened.filter_observations(limit=5)
        assert obs_rows[0]["result"] == "WIN"
    finally:
        reopened.close()
