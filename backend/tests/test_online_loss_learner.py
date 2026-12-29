"""Tests for the 24/7 Continuous Automatic Online Loss-Learning Engine (Shadow-Only, R$ 0)."""

from __future__ import annotations

import copy
import math
import sqlite3
import threading
import time

from fastapi.testclient import TestClient

from app.main import build_app
from app.online_loss_learner import (
    DEFAULT_BIAS_MAX,
    DEFAULT_BIAS_MIN,
    DEFAULT_W_MAX,
    ONLINE_LOSS_LEARNER_VERSION,
    OnlineLossLearner,
    extract_causal_fingerprint,
)
from app.shadow_learning import ShadowLearningEngine
from app.shadow_modes import build_shadow_modes_report


def _make_candles(n: int = 120, start_ms: int = 1_766_000_000_000, step_ms: int = 60_000) -> list[dict]:
    out = []
    price = 100.0
    for i in range(n):
        drift = math.sin(i * 0.25) * 0.15 + (0.04 if i % 3 == 0 else -0.02)
        o = price
        c = max(1.0, o + drift)
        h = max(o, c) + 0.08
        l = min(o, c) - 0.07
        out.append(
            {
                "open_time_ms": start_ms + i * step_ms,
                "open": round(o, 6),
                "high": round(h, 6),
                "low": round(l, 6),
                "close": round(c, 6),
                "volume": 100.0 + (i % 7) * 15.0,
            }
        )
        price = c
    return out


def test_extract_causal_fingerprint_zero_future_leakage() -> None:
    candles = _make_candles(120)
    perturbed = copy.deepcopy(candles)
    basis_idx = 80
    for k in range(basis_idx + 1, len(perturbed)):
        perturbed[k]["open"] *= 1.8
        perturbed[k]["high"] *= 2.1
        perturbed[k]["low"] *= 0.4
        perturbed[k]["close"] *= 1.9
        perturbed[k]["volume"] *= 9.0

    fp1 = extract_causal_fingerprint(candles, symbol="BTCUSDT", direction="CALL", basis_idx=basis_idx)
    fp2 = extract_causal_fingerprint(perturbed, symbol="BTCUSDT", direction="CALL", basis_idx=basis_idx)

    max_diff = max(abs(a - b) for a, b in zip(fp1["z_meta"], fp2["z_meta"]))
    assert max_diff == 0.0
    assert fp1["hour_bucket"] == fp2["hour_bucket"]
    assert fp1["open_gap_bps"] == fp2["open_gap_bps"]
    assert fp1["vol_regime"] == fp2["vol_regime"]
    assert fp1["tf3_alignment"] == fp2["tf3_alignment"]
    assert fp1["pattern_keys"] == fp2["pattern_keys"]


def test_online_loss_learner_bounded_weights_and_persistent_autopsy(tmp_path) -> None:
    db_path = tmp_path / "shadow_test.db"
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    learner = OnlineLossLearner(conn, threading.Lock())
    candles = _make_candles(90)
    fp = extract_causal_fingerprint(candles, symbol="XRPUSDT", direction="PUT", basis_idx=85)
    now_ms = int(time.time() * 1000)

    for i in range(30):
        res = learner.record_closed_trade(
            source="dual_consensus_1m",
            symbol="XRPUSDT",
            domain="CRYPTO_SPOT",
            interval="1m",
            direction="PUT",
            won=False,
            basis_open_time_ms=candles[85]["open_time_ms"] + i * 60_000,
            settled_at_ms=now_ms + i * 60_000,
            fingerprint=fp,
            p_up_raw=0.31,
        )
        assert res["updated"] is True

    for i in range(5):
        learner.record_closed_trade(
            source="dual_consensus_1m",
            symbol="BTCUSDT",
            domain="CRYPTO_SPOT",
            interval="1m",
            direction="CALL",
            won=True,
            basis_open_time_ms=candles[85]["open_time_ms"] + (40 + i) * 60_000,
            settled_at_ms=now_ms + (40 + i) * 60_000,
            fingerprint=extract_causal_fingerprint(candles, symbol="BTCUSDT", direction="CALL", basis_idx=85),
            p_up_raw=0.72,
        )

    st = learner.status(limit_recent=10)
    assert st["enabled"] is True
    assert st["version"] == ONLINE_LOSS_LEARNER_VERSION
    assert st["decision"] == "AGUARDAR"
    assert st["real_orders"] == 0
    assert st["cost_brl"] == 0.0
    assert st["losses_analyzed_total"] == 30
    assert st["losses_learned_total"] == 30
    assert st["wins_learned_total"] == 5
    assert st["total_closed_learned"] == 35
    assert st["active_veto_patterns_count"] >= 1
    assert len(st["recent_loss_autopsies"]) == 10

    bw = st["bounded_weights"]
    assert DEFAULT_BIAS_MIN <= bw["bias"] <= DEFAULT_BIAS_MAX
    for k, v in bw.items():
        if k != "bias":
            assert -DEFAULT_W_MAX <= v <= DEFAULT_W_MAX

    ev = learner.evaluate_signal(fp)
    assert ev["vetoed"] is True
    assert ev["veto_reason"] is not None
    conn.close()


def test_shadow_engine_records_loss_autopsy_and_exposes_routes(tmp_path) -> None:
    db_path = tmp_path / "shadow_live.db"
    eng = ShadowLearningEngine(db_path, fetch_enabled=False)
    try:
        candles = _make_candles(80)
        now_ms = candles[-1]["open_time_ms"] + 120_000
        rows = [
            {
                "symbol": "BTCUSDT",
                "domain": "CRYPTO_SPOT",
                "interval": "1m",
                "source": "xglobal_bridge",
                **c,
            }
            for c in candles
        ]
        eng.store_public_candles(rows, now_ms=now_ms)
        eng.run_cycle(now_ms=now_ms)

        st = eng.status()
        assert "online_loss_learner" in st
        assert st["online_loss_learner"]["enabled"] is True

        ll = eng.online_loss_learner_status()
        assert ll["decision"] == "AGUARDAR"
        assert ll["real_orders"] == 0
        assert ll["cost_brl"] == 0.0

        modes = build_shadow_modes_report(db_path)
        assert "online_loss_learner" in modes
        assert modes["online_loss_learner"]["enabled"] is True
    finally:
        eng.close()


def test_fastapi_loss_learner_route(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "route_shadow.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    app = build_app()
    with TestClient(app) as client:
        unauth = client.get("/api/shadow/loss-learner/status")
        assert unauth.status_code == 401
        resp = client.get("/api/shadow/loss-learner/status", auth=("titan", "titan-test-secret"))
        assert resp.status_code == 200
        body = resp.json()
        assert body["enabled"] is False
        assert body["runtime_status"] == "DISABLED"
        assert body["decision"] == "AGUARDAR"
        assert body["real_orders"] == 0
        assert body["cost_brl"] == 0.0
        assert "bounded_weights" in body
        assert "top_active_avoidance_patterns" in body
