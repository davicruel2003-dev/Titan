import sqlite3

from app.method_discovery import FAMILIES, MIN_TRADES, MethodDiscovery
from app.method_discovery_genome import dump_genome, parse_genome


def test_expanded_families_are_registered():
    for name in ("move_speed", "move_acceleration", "exhaustion", "trend_vol_context", "cross_asset_lead"):
        assert name in FAMILIES


def test_retired_variant_and_results_are_not_deleted(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    vid = eng._conn.execute("SELECT id FROM discovery_variants LIMIT 1").fetchone()["id"]
    eng._conn.execute("UPDATE discovery_variants SET active=0, retired_at_ms=1 WHERE id=?", (vid,))
    eng._conn.execute(
        """INSERT INTO discovery_trades
           (candidate_id, symbol, domain, interval, decision_open_ms, direction, win, pnl, payout, legacy)
           VALUES (?, 'BTCUSDT.OTC', 'XGLOBAL_OTC', '5m', 1, 1, 0, -1, 0.93, 1)""",
        (vid,),
    )
    eng._conn.execute("UPDATE variant_registry SET retired=1 WHERE model_id=?", (vid,))
    eng._conn.commit()
    eng._cap_storage()
    assert eng._conn.execute("SELECT COUNT(*) AS n FROM discovery_variants WHERE id=?", (vid,)).fetchone()["n"] == 1
    assert eng._conn.execute("SELECT COUNT(*) AS n FROM discovery_trades WHERE candidate_id=?", (vid,)).fetchone()["n"] == 1
    assert eng._conn.execute("SELECT retired FROM variant_registry WHERE model_id=?", (vid,)).fetchone()["retired"] == 1


def test_low_evidence_candidate_is_not_retired(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    vid = eng._conn.execute("SELECT id FROM discovery_variants WHERE family != 'online_logit' LIMIT 1").fetchone()["id"]
    for i in range(60):
        eng._conn.execute(
            """INSERT INTO discovery_trades
               (candidate_id, symbol, domain, interval, decision_open_ms, direction, win, pnl, payout, legacy)
               VALUES (?, 'BTCUSDT.OTC', 'XGLOBAL_OTC', '5m', ?, 1, 0, -1, 0.93, 0)""",
            (vid, i + 10),
        )
    eng._conn.commit()
    eng._evolve(10_000)
    active = eng._conn.execute("SELECT active FROM discovery_variants WHERE id=?", (vid,)).fetchone()["active"]
    assert active == 1
    assert MIN_TRADES == 300


def test_admitted_child_gets_new_id(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    parent = eng._conn.execute("SELECT * FROM discovery_variants LIMIT 1").fetchone()
    genome = parse_genome(parent["genome_json"] or parent["genome"], parent["family"], parent["domain"], parent["interval"], int(parent["param"]))
    genome["invert"] = 1
    child_id = eng._insert_variant(genome, int(parent["created_at_ms"]) + 5_000, parent["id"])
    assert child_id != parent["id"]
    child = eng._conn.execute("SELECT created_at_ms, parent_id FROM discovery_variants WHERE id=?", (child_id,)).fetchone()
    assert child["created_at_ms"] == int(parent["created_at_ms"]) + 5_000
    assert child["parent_id"] == parent["id"]
    assert eng._conn.execute("SELECT COUNT(*) AS n FROM prediction_ledger WHERE model_id=?", (child_id,)).fetchone()["n"] == 0


def test_genome_with_online_learner_cannot_certify(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    row = eng._conn.execute("SELECT * FROM discovery_variants WHERE family != 'online_logit' LIMIT 1").fetchone()
    genome = parse_genome(row["genome_json"] or row["genome"], row["family"], row["domain"], row["interval"], int(row["param"]))
    genome["tools"] = [{"family": row["family"], "param": int(row["param"])}, {"family": "online_logit", "param": 1}]
    eng._conn.execute("UPDATE discovery_variants SET genome_json=? WHERE id=?", (dump_genome(genome), row["id"]))
    eng._conn.commit()
    cert = eng.certification()
    item = next(v for v in cert["variants"] if v["id"] == row["id"])
    assert item["status"] == "NAO_CERTIFICA"
    assert item["certifying"] is False


def test_prescreen_does_not_write_ledger(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    row = eng._conn.execute("SELECT * FROM discovery_variants LIMIT 1").fetchone()
    genome = parse_genome(row["genome_json"] or row["genome"], row["family"], row["domain"], row["interval"], int(row["param"]))
    before = eng._conn.execute("SELECT COUNT(*) AS n FROM prediction_ledger").fetchone()["n"]
    eng._prescreen(genome)
    after = eng._conn.execute("SELECT COUNT(*) AS n FROM prediction_ledger").fetchone()["n"]
    assert after == before
