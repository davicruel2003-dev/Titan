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


def _valid_store_snapshot(tmp_path, label):
    store = Store(tmp_path / f"{label}.sqlite3")
    store.audit(label, {"value": label})
    backup = sqlite3.connect(":memory:")
    store._conn.backup(backup)
    raw = backup.serialize()
    backup.close()
    store.close()
    return (gzip.compress(raw), hashlib.sha256(raw).hexdigest(), len(raw), "commit")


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
    neon.rows.append(_valid_store_snapshot(tmp_path, "older-valid"))
    neon.rows.insert(0, (b"not-gzip", "bad-hash", 12, "commit"))
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)

    target = tmp_path / "restored.sqlite3"
    assert sqlite_backup.restore_sqlite(target) is True
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT kind FROM audit WHERE kind='older-valid'").fetchone()[0] == "older-valid"


def test_restore_does_not_replace_healthy_local_database(monkeypatch, tmp_path):
    neon = _NeonMemory()
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)
    target = tmp_path / "healthy.sqlite3"
    store = Store(target)
    store.audit("local-healthy", {"value": "local"})
    store.close()
    assert sqlite_backup.restore_sqlite(target) is False
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT kind FROM audit WHERE kind='local-healthy'").fetchone()[0] == "local-healthy"



def test_restore_preserves_corrupt_local_database_before_replacing_it(monkeypatch, tmp_path):
    neon = _NeonMemory()
    neon.rows.append(_valid_store_snapshot(tmp_path, "restored-from-neon"))
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)

    target = tmp_path / "corrupt.sqlite3"
    original = b"not a valid sqlite database"
    target.write_bytes(original)
    assert sqlite_backup.restore_sqlite(target) is True

    preserved = list(tmp_path.glob("corrupt.sqlite3.corrupt-*.sqlite3"))
    assert len(preserved) == 1
    assert preserved[0].read_bytes() == original
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT kind FROM audit WHERE kind='restored-from-neon'").fetchone()[0] == "restored-from-neon"


def test_restore_does_not_replace_corrupt_local_database_if_preservation_fails(monkeypatch, tmp_path):
    import pytest

    neon = _NeonMemory()
    neon.rows.append(_valid_store_snapshot(tmp_path, "valid-neon-copy"))
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)
    monkeypatch.setattr(
        sqlite_backup,
        "_preserve_local_file",
        lambda path: (_ for _ in ()).throw(OSError("disk full")),
    )

    target = tmp_path / "corrupt.sqlite3"
    original = b"corrupt-but-preserve-me"
    target.write_bytes(original)

    with pytest.raises(RuntimeError, match="Todos os snapshots"):
        sqlite_backup.restore_sqlite(target)
    assert target.read_bytes() == original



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


def test_restore_replaces_empty_integrity_ok_database(monkeypatch, tmp_path):
    neon = _NeonMemory()
    neon.rows.append(_valid_store_snapshot(tmp_path, "restored-after-empty-db"))
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)

    target = tmp_path / "empty-but-valid.sqlite3"
    with sqlite3.connect(target):
        pass
    with sqlite3.connect(f"file:{target}?mode=ro", uri=True) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []

    assert sqlite_backup.restore_sqlite(target) is True
    with sqlite3.connect(target) as conn:
        assert conn.execute(
            "SELECT kind FROM audit WHERE kind='restored-after-empty-db'"
        ).fetchone()[0] == "restored-after-empty-db"


def test_restore_blocks_empty_integrity_ok_database_without_snapshot(monkeypatch, tmp_path):
    neon = _NeonMemory()
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)
    target = tmp_path / "empty-but-valid.sqlite3"
    with sqlite3.connect(target):
        pass

    import pytest
    with pytest.raises(RuntimeError, match="nenhum snapshot"):
        sqlite_backup.restore_sqlite(target)


def test_restore_skips_hash_valid_empty_snapshot_and_uses_previous(monkeypatch, tmp_path):
    neon = _NeonMemory()
    neon.rows.append(_valid_store_snapshot(tmp_path, "previous-operational-snapshot"))

    empty_path = tmp_path / "empty-snapshot.sqlite3"
    with sqlite3.connect(empty_path):
        pass
    raw = empty_path.read_bytes()
    neon.rows.insert(0, (gzip.compress(raw), hashlib.sha256(raw).hexdigest(), len(raw), "commit"))

    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)
    target = tmp_path / "restored.sqlite3"

    assert sqlite_backup.restore_sqlite(target) is True
    with sqlite3.connect(target) as conn:
        assert conn.execute(
            "SELECT kind FROM audit WHERE kind='previous-operational-snapshot'"
        ).fetchone()[0] == "previous-operational-snapshot"


def test_restore_rejects_schema_missing_nonessential_operational_table(tmp_path):
    target = tmp_path / "incomplete-schema.sqlite3"
    store = Store(target)
    store.audit("schema-check", {"value": 1})
    with store._lock:
        store._conn.execute("DROP TABLE learning_samples")
        store._conn.commit()
    store.close()

    assert sqlite_backup._sqlite_is_usable(target) is False


def test_restore_rejects_schema_with_missing_required_column(tmp_path):
    target = tmp_path / "missing-column.sqlite3"
    store = Store(target)
    with store._lock:
        store._conn.execute("ALTER TABLE decisions RENAME COLUMN signal TO signal_legacy")
        store._conn.commit()
    store.close()

    assert sqlite_backup._sqlite_is_usable(target) is False


def test_restore_accepts_current_store_schema(tmp_path):
    target = tmp_path / "current-schema.sqlite3"
    store = Store(target)
    store.audit("schema-check", {"value": 1})
    store.close()

    assert sqlite_backup._sqlite_is_usable(target) is True


def test_restore_allows_empty_sqlite_file_without_neon_on_first_boot(monkeypatch, tmp_path):
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "")
    target = tmp_path / "empty-first-boot.sqlite3"
    with sqlite3.connect(target):
        pass

    assert sqlite_backup._sqlite_is_empty(target) is True
    assert sqlite_backup.restore_sqlite(target) is False
    assert sqlite_backup._sqlite_is_empty(target) is True


def test_restore_still_blocks_nonempty_incompatible_database_without_neon(monkeypatch, tmp_path):
    import pytest

    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "")
    target = tmp_path / "incompatible-with-data.sqlite3"
    with sqlite3.connect(target) as conn:
        conn.execute("CREATE TABLE legacy_data (value TEXT NOT NULL)")
        conn.execute("INSERT INTO legacy_data VALUES ('must-not-be-discarded')")

    with pytest.raises(RuntimeError, match="inicialização bloqueada"):
        sqlite_backup.restore_sqlite(target)
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT value FROM legacy_data").fetchone()[0] == "must-not-be-discarded"


def test_restore_preserves_integral_local_database_with_incompatible_schema(monkeypatch, tmp_path):
    import pytest

    neon = _NeonMemory()
    neon.rows.append(_valid_store_snapshot(tmp_path, "older-neon-snapshot"))
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)

    target = tmp_path / "valid-but-incompatible.sqlite3"
    store = Store(target)
    store.audit("local-unique-data", {"must_survive": True})
    with store._lock:
        store._conn.execute("DROP TABLE learning_samples")
        store._conn.commit()
    store.close()

    original_bytes = target.read_bytes()
    with pytest.raises(RuntimeError, match="esquema incompatível"):
        sqlite_backup.restore_sqlite(target)

    assert target.read_bytes() == original_bytes
    with sqlite3.connect(target) as conn:
        row = conn.execute(
            "SELECT payload_json FROM audit WHERE kind='local-unique-data'"
        ).fetchone()
        assert row is not None
        assert "must_survive" in row[0]



def test_save_snapshot_rejects_invalid_sqlite_backup_before_neon_insert(monkeypatch, tmp_path):
    neon = _NeonMemory()
    monkeypatch.setattr(sqlite_backup, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(sqlite_backup.psycopg, "connect", lambda *a, **k: neon)
    monkeypatch.setattr(sqlite_backup, "_sqlite_is_usable", lambda path: False)

    store = Store(tmp_path / "invalid-source.sqlite3")
    try:
        assert sqlite_backup.save_snapshot(store) is False
        assert neon.rows == []
    finally:
        store.close()
