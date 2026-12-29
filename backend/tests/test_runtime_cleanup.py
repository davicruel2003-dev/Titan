from app.method_discovery import ACTIVE_CAP, MethodDiscovery, _bootstrap_resamples
from app.scanner import consult_sniper_online_loss
from app.shadow_learning import CHART_EXHAUSTION_RUNTIME, ONLINE_LOSS_LEARNER_RUNTIME


def test_bootstrap_resamples_cover_adjusted_alpha():
    alpha = 0.05 / 16
    n = _bootstrap_resamples(alpha)
    assert n >= 2000
    assert n * alpha >= 20


def test_free_slots_fill_with_new_families(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    before = eng._conn.execute("SELECT COUNT(*) AS n FROM discovery_variants WHERE active=1").fetchone()["n"]
    assert before < ACTIVE_CAP
    added = eng.fill_free_slots_with_new_families(1_800_000_000_000)
    assert added == ACTIVE_CAP - before
    families = {r["family"] for r in eng._conn.execute("SELECT family FROM discovery_variants WHERE active=1")}
    assert {"move_speed", "move_acceleration", "exhaustion", "trend_vol_context"} <= families
    again = eng.fill_free_slots_with_new_families(1_800_000_100_000)
    assert again == 0


def test_failed_engines_are_off_and_sniper_is_not_blocked():
    assert ONLINE_LOSS_LEARNER_RUNTIME is False
    assert CHART_EXHAUSTION_RUNTIME is False
    result = consult_sniper_online_loss(None, "BTCUSDT.OTC", "COMPRA", [])
    assert result["consulted"] is True
    assert result["vetoed"] is False
    assert result["disabled"] is True
