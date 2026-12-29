"""Dedicated tests proving Binance is 100% purged from TITAN's active operational pipeline,
asset selection is hard-clamped to 1..10 (default Top 10), live ranking flags Top-10 vs cut assets,
and cross-asset OnlineLossLearner updates both global weights and per-asset calibration.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.microstructure_shadow as ms
import app.shadow_learning as sl
from app.all_assets_scanner import (
    MULTI_ASSET_DEFAULT,
    MULTI_ASSET_MAX,
    MULTI_ASSET_MIN,
    parse_max_active_assets,
    select_multi_asset_ranking,
)
from app.main import build_app
from app.online_loss_learner import OnlineLossLearner, extract_causal_fingerprint
from app.store import Store
from app.xglobal_asset_catalog import PRIMARY_SOURCE, RESERVE_SOURCE, XGLOBAL_ASSET_CATALOG


def test_binance_purged_from_shadow_and_microstructure_modules(monkeypatch):
    assert not hasattr(sl, "parse_binance")
    assert all("binance" not in name.lower() for name, _, _ in sl.PUBLIC_SOURCES)
    assert sl.XGLOBAL_ONLY_MODE is True
    assert sl.BINANCE_ENABLED is False

    assert not hasattr(ms, "parse_binance_depth")
    assert not hasattr(ms, "parse_binance_trades")
    assert all("binance" not in item[0].lower() for item in ms._sources("BTCUSDT"))

    # Defaults to False even outside pytest in X Global ONLY mode
    import sys

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("TITAN_SHADOW_PUBLIC_FETCH", raising=False)
    monkeypatch.delenv("TITAN_MICROSTRUCTURE_COLLECTOR", raising=False)
    monkeypatch.delitem(sys.modules, "pytest", raising=False)
    assert sl.public_fetch_enabled() is False
    assert ms.collector_enabled() is False


def test_shadow_engine_rejects_and_ignores_binance_rows(tmp_path: Path):
    eng = sl.ShadowLearningEngine(tmp_path / "shadow_learning.db", None, fetch_enabled=False)
    try:
        res = eng.store_public_candles(
            [
                {
                    "symbol": "BTCUSDT",
                    "domain": sl.DOMAIN_CRYPTO_SPOT,
                    "interval": "1m",
                    "open_time_ms": 1_700_000_000_000,
                    "open": 100.0,
                    "high": 101.0,
                    "low": 99.0,
                    "close": 100.5,
                    "volume": 10.0,
                    "source": "BINANCE_PUBLIC_KLINES",
                }
            ]
        )
        assert res["inserted"] == 0
        assert res["rejected"] == 1

        # Even if legacy BINANCE rows exist in SQLite, load_series() ignores them
        with eng._lock:
            eng._conn.execute(
                """INSERT INTO shadow_candles
                   (symbol, domain, interval, open_time_ms, open, high, low, close, volume, source, fetched_at_ms)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                ("BTCUSDT", "CRYPTO_SPOT", "1m", 1_700_000_000_000, 100.0, 101.0, 99.0, 100.5, 10.0, "BINANCE_PUBLIC_KLINES", 1_700_000_060_000),
            )
            eng._conn.commit()
        series, _ = eng.load_series()
        assert len(series) == 0
    finally:
        eng.close()


def test_catalog_and_hard_1_to_10_asset_clamp_and_live_ranking():
    assert "BINANCE" not in RESERVE_SOURCE.upper()
    assert PRIMARY_SOURCE == "XGLOBAL_BRIDGE_PRIMARY"
    assert all(e["reserve_fallback_allowed"] is False for e in XGLOBAL_ASSET_CATALOG)
    assert all(e["data_source_policy"] == "XGLOBAL_BRIDGE_ONLY" for e in XGLOBAL_ASSET_CATALOG)

    assert MULTI_ASSET_MIN == 1
    assert MULTI_ASSET_MAX == 10
    assert MULTI_ASSET_DEFAULT == 10
    assert parse_max_active_assets(1) == 1
    assert parse_max_active_assets(10) == 10
    for bad in (0, 11, 20, -5):
        with pytest.raises(ValueError):
            parse_max_active_assets(bad)

    opps = []
    for idx in range(14):
        hr = round(0.68 - idx * 0.015, 4)
        wins = int(round(hr * 100))
        opps.append(
            {
                "symbol": f"XASSET{idx:02d}.OTC",
                "interval": "1m",
                "direction": "CALL",
                "settled_outcomes": 100,
                "wins": wins,
                "hit_rate": hr,
                "wilson_lcb_95": round(hr - 0.08, 4),
                "ev_85": round(hr * 0.85 - (1.0 - hr), 4),
                "above_breakeven_85": hr >= 0.540541,
                "anti_loss_vetoed": False,
            }
        )
    ranked = select_multi_asset_ranking(opps)
    assert ranked["effective_limit"] == 10
    assert ranked["active_assets_count"] <= 10
    assert ranked["total_scanned_assets"] == 14
    assert len(ranked["live_asset_ranking"]) == 14
    assert all(row["rank"] == i + 1 for i, row in enumerate(ranked["live_asset_ranking"]))
    assert len(ranked["cut_underperforming_assets"]) == 14 - ranked["active_assets_count"]
    assert all(not row["selected_in_top_10"] and row["cut_reason"] for row in ranked["cut_underperforming_assets"])


def test_cross_asset_online_loss_learner_updates_global_and_per_asset():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    learner = OnlineLossLearner(conn)
    candles = [
        {"open_time_ms": 1_700_000_000_000 + i * 60_000, "open": 100.0 + i * 0.1, "high": 100.5 + i * 0.1, "low": 99.8 + i * 0.1, "close": 100.2 + i * 0.1, "volume": 10.0}
        for i in range(40)
    ]
    fp_eur = extract_causal_fingerprint(candles, symbol="EURUSD.OTC", direction="CALL")
    before_btc = learner.evaluate_signal(extract_causal_fingerprint(candles, symbol="BTCUSDT.OTC", direction="CALL"), record_veto_counter=False)

    # Record losses on EURUSD.OTC — shared global weights & cross-asset patterns immediately update for BTCUSDT.OTC too!
    for k in range(5):
        learner.record_closed_trade(
            source="xglobal_bridge",
            symbol="EURUSD.OTC",
            domain="XGLOBAL_OTC",
            interval="1m",
            direction="CALL",
            won=False,
            basis_open_time_ms=candles[-1]["open_time_ms"] + k * 60_000,
            settled_at_ms=candles[-1]["open_time_ms"] + (k + 1) * 60_000,
            fingerprint=fp_eur,
            p_up_raw=0.60,
        )
    after_btc = learner.evaluate_signal(extract_causal_fingerprint(candles, symbol="BTCUSDT.OTC", direction="CALL"), record_veto_counter=False)
    assert after_btc["meta_reliability"] < before_btc["meta_reliability"]

    st = learner.status()
    assert st["cross_asset_learning"] is True
    assert st["shared_global_weights"] is True
    assert st["per_asset_calibration"] is True
    assert st["active_asset_cap"] == 10
    assert st["xglobal_only_mode"] is True
    assert st["binance_enabled"] is False
    conn.close()


def test_api_endpoints_report_xglobal_only_and_zero_binance(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "test-pass-123")
    app = build_app(store=Store(tmp_path / "titan.db"))
    auth = ("titan", "test-pass-123")
    with TestClient(app) as client:
        s1 = client.get("/api/shadow-learning/status", auth=auth).json()
        assert s1["xglobal_only_mode"] is True
        assert s1["binance_enabled"] is False
        assert s1["binance_active_feeds"] == 0
        assert s1["public_fuel"]["enabled"] is False
        assert s1["public_fuel"]["sources"] == []
        assert s1["DECISION"] == "AGUARDAR"
        assert s1["REAL_ORDERS"] == 0

        s2 = client.get("/api/shadow/microstructure/status", auth=auth).json()
        assert s2["xglobal_only_mode"] is True
        assert s2["binance_enabled"] is False
        assert "binance" not in s2["sources"]
        assert s2["DECISION"] == "AGUARDAR"
        assert s2["REAL_ORDERS"] == 0

        s3 = client.get("/api/scanner/top-ranked", auth=auth).json()
        assert s3["xglobal_only_mode"] is True
        assert s3["binance_enabled"] is False
        assert s3["source_policy"]["reserve_fallback"] is None
        assert s3["qualified_multi_asset_ranking"]["max_active_assets_cap"] == 10
        assert s3["decision"] == "AGUARDAR"
        assert s3["real_orders"] == 0
