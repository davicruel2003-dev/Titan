"""Tests for live champion scorecard/auto-demotion, low-accuracy suppression,
timeframe-aware causal 5m/15m prediction, and authenticated GET /api/shadow/predictions."""

from __future__ import annotations


import pytest


@pytest.fixture(autouse=True)
def _legacy_runtime_on_for_legacy_tests(monkeypatch):
    """Estes testes cobrem o preditor legado; em produção ele fica desligado."""
    monkeypatch.setattr("app.shadow_learning.LEGACY_SHADOW_PREDICTOR_RUNTIME", True)
    monkeypatch.setattr("app.shadow_learning.LEGACY_SHADOW_OPTIMIZER_RUNTIME", True)

import base64
import math
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import build_app
from app.shadow_learning import (
    DOMAIN_CRYPTO_SPOT,
    LOW_ACCURACY_MIN_N,
    SHADOW_ABSTAIN,
    SHADOW_DOWN,
    SHADOW_UP,
    ShadowLearningEngine,
    compute_causal_candle_indicators,
    shadow_predict,
)
from app.shadow_optimizer import (
    LIVE_DEMOTION_MIN_N,
    config_hash,
    wilson_lcb_95,
    wilson_ucb_95,
)


def _auth(password: str = "test-secret-pass") -> dict[str, str]:
    tok = base64.b64encode(f"titan:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {tok}"}


def _make_candles(
    symbol: str = "BTCUSDT",
    interval: str = "15m",
    n: int = 80,
    start_ms: int = 1_766_000_000_000,
    step_ms: int = 900_000,
) -> list[dict]:
    rows = []
    price = 100.0
    for i in range(n):
        # Deterministic oscillating series with realistic wicks (no synthetic claims; unit test fixture)
        delta = math.sin(i * 0.55) * 0.9 + math.cos(i * 1.1) * 0.4
        o = price
        c = max(1.0, o + delta)
        h = max(o, c) + 0.35
        l = min(o, c) - 0.30
        rows.append(
            {
                "symbol": symbol,
                "domain": DOMAIN_CRYPTO_SPOT,
                "interval": interval,
                "open_time_ms": start_ms + i * step_ms,
                "open": round(o, 4),
                "high": round(h, 4),
                "low": round(l, 4),
                "close": round(c, 4),
                "volume": 100.0 + (i % 7) * 5.0,
                "source": "test_fixture",
            }
        )
        price = c
    return rows


def test_live_champion_post_promotion_scorecard_and_auto_demotion(tmp_path: Path):
    engine = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        opt = engine.optimizer
        cfg = {"signal_mode": "mean_reversion_rsi", "min_confidence": 0.56}
        cfg_h = config_hash(cfg)
        metrics = {
            "oos_brier": 0.24,
            "oos_ece": 0.04,
            "oos_hit_rate": 0.62,
            "oos_directional_n": 60,
            "oos_hits": 37,
            "oos_wilson_lcb_95": wilson_lcb_95(37, 60),
            "oos_ev_at_85_payout": 0.62 * 0.85 - 0.38,
            "oos_abstain_rate": 0.5,
            "oos_anti_loss_triggers": 0,
        }
        promoted_at = 1_766_500_000_000
        with engine._lock:
            opt._upsert_domain_champion(DOMAIN_CRYPTO_SPOT, cfg, cfg_h, metrics, 500, promoted_at)
            opt._upsert_timeframe_champion(DOMAIN_CRYPTO_SPOT, "15m", cfg, cfg_h, metrics, 500, promoted_at)
            opt._upsert_asset_champion(DOMAIN_CRYPTO_SPOT, "ADAUSDT", cfg, cfg_h, metrics, 500, promoted_at)
            engine._conn.commit()

        # Pre-promotion outcomes MUST be ignored
        pre_events = opt.record_live_outcome(
            domain=DOMAIN_CRYPTO_SPOT,
            symbol="ADAUSDT",
            interval="15m",
            hit=0,
            scored_at_ms=promoted_at - 1000,
        )
        assert pre_events == []
        sc_before = opt.live_scorecards()
        assert len(sc_before["active_scorecards"]) == 3
        assert all(s["live_total"] == 0 for s in sc_before["active_scorecards"])

        # Feed LIVE_DEMOTION_MIN_N degraded outcomes (8 wins, 12 losses = 40% < 50%)
        demoted_all = []
        for i in range(LIVE_DEMOTION_MIN_N):
            hit = 1 if i < 8 else 0
            ev = opt.record_live_outcome(
                domain=DOMAIN_CRYPTO_SPOT,
                symbol="ADAUSDT",
                interval="15m",
                hit=hit,
                scored_at_ms=promoted_at + (i + 1) * 60_000,
            )
            demoted_all.extend(ev)

        assert len(demoted_all) == 3  # DOMAIN, TIMEFRAME, ASSET all auto-demoted
        assert {e["scope"] for e in demoted_all} == {"DOMAIN", "TIMEFRAME", "ASSET"}
        assert all(e["live_total"] == LIVE_DEMOTION_MIN_N for e in demoted_all)
        assert all(abs(e["live_hit_rate"] - 0.40) < 1e-12 for e in demoted_all)

        # Active champion tables must be cleared for those demoted champions
        assert opt._get_domain_champion(DOMAIN_CRYPTO_SPOT) is None
        assert opt._get_timeframe_champion(DOMAIN_CRYPTO_SPOT, "15m") is None
        assert opt._get_asset_champion(DOMAIN_CRYPTO_SPOT, "ADAUSDT") is None

        # Audit trail persists in optimizer.status()["live_scorecard"]
        st = opt.status()
        assert st["live_scorecard"]["demoted_count"] == 3
        assert len(st["live_scorecard"]["demoted_champions"]) == 3
        assert st["DECISION"] == "AGUARDAR"
        assert st["REAL_ORDERS"] == 0
        assert st["shadow_only"] is True
    finally:
        engine.close()


def test_healthy_live_champion_is_not_demoted(tmp_path: Path):
    engine = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        opt = engine.optimizer
        cfg = {"signal_mode": "mean_reversion_rsi", "min_confidence": 0.56}
        cfg_h = config_hash(cfg)
        metrics = {
            "oos_brier": 0.24,
            "oos_ece": 0.04,
            "oos_hit_rate": 0.62,
            "oos_directional_n": 60,
            "oos_hits": 37,
            "oos_wilson_lcb_95": wilson_lcb_95(37, 60),
            "oos_ev_at_85_payout": 0.62 * 0.85 - 0.38,
            "oos_abstain_rate": 0.5,
            "oos_anti_loss_triggers": 0,
        }
        promoted_at = 1_766_500_000_000
        with engine._lock:
            opt._upsert_timeframe_champion(DOMAIN_CRYPTO_SPOT, "5m", cfg, cfg_h, metrics, 500, promoted_at)
            engine._conn.commit()

        # 14 wins / 6 losses = 70% -> must stay active
        for i in range(LIVE_DEMOTION_MIN_N):
            hit = 1 if i < 14 else 0
            ev = opt.record_live_outcome(
                domain=DOMAIN_CRYPTO_SPOT,
                symbol="XRPUSDT",
                interval="5m",
                hit=hit,
                scored_at_ms=promoted_at + (i + 1) * 300_000,
            )
            assert ev == []

        assert opt._get_timeframe_champion(DOMAIN_CRYPTO_SPOT, "5m") is not None
        sc = opt.live_scorecards()
        assert sc["demoted_count"] == 0
        assert len(sc["active_scorecards"]) == 1
        assert sc["active_scorecards"][0]["live_hits"] == 14
        assert sc["active_scorecards"][0]["live_losses"] == 6
    finally:
        engine.close()


def test_low_accuracy_suppression_guard_blocks_bleeding_series(tmp_path: Path):
    engine = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        t0 = 1_766_000_000_000
        # Insert 20 scored directional predictions with only 5 wins (25% -> UCB95 = 0.468 < 0.5405)
        with engine._lock:
            for i in range(LOW_ACCURACY_MIN_N):
                hit = 1 if i < 5 else 0
                engine._conn.execute(
                    """INSERT INTO shadow_predictions (
                         symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                         basis_close, prediction, raw_prediction, p_up,
                         anti_loss_guard, repeat_loss_block, low_accuracy_suppression,
                         regime, volatility_bucket, created_at_ms, outcome, target_close, hit, scored_at_ms
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        "ADAUSDT", DOMAIN_CRYPTO_SPOT, "15m",
                        t0 + i * 900_000, t0 + (i + 1) * 900_000,
                        1.0, SHADOW_UP, SHADOW_UP, 0.62,
                        0, 0, 0,
                        "RANGING", "MEDIUM", t0 + i * 900_000,
                        "UP" if hit else "DOWN", 1.01 if hit else 0.99, hit, t0 + (i + 1) * 900_000,
                    ),
                )
            engine._conn.commit()
        assert wilson_ucb_95(5, LOW_ACCURACY_MIN_N) < 0.5405
        assert engine._is_low_accuracy_suppressed("ADAUSDT", DOMAIN_CRYPTO_SPOT, "15m") is True
        # Other series remain unaffected (strict isolation)
        assert engine._is_low_accuracy_suppressed("XRPUSDT", DOMAIN_CRYPTO_SPOT, "5m") is False
    finally:
        engine.close()


def test_causal_future_perturbation_zero_diff_for_predict_and_indicators():
    candles = _make_candles(symbol="ETHUSDT", interval="15m", n=80)
    cut = 45
    perturbed = [dict(c) for c in candles]
    for i in range(cut + 1, len(perturbed)):
        perturbed[i]["open"] = float(perturbed[i]["open"]) * 2.5
        perturbed[i]["high"] = float(perturbed[i]["high"]) * 3.0
        perturbed[i]["low"] = float(perturbed[i]["low"]) * 0.2
        perturbed[i]["close"] = float(perturbed[i]["close"]) * 2.8

    max_diff = 0.0
    for itv in ("1m", "5m", "15m"):
        for idx in range(25, cut + 1):
            orig_closes = [float(c["close"]) for c in candles[: idx + 1]]
            pert_closes = [float(c["close"]) for c in perturbed[: idx + 1]]
            d1, p1 = shadow_predict(orig_closes, interval=itv)
            d2, p2 = shadow_predict(pert_closes, interval=itv)
            assert d1 == d2
            max_diff = max(max_diff, abs(p1 - p2))

    for idx in range(25, cut + 1):
        ind1 = compute_causal_candle_indicators(candles[: idx + 1])
        ind2 = compute_causal_candle_indicators(perturbed[: idx + 1])
        assert ind1 == ind2
        for k in ("rsi", "bb_z", "wick_ratio", "body_ratio"):
            if ind1[k] is not None and ind2[k] is not None:
                max_diff = max(max_diff, abs(float(ind1[k]) - float(ind2[k])))

    assert max_diff == 0.0


def test_15m_mean_reversion_direction_on_overextended_run():
    # Strictly rising sequence -> RSI near 100 and rev5 < 0 -> 15m/5m must signal SHADOW_DOWN (mean reversion)
    rising = [100.0 + i * 0.5 for i in range(30)]
    pred_15m, p_15m = shadow_predict(rising, interval="15m")
    pred_5m, p_5m = shadow_predict(rising, interval="5m")
    assert pred_15m == SHADOW_DOWN and p_15m < 0.44
    assert pred_5m == SHADOW_DOWN and p_5m < 0.44

    # Strictly falling sequence -> 15m/5m must signal SHADOW_UP (mean reversion)
    falling = [130.0 - i * 0.5 for i in range(30)]
    pred_15m_f, p_15m_f = shadow_predict(falling, interval="15m")
    assert pred_15m_f == SHADOW_UP and p_15m_f > 0.56


def test_shadow_predictions_endpoint_auth_filters_and_candle_fields(tmp_path: Path, monkeypatch):
    from app.http_auth import reset_lockouts

    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass")
    monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    reset_lockouts()

    app = build_app()
    with TestClient(app) as client:
        # Unauthenticated MUST return 401
        assert client.get("/api/shadow/predictions").status_code == 401

        # Seed real-shaped closed candles into shadow engine and run a cycle
        engine = app.state.shadow_learning
        now_ms = 1_766_900_000_000
        candles_15m = _make_candles("BTCUSDT", "15m", n=60, start_ms=now_ms - 65 * 900_000, step_ms=900_000)
        candles_1m = _make_candles("XRPUSDT", "1m", n=60, start_ms=now_ms - 65 * 60_000, step_ms=60_000)
        engine.store_public_candles(candles_15m + candles_1m, now_ms=now_ms)
        engine.run_cycle(now_ms=now_ms)

        # Validation of limit bounds
        assert client.get("/api/shadow/predictions?limit=0", headers=_auth()).status_code == 422
        assert client.get("/api/shadow/predictions?limit=501", headers=_auth()).status_code == 422

        # Authenticated request returns 200 with full candle-by-candle fields
        resp = client.get("/api/shadow/predictions?limit=25", headers=_auth())
        assert resp.status_code == 200
        body = resp.json()
        assert body["shadow_only"] is True
        assert body["DECISION"] == "AGUARDAR"
        assert body["REAL_ORDERS"] == 0
        assert body["synthetic_data"] is False
        assert body["count"] > 0
        assert body["count"] <= 25

        required_fields = {
            "symbol",
            "interval",
            "open_time_ms",
            "direction",
            "outcome",
            "confidence",
            "regime",
            "volatility_bucket",
            "rsi",
            "bb_z",
            "wick_ratio",
            "streak",
            "body_ratio",
        }
        first = body["predictions"][0]
        assert required_fields <= set(first.keys())
        assert first["direction"] in {"CALL", "PUT", "ABSTAIN"}
        assert first["outcome"] in {"WIN", "LOSS", "ABSTAIN", "TIE", "PENDING"}
        assert first["rsi"] is not None
        assert first["bb_z"] is not None
        assert first["wick_ratio"] is not None
        assert first["body_ratio"] is not None

        # Filtering by symbol & interval
        resp_f = client.get("/api/shadow/predictions?symbol=BTCUSDT&interval=15m&limit=10", headers=_auth())
        assert resp_f.status_code == 200
        f_body = resp_f.json()
        assert f_body["count"] > 0
        assert all(p["symbol"] == "BTCUSDT" and p["interval"] == "15m" for p in f_body["predictions"])

        # Filtering by direction
        resp_d = client.get("/api/shadow/predictions?direction=CALL&limit=10", headers=_auth())
        assert resp_d.status_code == 200
        d_body = resp_d.json()
        assert all(p["direction"] == "CALL" for p in d_body["predictions"])
