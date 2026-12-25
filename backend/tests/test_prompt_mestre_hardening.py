"""Testes de endurecimento do Prompt Mestre (Seções 4, 5, 6, 7 e 8)."""

from __future__ import annotations

import threading

from app.candles import Candle
from app.filter_monitor import (
    build_filter_monitor_report,
    record_filter_observation,
    settle_due_filter_observations,
)
from app.loss_analyzer import analyze_recorded_losses
from app.store import Store
from app.timeframe_guards import evaluate_timeframe_guard, volatility_context


def _make_bars(n: int = 25, *, bar_ms: int = 60_000, start_ms: int = 1_700_000_040_000, step: float = 0.5):
    bars = []
    px = 100.0
    for i in range(n):
        o = px
        c = px + step
        h = max(o, c) + 0.25
        l = min(o, c) - 0.25
        bars.append({
            "open_time_ms": start_ms + i * bar_ms,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "complete": True,
            "integrity_ok": True,
        })
        px = c
    return bars


def test_loss_analyzer_never_fabricates_autopsies_and_separates_ties():
    empty = analyze_recorded_losses([])
    assert empty["total_observations"] == 0
    assert empty["total_losses_analyzed"] == 0
    assert empty["loss_autopsies"] == []

    obs = [
        {"id": 1, "symbol": "BTCUSDT.OTC", "timeframe": "1m", "direction": "COMPRA", "stage": "ALLOWED", "result": "WIN", "entry_close": 100.0, "exit_close": 101.0, "decided_at_ms": 1_700_000_040_000, "due_at_ms": 1_700_000_100_000, "settled_at_ms": 1_700_000_100_000},
        {"id": 2, "symbol": "BTCUSDT.OTC", "timeframe": "1m", "direction": "COMPRA", "stage": "ALLOWED", "result": "TIE", "entry_close": 100.0, "exit_close": 100.0, "decided_at_ms": 1_700_000_100_000, "due_at_ms": 1_700_000_160_000, "settled_at_ms": 1_700_000_160_000},
        {"id": 3, "symbol": "ETHUSDT.OTC", "timeframe": "5m", "direction": "VENDA", "stage": "VETOED_META", "veto_reason": "META_VETO", "meta_label_score": 0.48, "mtf_score": 0.1, "regime_state": "CHOP", "cert_positive": 0, "result": "LOSS", "entry_close": 200.0, "exit_close": 202.0, "decided_at_ms": 1_700_000_040_000, "due_at_ms": 1_700_000_340_000, "settled_at_ms": 1_700_000_355_000},
    ]
    rep = analyze_recorded_losses(obs)
    assert rep["overall"]["directional_n"] == 2  # excludes TIE from denominator
    assert rep["overall"]["directional_precision_excl_ties"] == 0.5
    assert rep["overall"]["tie_rate"] == round(1 / 3, 4)
    assert rep["total_losses_analyzed"] == 1
    autopsy = rep["loss_autopsies"][0]
    assert autopsy["causal_proof"] == "HYPOTHESIS_ONLY"
    codes = {h["code"] for h in autopsy["hypotheses"]}
    assert {"SERVER_FILTER_VETOED", "UNCERTIFIED_BUCKET", "LOW_META_CONFIDENCE", "WEAK_MTF_COHERENCE", "UNFAVORABLE_REGIME", "SETTLEMENT_DELAY"} <= codes


def test_volatility_context_is_non_directional_filter_only():
    bars = _make_bars(25)
    ctx = volatility_context(bars)
    assert ctx["context_only"] is True
    assert ctx["directional_vote"] is None
    assert ctx["block"] is False


def test_m1_guard_blocks_incomplete_gapped_delayed_chop_and_exhausted_impulse():
    bars = _make_bars(25, bar_ms=60_000)
    last_close_ms = bars[-1]["open_time_ms"] + 60_000
    assert evaluate_timeframe_guard(timeframe="1m", direction="COMPRA", bars=bars, now_ms=last_close_ms + 2_000)["allow"] is True

    # Incomplete candle
    bad_inc = [dict(b) for b in bars]
    bad_inc[-1]["complete"] = False
    r_inc = evaluate_timeframe_guard(timeframe="1m", direction="COMPRA", bars=bad_inc, now_ms=last_close_ms)
    assert r_inc["decision"] == "AGUARDAR" and r_inc["allow"] is False

    # Delayed feed
    r_late = evaluate_timeframe_guard(timeframe="1m", direction="COMPRA", bars=bars, now_ms=last_close_ms + 30_000)
    assert r_late["decision"] == "AGUARDAR" and r_late["allow"] is False

    # Gapped / missing candle
    bad_gap = [dict(b) for b in bars]
    bad_gap[-1]["open_time_ms"] += 60_000
    r_gap = evaluate_timeframe_guard(timeframe="1m", direction="COMPRA", bars=bad_gap)
    assert r_gap["decision"] == "AGUARDAR" and r_gap["allow"] is False

    # Exhausted 4-bar impulse with huge final body
    exh = [dict(b) for b in bars]
    exh[-1]["close"] = exh[-1]["open"] + 5.0
    exh[-1]["high"] = exh[-1]["close"] + 0.1
    r_exh = evaluate_timeframe_guard(timeframe="1m", direction="COMPRA", bars=exh, now_ms=last_close_ms)
    assert r_exh["decision"] == "AGUARDAR" and "EXHAUSTED" in r_exh["reason"]


def test_m5_and_m15_guards_enforce_coherence_and_regime():
    m5_bars = _make_bars(25, bar_ms=300_000, step=1.0)
    # M1 <-> M5 conflict -> AGUARDAR
    r_conf = evaluate_timeframe_guard(timeframe="5m", direction="COMPRA", bars=m5_bars, m1_direction="VENDA")
    assert r_conf["decision"] == "AGUARDAR" and "M5_M1_CONFLICT" in r_conf["reason"]

    # M5 false breakout wick against direction -> AGUARDAR
    wick_bars = [dict(b) for b in m5_bars]
    wick_bars[-1]["high"] = wick_bars[-1]["close"] + 4.0
    r_wick = evaluate_timeframe_guard(timeframe="5m", direction="COMPRA", bars=wick_bars, m1_direction="COMPRA")
    assert r_wick["decision"] == "AGUARDAR" and "FALSE_BREAKOUT" in r_wick["reason"]

    # M15 macro trend conflict -> AGUARDAR
    m15_up = _make_bars(25, bar_ms=900_000, step=2.0)
    r_m15_contra = evaluate_timeframe_guard(timeframe="15m", direction="VENDA", bars=m15_up)
    assert r_m15_contra["decision"] == "AGUARDAR" and "M15_REGIME_CONFLICT" in r_m15_contra["reason"]
    r_m15_ok = evaluate_timeframe_guard(timeframe="15m", direction="COMPRA", bars=m15_up)
    assert r_m15_ok["allow"] is True and r_m15_ok["decision"] == "COMPRA"


def test_observation_without_entries_mode_and_concurrent_settlement(tmp_path):
    store = Store(tmp_path / "obs-mode.db")
    assert store.auto_enabled() is False  # Operar OFF
    bal_before = float(store.auto_account()["balance"])

    t0 = 1_700_000_040_000
    obs_id = record_filter_observation(
        store,
        decided_at_ms=t0,
        symbol="BTCUSDT.OTC",
        timeframe="1m",
        direction="COMPRA",
        stage="OBSERVATION_ONLY",
        veto_reason=None,
        meta_label_score=0.72,
        mtf_score=0.55,
        regime_state="TREND",
        cert_positive=True,
        cert_expectancy=0.12,
        entry_close=100.0,
        horizon=1,
        trade_id=None,
    )
    assert obs_id is not None
    due_ms = t0 + 60_000

    # Reject BACKFILL and incomplete candles
    backfill_c = Candle("BTCUSDT.OTC", "1m", t0, 100.0, 102.0, 99.0, 101.0, 10.0, "BACKFILL", due_ms, True, True)
    incomplete_c = Candle("BTCUSDT.OTC", "1m", t0, 100.0, 102.0, 99.0, 101.0, 10.0, "LIVE_WS", due_ms, False, True)
    assert settle_due_filter_observations(store, symbol="BTCUSDT.OTC", exit_candles=[backfill_c, incomplete_c], now_ms=due_ms) == 0

    # Concurrent exact settlement settles exactly once
    exact_c = Candle("BTCUSDT.OTC", "1m", t0, 100.0, 102.0, 99.0, 101.5, 10.0, "LIVE_WS", due_ms, True, True)
    results = []
    def _worker():
        results.append(settle_due_filter_observations(store, symbol="BTCUSDT.OTC", exit_candles=[exact_c], now_ms=due_ms))

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    assert sum(results) == 1
    assert float(store.auto_account()["balance"]) == bal_before
    assert store.auto_trades() == []  # Executed trades strictly separated from observations
    rep = build_filter_monitor_report(store)
    assert rep["before_filters"]["wins"] == 1 and rep["observation_only"]["wins"] == 1
    store.close()
