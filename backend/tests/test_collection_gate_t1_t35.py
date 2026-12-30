"""Suite T1–T35 — Bloqueio arquitetural de coleta, proveniência, Bridge, revogação e integridade preditiva.

Executa em ambiente isolado com interceptação de rede em nível de socket, DNS,
asyncio e bibliotecas HTTP/WS. Nenhum acesso à produção, corretora ou XGlobal.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import hashlib
import os
import re
import socket
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.candles import Candle
from app.collection_gate import (
    CollectionBlockedError,
    CollectionGate,
    IngestionType,
    SourceCategory,
    connect_websocket,
    create_async_http_client,
    gated_sync_http_get,
    gated_urllib_get_bytes,
    get_candle_provenance,
    get_gate,
)
from app.combined_validation import model_hash
from app.main import build_app
from app.method_discovery import MethodDiscovery, discovery_enabled
from app.ops_diagnostics import SECURITY_HEADERS
from app.shadow_learning import ShadowLearningEngine, fetch_public_spot_candles, public_fetch_enabled
from app.store import Store
from app.xglobal import XGlobalSocket, fetch_candles, fetch_symbols_metadata
from app.xglobal_rest_feed import poll_xglobal_rest_candles, xglobal_rest_feed_enabled

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_DIR = REPO_ROOT / "backend" / "app"
FRONTEND_DIR = REPO_ROOT / "frontend"

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", ""}


def _basic_headers(password: str = "titan-test-secret") -> dict[str, str]:
    tok = base64.b64encode(f"titan:{password}".encode()).decode()
    return {"Authorization": f"Basic {tok}"}


def _sample_candle(symbol: str = "BTCUSDT.OTC", open_time_ms: int = 1_700_000_040_000) -> Candle:
    return Candle(
        symbol=symbol,
        interval="1m",
        open_time_ms=open_time_ms,
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.5,
        volume=10.0,
        source="REST_HISTORICAL",
        received_at_ms=open_time_ms + 60_000,
        complete=True,
        integrity_ok=True,
    )


@pytest.fixture()
def network_guard(monkeypatch):
    """Guarda de rede em nível baixo: socket, connect_ex, create_connection, DNS getaddrinfo e asyncio."""
    attempts: list[dict[str, Any]] = []
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create_conn = socket.create_connection
    real_getaddrinfo = socket.getaddrinfo
    real_open_conn = asyncio.open_connection

    def _is_external(host: Any) -> bool:
        if host is None:
            return False
        s = str(host).strip().lower()
        return s not in LOOPBACK_HOSTS and not s.startswith("127.")

    def guarded_connect(self, address):
        host = address[0] if isinstance(address, tuple) and address else address
        if _is_external(host):
            attempts.append({"api": "socket.connect", "target": str(address)})
            raise OSError(f"NETWORK_GUARD_BLOCKED socket.connect({address})")
        return real_connect(self, address)

    def guarded_connect_ex(self, address):
        host = address[0] if isinstance(address, tuple) and address else address
        if _is_external(host):
            attempts.append({"api": "socket.connect_ex", "target": str(address)})
            raise OSError(f"NETWORK_GUARD_BLOCKED socket.connect_ex({address})")
        return real_connect_ex(self, address)

    def guarded_create_connection(address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) and address else address
        if _is_external(host):
            attempts.append({"api": "socket.create_connection", "target": str(address)})
            raise OSError(f"NETWORK_GUARD_BLOCKED socket.create_connection({address})")
        return real_create_conn(address, *args, **kwargs)

    def guarded_getaddrinfo(host, port, *args, **kwargs):
        if _is_external(host):
            attempts.append({"api": "socket.getaddrinfo", "target": f"{host}:{port}"})
            raise socket.gaierror(f"NETWORK_GUARD_BLOCKED getaddrinfo({host})")
        return real_getaddrinfo(host, port, *args, **kwargs)

    async def guarded_open_connection(host=None, port=None, *args, **kwargs):
        if _is_external(host):
            attempts.append({"api": "asyncio.open_connection", "target": f"{host}:{port}"})
            raise OSError(f"NETWORK_GUARD_BLOCKED asyncio.open_connection({host}:{port})")
        return await real_open_conn(host, port, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
    monkeypatch.setattr(asyncio, "open_connection", guarded_open_connection)
    return attempts


@pytest.fixture(autouse=True)
def reset_default_gate():
    gate = get_gate()
    gate.revoke_sync(reason="TEST_SETUP_RESET")
    gate.clear_audit_for_tests()
    yield
    gate.revoke_sync(reason="TEST_TEARDOWN_RESET")


# ---------------------------------------------------------------------------
# T1–T14: Core gate, fail-closed, lifecycle, reads, architecture
# ---------------------------------------------------------------------------

def test_t01_missing_flags_block(monkeypatch, network_guard):
    for var in ("TITAN_LIVE_COLLECTION_ENABLED", "TITAN_XGLOBAL_DEPENDENCY_ENABLED", "TITAN_COLLECTION_GATE_MODE"):
        monkeypatch.delenv(var, raising=False)
    d = get_gate().authorize(SourceCategory.MARKET_DATA, "xglobal_rest", "fetch", "test_t01")
    assert d.allowed is False
    assert len(network_guard) == 0


def test_t02_live_collection_disabled_blocks_all_market_paths(tmp_path, network_guard):
    store = Store(tmp_path / "t02.db")
    rep = asyncio.run(poll_xglobal_rest_candles(store))
    assert rep.get("blocked") is True
    assert rep.get("inserted") == 0
    md = MethodDiscovery(tmp_path / "disc.db")
    md_rep = asyncio.run(md.poll_and_score())
    assert md_rep.get("blocked") is True
    assert md_rep.get("requests") == 0
    assert len(network_guard) == 0


def test_t03_xglobal_dependency_disabled_independent_operation(tmp_path, monkeypatch, network_guard):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    store = Store(tmp_path / "t03.db")
    store.insert_candle(_sample_candle())
    app = build_app(store)
    with TestClient(app) as client:
        r = client.get("/api/candles?symbol=BTCUSDT.OTC&interval=1m", headers=_basic_headers())
        assert r.status_code == 200
        assert len(r.json()["candles"]) == 1
    assert len(network_guard) == 0


def test_t04_lifespan_no_external_market_tasks(tmp_path, monkeypatch, network_guard):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    monkeypatch.setenv("TITAN_CONNECT", "1")
    app = build_app(Store(tmp_path / "t04.db"))
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert get_gate().active_tasks(SourceCategory.MARKET_DATA) == []
    assert len(network_guard) == 0


def test_t05_reconnect_blocked_when_denied(network_guard):
    statuses: list[str] = []
    ws = XGlobalSocket(lambda *_: None, statuses.append)
    asyncio.run(ws.run())
    assert "BLOQUEADO" in statuses
    assert ws.connected is False
    assert len(network_guard) == 0


def test_t06_shadow_polling_blocks_external_collection(tmp_path, network_guard):
    assert xglobal_rest_feed_enabled() is False
    assert public_fetch_enabled() is False
    assert discovery_enabled() is False
    rows, src, errs = fetch_public_spot_candles("BTCUSDT")
    assert rows == []
    assert src is None
    assert len(errs) >= 1 and all("CollectionBlockedError" in str(e) for e in errs)
    assert len(network_guard) == 0


def test_t07_offline_stored_read_succeeds_without_network(tmp_path, monkeypatch, network_guard):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    store = Store(tmp_path / "t07.db")
    store.insert_candle(_sample_candle())
    app = build_app(store)
    with TestClient(app) as client:
        r = client.get("/api/candles?symbol=BTCUSDT.OTC&interval=1m", headers=_basic_headers())
        assert r.status_code == 200
        body = r.json()
        assert body["offline_mode"] is True
        assert body["collection_blocked"] is True
        assert len(body["candles"]) == 1
    assert len(network_guard) == 0


def test_t08_read_query_does_not_schedule_backfill(tmp_path, monkeypatch, network_guard):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    monkeypatch.setenv("TITAN_CONNECT", "1")
    store = Store(tmp_path / "t08.db")
    app = build_app(store)
    with TestClient(app) as client:
        r = client.get("/api/candles?symbol=BTCUSDT.OTC&interval=1m", headers=_basic_headers())
        assert r.status_code == 200
        time.sleep(0.15)
        inflight = getattr(app.state.hub, "_candle_backfill_inflight", set())
        assert len(inflight) == 0
        assert get_gate().active_tasks(SourceCategory.MARKET_DATA) == []
    assert len(network_guard) == 0


def test_t09_invalid_or_ambiguous_config_fails_closed(monkeypatch, network_guard):
    for bad in ("maybe", "2", "", "yes_please", "enabled"):
        monkeypatch.setenv("TITAN_LIVE_COLLECTION_ENABLED", bad)
        d = get_gate().authorize(SourceCategory.MARKET_DATA, "xglobal_rest", "fetch", "test_t09")
        assert d.allowed is False
        assert d.reason == "AMBIGUOUS_OR_INVALID_ENV_CONFIG"
    monkeypatch.delenv("TITAN_LIVE_COLLECTION_ENABLED", raising=False)
    monkeypatch.setenv("TITAN_COLLECTION_GATE_MODE", "permissive")
    d2 = get_gate().authorize(SourceCategory.MARKET_DATA, "xglobal_rest", "fetch", "test_t09")
    assert d2.allowed is False
    assert d2.reason == "INVALID_GATE_MODE_CONFIG"
    assert len(network_guard) == 0


def test_t10_alternative_paths_blocked(tmp_path, network_guard):
    from app.service import Hub
    hub = Hub(Store(tmp_path / "t10.db"))
    assert hub.refresh_market_closed_if_stale(force=True) == set()
    assert asyncio.run(hub.refresh_market_closed_async(force=True)) == set()
    assert hub.request_candle_backfill("BTCUSDT.OTC") is False
    asyncio.run(hub.backfill())
    with pytest.raises(CollectionBlockedError):
        asyncio.run(fetch_candles(None, "BTCUSDT.OTC", "1m", 1000, 2000))
    with pytest.raises(CollectionBlockedError):
        asyncio.run(fetch_symbols_metadata(None))
    # Advisors/auxiliary cannot access market hosts even if auxiliary enabled
    d_aux = get_gate().authorize(
        SourceCategory.EXTERNAL_AUXILIARY,
        "ultron_web_tools",
        "http_get",
        "test_t10",
        url="https://symbol-prices-aggregator.mybrokerdev.com/candles",
    )
    assert d_aux.allowed is False
    assert d_aux.reason == "AUXILIARY_CANNOT_ACCESS_MARKET_HOST"
    assert len(network_guard) == 0


def test_t12_absence_of_authorization_blocks(network_guard):
    with pytest.raises(CollectionBlockedError):
        create_async_http_client(category=SourceCategory.MARKET_DATA, source="any", caller="test_t12")
    with pytest.raises(CollectionBlockedError):
        connect_websocket("wss://symbol-ws.mybrokerdev.com/ws", category=SourceCategory.MARKET_DATA, source="xglobal_ws", caller="test_t12")
    with pytest.raises(CollectionBlockedError):
        gated_urllib_get_bytes("https://api.kraken.com/0/public/OHLC", category=SourceCategory.MARKET_DATA, source="kraken", caller="test_t12")
    assert len(network_guard) == 0


def test_t13_audit_logs_match_attempts(network_guard):
    gate = get_gate()
    gate.clear_audit_for_tests()
    d1 = gate.authorize(SourceCategory.MARKET_DATA, "s1", "op1", "c1")
    d2 = gate.authorize(SourceCategory.EXTERNAL_AUXILIARY, "s2", "op2", "c2")
    logs = gate.audit_log()
    assert len(logs) == 2
    assert logs[0]["authorization_id"] == d1.authorization_id
    assert logs[1]["authorization_id"] == d2.authorization_id
    assert len(network_guard) == 0


def test_t14_architectural_import_regression():
    forbidden = {"httpx", "requests", "aiohttp", "websockets", "websocket"}
    violations: list[str] = []
    for py_file in sorted(APP_DIR.glob("*.py")):
        if py_file.name == "collection_gate.py":
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in forbidden or alias.name == "urllib.request":
                        violations.append(f"{py_file.name}:{node.lineno}:import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod.split(".")[0] in forbidden or mod == "urllib.request" or (mod == "urllib" and any(a.name == "request" for a in node.names)):
                    violations.append(f"{py_file.name}:{node.lineno}:from {mod}")
    assert violations == [], f"External client imports outside collection_gate.py: {violations}"


# ---------------------------------------------------------------------------
# T17: CSP header deterministic check (T11, T15, T16, T18 also in Chromium CDP)
# ---------------------------------------------------------------------------

def test_t17_deterministic_csp_header(tmp_path, monkeypatch, network_guard):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    app = build_app(Store(tmp_path / "t17.db"))
    with TestClient(app) as client:
        r = client.get("/healthz")
        csp = r.headers.get("Content-Security-Policy", "")
        assert "connect-src 'self'" in csp
        assert "script-src 'self'" in csp
        assert "worker-src 'self'" in csp
        assert "frame-src 'none'" in csp
        assert csp == SECURITY_HEADERS["Content-Security-Policy"]


def test_t15_static_frontend_no_xglobal_feed():
    app_js = (FRONTEND_DIR / "app.js").read_text(encoding="utf-8")
    assert "mybrokerdev.com" not in app_js
    assert "XGLOBAL_WS" not in app_js


# ---------------------------------------------------------------------------
# T19–T23: Low-level network APIs, DNS, subprocess, dynamic imports
# ---------------------------------------------------------------------------

def test_t19_socket_apis_blocked_by_guard(network_guard):
    with pytest.raises(OSError):
        s = socket.socket()
        try:
            s.connect(("symbol-prices-aggregator.mybrokerdev.com", 443))
        finally:
            s.close()
    with pytest.raises(OSError):
        s = socket.socket()
        try:
            s.connect_ex(("symbol-prices-aggregator.mybrokerdev.com", 443))
        finally:
            s.close()
    with pytest.raises(OSError):
        socket.create_connection(("symbol-prices-aggregator.mybrokerdev.com", 443), timeout=1)
    apis = {a["api"] for a in network_guard}
    assert {"socket.connect", "socket.connect_ex", "socket.create_connection"} <= apis


def test_t20_asyncio_connection_apis_blocked(network_guard):
    async def _run():
        with pytest.raises(OSError):
            await asyncio.open_connection("symbol-prices-aggregator.mybrokerdev.com", 443)
        loop = asyncio.get_running_loop()
        with pytest.raises(OSError):
            await loop.create_connection(asyncio.Protocol, "symbol-prices-aggregator.mybrokerdev.com", 443)
        s = socket.socket()
        s.setblocking(False)
        try:
            with pytest.raises(OSError):
                await loop.sock_connect(s, ("93.184.216.34", 443))
        finally:
            s.close()
    asyncio.run(_run())
    assert len(network_guard) >= 2


def test_t21_dns_getaddrinfo_blocked_for_market_hosts(network_guard):
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("symbol-prices-aggregator.mybrokerdev.com", 443)
    assert any(a["api"] == "socket.getaddrinfo" for a in network_guard)


def test_t22_subprocess_no_network_calls():
    bad: list[str] = []
    for py_file in sorted(APP_DIR.glob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        for m in re.finditer(r"subprocess\.(run|Popen|call|check_output|check_call)\([^)]*\)", text):
            snippet = m.group(0)
            if any(k in snippet.lower() for k in ("curl", "wget", "http://", "https://", "nc ", "ssh")):
                bad.append(f"{py_file.name}:{snippet[:80]}")
    assert bad == []


def test_t23_dynamic_imports_no_network_clients():
    bad: list[str] = []
    pat = re.compile(r"(__import__|import_module)\s*\([^)]*(httpx|requests|aiohttp|websockets|urllib\.request)[^)]*\)")
    for py_file in sorted(APP_DIR.glob("*.py")):
        if py_file.name == "collection_gate.py":
            continue
        text = py_file.read_text(encoding="utf-8")
        for m in pat.finditer(text):
            bad.append(f"{py_file.name}:{m.group(0)}")
    assert bad == []


# ---------------------------------------------------------------------------
# T24–T27 & T34: Revocation barrier, stale clients/callbacks, concurrency
# ---------------------------------------------------------------------------

def test_t24_t25_t26_t34_revocation_barrier_and_stale_references(network_guard):
    async def _run():
        gate = CollectionGate()
        ep = gate.grant_for_isolated_test(SourceCategory.MARKET_DATA)

        # Create wrapped client and named task under epoch
        client = create_async_http_client(
            category=SourceCategory.MARKET_DATA,
            source="test_src",
            caller="test_t34",
            gate=gate,
        )
        started = asyncio.Event()

        async def _worker(task_epoch: int):
            started.set()
            while gate.is_epoch_valid(task_epoch):
                await asyncio.sleep(0.02)

        task = gate.start_named_task(
            "market-worker",
            _worker,
            category=SourceCategory.MARKET_DATA,
            source="test_src",
            caller="test_t34",
        )
        await started.wait()
        assert gate.active_tasks(SourceCategory.MARKET_DATA) == ["market-worker"]
        assert gate.active_clients_count(SourceCategory.MARKET_DATA) == 1

        # Revocation barrier
        res = await gate.revoke(category=SourceCategory.MARKET_DATA, timeout_s=2.0)
        assert res.ok is True
        assert res.stop_condition is False
        assert res.new_epoch == ep + 1
        assert res.residual_tasks == ()
        assert res.residual_clients == 0
        assert task.done()
        assert gate.active_tasks(SourceCategory.MARKET_DATA) == []
        assert gate.active_clients_count(SourceCategory.MARKET_DATA) == 0

        # T24: new ops blocked after revoke
        assert gate.authorize(SourceCategory.MARKET_DATA, "test_src", "op", "test_t24").allowed is False

        # T26: stale callback dropped & old client fails
        assert gate.drop_if_stale(ep, "old_callback") is False
        with pytest.raises(CollectionBlockedError):
            await client.get("https://example.invalid/test")

        # T34 timeout -> STOP_CONDITION
        gate.grant_for_isolated_test(SourceCategory.MARKET_DATA)

        async def _stubborn(_ep: int):
            deadline = time.monotonic() + 0.35
            while time.monotonic() < deadline:
                try:
                    await asyncio.sleep(0.05)
                except asyncio.CancelledError:
                    pass

        gate.start_named_task("stubborn", _stubborn, category=SourceCategory.MARKET_DATA, source="test_src", caller="t34")
        await asyncio.sleep(0.02)
        res_to = await gate.revoke(category=SourceCategory.MARKET_DATA, timeout_s=0.05)
        assert res_to.ok is False
        assert res_to.stop_condition is True
        assert "stubborn" in res_to.residual_tasks
        await asyncio.sleep(0.55)

    asyncio.run(_run())
    assert len(network_guard) == 0


def test_t27_idempotent_single_flight_concurrency(network_guard):
    async def _run():
        gate = CollectionGate()
        gate.grant_for_isolated_test(SourceCategory.MARKET_DATA)
        runs = 0

        async def _worker(_ep: int):
            nonlocal runs
            runs += 1
            await asyncio.sleep(0.2)

        t1 = gate.start_named_task("singleton", _worker, category=SourceCategory.MARKET_DATA, source="s", caller="t27")
        t2 = gate.start_named_task("singleton", _worker, category=SourceCategory.MARKET_DATA, source="s", caller="t27")
        assert t1 is t2
        await asyncio.sleep(0.02)
        assert runs == 1
        assert gate.active_tasks(SourceCategory.MARKET_DATA) == ["singleton"]
        await gate.revoke(category=SourceCategory.MARKET_DATA, timeout_s=2.0)

    asyncio.run(_run())
    assert len(network_guard) == 0


# ---------------------------------------------------------------------------
# T28 & T31: Bridge closed by default, auth + validation + audit without payload
# ---------------------------------------------------------------------------

def test_t28_t31_bridge_closed_by_default(tmp_path, monkeypatch, network_guard):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    store = Store(tmp_path / "t31.db")
    app = build_app(store)
    payload = {
        "symbol": "BTCUSDT.OTC",
        "interval": "1m",
        "marketClosed": False,
        "candles": [
            {"open_time_ms": 1_700_000_040_000, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1.0}
        ],
    }
    with TestClient(app) as client:
        # Unauthenticated -> 401
        r_unauth = client.post("/api/bridge/candles", json=payload)
        assert r_unauth.status_code == 401

        # Authenticated while LIVE_COLLECTION_ENABLED=False -> 423 Locked, 0 rows persisted
        get_gate().clear_audit_for_tests()
        r_blocked = client.post("/api/bridge/candles", json=payload, headers=_basic_headers())
        assert r_blocked.status_code == 423
        body = r_blocked.json()
        assert body["ok"] is False
        assert body["reason"] == "BRIDGE_INGEST_BLOCKED"
        assert body["authorization_id"].startswith("gate-")

        # Zero candles persisted and zero bridge_asset_flags persisted
        cnt = store._conn.execute("SELECT COUNT(*) FROM candles").fetchone()[0]
        assert cnt == 0
        flags_tbl = store._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='bridge_asset_flags'"
        ).fetchone()
        if flags_tbl:
            assert store._conn.execute("SELECT COUNT(*) FROM bridge_asset_flags").fetchone()[0] == 0

        # Audit log recorded WITHOUT candle payload
        bridge_logs = get_gate().bridge_audit_log()
        assert len(bridge_logs) == 1
        entry = bridge_logs[0]
        assert entry["status_code"] == 423
        assert entry["declared_candles"] == 1
        assert "candles" not in entry
        assert "100.5" not in str(entry)
    assert len(network_guard) == 0


# ---------------------------------------------------------------------------
# T29, T32, T33: Provenance atomicity across 3 SQLite DBs & legacy labeling
# ---------------------------------------------------------------------------

def test_t29_t32_provenance_atomicity_all_three_dbs(tmp_path, monkeypatch, network_guard):
    # 1. Main store (titan.db)
    store = Store(tmp_path / "titan.db")
    c = _sample_candle()
    assert store.insert_candle(c, authorization_id="auth-123", ingest_path="test_path", ingestion_type=IngestionType.TITAN_COLLECTION) is True
    prov = store.candle_provenance(c.symbol, c.interval, c.open_time_ms)
    assert prov["legacy"] is False
    assert prov["authorization_id"] == "auth-123"
    assert prov["ingest_path"] == "test_path"
    assert prov["ingestion_type"] == "TITAN_COLLECTION"

    # Simulated provenance failure rolls back candle too (atomicity)
    import app.store as store_mod
    def _boom(*args, **kwargs):
        raise RuntimeError("SIMULATED_PROVENANCE_FAILURE")
    monkeypatch.setattr(store_mod, "record_provenance_in_tx", _boom)
    c2 = _sample_candle(open_time_ms=1_700_000_100_000)
    with pytest.raises(RuntimeError, match="SIMULATED_PROVENANCE_FAILURE"):
        store.insert_candle(c2)
    # Neither candle nor provenance exists for c2
    row = store._conn.execute("SELECT COUNT(*) FROM candles WHERE open_time_ms=?", (c2.open_time_ms,)).fetchone()[0]
    assert row == 0

    # 2. Shadow DB (shadow_learning.db)
    sh = ShadowLearningEngine(tmp_path / "shadow_learning.db")
    sh.store_public_candles([{
        "symbol": "BTCUSDT",
        "domain": "CRYPTO_SPOT",
        "interval": "1m",
        "open_time_ms": 1_700_000_040_000,
        "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1.0,
        "source": "kraken",
    }])
    sh_prov = get_candle_provenance(sh._conn, candle_table="shadow_candles", symbol="BTCUSDT", domain="CRYPTO_SPOT", interval="1m", open_time_ms=1_700_000_040_000)
    assert sh_prov["legacy"] is False
    assert sh_prov["ingest_path"] == "shadow_learning.ingest_public_candles"
    sh.close()

    # 3. Discovery DB (method_discovery.db)
    md = MethodDiscovery(tmp_path / "method_discovery.db")
    md._store("BTCUSDT.OTC", "1m", [c])
    md_prov = get_candle_provenance(md._conn, candle_table="discovery_candles", symbol="BTCUSDT.OTC", domain="XGLOBAL_OTC", interval="1m", open_time_ms=c.open_time_ms)
    assert md_prov["legacy"] is False
    assert md_prov["ingest_path"] == "method_discovery._store"
    assert len(network_guard) == 0


def test_t33_legacy_candles_labeled_unknown_no_invented_origin(tmp_path, network_guard):
    store = Store(tmp_path / "legacy.db")
    c = _sample_candle()
    # Insert legacy candle directly without provenance row
    store._conn.execute(
        "INSERT INTO candles VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (c.symbol, c.interval, c.open_time_ms, c.open, c.high, c.low, c.close, c.volume, c.source, c.received_at_ms, 1, 1, c.content_sha256()),
    )
    store._conn.commit()
    prov = store.candle_provenance(c.symbol, c.interval, c.open_time_ms)
    assert prov["legacy"] is True
    assert prov["source"] == "LEGADO/DESCONHECIDO"
    assert prov["authorization_id"] == "LEGADO/DESCONHECIDO"
    assert prov["ingest_path"] == "LEGADO/DESCONHECIDO"
    assert len(network_guard) == 0


# ---------------------------------------------------------------------------
# T30 & T35: Offline preservation, protected hashes, V2 model & predictive integrity
# ---------------------------------------------------------------------------

def test_t30_protected_hashes_and_offline_endpoints(tmp_path, monkeypatch, network_guard):
    expected = {
        REPO_ROOT / "backend" / "app" / "http_auth.py": "12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e",
        REPO_ROOT / "backend" / "requirements.txt": "be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e",
        REPO_ROOT / "render.yaml": "f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46",
    }
    for p, h in expected.items():
        assert hashlib.sha256(p.read_bytes()).hexdigest() == h

    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    store = Store(tmp_path / "t30.db")
    app = build_app(store)
    with TestClient(app) as client:
        r_dash = client.get("/", headers=_basic_headers())
        assert r_dash.status_code == 200
        r_empty = client.get("/api/candles?symbol=BTCUSDT.OTC&interval=1m", headers=_basic_headers())
        assert r_empty.status_code == 200
        body = r_empty.json()
        assert body["data_available"] is False
        assert body["stale"] is True
        assert body["offline_mode"] is True
    assert len(network_guard) == 0


def test_t35_predictive_integrity_and_v2_model_hash(tmp_path, network_guard):
    import app.method_discovery as md_mod
    assert model_hash(md_mod) == "99ea6bc29cfb86d35840dbce97be8d827c6ed88102bff1191ffd80fefbacd4ba"
    # Deterministic output on a fixed non-representative fixture
    md = MethodDiscovery(tmp_path / "t35.db")
    bars = [
        {"open_time_ms": 1_700_000_000_000 + i * 60_000, "open": 100.0 + i * 0.1, "high": 100.5 + i * 0.1, "low": 99.5 + i * 0.1, "close": 100.2 + i * 0.1}
        for i in range(60)
    ]
    cand = {"domain": "XGLOBAL_OTC", "interval": "5m"}
    out1 = md._combined_direction(cand, bars, 59, "BTCUSDT.OTC", {})
    out2 = md._combined_direction(cand, bars, 59, "BTCUSDT.OTC", {})
    assert out1 == out2
    assert len(network_guard) == 0
