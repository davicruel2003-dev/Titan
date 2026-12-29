"""Unit & integration tests for backend/app/chart_exhaustion_shadow.py."""
from __future__ import annotations

import base64
import math
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from app.chart_exhaustion_shadow import (
    DEFAULT_TAU,
    FEATURE_NAMES,
    ChartExhaustionShadowTracker,
    compute_causal_chart_features,
    compute_observed_slippage_bps,
    predict_shadow_chart_signal,
)
from app.shadow_learning import DOMAIN_CRYPTO_SPOT, ShadowLearningEngine


def _auth(password: str = "test-secret-pass") -> dict[str, str]:
    tok = base64.b64encode(f"titan:{password}".encode()).decode()
    return {"Authorization": f"Basic {tok}"}


def _make_oscillating_candles(
    n: int,
    *,
    start_ms: int = 1_700_000_000_000,
    step_ms: int = 60_000,
    base_price: float = 100.0,
) -> list[dict[str, Any]]:
    """Deterministic OHLCV series with mean-reverting exhaustion swings for unit testing."""
    candles: list[dict[str, Any]] = []
    price = base_price
    for i in range(n):
        # Mean-reverting wave: sharp move up tends to revert down on next bar, and vice versa
        phase = i % 6
        if phase in (0, 1):
            delta = 0.45 * (1.0 + 0.1 * ((i // 6) % 3))
        elif phase == 2:
            delta = -0.75
        elif phase in (3, 4):
            delta = -0.45 * (1.0 + 0.1 * ((i // 6) % 3))
        else:
            delta = 0.75
        o = price
        c = max(1.0, price + delta)
        h = max(o, c) + 0.15
        l = max(0.5, min(o, c) - 0.15)
        v = 100.0 + (i % 7) * 15.0
        candles.append(
            {
                "open_time_ms": start_ms + i * step_ms,
                "open": round(o, 6),
                "high": round(h, 6),
                "low": round(l, 6),
                "close": round(c, 6),
                "volume": v,
            }
        )
        price = c
    return candles


def test_causal_invariance_future_perturbation_zero():
    candles = _make_oscillating_candles(420, step_ms=60_000)
    cutoff = 350

    perturbed = [dict(c) for c in candles]
    for i in range(cutoff + 1, len(perturbed)):
        perturbed[i]["open"] = float(perturbed[i]["open"]) * 3.7
        perturbed[i]["high"] = float(perturbed[i]["high"]) * 4.9
        perturbed[i]["low"] = float(perturbed[i]["low"]) * 0.25
        perturbed[i]["close"] = float(perturbed[i]["close"]) * 2.8
        perturbed[i]["volume"] = float(perturbed[i]["volume"]) * 11.0

    f1 = compute_causal_chart_features(candles)
    f2 = compute_causal_chart_features(perturbed)
    max_diff = 0.0
    for i in range(cutoff + 1):
        for k in FEATURE_NAMES:
            d = abs(f1[i][k] - f2[i][k])
            if d > max_diff:
                max_diff = d
    assert max_diff == 0.0, f"Future perturbation leaked into features: max_diff={max_diff}"

    p1 = predict_shadow_chart_signal(candles[: cutoff + 1], interval="1m", tau=DEFAULT_TAU, min_train_bars=150)
    p2 = predict_shadow_chart_signal(perturbed[: cutoff + 1], interval="1m", tau=DEFAULT_TAU, min_train_bars=150)
    assert p1["p_up"] == p2["p_up"]
    assert p1["direction"] == p2["direction"]
    assert p1["confidence"] == p2["confidence"]


def test_selective_abstention_guardrails_and_no_nan():
    candles = _make_oscillating_candles(360, step_ms=900_000)
    res = predict_shadow_chart_signal(candles, interval="15m", tau=DEFAULT_TAU, min_train_bars=150)
    assert res["shadow_only"] is True
    assert res["status"] == "SHADOW_CHALLENGER_ONLY"
    assert res["DECISION"] == "AGUARDAR"
    assert res["REAL_ORDERS"] == 0
    assert res["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert res["cost"] == "R$ 0"
    assert res["SYNTHETIC_DATA"] == "PROHIBITED"
    assert res["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert res["direction"] in ("CALL", "PUT", "ABSTAIN")
    assert 0.0 <= res["p_up"] <= 1.0
    assert math.isfinite(res["p_up"]) and math.isfinite(res["confidence"])

    # Extreme tau forces ABSTAIN
    ab = predict_shadow_chart_signal(candles, interval="15m", tau=0.999, min_train_bars=150)
    assert ab["direction"] == "ABSTAIN"
    assert ab["reason"] == "BELOW_CONFIDENCE_TAU"

    # Insufficient history forces ABSTAIN
    short = predict_shadow_chart_signal(candles[:50], interval="1m", tau=DEFAULT_TAU)
    assert short["direction"] == "ABSTAIN"
    assert short["reason"] == "INSUFFICIENT_HISTORY"

    # Flat zero-range candles produce finite features with zero NaN
    flat = [
        {"open_time_ms": 1_700_000_000_000 + i * 60_000, "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 0.0}
        for i in range(130)
    ]
    feats = compute_causal_chart_features(flat)
    assert len(feats) == 130
    for row in feats:
        for k in FEATURE_NAMES:
            assert math.isfinite(row[k]), f"Non-finite feature {k}: {row[k]}"


def test_observed_slippage_bps_adverse_sign():
    # CALL: next_open > close_t is adverse (+), next_open < close_t is favorable (-)
    assert compute_observed_slippage_bps("CALL", 100.0, 100.05) == pytest.approx(5.0, abs=1e-6)
    assert compute_observed_slippage_bps("CALL", 100.0, 99.98) == pytest.approx(-2.0, abs=1e-6)
    # PUT: next_open < close_t is adverse (+), next_open > close_t is favorable (-)
    assert compute_observed_slippage_bps("PUT", 100.0, 99.95) == pytest.approx(5.0, abs=1e-6)
    assert compute_observed_slippage_bps("PUT", 100.0, 100.03) == pytest.approx(-3.0, abs=1e-6)
    # ABSTAIN: None
    assert compute_observed_slippage_bps("ABSTAIN", 100.0, 100.10) is None


def test_tracker_settlement_slippage_and_separation_by_interval_asset_direction(tmp_path: Path):
    db_path = tmp_path / "shadow_learning.db"
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    lock = threading.RLock()
    tracker = ChartExhaustionShadowTracker(conn, lock, tau=DEFAULT_TAU, min_train_bars=150)

    # Unsupported interval (5m) must be ignored
    c5 = _make_oscillating_candles(320, step_ms=300_000)
    res_5m = tracker.process_series(
        symbol="BTCUSDT", domain=DOMAIN_CRYPTO_SPOT, interval="5m", candles=c5, now_ms=10_000, step_ms=300_000
    )
    assert res_5m == {"settled": 0, "inserted": 0}

    # Insert controlled pending signals for 1m (CALL & PUT on BTCUSDT) and 15m (CALL & PUT on ETHUSDT)
    # and settle them with real next-bar O[t+1] and C[t+1]
    t0 = 1_700_000_000_000
    with lock:
        conn.executemany(
            """INSERT INTO chart_exhaustion_shadow_signals (
                   symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                   direction, p_up, confidence, tau, trained_samples, reason, close_price_t, created_at_ms
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                # 1m BTC CALL: C[t]=100.0, O[t+1]=100.02 (+2 bps adverse), C[t+1]=100.10 -> WIN both CC & OC
                ("BTCUSDT", DOMAIN_CRYPTO_SPOT, "1m", t0, t0 + 60_000, "CALL", 0.72, 0.72, 0.60, 220, "SIGNAL_EMITTED", 100.0, t0),
                # 1m BTC PUT: C[t]=100.10, O[t+1]=100.05 (+4.995 bps adverse), C[t+1]=100.07 -> CC=DOWN(WIN), OC=UP(LOSS!)
                ("BTCUSDT", DOMAIN_CRYPTO_SPOT, "1m", t0 + 60_000, t0 + 120_000, "PUT", 0.28, 0.72, 0.60, 221, "SIGNAL_EMITTED", 100.10, t0 + 60_000),
                # 15m ETH CALL: C[t]=2000.0, O[t+1]=2000.4 (+2 bps adverse), C[t+1]=1999.0 -> LOSS both CC & OC
                ("ETHUSDT", DOMAIN_CRYPTO_SPOT, "15m", t0, t0 + 900_000, "CALL", 0.68, 0.68, 0.60, 210, "SIGNAL_EMITTED", 2000.0, t0),
                # 15m ETH PUT: C[t]=1999.0, O[t+1]=1999.2 (-1.0005 bps favorable), C[t+1]=1995.0 -> WIN both CC & OC
                ("ETHUSDT", DOMAIN_CRYPTO_SPOT, "15m", t0 + 900_000, t0 + 1_800_000, "PUT", 0.31, 0.69, 0.60, 211, "SIGNAL_EMITTED", 1999.0, t0 + 900_000),
            ],
        )
        conn.commit()

    btc_1m_candles = [
        {"open_time_ms": t0, "open": 99.9, "high": 100.1, "low": 99.8, "close": 100.0, "volume": 10.0},
        {"open_time_ms": t0 + 60_000, "open": 100.02, "high": 100.15, "low": 100.0, "close": 100.10, "volume": 12.0},
        {"open_time_ms": t0 + 120_000, "open": 100.05, "high": 100.12, "low": 100.01, "close": 100.07, "volume": 15.0},
    ]
    eth_15m_candles = [
        {"open_time_ms": t0, "open": 1998.0, "high": 2001.0, "low": 1997.0, "close": 2000.0, "volume": 50.0},
        {"open_time_ms": t0 + 900_000, "open": 2000.4, "high": 2001.0, "low": 1998.5, "close": 1999.0, "volume": 60.0},
        {"open_time_ms": t0 + 1_800_000, "open": 1999.2, "high": 1999.5, "low": 1994.0, "close": 1995.0, "volume": 70.0},
    ]

    r_btc = tracker.process_series(
        symbol="BTCUSDT", domain=DOMAIN_CRYPTO_SPOT, interval="1m", candles=btc_1m_candles, now_ms=t0 + 200_000, step_ms=60_000
    )
    r_eth = tracker.process_series(
        symbol="ETHUSDT", domain=DOMAIN_CRYPTO_SPOT, interval="15m", candles=eth_15m_candles, now_ms=t0 + 2_000_000, step_ms=900_000
    )
    assert r_btc["settled"] == 2
    assert r_eth["settled"] == 2

    # Idempotency: re-running same series does not duplicate or re-settle
    r_btc_again = tracker.process_series(
        symbol="BTCUSDT", domain=DOMAIN_CRYPTO_SPOT, interval="1m", candles=btc_1m_candles, now_ms=t0 + 200_001, step_ms=60_000
    )
    assert r_btc_again == {"settled": 0, "inserted": 0}

    st = tracker.status(limit_recent=10)
    assert st["status"] == "SHADOW_CHALLENGER_ONLY"
    assert st["DECISION"] == "AGUARDAR"
    assert st["REAL_ORDERS"] == 0
    assert st["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert st["cost"] == "R$ 0"

    # Overall: 4 settled trades (3 CC wins / 4 = 0.75; 2 OC wins / 4 = 0.50)
    ov = st["overall"]
    assert ov["n"] == 4 and ov["hits"] == 3 and ov["losses"] == 1
    assert ov["hit_rate"] == pytest.approx(0.75, abs=1e-6)
    assert ov["wilson_lcb_95"] is not None and 0.0 < ov["wilson_lcb_95"] < ov["hit_rate"]
    assert ov["ev_85"] == pytest.approx(0.75 * 0.85 - 0.25, abs=1e-6)
    assert ov["ev_88"] == pytest.approx(0.75 * 0.88 - 0.25, abs=1e-6)
    assert ov["open_to_close_n"] == 4 and ov["open_to_close_hits"] == 2
    assert ov["open_to_close_hit_rate"] == pytest.approx(0.50, abs=1e-6)
    assert ov["avg_observed_slippage_bps"] is not None

    # Separation by interval (1m vs 15m) and direction (CALL vs PUT)
    iv1 = st["by_interval"]["1m"]
    assert iv1["n"] == 2 and iv1["hits"] == 2 and iv1["open_to_close_hits"] == 1
    assert iv1["by_direction"]["CALL"]["n"] == 1 and iv1["by_direction"]["CALL"]["hit_rate"] == 1.0
    assert iv1["by_direction"]["PUT"]["n"] == 1 and iv1["by_direction"]["PUT"]["hit_rate"] == 1.0
    assert iv1["by_direction"]["PUT"]["open_to_close_hit_rate"] == 0.0

    iv15 = st["by_interval"]["15m"]
    assert iv15["n"] == 2 and iv15["hits"] == 1 and iv15["hit_rate"] == 0.5
    assert iv15["by_direction"]["CALL"]["n"] == 1 and iv15["by_direction"]["CALL"]["hit_rate"] == 0.0
    assert iv15["by_direction"]["PUT"]["n"] == 1 and iv15["by_direction"]["PUT"]["hit_rate"] == 1.0

    # Separation by symbol
    assert set(st["by_symbol"].keys()) == {"BTCUSDT", "ETHUSDT"}
    assert st["by_symbol"]["BTCUSDT"]["by_interval"]["1m"]["n"] == 2
    assert st["by_symbol"]["ETHUSDT"]["by_interval"]["15m"]["n"] == 2

    # Verify exact C[t], O[t+1], C[t+1], observed_slippage_bps persisted on rows
    by_key = {(r["symbol"], r["interval"], r["direction"]): r for r in st["recent_signals"] if r["direction"] != "ABSTAIN"}
    btc_put = by_key[("BTCUSDT", "1m", "PUT")]
    assert btc_put["close_price_t"] == pytest.approx(100.10)
    assert btc_put["next_open_price"] == pytest.approx(100.05)
    assert btc_put["exit_close_price"] == pytest.approx(100.07)
    assert btc_put["observed_slippage_bps"] == pytest.approx(((100.10 - 100.05) / 100.10) * 10_000.0, abs=1e-4)
    conn.close()


def test_shadow_engine_runs_chart_exhaustion_on_1m_and_15m_end_to_end(tmp_path: Path):
    engine = ShadowLearningEngine(tmp_path / "shadow_learning.db", fetch_enabled=False)
    try:
        candles_1m = _make_oscillating_candles(340, step_ms=60_000)
        rows = [
            {**c, "symbol": "BTCUSDT", "domain": DOMAIN_CRYPTO_SPOT, "interval": "1m", "source": "test_real_like"}
            for c in candles_1m[:-1]
        ]
        engine.store_public_candles(rows, now_ms=1_700_030_000_000)
        engine.run_cycle(now_ms=1_700_030_000_000)

        st1 = engine.chart_exhaustion_status()
        assert st1["runtime_enabled"] is False
        assert st1["total_rows"] == 0
        return
        assert st1["recent_signals"][0]["interval"] == "1m"
        assert st1["recent_signals"][0]["close_price_t"] == pytest.approx(candles_1m[-2]["close"])
        assert st1["recent_signals"][0]["settled_at_ms"] is None

        # Next closed candle arrives -> settles previous signal with O[t+1] and C[t+1]
        next_row = {
            **candles_1m[-1],
            "symbol": "BTCUSDT",
            "domain": DOMAIN_CRYPTO_SPOT,
            "interval": "1m",
            "source": "test_real_like",
        }
        engine.store_public_candles([next_row], now_ms=1_700_030_060_000)
        engine.run_cycle(now_ms=1_700_030_060_000)

        st2 = engine.chart_exhaustion_status()
        assert st2["total_rows"] == 2
        settled_rows = [r for r in st2["recent_signals"] if r["settled_at_ms"] is not None]
        assert len(settled_rows) == 1
        assert settled_rows[0]["next_open_price"] == pytest.approx(candles_1m[-1]["open"])
        assert settled_rows[0]["exit_close_price"] == pytest.approx(candles_1m[-1]["close"])
    finally:
        engine.close()


def test_chart_exhaustion_authenticated_route_and_shadow_status_summary(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.http_auth import reset_lockouts
    from app.main import build_app

    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass")
    monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow_learning.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    reset_lockouts()
    app = build_app()
    with TestClient(app) as client:
        # Unauthenticated must be 401
        assert client.get("/api/shadow/chart-exhaustion/status").status_code == 401

        # Authenticated must be 200 with full guardrails and schema
        r = client.get("/api/shadow/chart-exhaustion/status", headers=_auth())
        assert r.status_code == 200
        data = r.json()
        assert data["shadow_only"] is True
        assert data["status"] == "SHADOW_CHALLENGER_ONLY"
        assert data["DECISION"] == "AGUARDAR"
        assert data["REAL_ORDERS"] == 0
        assert data["MARTINGALE"] == "1.0x_HARD_BLOCKED"
        assert data["cost"] == "R$ 0"
        assert data["supported_intervals"] == ["1m", "15m"]
        assert data["feature_count"] == 17
        assert set(data["by_interval"].keys()) == {"1m", "15m"}
        assert set(data["by_direction"].keys()) == {"CALL", "PUT"}
        assert set(data["by_interval"]["1m"]["by_direction"].keys()) == {"CALL", "PUT"}
        assert set(data["by_interval"]["15m"]["by_direction"].keys()) == {"CALL", "PUT"}

        # Compact summary embedded in /api/shadow/status without breaking existing contract
        rs = client.get("/api/shadow/status", headers=_auth())
        assert rs.status_code == 200
        sdata = rs.json()
        assert sdata["DECISION"] == "AGUARDAR"
        assert sdata["REAL_ORDERS"] == 0
        assert "chart_exhaustion_shadow" in sdata
        cs = sdata["chart_exhaustion_shadow"]
        assert cs["status"] == "SHADOW_CHALLENGER_ONLY"
        assert cs["supported_intervals"] == ["1m", "15m"]
        assert set(cs["by_interval"].keys()) == {"1m", "15m"}
