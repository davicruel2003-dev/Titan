import gzip
import hashlib
import sqlite3

from app import sqlite_backup
from app.store import Store


class _Cursor:
    def __init__(self, row=None, rows=None):
        self.row = row
        self.rows = rows or []

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class _NeonMemory:
    def __init__(self):
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params=None):
        if query.startswith("INSERT INTO titan_sqlite_snapshots"):
            payload, digest, size, commit = params
            self.rows.insert(0, (payload, digest, size, commit))
        elif query.startswith("DELETE FROM titan_sqlite_snapshots"):
            keep = params[0]
            self.rows = self.rows[:keep]
        elif query.startswith("SELECT payload, sha256, uncompressed_bytes"):
            return _Cursor(rows=[row[:3] for row in self.rows[:3]])
        return _Cursor()


def test_snapshot_round_trip_and_restore(monkeypatch, tmp_path):
    neon = _NeonMemory()
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)

    source = tmp_path / "source.sqlite3"
    store = Store(source)
    store.audit("snapshot-test", {"value": 42})
    assert sqlite_backup.save_snapshot(store) is True
    store.close()

    restored = tmp_path / "restored.sqlite3"
    assert sqlite_backup.restore_sqlite(restored) is True
    with sqlite3.connect(restored) as conn:
        row = conn.execute("SELECT kind, payload_json FROM audit").fetchone()
    assert row[0] == "snapshot-test"
    assert '"value": 42' in row[1]


def test_restore_skips_corrupt_latest_and_uses_previous(monkeypatch, tmp_path):
    neon = _NeonMemory()
    valid = sqlite3.connect(":memory:")
    valid.execute("CREATE TABLE proof (value TEXT)")
    valid.execute("INSERT INTO proof VALUES ('older-valid')")
    backup = sqlite3.connect(":memory:")
    valid.backup(backup)
    raw = backup.serialize()
    compressed = gzip.compress(raw)
    neon.rows.append((compressed, hashlib.sha256(raw).hexdigest(), len(raw), "commit"))
    neon.rows.insert(0, (b"not-gzip", "bad-hash", 12, "commit"))
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)

    target = tmp_path / "restored.sqlite3"
    assert sqlite_backup.restore_sqlite(target) is True
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT value FROM proof").fetchone()[0] == "older-valid"


def test_restore_does_not_replace_healthy_local_database(monkeypatch, tmp_path):
    neon = _NeonMemory()
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)
    target = tmp_path / "healthy.sqlite3"
    with sqlite3.connect(target) as conn:
        conn.execute("CREATE TABLE proof (value TEXT)")
        conn.execute("INSERT INTO proof VALUES ('local')")
    assert sqlite_backup.restore_sqlite(target) is False
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT value FROM proof").fetchone()[0] == "local"



def test_restore_replaces_corrupt_local_database(monkeypatch, tmp_path):
    neon = _NeonMemory()
    valid = sqlite3.connect(":memory:")
    valid.execute("CREATE TABLE proof (value TEXT)")
    valid.execute("INSERT INTO proof VALUES ('restored-from-neon')")
    backup = sqlite3.connect(":memory:")
    valid.backup(backup)
    raw = backup.serialize()
    neon.rows.append((gzip.compress(raw), hashlib.sha256(raw).hexdigest(), len(raw), "commit"))
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)

    target = tmp_path / "corrupt.sqlite3"
    target.write_bytes(b"not a valid sqlite database")
    assert sqlite_backup.restore_sqlite(target) is True
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT value FROM proof").fetchone()[0] == "restored-from-neon"



def test_restore_blocks_startup_when_no_snapshot_exists(monkeypatch, tmp_path):
    neon = _NeonMemory()
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)
    target = tmp_path / "missing.sqlite3"

    import pytest
    with pytest.raises(RuntimeError, match="nenhum snapshot"):
        sqlite_backup.restore_sqlite(target)
    assert not target.exists()


def test_restore_blocks_startup_when_neon_is_unavailable(monkeypatch, tmp_path):
    def unavailable(*args, **kwargs):
        raise OSError("Neon unavailable")

    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", unavailable)
    target = tmp_path / "missing.sqlite3"

    import pytest
    with pytest.raises(RuntimeError, match="inicialização bloqueada"):
        sqlite_backup.restore_sqlite(target)
    assert not target.exists()


def test_restore_blocks_startup_when_all_snapshots_are_invalid(monkeypatch, tmp_path):
    neon = _NeonMemory()
    neon.rows.append((b"invalid-gzip", "bad-hash", 10, "commit"))
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)
    target = tmp_path / "corrupt.sqlite3"
    target.write_bytes(b"corrupt-local-db")

    import pytest
    with pytest.raises(RuntimeError, match="Todos os snapshots"):
        sqlite_backup.restore_sqlite(target)
    assert target.read_bytes() == b"corrupt-local-db"
