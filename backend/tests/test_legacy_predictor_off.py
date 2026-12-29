from app.method_discovery import (
    BOOTSTRAP_CAP,
    MethodDiscovery,
    _block_analytic_lower,
    _bootstrap_method,
    _bootstrap_needed,
)
from app.shadow_learning import (
    LEGACY_SHADOW_OPTIMIZER_RUNTIME,
    LEGACY_SHADOW_PREDICTOR_RUNTIME,
    ShadowLearningEngine,
)


def test_legacy_predictor_does_not_insert_predictions(tmp_path):
    assert LEGACY_SHADOW_PREDICTOR_RUNTIME is False
    assert LEGACY_SHADOW_OPTIMIZER_RUNTIME is False
    eng = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        before = eng._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions").fetchone()["n"]
        eng.run_cycle(now_ms=1_800_000_000_000)
        after = eng._conn.execute("SELECT COUNT(*) AS n FROM shadow_predictions").fetchone()["n"]
        assert after == before
        st = eng.status()
        assert st["legacy_predictor_runtime"] is False
        assert st["legacy_optimizer_runtime"] is False
        assert st["loop_role"] == "host_feed_and_discovery"
        opt = eng.run_optimizer_cycle()
        assert opt["ran"] is False
        assert opt["runtime_enabled"] is False
    finally:
        eng.close()


def test_bootstrap_falls_back_when_cap_is_too_small():
    assert _bootstrap_method(0.05 / 16) == "time_block_bootstrap"
    tiny = 0.05 / 100000
    assert _bootstrap_needed(tiny) > BOOTSTRAP_CAP
    assert _bootstrap_method(tiny) == "block_analytic_lower_bound"
    rows = [{"decision_ts": i} for i in range(20)]
    wins = [1 if i % 2 == 0 else 0 for i in range(20)]
    lb = _block_analytic_lower(rows, wins, tiny)
    assert lb is not None and lb <= 0.5


def test_certification_status_reports_effective_bootstrap(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    cert = eng.certification()
    assert cert["bootstrap"] in {"time_block_bootstrap", "block_analytic_lower_bound"}
    assert "bootstrap_needed" in cert
