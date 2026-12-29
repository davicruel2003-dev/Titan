"""Fair round-robin scheduling (no 5m / per-asset starvation), domain champion
Wilson/EV reporting, wick_rejection_exhaustion challenger, and CALL/PUT breakdown.

All data below is deterministic test fixture data stored through the same real-candle
path; nothing here is used as market evidence. Shadow-only governance is asserted.
"""

from __future__ import annotations


import pytest


@pytest.fixture(autouse=True)
def _legacy_runtime_on_for_legacy_tests(monkeypatch):
    """Estes testes cobrem o preditor legado; em produção ele fica desligado."""
    monkeypatch.setattr("app.shadow_learning.LEGACY_SHADOW_PREDICTOR_RUNTIME", True)
    monkeypatch.setattr("app.shadow_learning.LEGACY_SHADOW_OPTIMIZER_RUNTIME", True)

import asyncio
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import build_app
from app.shadow_learning import DOMAIN_CRYPTO_SPOT, ShadowLearningEngine
from app.shadow_optimizer import (
    BASELINE_CONFIG,
    CANDIDATE_CATALOG,
    CYCLE_HARD_CAP_S,
    SHADOW_DOWN,
    SHADOW_UP,
    WICK_REJECTION_SIGNAL_MODE,
    _precompute_series_features,
    evaluate_candidate_walkforward,
    ev_at_85_payout,
    wick_rejection_direction,
    wilson_lcb_95,
)
from test_shadow_optimizer import NOW, _auth, _make_candles


def _seed(engine: ShadowLearningEngine, symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT"), n: int = 420) -> None:
    for k, sym in enumerate(symbols):
        for interval in ("1m", "5m", "15m"):
            engine.store_public_candles(
                _make_candles(sym, DOMAIN_CRYPTO_SPOT, n, interval=interval, seed=k * 0.6, pattern="oscillating"),
                now_ms=NOW,
            )


def test_tight_budget_never_starves_5m_and_rotates_timeframes(tmp_path: Path):
    engine = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        _seed(engine)
        series, _ = engine.load_series()
        firsts = []
        for c in range(5):
            rep = engine.optimizer.run_cycle_for_series(
                series,
                domain_filter=DOMAIN_CRYPTO_SPOT,
                force=True,
                now_ms=NOW + c,
                time_budget_s=0.2,  # tight budget: old fixed order starved 5m + assets
            )
            dom = rep["domains"][DOMAIN_CRYPTO_SPOT]
            tfs = dom["timeframes"]
            assert "CRYPTO_SPOT:5m" in tfs, f"5m starved in cycle {c}: {sorted(tfs)}"
            assert tfs["CRYPTO_SPOT:5m"].get("evaluated", 0) >= 1
            for key in ("CRYPTO_SPOT:1m", "CRYPTO_SPOT:15m"):
                assert tfs[key].get("evaluated", 0) >= 1, (c, key, tfs[key])
            assert rep["assets"], f"per-asset slice starved in cycle {c}"
            assert rep["cycle_latency_ms"] <= (CYCLE_HARD_CAP_S + 1.0) * 1000.0
            assert rep["shadow_only"] is True
            assert rep["DECISION"] == "AGUARDAR"
            assert rep["REAL_ORDERS"] == 0
            firsts.append(dom["schedule"]["slice_order"][0])
        assert len(set(firsts)) >= 3, firsts  # round-robin really rotates the first slice
        st = engine.optimizer.status(series=series)
        assert "CRYPTO_SPOT:5m" in st["champions_by_timeframe"]
        assert st["champions_by_asset"], "per-asset champions never evaluated"
    finally:
        engine.close()


def test_per_asset_rotation_covers_assets_across_cycles(tmp_path: Path):
    engine = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        _seed(engine, symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"))
        series, _ = engine.load_series()
        seen: set[str] = set()
        for c in range(6):
            rep = engine.optimizer.run_cycle_for_series(
                series, domain_filter=DOMAIN_CRYPTO_SPOT, force=True, now_ms=NOW + c, time_budget_s=0.2
            )
            assert rep["assets"]
            seen.update(rep["assets"])
        assert len({k.split(":")[1].split("|")[0] for k in seen}) == 4, seen
        # Cursor persisted in SQLite so rotation survives a restart.
        rows = engine.optimizer._conn.execute(
            "SELECT key, cursor FROM shadow_optimizer_schedule ORDER BY key"
        ).fetchall()
        assert {r["key"] for r in rows} >= {"slice:CRYPTO_SPOT", "asset:CRYPTO_SPOT"}
        assert all(int(r["cursor"]) >= 6 for r in rows)
    finally:
        engine.close()


def test_domain_champion_reports_wilson_lcb_and_ev(tmp_path: Path):
    engine = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        _seed(engine, symbols=("BTCUSDT", "ETHUSDT"))
        engine.run_optimizer_cycle(domain=DOMAIN_CRYPTO_SPOT, force=True, now_ms=NOW)
        dom = engine.status()["optimizer"]["champions_by_domain"][DOMAIN_CRYPTO_SPOT]
        assert "oos_wilson_lcb_95" in dom and "oos_ev_at_85_payout" in dom
        assert "wilson_lcb_95" in dom and "ev_at_85_payout" in dom
        if dom["oos_hit_rate"] is not None:
            assert dom["oos_wilson_lcb_95"] is not None
            assert dom["oos_wilson_lcb_95"] <= dom["oos_hit_rate"] + 1e-12
            assert abs(dom["oos_ev_at_85_payout"] - ev_at_85_payout(dom["oos_hit_rate"])) < 1e-12
            n = int(dom["oos_directional_n"])
            assert abs(dom["oos_wilson_lcb_95"] - wilson_lcb_95(int(dom["oos_hits"]), n)) < 1e-12
    finally:
        engine.close()


def test_wick_rejection_requires_overextension_and_rejection_wick():
    base = {"ready": True, "rsi7": 50.0, "bb_z": 0.0, "streak_len": 0, "streak_dir": 0,
            "upper_wick_ratio": 0.0, "lower_wick_ratio": 0.0}
    # Overbought but no upper rejection wick -> abstain.
    assert wick_rejection_direction({**base, "rsi7": 80.0, "upper_wick_ratio": 0.2}, 0.45) is None
    # Upper rejection wick but no overextension -> abstain.
    assert wick_rejection_direction({**base, "upper_wick_ratio": 0.7}, 0.45) is None
    # Overbought + upper wick rejection -> PUT.
    assert wick_rejection_direction({**base, "rsi7": 80.0, "upper_wick_ratio": 0.6}, 0.45) == SHADOW_DOWN
    assert wick_rejection_direction({**base, "streak_dir": 1, "streak_len": 3, "bb_z": 0.2, "upper_wick_ratio": 0.5}, 0.45) == SHADOW_DOWN
    # Oversold + lower wick rejection -> CALL.
    assert wick_rejection_direction({**base, "bb_z": -2.0, "lower_wick_ratio": 0.5}, 0.45) == SHADOW_UP
    assert wick_rejection_direction({**base, "streak_dir": -1, "streak_len": 4, "lower_wick_ratio": 0.5}, 0.45) == SHADOW_UP
    # min_wick_ratio parametrizes the confirmation.
    feat = {**base, "rsi7": 20.0, "lower_wick_ratio": 0.4}
    assert wick_rejection_direction(feat, 0.35) == SHADOW_UP
    assert wick_rejection_direction(feat, 0.45) is None
    assert wick_rejection_direction({**base, "ready": False, "rsi7": 90.0, "upper_wick_ratio": 0.9}, 0.35) is None


def test_wick_rejection_features_are_causal_and_mode_is_challenger_only():
    candles = _make_candles("BTCUSDT", DOMAIN_CRYPTO_SPOT, 300, interval="5m", seed=0.4)
    feats = _precompute_series_features(candles)
    mutated = [dict(c) for c in candles]
    for c in mutated[200:]:
        c["high"] = float(c["high"]) * 1.5
        c["low"] = float(c["low"]) * 0.5
        c["close"] = float(c["close"]) * 1.2
    feats_m = _precompute_series_features(mutated)
    keys = ("rsi7", "bb_z", "upper_wick_ratio", "lower_wick_ratio", "streak_len", "streak_dir")
    for i in range(200):
        for k in keys:
            assert feats[i].get(k) == feats_m[i].get(k), (i, k)
    wick = [c for c in CANDIDATE_CATALOG if c["signal_mode"] == WICK_REJECTION_SIGNAL_MODE]
    assert wick and {c["min_wick_ratio"] for c in wick} == {0.35, 0.45, 0.55}
    # Legacy candidates keep their original catalog prefix positions.
    assert all(c["signal_mode"] != WICK_REJECTION_SIGNAL_MODE for c in CANDIDATE_CATALOG[:5400])
    assert len(CANDIDATE_CATALOG) == 5400 + 2700
    cfg = dict(BASELINE_CONFIG)
    cfg.update(signal_mode=WICK_REJECTION_SIGNAL_MODE, min_wick_ratio=0.35)
    m = evaluate_candidate_walkforward({"BTCUSDT:5m": feats}, cfg)
    assert m["oos_directional_n"] > 0
    assert 0.0 <= m["oos_abstain_rate"] <= 1.0
    assert "oos_wilson_lcb_95" in m and "oos_ev_at_85_payout" in m


def test_by_direction_call_put_breakdown_in_status(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TITAN_APP_PASSWORD", "test-secret-pass")
    engine = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        empty = engine.direction_breakdown()
        assert empty["CALL"]["total"] == 0 and empty["CALL"]["hit_rate"] is None
        _seed(engine, symbols=("BTCUSDT", "ETHUSDT"), n=260)
        engine.run_cycle(now_ms=NOW)
        bd = engine.status()["by_direction"]
        rows = engine._conn.execute(
            """SELECT prediction, SUM(CASE WHEN hit=1 THEN 1 ELSE 0 END) h, COUNT(*) n
               FROM shadow_predictions WHERE outcome IS NOT NULL AND hit IS NOT NULL
               AND prediction IN ('SHADOW_UP','SHADOW_DOWN') GROUP BY prediction"""
        ).fetchall()
        expect = {r["prediction"]: (int(r["h"]), int(r["n"])) for r in rows}
        for side, pred in (("CALL", "SHADOW_UP"), ("PUT", "SHADOW_DOWN")):
            h, n = expect.get(pred, (0, 0))
            assert bd[side]["hits"] == h and bd[side]["total"] == n
            assert bd[side]["losses"] == n - h
            if n:
                assert abs(bd[side]["hit_rate"] - h / n) < 1e-12
                assert bd[side]["wilson_lcb_95"] <= bd[side]["hit_rate"] + 1e-12
                assert abs(bd[side]["ev_at_85_payout"] - (h / n * 0.85 - (1 - h / n))) < 1e-12
        assert bd["CALL"]["total"] + bd["PUT"]["total"] > 0
        assert bd["by_timeframe"]
        assert all(k.startswith("CRYPTO_SPOT:") for k in bd["by_timeframe"])
        assert bd["shadow_only"] is True
    finally:
        engine.close()


def test_status_endpoint_exposes_by_direction_and_stays_shadow_only(tmp_path: Path, monkeypatch):
    from app.http_auth import reset_lockouts

    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass")
    monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    reset_lockouts()
    app = build_app()
    with TestClient(app) as client:
        assert client.get("/api/shadow/status").status_code == 401
        r = client.get("/api/shadow/status", headers=_auth())
        assert r.status_code == 200
        data = r.json()
        assert "by_direction" in data
        assert {"CALL", "PUT", "by_timeframe"} <= set(data["by_direction"])
        assert data["DECISION"] == "AGUARDAR"
        assert data["REAL_ORDERS"] == 0


def test_fair_cycle_runs_off_event_loop_with_bounded_latency(tmp_path: Path):
    engine = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        _seed(engine)

        async def _probe():
            lags = []
            stop = False

            async def hb():
                while not stop:
                    t0 = time.perf_counter()
                    await asyncio.sleep(0.01)
                    lags.append((time.perf_counter() - t0 - 0.01) * 1000.0)

            task = asyncio.create_task(hb())
            res = await asyncio.to_thread(engine.run_optimizer_cycle, domain=DOMAIN_CRYPTO_SPOT, force=True, now_ms=NOW)
            stop = True
            await task
            return max(lags), res

        max_lag, res = asyncio.run(_probe())
        assert res["cycle_latency_ms"] <= (CYCLE_HARD_CAP_S + 1.0) * 1000.0
        assert max_lag < 250.0
        assert res["assets"]
    finally:
        engine.close()
