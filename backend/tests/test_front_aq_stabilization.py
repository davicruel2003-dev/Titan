"""Suíte de estabilização pós-publicação (Frente AQ).

Cobre:
- Autenticação HTTP/WS, headers de segurança e proteção contra CORS aberto.
- SQLite WAL, escrita/leitura, PRAGMA integrity_check, backup online, restore verificado,
  rejeição de backup corrompido, concorrência multi-thread e persistência após reinicialização.
- Alertas de espaço em volume (OK / WARNING >=75% / CRITICAL >=90%) sem auto-exclusão,
  e classificação honesta de armazenamento persistente vs efêmero.
- Diagnóstico operacional interno (/api/ops-diagnostics) e preservação das 12 travas permanentes.
- Reconexão WebSocket e telemetria sem polling artificial.
"""

from __future__ import annotations

import base64
import sqlite3
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.candles import Candle
from app.main import app_commit, build_app
from app.ops_diagnostics import (
    PERMANENT_LOCKS,
    SECURITY_HEADERS,
    classify_storage_persistence,
    compute_volume_space_diagnostics,
    inspect_sqlite_health,
    restore_sqlite_backup,
)
from app.store import Store


def _basic_headers(password: str, user: str = "titan") -> dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _sample_candle(open_time_ms: int, close: float = 1.1050) -> Candle:
    return Candle(
        symbol="EURUSD.OTC",
        interval="1m",
        open_time_ms=open_time_ms,
        open=1.1000,
        high=1.1100,
        low=1.0950,
        close=close,
        volume=120.0,
        source="REST_HISTORICAL",
        received_at_ms=open_time_ms + 60_000,
        complete=True,
        integrity_ok=True,
    )


def test_app_commit_supports_render_and_railway_env(monkeypatch):
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    monkeypatch.delenv("RAILWAY_GIT_COMMIT_SHA", raising=False)
    monkeypatch.delenv("GIT_COMMIT_SHA", raising=False)
    assert app_commit() == "dev"

    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "4781ae2d02b5555b19c9c76af063b39138d045c8")
    assert app_commit() == "4781ae2d02b5555b19c9c76af063b39138d045c8"

    monkeypatch.setenv("RENDER_GIT_COMMIT", "abcdef123456")
    assert app_commit() == "abcdef123456"


def test_auth_security_headers_and_cors_protection(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass-aq")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    store = Store(tmp_path / "titan.db")
    app = build_app(store=store)
    try:
        with TestClient(app) as client:
            # Public health endpoints
            r_hc = client.get("/healthz")
            assert r_hc.status_code == 200
            assert r_hc.json() == {"ok": True}
            for k, v in SECURITY_HEADERS.items():
                assert r_hc.headers.get(k) == v

            # Unauthenticated protected routes must return 401
            for path in ["/", "/api/state", "/api/evidence-center", "/api/ops-diagnostics", "/api/backup/sqlite"]:
                resp = client.get(path)
                assert resp.status_code == 401, f"{path} should reject unauthenticated access"

            # Authenticated ops-diagnostics returns 200 + security headers + no wildcard CORS
            headers = {**_basic_headers("test-secret-pass-aq"), "Origin": "https://evil.example"}
            r_ops = client.get("/api/ops-diagnostics", headers=headers)
            assert r_ops.status_code == 200
            assert r_ops.headers.get("access-control-allow-origin") is None
            for k, v in SECURITY_HEADERS.items():
                assert r_ops.headers.get(k) == v

            payload = r_ops.json()
            assert payload["service_status"] == "healthy"
            assert payload["monitoring_mode"] == "on_demand_zero_background_traffic"
            assert payload["last_healthcheck"]["ok"] is True
            assert payload["last_healthcheck"]["count"] >= 1
            assert payload["database"]["wal_enabled"] is True
            assert payload["database"]["integrity_check"] == "ok"
            assert payload["volume"]["auto_delete_enabled"] is False
            # All 12 permanent locks preserved
            for lock_k, lock_v in PERMANENT_LOCKS.items():
                assert payload["permanent_locks"][lock_k] == lock_v
    finally:
        store.close()


def test_sqlite_wal_backup_restore_and_corrupt_rejection(tmp_path):
    db_path = tmp_path / "titan.db"
    store = Store(db_path)
    try:
        store.insert_candle(_sample_candle(1_700_000_000_000, close=1.1011))
        store.insert_candle(_sample_candle(1_700_000_060_000, close=1.1022))

        health = inspect_sqlite_health(db_path)
        assert health["healthy"] is True
        assert health["wal_enabled"] is True
        assert health["integrity_check"] == "ok"
        assert health["table_count"] >= 10

        backup_path = tmp_path / "backup.sqlite3"
        meta = store.backup_to(backup_path)
        assert meta["integrity"] == "ok"
        assert meta["size_bytes"] > 0
        assert len(meta["sha256"]) == 64
    finally:
        store.close()

    # Corrupt file must be rejected without overwriting target
    corrupt_path = tmp_path / "corrupt.sqlite3"
    corrupt_path.write_bytes(b"NOT_A_VALID_SQLITE_DATABASE_HEADER_00000000")
    restored_target = tmp_path / "restored.db"
    with pytest.raises(sqlite3.DatabaseError):
        restore_sqlite_backup(corrupt_path, restored_target)
    assert not restored_target.exists()

    # Valid restore roundtrip
    res = restore_sqlite_backup(backup_path, restored_target)
    assert res["ok"] is True
    assert res["integrity"] == "ok"

    reopened = Store(restored_target)
    try:
        candles = reopened.recent_candles("EURUSD.OTC", "1m", 10)
        assert len(candles) == 2
        assert candles[-1]["close"] == pytest.approx(1.1022)
    finally:
        reopened.close()


def test_sqlite_concurrency_and_service_restart_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "restart-pass-aq")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    db_path = tmp_path / "titan.db"

    # Multi-threaded concurrent writes + reads
    store1 = Store(db_path)
    errors: list[Exception] = []

    def writer(worker_id: int):
        try:
            for i in range(15):
                ts = 1_700_100_000_000 + (worker_id * 100 + i) * 60_000
                store1.insert_candle(_sample_candle(ts, close=1.1000 + worker_id * 0.001 + i * 0.0001))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(w,)) for w in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []

    # Simulate service shutdown & restart against same persistent path
    store1.close()

    store2 = Store(db_path)
    app2 = build_app(store=store2)
    try:
        with TestClient(app2) as client:
            r_backup = client.get("/api/backup/sqlite", headers=_basic_headers("restart-pass-aq"))
            assert r_backup.status_code == 200
            assert r_backup.headers.get("X-Titan-Backup-Integrity") == "ok"

            r_ops = client.get("/api/ops-diagnostics", headers=_basic_headers("restart-pass-aq"))
            assert r_ops.status_code == 200
            ops = r_ops.json()
            assert ops["last_backup"] is not None
            assert ops["last_backup"]["integrity"] == "ok"
            assert ops["database"]["healthy"] is True

        persisted = store2.recent_candles("EURUSD.OTC", "1m", 100)
        assert len(persisted) == 60
    finally:
        store2.close()


def test_volume_alerts_never_auto_delete_and_storage_honesty(tmp_path, monkeypatch):
    monkeypatch.delenv("RAILWAY_VOLUME_MOUNT_PATH", raising=False)
    monkeypatch.delenv("TITAN_DATA_DIR", raising=False)

    # Local tmp_path must NOT be misrepresented as a persistent cloud volume
    storage = classify_storage_persistence(tmp_path / "titan.db")
    assert storage["is_persistent"] is False
    assert storage["storage_class"] == "ephemeral_or_local_fs"

    # Write a sentinel file and verify threshold alerts NEVER delete it
    sentinel = tmp_path / "important_data.bin"
    sentinel.write_bytes(b"precious-data")

    limit = 500 * 1024 * 1024
    ok_diag = compute_volume_space_diagnostics(tmp_path, configured_limit_bytes=limit, override_total_bytes=limit, override_used_bytes=int(limit * 0.20))
    assert ok_diag["alert_level"] == "OK"
    assert ok_diag["auto_delete_enabled"] is False

    warn_diag = compute_volume_space_diagnostics(tmp_path, configured_limit_bytes=limit, override_total_bytes=limit, override_used_bytes=int(limit * 0.80))
    assert warn_diag["alert_level"] == "WARNING"
    assert warn_diag["alert_message"] is not None
    assert warn_diag["auto_delete_enabled"] is False

    crit_diag = compute_volume_space_diagnostics(tmp_path, configured_limit_bytes=limit, override_total_bytes=limit, override_used_bytes=int(limit * 0.95))
    assert crit_diag["alert_level"] == "CRITICAL"
    assert crit_diag["alert_message"] is not None
    assert crit_diag["auto_delete_enabled"] is False

    # Sentinel file untouched
    assert sentinel.exists() and sentinel.read_bytes() == b"precious-data"


def test_websocket_connect_reconnect_and_telemetry(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "ws-pass-aq")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    store = Store(tmp_path / "titan.db")
    app = build_app(store=store)
    try:
        with TestClient(app) as client:
            # First authenticate over HTTP to get session cookie
            r_root = client.get("/", headers=_basic_headers("ws-pass-aq"))
            assert r_root.status_code == 200
            cookie = r_root.cookies.get("titan_session")
            assert cookie

            # Connect #1
            with client.websocket_connect("/ws", headers={"Cookie": f"titan_session={cookie}"}) as ws1:
                msg1 = ws1.receive_json()
                assert msg1["type"] == "hello"

            # Reconnect #2
            with client.websocket_connect("/ws", headers={"Cookie": f"titan_session={cookie}"}) as ws2:
                msg2 = ws2.receive_json()
                assert msg2["type"] == "hello"

            r_ops = client.get("/api/ops-diagnostics", headers=_basic_headers("ws-pass-aq"))
            assert r_ops.status_code == 200
            ws_stats = r_ops.json()["websocket"]
            assert ws_stats["total_connections"] >= 2
            assert ws_stats["reconnects_observed"] >= 1
            assert ws_stats["active_connections"] == 0
    finally:
        store.close()
