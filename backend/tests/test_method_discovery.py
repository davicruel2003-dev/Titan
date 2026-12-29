from app.method_discovery import ACTIVE_CAP, CORE_FAMILIES, FAMILIES, MethodDiscovery, discovery_enabled, wilson_lower


def test_seed_is_evolutionary_and_covers_new_families(tmp_path):
    eng = MethodDiscovery(tmp_path / "method_discovery.db")
    status = eng.status()
    assert discovery_enabled() is False
    assert status["evolutionary"] is True
    assert status["DECISION"] == "AGUARDAR"
    assert status["REAL_ORDERS"] == 0
    assert status["auto_enable_trading"] is False
    assert status["active_count"] <= ACTIVE_CAP
    assert status["variants_ever_tried"] == status["active_count"]
    families = {c["family"] for c in status["candidates"]}
    assert set(CORE_FAMILIES) <= families
    assert set(CORE_FAMILIES) < set(FAMILIES)
    assert all(c["label"] == "NAO_PROVADO" for c in status["candidates"])
    assert status["found"] == []


def test_restart_keeps_variants_and_creation_time(tmp_path):
    path = tmp_path / "method_discovery.db"
    first = MethodDiscovery(path).status()
    second = MethodDiscovery(path).status()
    assert [c["id"] for c in first["candidates"]] == [c["id"] for c in second["candidates"]]
    assert [c["created_at_ms"] for c in first["candidates"]] == [c["created_at_ms"] for c in second["candidates"]]


def test_wilson_lower_below_point_estimate():
    lb = wilson_lower(180, 300, 2.0)
    assert lb is not None and lb < 180 / 300
