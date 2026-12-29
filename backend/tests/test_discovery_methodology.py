import sqlite3

import pytest

from app.method_discovery import MethodDiscovery, STEP_MS


def _bar(symbol, interval, open_ms, o, h, l, c, domain="XGLOBAL_OTC"):
    return (symbol, domain, interval, open_ms, o, h, l, c)


def _insert_bars(eng, rows):
    eng._conn.executemany(
        """INSERT OR REPLACE INTO discovery_candles
           (symbol, domain, interval, open_time_ms, open, high, low, close)
           VALUES (?,?,?,?,?,?,?,?)""",
        rows,
    )
    eng._conn.commit()


def _force_variant(eng, family, domain, interval, param, created):
    eng._conn.execute("UPDATE discovery_variants SET active=0")
    eng._conn.execute(
        """INSERT INTO discovery_variants
           (id, genome, family, domain, interval, param, created_at_ms, parent_id, active)
           VALUES ('vt','g',?,?,?,?,?,NULL,1)""",
        (family, domain, interval, param, created),
    )
    eng._conn.execute(
        "INSERT OR IGNORE INTO variant_registry(model_id, created_at_ms, retired) VALUES ('vt', ?, 0)",
        (created,),
    )
    eng._conn.commit()


def test_ledger_records_before_outcome_and_is_immutable(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    step = STEP_MS["5m"]
    created = 1_700_000_000_000
    _force_variant(eng, "candle_flow", "XGLOBAL_OTC", "5m", 1, created)
    start = created + step
    rows = []
    price = 100.0
    for i in range(40):
        o = price
        c = price + (1 if i % 2 == 0 else -0.4)
        rows.append(_bar("BTCUSDT.OTC", "5m", start + i * step, o, c + 0.01, o - 1.0, c))
        price = c
    _insert_bars(eng, rows)
    decision_open = start + 35 * step
    decision_ts = decision_open + step
    now = decision_ts + 60_000  # depois da decisão, antes do fechamento do próximo candle
    added = eng.record_ledger(now)
    assert added >= 1
    row = eng._conn.execute(
        "SELECT * FROM prediction_ledger WHERE model_id='vt' AND asset='BTCUSDT.OTC' AND decision_ts=?",
        (decision_ts,),
    ).fetchone()
    assert row is not None
    assert row["state"] == "PENDING"
    assert row["outcome"] is None
    assert row["written_at_ms"] < decision_ts + step
    assert row["phase"] == "FROZEN_PROSPECTIVE"
    with pytest.raises(sqlite3.IntegrityError):
        eng._conn.execute("UPDATE prediction_ledger SET direction=-direction WHERE prediction_id=?", (row["prediction_id"],))
    with pytest.raises(sqlite3.IntegrityError):
        eng._conn.execute("DELETE FROM prediction_ledger WHERE prediction_id=?", (row["prediction_id"],))
    eng._conn.rollback()

    # resultado ainda não fechou
    assert eng.settle_ledger(now) == 0
    # próximo candle fecha
    nxt_open = decision_ts
    # A entrada executável é a primeira abertura estritamente depois da gravação.
    settled = eng.settle_ledger(decision_ts + 2 * step + 1)
    assert settled >= 1
    done = eng._conn.execute("SELECT * FROM prediction_ledger WHERE prediction_id=?", (row["prediction_id"],)).fetchone()
    assert done["state"] == "SETTLED"
    nxt = eng._conn.execute(
        """SELECT open, open_time_ms FROM discovery_candles
           WHERE symbol='BTCUSDT.OTC' AND interval='5m' AND open_time_ms > ?
           ORDER BY open_time_ms LIMIT 1""",
        (done["written_at_ms"],),
    ).fetchone()
    assert done["entry_reference_ts"] > done["written_at_ms"]
    assert done["entry_reference_price"] == nxt["open"]
    with pytest.raises(sqlite3.IntegrityError):
        eng._conn.execute("UPDATE prediction_ledger SET outcome='WIN' WHERE prediction_id=?", (done["prediction_id"],))
    eng._conn.rollback()


def test_does_not_register_after_outcome_exists(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    step = STEP_MS["5m"]
    created = 1_700_000_000_000
    _force_variant(eng, "candle_flow", "XGLOBAL_OTC", "5m", 1, created)
    start = created + step
    rows = []
    price = 50.0
    for i in range(40):
        o = price
        c = price + 1.0
        rows.append(_bar("ETHUSDT.OTC", "5m", start + i * step, o, c + 0.1, o - 0.1, c))
        price = c
    _insert_bars(eng, rows)
    last_decision = start + 38 * step + step
    now = last_decision + step + 1  # resultado já fechou
    eng.record_ledger(now)
    n = eng._conn.execute("SELECT COUNT(*) AS n FROM prediction_ledger WHERE decision_ts=?", (last_decision,)).fetchone()["n"]
    assert n == 0


def test_tie_is_recorded_and_counts_as_loss(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    step = STEP_MS["5m"]
    created = 1_700_000_000_000
    _force_variant(eng, "candle_flow", "XGLOBAL_OTC", "5m", 1, created)
    start = created + step
    rows = []
    price = 10.0
    for i in range(36):
        o = price
        c = price + 0.5
        rows.append(_bar("SOLUSDT.OTC", "5m", start + i * step, o, c + 0.01, o - 1.0, c))
        price = c
    _insert_bars(eng, rows)
    decision_open = start + 35 * step
    decision_ts = decision_open + step
    eng.record_ledger(decision_ts + 1_000)
    # próximo candle plano: abre e fecha no mesmo preço
    # candle de entrada: primeira abertura depois da gravação, plano
    _insert_bars(eng, [_bar("SOLUSDT.OTC", "5m", decision_ts + step, 20.0, 20.0, 20.0, 20.0)])
    eng.settle_ledger(decision_ts + 2 * step + 1)
    row = eng._conn.execute(
        "SELECT * FROM prediction_ledger WHERE model_id='vt' AND asset='SOLUSDT.OTC'"
    ).fetchone()
    assert row is not None
    assert row["tie"] == 1
    assert row["outcome"] == "TIE"
    assert row["executable_win"] == 0


def test_following_flat_candle_is_not_dropped_from_development_score(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    step = STEP_MS["5m"]
    created = 1_700_000_000_000
    _force_variant(eng, "candle_flow", "XGLOBAL_OTC", "5m", 1, created)
    start = created + step
    rows = []
    price = 10.0
    for i in range(36):
        o = price
        c = price + 0.8
        rows.append(_bar("XRPUSDT.OTC", "5m", start + i * step, o, c + 0.2, o - 0.2, c))
        price = c
    # candle seguinte plano
    flat_open = start + 36 * step
    rows.append(_bar("XRPUSDT.OTC", "5m", flat_open, price, price, price, price))
    _insert_bars(eng, rows)
    eng.score_new()
    n = eng._conn.execute(
        "SELECT COUNT(*) AS n FROM discovery_trades WHERE candidate_id='vt' AND symbol='XRPUSDT.OTC' AND decision_open_ms=?",
        (start + 35 * step,),
    ).fetchone()["n"]
    assert n == 1
    win = eng._conn.execute(
        "SELECT win FROM discovery_trades WHERE candidate_id='vt' AND symbol='XRPUSDT.OTC' AND decision_open_ms=?",
        (start + 35 * step,),
    ).fetchone()["win"]
    assert win == 0


def test_pre_fix_trades_marked_legacy_once(tmp_path):
    path = tmp_path / "d.db"
    eng = MethodDiscovery(path)
    eng._conn.execute(
        """INSERT INTO discovery_trades
           (candidate_id, symbol, domain, interval, decision_open_ms, direction, win, pnl, payout, legacy)
           VALUES ('old','BTCUSDT.OTC','XGLOBAL_OTC','5m',1,1,0,-1,0.93,0)"""
    )
    eng._conn.execute("DELETE FROM discovery_meta WHERE key='legacy_marked'")
    eng._conn.commit()
    eng._migrate_methodology()
    legacy = eng._conn.execute("SELECT legacy FROM discovery_trades WHERE candidate_id='old'").fetchone()["legacy"]
    assert legacy == 1
    eng._conn.execute(
        """INSERT INTO discovery_trades
           (candidate_id, symbol, domain, interval, decision_open_ms, direction, win, pnl, payout, legacy)
           VALUES ('new','BTCUSDT.OTC','XGLOBAL_OTC','5m',2,1,1,0.93,0.93,0)"""
    )
    eng._conn.commit()
    eng._migrate_methodology()
    again = eng._conn.execute("SELECT legacy FROM discovery_trades WHERE candidate_id='new'").fetchone()["legacy"]
    assert again == 0


def test_learner_cannot_certify_and_small_sample_is_inconclusive(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    status = eng.status()
    cert = status["certification"]
    assert cert["learner_certifies"] is False
    assert cert["required_sample"]["XGLOBAL_OTC"] == 296
    assert cert["required_sample"]["XGLOBAL_REAL"] == 3171
    for item in cert["variants"]:
        if item["family"] == "online_logit":
            assert item["status"] == "NAO_CERTIFICA"
        else:
            assert item["status"] == "INCONCLUSIVO"
    assert status["found"] == []
    assert status["ledger"]["registered"] == 0


def test_retired_variants_stay_in_registry(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    before = eng._conn.execute("SELECT COUNT(*) AS n FROM variant_registry").fetchone()["n"]
    vid = eng._conn.execute("SELECT id FROM discovery_variants LIMIT 1").fetchone()["id"]
    eng._conn.execute("UPDATE discovery_variants SET active=0 WHERE id=?", (vid,))
    eng._conn.execute("UPDATE variant_registry SET retired=1 WHERE model_id=?", (vid,))
    eng._conn.commit()
    after = eng._conn.execute("SELECT COUNT(*) AS n FROM variant_registry").fetchone()["n"]
    assert after == before
    assert eng._conn.execute("SELECT retired FROM variant_registry WHERE model_id=?", (vid,)).fetchone()["retired"] == 1


def test_abstentions_are_aggregated_once(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    step = STEP_MS["5m"]
    created = 1_700_000_000_000
    _force_variant(eng, "round_number", "XGLOBAL_OTC", "5m", 5, created)
    start = created + step
    rows = []
    for i in range(36):
        # preço longe de número redondo relativo tende a abster; se não, ainda assim a segunda chamada não duplica
        o = 1.234567 + i * 0.000001
        c = o + 0.0000003
        rows.append(_bar("ADAUSDT.OTC", "5m", start + i * step, o, c + 0.0000001, o - 0.0000001, c))
    _insert_bars(eng, rows)
    decision_ts = start + 35 * step + step
    now = decision_ts + 1_000
    eng.record_ledger(now)
    first = eng._conn.execute("SELECT COALESCE(SUM(n),0) AS n FROM abstention_counts").fetchone()["n"]
    eng.record_ledger(now)
    second = eng._conn.execute("SELECT COALESCE(SUM(n),0) AS n FROM abstention_counts").fetchone()["n"]
    assert second == first
