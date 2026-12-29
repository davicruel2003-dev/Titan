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


def test_repeated_poll_cycles_keep_six_frozen_slots_and_retire_duplicates(tmp_path, monkeypatch):
    import asyncio
    import json

    async def no_fetch(*args, **kwargs):
        return []

    monkeypatch.setattr(md, "_fetch", no_fetch)
    path = tmp_path / "d.db"
    eng = MethodDiscovery(path)
    step = 300_000
    now = (int(time.time() * 1000) // step) * step + 1_000
    eng.ensure_classic_cohort(now - 3_600_000)
    asyncio.run(eng.poll_and_score(now - step))

    for symbol in ("BTCUSDT.OTC",):
        for t, o, h, l, c in _bars(40, now - 1_000 - 40 * step, step):
            eng._conn.execute(
                """INSERT OR IGNORE INTO discovery_candles
                   (symbol, domain, interval, open_time_ms, open, high, low, close)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (symbol, "XGLOBAL_OTC", "5m", t, o, h, l, c),
            )
    eng._conn.commit()
    run_cycle(eng, now)

    def active():
        return sorted(
            r["id"] for r in eng._conn.execute(
                "SELECT id FROM discovery_variants WHERE family='combined_tools' AND active=1"
            )
        )

    original = active()
    assert len(original) == 6
    freeze = report(eng, now)["freeze_ms"]
    digest = model_hash(md)
    registry_before = eng.certification()["registry_size"]
    records_before = [
        tuple(r) for r in eng._conn.execute(
            """SELECT record_id, model_id, model_hash, written_at_ms, direction, components
               FROM combined_validation_records ORDER BY record_id"""
        )
    ]
    assert records_before

    # Simula duplicatas criadas antes da existência da proteção.
    eng._conn.execute("DROP TRIGGER IF EXISTS combined_validation_one_active_slot_cohort")
    duplicates = []
    for domain in ("XGLOBAL_OTC", "XGLOBAL_REAL"):
        src = eng._conn.execute(
            "SELECT genome_json FROM discovery_variants WHERE family='combined_tools' AND domain=? AND interval='15m'",
            (domain,),
        ).fetchone()
        vid = eng._insert_variant(json.loads(src["genome_json"]), now, None)
        eng._conn.execute("UPDATE discovery_variants SET cohort='frozen_combined' WHERE id=?", (vid,))
        eng._conn.execute(
            """INSERT INTO discovery_trades
               (candidate_id, symbol, domain, interval, decision_open_ms, direction, win, pnl, payout)
               VALUES (?, 'BTCUSDT.OTC', ?, '15m', ?, 1, 0, -1, 0.93)""",
            (vid, domain, now),
        )
        duplicates.append(vid)
    eng._conn.commit()
    assert eng.certification()["registry_size"] == registry_before + 2

    for cycle in range(1, 5):
        asyncio.run(eng.poll_and_score(now + cycle * step))
        assert active() == original
        assert eng._conn.execute(
            "SELECT COUNT(*) AS n FROM discovery_variants WHERE family='combined_tools'"
        ).fetchone()["n"] == 8

    for vid in duplicates:
        row = eng._conn.execute(
            "SELECT active, retire_reason FROM discovery_variants WHERE id=?", (vid,)
        ).fetchone()
        assert row["active"] == 0
        assert row["retire_reason"] == "duplicado_modelo_congelado"
        assert eng._conn.execute(
            "SELECT COUNT(*) AS n FROM discovery_trades WHERE candidate_id=?", (vid,)
        ).fetchone()["n"] == 1
        assert eng._conn.execute(
            "SELECT retired FROM variant_registry WHERE model_id=?", (vid,)
        ).fetchone()["retired"] == 1

    rep = report(eng, now + 4 * step)
    assert rep["freeze_ms"] == freeze
    assert rep["model_hash"] == digest
    assert eng.certification()["registry_size"] == registry_before
    assert eng.status()["variants_ever_tried"] == registry_before
    records_after = {
        r[0]: tuple(r)
        for r in eng._conn.execute(
            """SELECT record_id, model_id, model_hash, written_at_ms, direction, components
               FROM combined_validation_records"""
        )
    }
    for row in records_before:
        assert records_after[row[0]] == row
    assert rep["integrity"]["orphan_outcomes"] == 0
    assert rep["integrity"]["active_combined_slots"] == 6
    assert rep["integrity"]["deactivated_duplicate_slots"] == 2
    assert set(rep["new_tool_registration_counts"]) >= {"pullback", "combined_tools", "swing_structure"}
    assert rep["new_tool_registration_counts"]["pullback"]["combined_component_recorded"] > 0

    eng._conn.commit()
    restarted = MethodDiscovery(path)
    asyncio.run(restarted.poll_and_score(now + 5 * step))
    rep2 = report(restarted, now + 5 * step)
    assert rep2["integrity"]["active_combined_slots"] == 6
    assert len(rep2["slot_registry"]) == 6
    assert rep2["slot_events"]["counts"] == {"CREATE": 8, "CLOSE": 2}
    assert rep2["freeze_ms"] == freeze
    assert rep2["model_hash"] == digest
    assert len(rep2["component_audit"]["summary"]) == 24
    example = rep2["component_audit"]["recent_examples"][0]
    assert len(example["components"]) == 24
    assert all(c["parent_prediction_id"] == example["parent_prediction_id"] for c in example["components"])
    assert set(rep2["isolated_new_tools"]) == set(md.CLASSIC_FAMILIES) - {"combined_tools"}
    assert {
        "unresolved_predictions", "orphan_outcomes", "missing_id", "wrong_asset",
        "wrong_timeframe", "resolved_before_expiry", "out_of_order", "mismatched_hashes",
    } <= set(rep2["integrity_checks"])

    # A proteção do banco impede criar outra vaga ativa para a mesma célula.
    src = restarted._conn.execute(
        "SELECT genome_json FROM discovery_variants WHERE family='combined_tools' LIMIT 1"
    ).fetchone()
    vid = restarted._insert_variant(json.loads(src["genome_json"]), now + 5 * step, None)
    try:
        restarted._conn.execute(
            "UPDATE discovery_variants SET cohort='frozen_combined' WHERE id=?", (vid,)
        )
        raise AssertionError("duplicate slot should be blocked")
    except sqlite3.IntegrityError:
        restarted._conn.rollback()


def test_base_rate_audit_matches_assets_and_period_and_treats_ties_as_loss():
    from app.combined_validation_audit import base_rate_audit

    def row(asset, ts, direction, outcome):
        return {
            "asset": asset, "decision_ts": ts, "direction": direction, "outcome": outcome,
            "tie": int(outcome == "TIE"), "state": "SETTLED",
            "domain": "XGLOBAL_OTC", "timeframe": "5m",
        }

    s1 = row("BTCUSDT.OTC", 10, 1, "WIN")
    s2 = row("BTCUSDT.OTC", 20, -1, "TIE")
    other = row("ETHUSDT.OTC", 15, 0, "DOWN")
    later = row("BTCUSDT.OTC", 30, 0, "DOWN")
    base, meta = base_rate_audit([s1, s2, other, later], [s1, s2], 1)
    assert meta["n"] == 2
    assert meta["assets"] == ["BTCUSDT.OTC"]
    assert meta["period"]["start_ms"] == 10 and meta["period"]["end_ms"] == 20
    assert meta["market_moves"] == {"UP": 1, "DOWN": 0, "TIE": 1}
    assert base == 0.25
