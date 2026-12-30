"""Ressalvas da revisão: proveniência/rollback nos três bancos (T32), revogação de reconexão (T25),
offline/visual (T30). Bancos temporários isolados, sem rede.
"""

from __future__ import annotations

import asyncio
import time
import base64
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.candles import Candle
from app.collection_gate import CollectionBlockedError, CollectionGate, SourceCategory, get_gate
from app.method_discovery import MethodDiscovery
from app.shadow_learning import ShadowLearningEngine
from app.store import Store
from app.xglobal import XGlobalSocket
from app.main import build_app


def _recent(minutes_ago: int) -> int:
    now = int(time.time() * 1000)
    return now - (now % 60_000) - minutes_ago * 60_000


def _candle(open_time_ms: int, symbol: str = "BTCUSDT.OTC") -> Candle:
    return Candle(
        symbol=symbol, interval="1m", open_time_ms=open_time_ms, open=100.0, high=101.0, low=99.0,
        close=100.5, volume=10.0, source="REST_HISTORICAL", received_at_ms=open_time_ms + 60_000,
        complete=True, integrity_ok=True,
    )


def _boom(*args, **kwargs):
    raise RuntimeError("SIMULATED_PROVENANCE_FAILURE")


def _count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_t32_rollback_titan_db_both_directions(tmp_path, monkeypatch):
    store = Store(tmp_path / "titan.db")
    import app.store as store_mod
    monkeypatch.setattr(store_mod, "record_provenance_in_tx", _boom)
    with pytest.raises(RuntimeError):
        store.insert_candle(_candle(1_700_000_040_000))
    assert _count(store._conn, "candles") == 0
    assert _count(store._conn, "candle_provenance") == 0
    monkeypatch.undo()
    # Sentido inverso: falha ao inserir o candle não deixa proveniência órfã.
    store.insert_candle(_candle(1_700_000_100_000))
    assert _count(store._conn, "candles") == 1
    assert _count(store._conn, "candle_provenance") == 1
    # Escrita seguinte continua consistente após o rollback.
    store.insert_candle(_candle(1_700_000_160_000))
    assert _count(store._conn, "candles") == _count(store._conn, "candle_provenance") == 2


def _shadow_row(open_time_ms):
    return {"symbol": "BTCUSDT", "domain": "CRYPTO_SPOT", "interval": "1m", "open_time_ms": open_time_ms,
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1.0, "source": "kraken"}


def test_t32_rollback_shadow_learning_db(tmp_path, monkeypatch):
    sh = ShadowLearningEngine(tmp_path / "shadow_learning.db", None, fetch_enabled=False)
    import app.shadow_learning as sh_mod
    monkeypatch.setattr(sh_mod, "record_provenance_in_tx", _boom)
    with pytest.raises(RuntimeError, match="SIMULATED_PROVENANCE_FAILURE"):
        sh.store_public_candles([_shadow_row(1_700_000_040_000), _shadow_row(1_700_000_100_000)])
    assert _count(sh._conn, "shadow_candles") == 0
    assert _count(sh._conn, "candle_provenance") == 0
    monkeypatch.undo()
    res = sh.store_public_candles([_shadow_row(1_700_000_040_000)])
    assert res["inserted"] == 1
    assert _count(sh._conn, "shadow_candles") == _count(sh._conn, "candle_provenance") == 1
    sh.close()


def test_t32_rollback_method_discovery_db(tmp_path, monkeypatch):
    md = MethodDiscovery(tmp_path / "method_discovery.db")
    import app.method_discovery as md_mod
    monkeypatch.setattr(md_mod, "record_provenance_in_tx", _boom)
    with pytest.raises(RuntimeError, match="SIMULATED_PROVENANCE_FAILURE"):
        md._store("BTCUSDT.OTC", "1m", [_candle(_recent(5)), _candle(_recent(4))])
    assert _count(md._conn, "discovery_candles") == 0
    assert _count(md._conn, "candle_provenance") == 0
    monkeypatch.undo()
    assert md._store("BTCUSDT.OTC", "1m", [_candle(_recent(5))]) == 1
    assert _count(md._conn, "discovery_candles") == _count(md._conn, "candle_provenance") == 1


def test_t32_three_dbs_have_independent_transactions(tmp_path, monkeypatch):
    """Falha em um banco não desfaz gravação já confirmada em outro: sem atomicidade global."""
    store = Store(tmp_path / "titan.db")
    store.insert_candle(_candle(1_700_000_040_000))
    md = MethodDiscovery(tmp_path / "method_discovery.db")
    import app.method_discovery as md_mod
    monkeypatch.setattr(md_mod, "record_provenance_in_tx", _boom)
    with pytest.raises(RuntimeError):
        md._store("BTCUSDT.OTC", "1m", [_candle(1_700_000_040_000)])
    assert _count(md._conn, "discovery_candles") == 0
    assert _count(store._conn, "candles") == 1


def test_t25_reconnect_after_revocation_stays_blocked():
    async def run():
        statuses = []
        gate = get_gate()
        gate.grant_for_isolated_test(SourceCategory.MARKET_DATA)
        sock = XGlobalSocket(lambda *_: None, statuses.append, url="ws://127.0.0.1:9/x", enforce_host=False)
        task = asyncio.create_task(sock.run())
        await asyncio.sleep(0.1)
        res = await gate.revoke(category=SourceCategory.MARKET_DATA, timeout_s=2.0)
        try:
            await asyncio.wait_for(task, timeout=2.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            task.cancel()
        assert res.residual_tasks == ()
        statuses.clear()
        await asyncio.wait_for(sock.run(), timeout=2.0)
        assert "CONECTADO" not in statuses
        assert statuses and statuses[-1] in ("PARADO", "BLOQUEADO")
        assert sock.connected is False
        assert gate.authorize(SourceCategory.MARKET_DATA, "xglobal_ws", "ws_connect_or_reconnect", "t25").allowed is False
        assert gate.active_tasks(SourceCategory.MARKET_DATA) == []
    asyncio.run(run())


def test_t30_offline_dashboard_visual_and_local_reads(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    store = Store(tmp_path / "t30b.db")
    for i in range(5):
        store.insert_candle(_candle(1_700_000_040_000 + i * 60_000))
    app = build_app(store)
    auth = {"Authorization": "Basic " + base64.b64encode(b"titan:titan-test-secret").decode()}
    with TestClient(app) as client:
        assert client.get("/").status_code == 401
        dash = client.get("/", headers=auth)
        assert dash.status_code == 200
        assert "text/html" in dash.headers.get("content-type", "")
        candles = client.get("/api/candles?symbol=BTCUSDT.OTC&interval=1m", headers=auth).json()
        assert candles["offline_mode"] is True and candles["collection_blocked"] is True
        assert len(candles["candles"]) == 5
        for url in ("/api/scanner", "/api/shadow/modes", "/api/ultron/status"):
            r = client.get(url, headers=auth)
            assert r.status_code in (200, 404), (url, r.status_code)
        vision = client.post("/api/ultron/vision/analyze", headers=auth, json={})
        assert vision.status_code in (200, 400, 422), vision.status_code
