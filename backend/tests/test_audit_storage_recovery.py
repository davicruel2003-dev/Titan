import gzip
import json
import shutil
import sqlite3
from collections import namedtuple

import pytest

from app import audit_storage
from app import combined_validation_v2 as v2
from app.candles import Candle, check_integrity
from app.store import Store
from test_combined_validation_v2_settlement import candle, rows, setup


def make_candle(close=100.5, received=1_700_000_100_000):
    return check_integrity(Candle(
        "BTCUSDT.OTC", "1m", 1_700_000_040_000,
        100.0, 103.0, 99.0, close, 12.0, "REST_HISTORICAL", received,
    ))


def test_repeated_conflict_is_audited_once_across_restarts(tmp_path):
    path = tmp_path / "titan.db"
    store = Store(path)
    try:
        assert store.insert_candle(make_candle())
        for i in range(5):
            assert not store.insert_candle(make_candle(101.5, 1_700_000_101_000 + i))
            assert not store._conn.in_transaction
        assert len(store.recent_audit(kind="candle_content_conflict")) == 1
        # Um conflito diferente da mesma vela continua sendo registrado.
        assert not store.insert_candle(make_candle(102.0))
        assert len(store.recent_audit(kind="candle_content_conflict")) == 2
    finally:
        store.close()
    store = Store(path)
    try:
        assert not store.insert_candle(make_candle(101.5, 1_700_000_200_000))
        assert len(store.recent_audit(kind="candle_content_conflict")) == 2
        assert store.candles("BTCUSDT.OTC", "1m")[0]["close"] == 100.5
    finally:
        store.close()


def legacy_db(tmp_path):
    path = tmp_path / "titan.db"
    store = Store(path)
    store.insert_candle(make_candle())
    store.insert_candle(make_candle(101.5, 1_700_000_101_000))
    store.close()
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    original = json.loads(conn.execute(
        "SELECT payload_json FROM audit WHERE kind='candle_content_conflict'"
    ).fetchone()[0])
    for i in range(100):
        p = dict(original, incoming_received_at_ms=1_700_000_102_000 + i)
        conn.execute(
            "INSERT INTO audit(ts_ms,kind,payload_json) VALUES (?,?,?)",
            (1_700_000_102_001 + i, "candle_content_conflict", json.dumps(p, separators=(",", ":"))),
        )
    conn.execute(
        "INSERT INTO audit(ts_ms,kind,payload_json) VALUES (?,?,?)",
        (1_700_000_200_000, "other_event", '{"keep":true}'),
    )
    conn.commit()
    before = {
        "audit": conn.execute("SELECT * FROM audit ORDER BY id").fetchall(),
        "candles": conn.execute("SELECT * FROM candles").fetchall(),
        "sequence": conn.execute("SELECT * FROM sqlite_sequence ORDER BY name").fetchall(),
    }
    conn.close()
    return path, before


def assert_preserved(path, before):
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        audit = [tuple(r) for r in conn.execute("SELECT * FROM audit ORDER BY id")]
        assert len(audit) == 2
        restored = sorted(audit + list(audit_storage._archive_rows(conn)))
        assert restored == before["audit"]
        assert conn.execute("SELECT * FROM candles").fetchall() == before["candles"]
        assert conn.execute("SELECT * FROM sqlite_sequence ORDER BY name").fetchall() == before["sequence"]
    finally:
        conn.close()


@pytest.mark.parametrize("low_space", [False, True])
def test_compaction_preserves_all_data_losslessly(tmp_path, monkeypatch, low_space):
    path, before = legacy_db(tmp_path)
    if low_space:
        Usage = namedtuple("Usage", "total used free")
        monkeypatch.setattr(audit_storage.shutil, "disk_usage", lambda _: Usage(100, 100, 0))
    result = audit_storage.compact_conflict_audit(path, min_audit_rows=10)
    assert result["status"] == "compacted"
    assert result["archived_repeated_conflicts"] == 100
    assert result["mode"] == ("compressed_recovery" if low_space else "atomic")
    assert_preserved(path, before)
    assert audit_storage.compact_conflict_audit(path, min_audit_rows=10)["status"] == "not_needed"
    store = Store(path)
    try:
        assert not store.insert_candle(make_candle(101.5, 1_700_000_300_000))
        assert len(store.recent_audit(kind="candle_content_conflict")) == 1
    finally:
        store.close()


@pytest.mark.parametrize("stage", ["marked", "renamed", "deleted", "partial_restore"])
def test_interrupted_low_space_compaction_recovers(tmp_path, monkeypatch, stage):
    path, before = legacy_db(tmp_path)
    compact = tmp_path / "copy.db"
    shutil.copy2(path, compact)
    audit_storage.compact_conflict_audit(compact, min_audit_rows=10)
    p = audit_storage._paths(path)
    with gzip.open(p["recovery"], "wb") as f:
        f.write(compact.read_bytes())
    p["marker"].write_text(json.dumps({"sha256": audit_storage._sha(compact)}))
    if stage in ("renamed", "deleted", "partial_restore"):
        path.rename(p["old"])
    if stage in ("deleted", "partial_restore"):
        p["old"].unlink()
    if stage == "partial_restore":
        path.write_bytes(b"partial")
    audit_storage.recover_interrupted(path)
    assert_preserved(path, before)
    assert not p["marker"].exists()


@pytest.mark.parametrize("interval", ["5m", "15m", "30m"])
def test_late_candle_after_outage_does_not_create_retroactive_entry(tmp_path, monkeypatch, interval):
    eng, boundary, clock = setup(tmp_path, monkeypatch)
    step = v2.STEP_MS[interval]
    clock["now"] = boundary + 45_000
    v2.record_boundary(eng, boundary, clock["now"])
    before = {r["record_id"]: r for r in rows(eng) if r["timeframe"] == interval}
    cutoff = v2.settlement_fix_start(eng)

    entry = boundary + step
    for symbol in ("BTCUSDT.OTC", "BTCUSDT"):
        candle(eng, symbol, interval, entry, 200.0, 201.0)
    eng._conn.commit()
    clock["now"] = entry + step + v2.SETTLEMENT_GRACE_MS + 1000
    v2.settle_v2(eng, clock["now"])
    after = {r["record_id"]: r for r in rows(eng)}
    for rid, old in before.items():
        new = after[rid]
        assert new["state"] == "NON_EXECUTABLE"
        assert new["actual_simulated_entry_at"] is None
        assert new["outcome"] is None
        assert {k: v for k, v in new.items() if k != "state"} == {
            k: v for k, v in old.items() if k != "state"
        }
    assert v2.settlement_fix_start(eng) == cutoff


def test_missed_boundaries_are_recorded_as_gaps_without_predictions(tmp_path, monkeypatch):
    eng, boundary, clock = setup(tmp_path, monkeypatch)
    eng._conn.execute(
        """INSERT INTO combined_validation_v2_boundaries
           (boundary_ms,status,attempts,first_attempt_ms,closed_at_ms,reason)
           VALUES (?, 'done', 1, ?, ?, 'fechamento_confirmado')""",
        (boundary, boundary, boundary),
    )
    eng._conn.commit()
    before = rows(eng)
    cutoff = v2.settlement_fix_start(eng)
    current = boundary + 4 * v2.BOUNDARY_MS
    clock["now"] = current + 20_000
    plan = v2.schedule(eng, clock["now"])
    assert plan == {"action": "run", "boundary_ms": current}
    states = dict(eng._conn.execute(
        "SELECT boundary_ms,status FROM combined_validation_v2_boundaries"
    ).fetchall())
    assert states[boundary] == "done"
    for i in range(1, 4):
        assert states[boundary + i * v2.BOUNDARY_MS] == "gap"
    assert states[current] == "pending"
    v2.schedule(eng, clock["now"] + 1000)
    assert rows(eng) == before
    assert v2.settlement_fix_start(eng) == cutoff
