import sqlite3
import time

from app.combined_validation import MODEL_VERSION, ensure_schema, model_hash, report, run_cycle
from app.method_discovery import MethodDiscovery
from app import method_discovery as md


def _bars(n, start, step):
    bars = []
    price = 100.0
    for i in range(n):
        o = price
        c = price + (0.8 if i % 2 == 0 else -0.5)
        bars.append((start + i * step, o, max(o, c) + 0.2, min(o, c) - 0.2, c))
        price = c
    return bars


def test_frozen_slots_cover_six_cells_and_keep_core(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    before = [(r["id"], r["active"]) for r in eng._conn.execute("SELECT id, active FROM discovery_variants")]
    now = int(time.time() * 1000)
    eng.ensure_classic_cohort(now)
    run_cycle(eng, now)
    slots = list(eng._conn.execute(
        "SELECT domain, interval, active, cohort FROM discovery_variants WHERE family='combined_tools'"
    ))
    cells = {(r["domain"], r["interval"]) for r in slots if r["active"]}
    assert cells == {
        ("XGLOBAL_OTC", "5m"), ("XGLOBAL_OTC", "15m"), ("XGLOBAL_OTC", "30m"),
        ("XGLOBAL_REAL", "5m"), ("XGLOBAL_REAL", "15m"), ("XGLOBAL_REAL", "30m"),
    }
    after = {r["id"]: r["active"] for r in eng._conn.execute("SELECT id, active FROM discovery_variants")}
    for vid, active in before:
        assert after[vid] == active
    assert len(eng._core_active()) == len(before)
    digest = model_hash(md)
    assert len(digest) == 64
    assert MODEL_VERSION == "combined-24-pr144"


def test_records_are_pre_outcome_and_immutable(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    now = int(time.time() * 1000)
    run_cycle(eng, now - 60_000)
    step = 300_000
    start = now - 39 * step
    for symbol in ("BTCUSDT.OTC", "ETHUSDT.OTC"):
        for t, o, h, l, c in _bars(39, start, step):
            eng._conn.execute(
                """INSERT OR IGNORE INTO discovery_candles
                   (symbol, domain, interval, open_time_ms, open, high, low, close)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (symbol, "XGLOBAL_OTC", "5m", t, o, h, l, c),
            )
    eng._conn.commit()
    # last closed 5m decision is within the open outcome window
    run_cycle(eng, now)
    rows = list(eng._conn.execute(
        "SELECT * FROM combined_validation_records WHERE domain='XGLOBAL_OTC' AND timeframe='5m'"
    ))
    assert rows
    for row in rows:
        assert int(row["written_at_ms"]) < int(row["expiry_ts"])
        assert len(row["components"].split(",")) == 24
        assert row["reason"] in ("selecionado", "abaixo_do_limiar", "decision_flat")
        assert row["model_version"] == MODEL_VERSION
    rid = rows[0]["record_id"]
    try:
        eng._conn.execute("UPDATE combined_validation_records SET direction=0 WHERE record_id=?", (rid,))
        raise AssertionError("direction should be immutable")
    except sqlite3.DatabaseError:
        pass
    rep = report(eng, now)
    assert rep["DECISION"] == "AGUARDAR"
    assert rep["REAL_ORDERS"] == 0
    assert rep["edge_declared"] is False
    assert len(rep["cells"]) == 6
    assert all(cell["edge_declared"] is False for cell in rep["cells"])
