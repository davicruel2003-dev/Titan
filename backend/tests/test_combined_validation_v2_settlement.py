import pytest

from app import combined_validation_v2 as v2
from app.combined_validation import model_hash, run_cycle
from app.method_discovery import MethodDiscovery
from app import method_discovery as md


def candle(eng, symbol, interval, opened, o, c):
    eng._conn.execute(
        """INSERT OR IGNORE INTO discovery_candles
           (symbol, domain, interval, open_time_ms, open, high, low, close)
           VALUES (?,?,?,?,?,?,?,?)""",
        (symbol, md._domain(symbol), interval, opened, o, max(o, c) + 0.1, min(o, c) - 0.1, c),
    )


def setup(tmp_path, monkeypatch):
    eng = MethodDiscovery(tmp_path / "d.db")
    # Alinhado a 30 minutos no fuso UTC.
    boundary = 1_799_998_200_000
    boundary -= boundary % 1_800_000
    clock = {"now": boundary - 60_000}
    monkeypatch.setattr(v2, "now_ms", lambda: clock["now"])
    monkeypatch.setattr(md, "OTC_ASSETS", ("BTCUSDT.OTC",))
    monkeypatch.setattr(md, "REAL_ASSETS", ("BTCUSDT",))
    eng.ensure_classic_cohort(clock["now"])
    run_cycle(eng, clock["now"])
    v2.start_evaluation(eng, clock["now"])

    def signal(cand, bars, i, symbol, breadth):
        return 1 if symbol == "BTCUSDT.OTC" else 0

    monkeypatch.setattr(eng, "_signal", signal)
    monkeypatch.setattr(md, "_flat", lambda bar: False)
    for interval, step in v2.STEP_MS.items():
        for symbol in ("BTCUSDT.OTC", "BTCUSDT"):
            for i in range(40):
                opened = boundary - (40 - i) * step
                candle(eng, symbol, interval, opened, 100 + i, 100.5 + i)
    eng._conn.commit()
    return eng, boundary, clock


def rows(eng):
    return [dict(r) for r in eng._conn.execute(
        "SELECT * FROM combined_validation_v2_records ORDER BY asset, timeframe, candle_close_ts"
    )]


@pytest.mark.parametrize("interval", ["5m", "15m", "30m"])
@pytest.mark.parametrize("scenario", ["normal", "delayed", "missing"])
def test_settlement_with_real_collection_order(tmp_path, monkeypatch, interval, scenario):
    eng, boundary, clock = setup(tmp_path, monkeypatch)
    step = v2.STEP_MS[interval]
    clock["now"] = boundary + 45_000
    v2.record_boundary(eng, boundary, clock["now"])
    initial = [r for r in rows(eng) if r["timeframe"] == interval]
    assert len(initial) == 2
    assert {r["asset"]: r["signal"] for r in initial} == {"BTCUSDT.OTC": 1, "BTCUSDT": 0}

    entry = boundary + step
    expiry = entry + step
    deadline = expiry + v2.SETTLEMENT_GRACE_MS
    # Ciclos de coleta a cada 5 minutos, 45 s depois do fechamento.
    first_collection = expiry + 45_000
    deliver_at = first_collection + (2 * v2.BOUNDARY_MS if scenario == "delayed" else 0)
    delivered = False

    tick = boundary + 60_000
    while tick <= deadline + 60_000:
        clock["now"] = tick
        is_cycle = (tick - boundary) % v2.BOUNDARY_MS == 45_000
        if is_cycle:
            if scenario != "missing" and not delivered and tick >= deliver_at:
                assert tick >= expiry
                candle(eng, "BTCUSDT.OTC", interval, entry, 200.0, 201.0)
                candle(eng, "BTCUSDT", interval, entry, 300.0, 299.0)
                eng._conn.commit()
                delivered = True
            v2.settle_v2(eng, tick)
        else:
            v2.settle_v2(eng, tick)

        current = [r for r in rows(eng) if r["timeframe"] == interval]
        for r in current:
            if not delivered:
                if scenario == "missing" and tick > deadline:
                    assert r["state"] == "NON_EXECUTABLE"
                else:
                    # Entre os ciclos, antes de o candle chegar, continua aguardando.
                    assert r["state"] in ("PENDING", "ABSTAIN"), (tick - boundary, r)
            else:
                assert r["state"] == "SETTLED"
                assert r["actual_simulated_entry_at"] == entry
                assert r["prediction_persisted_at"] < r["actual_simulated_entry_at"]
                assert r["actual_simulated_entry_at"] > r["prediction_available_at"]
                assert r["expiry_ts"] == expiry
                assert r["settlement_ts"] >= r["expiry_ts"]
                if r["signal"]:
                    assert r["outcome"] == "WIN" and r["valid"] == 1
                else:
                    assert r["outcome"] == "DOWN" and r["valid"] == 0
        tick += 15_000

    report = v2.report_v2(eng)
    cell = next(c for c in report["cells"] if c["domain"] == "XGLOBAL_OTC" and c["timeframe"] == interval)
    if scenario == "missing":
        assert report["valid_settled_signals"] == 0
        assert cell["non_executable"] == 1
    else:
        assert report["valid_settled_signals"] == 1
        assert cell["resolved"] == 1
        assert cell["references"]["always_call"] == 1
        assert cell["references"]["always_put"] == 0
        assert cell["references"]["random_50_50"] == 0.5


def test_records_before_fix_remain_unchanged_and_excluded(tmp_path, monkeypatch):
    eng, boundary, clock = setup(tmp_path, monkeypatch)
    step = 300_000
    clock["now"] = boundary + 45_000
    v2.record_boundary(eng, boundary, clock["now"])
    # Reproduz o estado deixado pela versao anterior: uma previsao descartada e outra pendente.
    eng._conn.execute(
        """UPDATE combined_validation_v2_records SET state='NON_EXECUTABLE'
           WHERE asset='BTCUSDT.OTC' AND timeframe='5m'"""
    )
    eng._conn.execute("DELETE FROM combined_validation_v2_meta WHERE key='settlement_fix_start_ms'")
    eng._conn.commit()
    before = rows(eng)
    assert before

    clock["now"] = boundary + step + 5_000
    v2.schedule(eng, clock["now"])
    new_boundary = boundary + step
    clock["now"] = new_boundary + 45_000
    for interval, s in v2.STEP_MS.items():
        if interval == "5m":
            for symbol in ("BTCUSDT.OTC", "BTCUSDT"):
                candle(eng, symbol, interval, boundary, 150.0, 151.0)
    eng._conn.commit()
    v2.record_boundary(eng, new_boundary, clock["now"])

    entry = new_boundary + step
    for symbol in ("BTCUSDT.OTC", "BTCUSDT"):
        candle(eng, symbol, "5m", entry, 151.0, 152.0)
    eng._conn.commit()
    clock["now"] = entry + step + 45_000
    v2.settle_v2(eng, clock["now"])

    after = {r["record_id"]: r for r in rows(eng)}
    for old in before:
        assert after[old["record_id"]] == old

    report = v2.report_v2(eng)
    assert report["excluded_before_settlement_fix"]["records"] == len(before)
    assert report["valid_settled_signals"] == 1
    exported = v2.export_records(eng, "v2", 500, 0)["records"]
    for r in exported:
        old = r["candle_close_ts"] == boundary
        assert r["confirmatory_sample"] is (not old)
        if old:
            assert "erro_na_liquidacao" in r["exclusion_reason"]

    # Reinicio preserva a mesma marca.
    restarted = MethodDiscovery(eng.path)
    assert v2.settlement_fix_start(restarted) == clock_start(eng)
    assert model_hash(md) == "99ea6bc29cfb86d35840dbce97be8d827c6ed88102bff1191ffd80fefbacd4ba"


def clock_start(eng):
    return int(v2._meta(eng, "settlement_fix_start_ms"))
