import sqlite3

import pytest

from app.candles import Candle, check_integrity
from app.store import Store


def test_backup_to_is_consistent_and_restorable(tmp_path):
    source = Store(tmp_path / "live" / "titan.db")
    candle = check_integrity(
        Candle(
            "BTCUSDT.OTC", "1m", 1_700_000_000_000,
            100.0, 101.0, 99.0, 100.5, 12.0,
            "REST_HISTORICAL", 1_700_000_060_000,
        )
    )
    assert source.insert_candle(candle)
    source.audit("backup_test", {"marker": "preserved"})

    result = source.backup_to(tmp_path / "backups" / "snapshot.db")

    assert result["integrity"] == "ok"
    assert result["size_bytes"] > 0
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


def test_backup_to_does_not_publish_corrupt_snapshot(tmp_path, monkeypatch):
    store = Store(tmp_path / "titan.db")
    destination = tmp_path / "backup.db"

    def broken_backup(_destination):
        raise sqlite3.DatabaseError("simulated backup failure")

    monkeypatch.setattr(store._conn, "backup", broken_backup)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="simulated"):
            store.backup_to(destination)
        assert not destination.exists()
    finally:
        store.close()
