import sqlite3
import time

from app import combined_validation_v2 as v2
from app.combined_validation import MODEL_VERSION, model_hash, run_cycle
from app.method_discovery import MethodDiscovery
from app import method_discovery as md


def _engine(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    now = int(time.time() * 1000)
    eng.ensure_classic_cohort(now)
    run_cycle(eng, now)
    return eng


def _insert_candle(eng, symbol, interval, open_ms, open_, close):
    eng._conn.execute(
        """INSERT OR IGNORE INTO discovery_candles
           (symbol, domain, interval, open_time_ms, open, high, low, close)
           VALUES (?,?,?,?,?,?,?,?)""",
        (symbol, "XGLOBAL_OTC" if symbol.endswith(".OTC") else "XGLOBAL_REAL", interval, open_ms, open_, max(open_, close) + 0.1, min(open_, close) - 0.1, close),
    )


def test_schedule_waits_for_delay_and_does_not_repeat(tmp_path):
    eng = _engine(tmp_path)
    boundary = 1_800_000_000_000
    boundary -= boundary % v2.BOUNDARY_MS
    assert v2.schedule(eng, boundary + 1_000)["action"] == "wait"
    first = v2.schedule(eng, boundary + v2.DELAY_MS)
    assert first["action"] == "run"
    v2.mark_boundary(eng, boundary, "done", boundary + v2.DELAY_MS, "teste")
    assert v2.schedule(eng, boundary + v2.DELAY_MS + 1_000)["action"] == "skip"
    later = boundary + v2.BOUNDARY_MS
    assert v2.schedule(eng, later + v2.RETRY_WINDOW_MS + 1)["action"] == "gap"
    assert v2.schedule(eng, later + v2.RETRY_WINDOW_MS + 2)["action"] == "skip"


def test_v2_timing_entry_and_immutability(tmp_path):
    eng = _engine(tmp_path)
    step = 300_000
    boundary = (int(time.time() * 1000) // step) * step - step
    v2.start_evaluation(eng, boundary - step)
    symbol = "BTCUSDT.OTC"
    for i in range(40):
        open_ms = boundary - (40 - i) * step
        _insert_candle(eng, symbol, "5m", open_ms, 100 + i, 100.4 + i)
    eng._conn.commit()
    calc = int(time.time() * 1000)
    result = v2.record_boundary(eng, boundary, calc)
    assert result["added"] >= 1
    row = eng._conn.execute(
        "SELECT * FROM combined_validation_v2_records WHERE asset=? AND timeframe='5m'",
        (symbol,),
    ).fetchone()
    assert row["candle_close_ts"] == boundary
    assert row["prediction_persisted_at"] is not None
    assert row["prediction_available_at"] >= row["prediction_persisted_at"]
    assert row["persistence_started_at"] <= row["prediction_persisted_at"]
    assert row["theoretical_entry_at"] == boundary

    entry_open = ((int(row["prediction_available_at"]) + v2.SAFETY_MARGIN_MS) // step + 1) * step
    _insert_candle(eng, symbol, "5m", entry_open, 150.0, 151.0)
    eng._conn.commit()
    v2.settle_v2(eng, entry_open + step)
    row = eng._conn.execute(
        "SELECT * FROM combined_validation_v2_records WHERE record_id=?",
        (row["record_id"],),
    ).fetchone()
    if row["actual_simulated_entry_at"] is not None:
        assert row["actual_simulated_entry_at"] > row["prediction_available_at"]
        assert row["prediction_persisted_at"] < row["actual_simulated_entry_at"]
        assert row["actual_simulated_entry_at"] == entry_open
    if row["settlement_ts"] is not None:
        assert row["settlement_ts"] >= row["expiry_ts"]
        assert row["expiry_ts"] == row["actual_simulated_entry_at"] + step

    try:
        eng._conn.execute(
            "UPDATE combined_validation_v2_records SET candle_close_ts=candle_close_ts+1 WHERE record_id=?",
            (row["record_id"],),
        )
        raise AssertionError("timestamp edit should fail")
    except sqlite3.IntegrityError:
        eng._conn.rollback()

    again = v2.record_boundary(eng, boundary, calc)
    count = eng._conn.execute(
        "SELECT COUNT(*) AS n FROM combined_validation_v2_records WHERE asset=? AND timeframe='5m'",
        (symbol,),
    ).fetchone()["n"]
    assert count == 1
    assert again["added"] == 0
    assert model_hash(md) == "99ea6bc29cfb86d35840dbce97be8d827c6ed88102bff1191ffd80fefbacd4ba"
    assert MODEL_VERSION == "combined-24-pr144"


def test_entry_never_uses_open_at_or_before_availability(tmp_path):
    eng = _engine(tmp_path)
    step = 300_000
    boundary = (int(time.time() * 1000) // step) * step - step
    v2.start_evaluation(eng, boundary - step)
    symbol = "ETHUSDT.OTC"
    for i in range(40):
        _insert_candle(eng, symbol, "5m", boundary - (40 - i) * step, 50 + i, 50.2 + i)
    eng._conn.commit()
    v2.record_boundary(eng, boundary, int(time.time() * 1000))
    row = eng._conn.execute(
        "SELECT * FROM combined_validation_v2_records WHERE asset=? AND timeframe='5m'",
        (symbol,),
    ).fetchone()
    _insert_candle(eng, symbol, "5m", boundary, 70.0, 71.0)
    eng._conn.commit()
    v2.settle_v2(eng, int(time.time() * 1000))
    row = eng._conn.execute(
        "SELECT * FROM combined_validation_v2_records WHERE record_id=?",
        (row["record_id"],),
    ).fetchone()
    assert row["prediction_available_at"] > boundary
    assert row["actual_simulated_entry_at"] is None or row["actual_simulated_entry_at"] > row["prediction_available_at"]
    assert row["actual_simulated_entry_at"] != boundary


def test_export_is_paginated(tmp_path):
    eng = _engine(tmp_path)
    page = v2.export_records(eng, "v1", 2, 0)
    assert page["limit"] == 2
    assert page["evaluation"] == "v1"
    assert page["label"] == "nao_confirmatoria"
    assert len(page["records"]) <= 2
