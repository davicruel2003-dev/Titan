"""Unit tests for GB-185: Strictly Causal Dual-Consensus 1m Champion & Clean Scoreboard Epoch Reset."""

from __future__ import annotations

import math
import sqlite3
import threading
from pathlib import Path

from fastapi.testclient import TestClient

from app.chart_exhaustion_shadow import (
    DUAL_CONSENSUS_FEATURE_NAMES,
    DUAL_CONSENSUS_TAU_C2C,
    DUAL_CONSENSUS_TAU_O2C,
    SHADOW_SYSTEM_VERSION,
    CausalChartExhaustionModel,
    ChartExhaustionShadowTracker,
    compute_causal_dual_consensus_features,
    predict_shadow_chart_signal,
)
from app.main import build_app
from app.shadow_modes import (
    MODE_1M_FAST,
    MODE_1M_SELECTIVE,
    MODE_CLASSIC,
    build_shadow_modes_report,
    get_shadow_scoreboard_epoch,
    reset_shadow_scoreboard_epoch,
)


def _make_oscillating_candles(n: int = 380, *, include_taker: bool = True) -> list[dict]:
    """Deterministic mean-reverting candle series for testing strict causality and settlement."""
    candles: list[dict] = []
    price = 100.0
    base_ts = 1_798_400_000_000
    for i in range(n):
        step = 0.25 * math.sin(i * 1.7) + (0.45 if i % 4 == 0 else -0.35 if i % 4 == 1 else 0.15 if i % 4 == 2 else -0.25)
        o = price
        c = max(10.0, o + step)
        h = max(o, c) + 0.12
        l = min(o, c) - 0.12
        vol = 1000.0 + 300.0 * abs(step)
        row = {
            "open_time_ms": base_ts + i * 60_000,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": vol,
        }
        if include_taker:
            row["taker_buy_base_vol"] = vol * (0.72 if c > o else 0.28)
        candles.append(row)
        price = c
    return candles


def test_dual_consensus_features_strictly_causal():
    candles = _make_oscillating_candles(140)
    f_orig = compute_causal_dual_consensus_features(candles)
    assert len(f_orig) == len(candles)
    for k in DUAL_CONSENSUS_FEATURE_NAMES:
        assert k in f_orig[-1]
        assert math.isfinite(f_orig[-1][k])

    # Mutate future candles strictly after index 100 -> features at 0..100 must be bit-identical
    mutated = [dict(c) for c in candles]
    for i in range(101, len(mutated)):
        mutated[i]["open"] *= 3.0
        mutated[i]["high"] *= 4.0
        mutated[i]["low"] *= 0.2
        mutated[i]["close"] *= 2.5
        mutated[i]["volume"] *= 10.0
        mutated[i]["taker_buy_base_vol"] = 0.0

    f_mut = compute_causal_dual_consensus_features(mutated)
    for i in range(101):
        for k in DUAL_CONSENSUS_FEATURE_NAMES:
            assert f_orig[i][k] == f_mut[i][k], f"Lookahead detected at idx={i}, feat={k}"


def test_dual_consensus_graceful_fallback_without_taker_volume():
    candles = _make_oscillating_candles(320, include_taker=False)
    feats = compute_causal_dual_consensus_features(candles)
    assert all(row["taker_imb"] == 0.0 for row in feats)
    pred = predict_shadow_chart_signal(candles, interval="1m", min_train_bars=120)
    assert pred["system_version"] == SHADOW_SYSTEM_VERSION
    assert pred["dual_consensus_direction"] in ("CALL", "PUT", "ABSTAIN")
    assert pred["DECISION"] == "AGUARDAR"
    assert pred["REAL_ORDERS"] == 0
    assert pred["cost"] == "R$ 0"


def test_regularize_bias_prevents_extreme_intercept_drift():
    # Strongly imbalanced labels (85% zeros) -> regularized bias must stay smaller in magnitude
    rows = [{"z_ret": float((i % 5) - 2)} for i in range(200)]
    labels = [1 if i % 7 == 0 else 0 for i in range(200)]
    m_unreg = CausalChartExhaustionModel(
        feature_names=("z_ret",), l2=120.0, lr=0.15, steps=200, regularize_bias=False
    ).fit(rows, labels)
    m_reg = CausalChartExhaustionModel(
        feature_names=("z_ret",), l2=120.0, lr=0.15, steps=200, regularize_bias=True
    ).fit(rows, labels)
    assert abs(m_reg.bias) < abs(m_unreg.bias)


def test_tracker_migrates_persists_and_settles_dual_consensus(tmp_path: Path):
    db_path = tmp_path / "shadow.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    lock = threading.RLock()
    tracker = ChartExhaustionShadowTracker(conn, lock, min_train_bars=120)

    candles = _make_oscillating_candles(340)
    r1 = tracker.process_series(
        symbol="ADAUSDT.OTC",
        domain="XGLOBAL_OTC",
        interval="1m",
        candles=candles[:-1],
        now_ms=candles[-2]["open_time_ms"] + 60_000,
        step_ms=60_000,
    )
    assert r1["inserted"] == 1

    r2 = tracker.process_series(
        symbol="ADAUSDT.OTC",
        domain="XGLOBAL_OTC",
        interval="1m",
        candles=candles,
        now_ms=candles[-1]["open_time_ms"] + 60_000,
        step_ms=60_000,
    )
    assert r2["settled"] == 1

    st = tracker.status(limit_recent=5)
    assert st["system_version"] == SHADOW_SYSTEM_VERSION
    assert st["dual_consensus_policy"]["tau_c2c"] == DUAL_CONSENSUS_TAU_C2C
    assert st["dual_consensus_policy"]["tau_o2c"] == DUAL_CONSENSUS_TAU_O2C
    assert "dual_consensus_scoreboard" in st
    conn.close()


def test_clean_scoreboard_epoch_reset_preserves_all_time_history(tmp_path: Path):
    db_path = tmp_path / "shadow_modes.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """CREATE TABLE chart_exhaustion_shadow_signals (
             id INTEGER PRIMARY KEY AUTOINCREMENT,
             symbol TEXT, interval TEXT, direction TEXT,
             anti_loss_allowed INTEGER, htf_trend_aligned INTEGER,
             dual_consensus_aligned INTEGER, dual_consensus_hit_c2c INTEGER,
             hit_close_to_close INTEGER, settled_at_ms INTEGER
           )"""
    )
    # 2 old-version losses before epoch, 3 new-version dual-consensus wins after epoch
    t_old = 1_798_430_000_000
    t_epoch = 1_798_440_000_000
    t_new = 1_798_450_000_000
    conn.executemany(
        """INSERT INTO chart_exhaustion_shadow_signals
           (symbol, interval, direction, anti_loss_allowed, htf_trend_aligned,
            dual_consensus_aligned, dual_consensus_hit_c2c, hit_close_to_close, settled_at_ms)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        [
            ("ADAUSDT", "1m", "PUT", 1, 1, 0, None, 0, t_old),
            ("ADAUSDT", "1m", "PUT", 1, 1, 0, None, 0, t_old + 60_000),
            ("ADAUSDT", "1m", "CALL", 1, 0, 1, 1, 1, t_new),
            ("BTCUSDT", "1m", "PUT", 1, 0, 1, 1, 1, t_new + 60_000),
            ("XRPUSDT", "1m", "CALL", 1, 0, 1, 1, 1, t_new + 120_000),
        ],
    )
    conn.commit()
    conn.close()

    # Before epoch reset: all 5 rows counted in selective champion (2 old losses + 3 new wins = 3/5)
    before = build_shadow_modes_report(db_path, now_ms=t_new + 300_000)
    assert before["scoreboard_epoch_active"] is False
    assert before["modes"][MODE_1M_SELECTIVE]["all_time"]["n"] == 5
    assert before["modes"][MODE_1M_SELECTIVE]["all_time"]["wins"] == 3

    # Reset clean epoch at t_epoch
    ep_ms, ep_ver = reset_shadow_scoreboard_epoch(
        db_path, epoch_ms=t_epoch, system_version=SHADOW_SYSTEM_VERSION
    )
    assert ep_ms == t_epoch
    assert ep_ver == SHADOW_SYSTEM_VERSION
    assert get_shadow_scoreboard_epoch(db_path) == (t_epoch, SHADOW_SYSTEM_VERSION)

    after = build_shadow_modes_report(db_path, now_ms=t_new + 300_000)
    assert after["scoreboard_epoch_active"] is True
    assert after["scoreboard_epoch_ms"] == t_epoch
    assert after["history_preserved"] is True
    # Displayed daily & since_epoch only measure the clean new cycle (3 wins, 0 losses = 100%)
    assert after["modes"][MODE_1M_SELECTIVE]["daily"]["n"] == 3
    assert after["modes"][MODE_1M_SELECTIVE]["daily"]["wins"] == 3
    assert after["modes"][MODE_1M_SELECTIVE]["since_epoch"]["n"] == 3
    assert after["modes"][MODE_1M_SELECTIVE]["since_epoch"]["wins"] == 3
    # Full historical DB records are 100% preserved in all_time!
    assert after["modes"][MODE_1M_SELECTIVE]["all_time"]["n"] == 5
    assert after["modes"][MODE_1M_SELECTIVE]["all_time"]["wins"] == 3
    assert after["DECISION"] == "AGUARDAR"
    assert after["REAL_ORDERS"] == 0
    assert after["MARTINGALE"] == "1.0x_HARD_BLOCKED"


def test_reset_epoch_http_endpoint(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    app = build_app()
    client = TestClient(app)
    resp = client.post(
        "/api/shadow/modes/reset-epoch",
        json={"system_version": SHADOW_SYSTEM_VERSION},
        auth=("titan", "titan-test-secret"),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["scoreboard_epoch_active"] is True
    assert data["scoreboard_epoch_version"] == SHADOW_SYSTEM_VERSION
    assert data["history_preserved"] is True
    assert data["DECISION"] == "AGUARDAR"
    assert data["REAL_ORDERS"] == 0
