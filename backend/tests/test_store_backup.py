import os
import stat

import pytest

from app.candles import Candle, check_integrity
from app.store import Store


def test_backup_to_is_consistent_and_restorable(tmp_path):
    source = Store(tmp_path / "live" / "titan.db")
    # O Store deve ativar WAL e sincronização FULL por padrão.
    assert source._conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert source._conn.execute("PRAGMA synchronous").fetchone()[0] == 2
    assert source._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    candle = check_integrity(
        Candle(
            "BTCUSDT.OTC", "1m", 1_700_000_040_000,
            100.0, 101.0, 99.0, 100.5, 12.0,
            "REST_HISTORICAL", 1_700_000_100_000,
        )
    )
    assert source.insert_candle(candle)
    source.audit("backup_test", {"marker": "preserved"})

    result = source.backup_to(tmp_path / "backups" / "snapshot.db")

    assert result["integrity"] == "ok"
    assert result["size_bytes"] > 0
    assert stat.S_IMODE(os.stat(result["path"]).st_mode) & 0o077 == 0
    assert len(result["sha256"]) == 64
    restored = Store(result["path"])
    try:
        rows = restored.candles("BTCUSDT.OTC", "1m")
        assert len(rows) == 1
        audit = restored._conn.execute(
            "SELECT kind, payload_json FROM audit ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert audit["kind"] == "backup_test"
        assert "preserved" in audit["payload_json"]
    finally:
        restored.close()
        source.close()


def test_backup_to_rejects_live_database_path(tmp_path):
    store = Store(tmp_path / "titan.db")
    try:
        with pytest.raises(ValueError, match="banco ativo"):
            store.backup_to(store.path)
    finally:
        store.close()



def test_authenticated_sqlite_backup_download(tmp_path, monkeypatch):
    import hashlib
    import sqlite3

    from fastapi.testclient import TestClient
    from app.main import build_app

    monkeypatch.setenv("APP_PASSWORD", "backup-download-secret")
    source = Store(tmp_path / "source.db")
    candle = check_integrity(
        Candle(
            "BTCUSDT.OTC", "1m", 1_700_000_040_000,
            100.0, 101.0, 99.0, 100.5, 12.0,
            "REST_HISTORICAL", 1_700_000_100_000,
        )
    )
    assert source.insert_candle(candle)
    source.audit("backup_download_test", {"marker": "downloaded"})
    app = build_app(source)

    try:
        with TestClient(app) as client:
            denied = client.get("/api/backup/sqlite")
            assert denied.status_code == 401

            token = __import__("base64").b64encode(
                b"owner:backup-download-secret"
            ).decode("ascii")
            response = client.get(
                "/api/backup/sqlite",
                headers={"Authorization": f"Basic {token}"},
            )
            assert response.status_code == 200
            assert response.headers["x-titan-backup-integrity"] == "ok"
            assert response.headers["x-titan-backup-sha256"] == hashlib.sha256(
                response.content
            ).hexdigest()
            assert response.headers["cache-control"] == "no-store"

            restored_path = tmp_path / "downloaded.sqlite3"
            restored_path.write_bytes(response.content)
            restored = sqlite3.connect(restored_path)
            try:
                assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert restored.execute(
                    "SELECT COUNT(*) FROM candles WHERE symbol='BTCUSDT.OTC'"
                ).fetchone()[0] == 1
                assert restored.execute(
                    "SELECT COUNT(*) FROM audit WHERE kind='backup_download_test'"
                ).fetchone()[0] == 1
            finally:
                restored.close()
    finally:
        source.close()

def test_conflicting_duplicate_candle_is_audited_without_overwriting(tmp_path):
    store = Store(tmp_path / "conflicts.db")
    try:
        first = check_integrity(
            Candle(
                "BTCUSDT.OTC", "1m", 1_700_000_040_000,
                100.0, 101.0, 99.0, 100.5, 12.0,
                "REST_HISTORICAL", 1_700_000_100_000,
            )
        )
        conflicting = check_integrity(
            Candle(
                "BTCUSDT.OTC", "1m", 1_700_000_040_000,
                100.0, 102.0, 99.0, 101.5, 14.0,
                "LIVE_WS", 1_700_000_101_000,
            )
        )
        assert store.insert_candle(first) is True
        assert store.insert_candle(conflicting) is False

        rows = store.candles("BTCUSDT.OTC", "1m")
        assert len(rows) == 1
        assert rows[0]["close"] == 100.5
        audit = store._conn.execute(
            "SELECT payload_json FROM audit WHERE kind='candle_content_conflict'"
        ).fetchone()
        assert audit is not None
        assert "REST_HISTORICAL" in audit["payload_json"]
        assert "LIVE_WS" in audit["payload_json"]
    finally:
        store.close()
\n

def test_same_market_candle_from_another_source_is_not_a_content_conflict(tmp_path):
    store = Store(tmp_path / "same-market.db")
    try:
        historical = check_integrity(
            Candle(
                "BTCUSDT.OTC", "1m", 1_700_000_040_000,
                100.0, 101.0, 99.0, 100.5, 12.0,
                "REST_HISTORICAL", 1_700_000_100_000,
            )
        )
        live = check_integrity(
            Candle(
                "BTCUSDT.OTC", "1m", 1_700_000_040_000,
                100.0, 101.0, 99.0, 100.5, 12.0,
                "LIVE_WS", 1_700_000_101_000,
            )
        )
        assert store.insert_candle(historical) is True
        assert store.insert_candle(live) is False
        assert store._conn.execute(
            "SELECT COUNT(*) FROM audit WHERE kind='candle_content_conflict'"
        ).fetchone()[0] == 0
        rows = store.candles("BTCUSDT.OTC", "1m")
        assert len(rows) == 1
        assert rows[0]["source"] == "REST_HISTORICAL"
    finally:
        store.close()
\n