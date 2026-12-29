import time

from app import combined_validation_v2 as v2
from app.combined_validation import run_cycle
from app.method_discovery import MethodDiscovery


def _engine(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    now = int(time.time() * 1000)
    eng.ensure_classic_cohort(now)
    run_cycle(eng, now)
    return eng


def _candle(eng, symbol, open_ms, open_, close):
    eng._conn.execute(
        """INSERT OR IGNORE INTO discovery_candles
           (symbol, domain, interval, open_time_ms, open, high, low, close)
           VALUES (?,?,?,?,?,?,?,?)""",
        (symbol, "XGLOBAL_OTC", "5m", open_ms, open_, max(open_, close) + 0.1, min(open_, close) - 0.1, close),
    )


def test_no_settlement_before_expiry_and_future_candle_ignored(tmp_path):
    eng = _engine(tmp_path)
    step = 300_000
    boundary = (int(time.time() * 1000) // step) * step - step
    v2.start_evaluation(eng, boundary - step)
    symbol = "BTCUSDT.OTC"
    for i in range(40):
        _candle(eng, symbol, boundary - (40 - i) * step, 100 + i, 100.5 + i)
    # candle that closes after the decision boundary must not become the decision candle
    _candle(eng, symbol, boundary, 999.0, 1000.0)
    eng._conn.commit()
    v2.record_boundary(eng, boundary, int(time.time() * 1000))
    row = eng._conn.execute(
        "SELECT * FROM combined_validation_v2_records WHERE asset=? AND timeframe='5m'",
        (symbol,),
    ).fetchone()
    assert row["candle_close_ts"] == boundary
    assert row["candle_open_ts"] == boundary - step
    v2.settle_v2(eng, int(time.time() * 1000))
    row = eng._conn.execute(
        "SELECT * FROM combined_validation_v2_records WHERE record_id=?",
        (row["record_id"],),
    ).fetchone()
    assert row["settlement_ts"] is None
    if row["expiry_ts"] is not None:
        assert int(time.time() * 1000) < int(row["expiry_ts"]) or row["state"] != "SETTLED"
