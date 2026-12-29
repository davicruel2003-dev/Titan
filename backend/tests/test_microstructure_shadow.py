"""Testes do coletor sombra de microestrutura (CVD + OBI + spread), somente sombra."""

from __future__ import annotations

import base64
import sqlite3
import time
from pathlib import Path

import pytest

from app.microstructure_shadow import (
    BREAKEVEN_HIT_RATE,
    SHADOW_ABSTAIN,
    SHADOW_DOWN,
    SHADOW_UP,
    TARGET_PROFITABLE_HIT_RATE,
    MicrostructureShadowCollector,
    aligned_signal,
    apply_direction_gate,
    book_features,
    collector_enabled,
    compute_features,
    direction_gate_state,
    metric_block,
    parse_coinbase_trades,
    parse_kraken_depth,
    parse_kraken_trades,
    trade_flow_features,
)

T0 = 1_798_459_000_000


def _book(bids, asks):
    return {"bids": [(p, q, None) for p, q in bids], "asks": [(p, q, None) for p, q in asks]}


BOOK = _book(
    [(100.0, 3.0), (99.9, 1.0), (99.8, 2.0), (99.7, 4.0), (99.6, 5.0), (99.5, 6.0)],
    [(100.2, 1.0), (100.3, 2.0), (100.4, 1.0), (100.5, 1.0), (100.6, 3.0), (100.7, 2.0)],
)


def _trades():
    return [
        {"price": 100.1, "qty": 2.0, "ts_ms": T0 - 10_000, "aggressor": "buy"},
        {"price": 100.1, "qty": 1.0, "ts_ms": T0 - 30_000, "aggressor": "sell"},
        {"price": 100.1, "qty": 1.0, "ts_ms": T0 - 50_000, "aggressor": "buy"},
        {"price": 100.1, "qty": 4.0, "ts_ms": T0 - 200_000, "aggressor": "sell"},
        {"price": 100.1, "qty": 9.0, "ts_ms": T0 - 400_000, "aggressor": "buy"},
    ]


def test_book_feature_math_exact():
    f = book_features(BOOK, T0)
    assert f["mid_price"] == pytest.approx(100.1)
    assert f["obi_l1"] == pytest.approx((3.0 - 1.0) / (3.0 + 1.0))
    b5 = 3 + 1 / 2 + 2 / 3 + 4 / 4 + 5 / 5
    a5 = 1 + 2 / 2 + 1 / 3 + 1 / 4 + 3 / 5
    assert f["obi_l5"] == pytest.approx((b5 - a5) / (b5 + a5))
    b10 = b5 + 6 / 6
    a10 = a5 + 2 / 6
    assert f["obi_l10"] == pytest.approx((b10 - a10) / (b10 + a10))
    assert f["spread_bps"] == pytest.approx(0.2 / 100.1 * 10000)
    micro = (100.2 * 3.0 + 100.0 * 1.0) / 4.0
    assert f["microprice_offset_bps"] == pytest.approx((micro - 100.1) / 100.1 * 10000)
    for k in ("obi_l1", "obi_l5", "obi_l10"):
        assert -1.0 <= f[k] <= 1.0


def test_trade_flow_math_exact():
    f = trade_flow_features(_trades(), T0)
    assert f["cvd_60s"] == pytest.approx(2.0 - 1.0 + 1.0)
    assert f["aggressor_imbalance_60s"] == pytest.approx(2.0 / 4.0)
    assert f["cvd_300s"] == pytest.approx(3.0 - 5.0)
    assert f["aggressor_imbalance_300s"] == pytest.approx(-2.0 / 8.0)
    assert f["trades_60s"] == 3
    assert f["trade_intensity_60s"] == pytest.approx(3 / 60)


def test_strict_causality_future_perturbation_max_diff_zero():
    base = compute_features(BOOK, _trades(), T0)
    future_trades = _trades() + [
        {"price": 1.0, "qty": 1000.0, "ts_ms": T0 + 1, "aggressor": "sell"},
        {"price": 1.0, "qty": 5000.0, "ts_ms": T0 + 90_000, "aggressor": "buy"},
    ]
    future_book = {
        "bids": BOOK["bids"] + [(100.05, 9999.0, T0 + 5_000)],
        "asks": BOOK["asks"] + [(100.15, 8888.0, T0 + 1)],
    }
    perturbed = compute_features(future_book, future_trades, T0)
    diffs = []
    for k, v in base.items():
        w = perturbed[k]
        if isinstance(v, (int, float)) and isinstance(w, (int, float)):
            diffs.append(abs(float(v) - float(w)))
        else:
            assert v == w
    assert max(diffs) == 0.0
    assert aligned_signal(base) == aligned_signal(perturbed)


def test_kraken_parsers_sides_and_timestamps():
    depth = {"error": [], "result": {"XXBTZUSD": {"bids": [["100", "2", 1798459000]], "asks": [["101", "1", 1798459000]]}}}
    b = parse_kraken_depth(depth)
    assert b["bids"][0] == (100.0, 2.0, 1798459000_000)
    trades = {"error": [], "result": {"XXBTZUSD": [["100", "0.5", 1798459000.5, "b", "l", "", 1], ["100", "0.2", 1798459001.0, "s", "m", "", 2]], "last": "1"}}
    t = parse_kraken_trades(trades)
    assert [x["aggressor"] for x in t] == ["buy", "sell"]
    assert t[0]["ts_ms"] == 1798459000500
    cb = parse_coinbase_trades([{"price": "1", "size": "1", "side": "sell", "time": "2026-12-28T11:57:42.793288Z"}])
    assert cb[0]["aggressor"] == "buy"  # Coinbase informa o lado maker


def test_aligned_signal_gating():
    up = {"obi_l5": 0.5, "aggressor_imbalance_60s": 0.4, "spread_bps": 1.0, "mid_price": 100.0}
    assert aligned_signal(up) == SHADOW_UP
    assert aligned_signal({**up, "obi_l5": -0.5, "aggressor_imbalance_60s": -0.4}) == SHADOW_DOWN
    assert aligned_signal({**up, "aggressor_imbalance_60s": -0.4}) == SHADOW_ABSTAIN
    assert aligned_signal({**up, "obi_l5": 0.1}) == SHADOW_ABSTAIN
    assert aligned_signal({**up, "spread_bps": 50.0}) == SHADOW_ABSTAIN
    assert aligned_signal({**up, "mid_price": None}) == SHADOW_ABSTAIN


def _strong_book(direction):
    if direction == "up":
        return _book([(100.00, 10.0), (99.99, 10.0), (99.98, 10.0)], [(100.01, 1.0), (100.02, 1.0), (100.03, 1.0)])
    return _book([(100.00, 1.0), (99.99, 1.0), (99.98, 1.0)], [(100.01, 10.0), (100.02, 10.0), (100.03, 10.0)])


def _flow(ts, direction):
    side = "buy" if direction == "up" else "sell"
    other = "sell" if direction == "up" else "buy"
    return [
        {"price": 100.0, "qty": 5.0, "ts_ms": ts - 5_000, "aggressor": side},
        {"price": 100.0, "qty": 1.0, "ts_ms": ts - 6_000, "aggressor": other},
    ]


def test_persistence_and_prospective_scoring_1m_5m_15m(tmp_path: Path):
    c = MicrostructureShadowCollector(tmp_path / "m.db", enabled=False)
    try:
        s_up = c.record_snapshot("BTCUSDT", _strong_book("up"), _flow(T0, "up"), T0, "KRAKEN")
        s_dn = c.record_snapshot("ETHUSDT", _strong_book("down"), _flow(T0, "down"), T0, "KRAKEN")
        assert s_up["raw_signal"] == SHADOW_UP and s_dn["raw_signal"] == SHADOW_DOWN
        # preços futuros reais (mid posterior) — BTC sobe, ETH sobe (PUT erra)
        for h in (1, 5, 15):
            ts = T0 + h * 60_000
            c.record_snapshot("BTCUSDT", _book([(101.00, 1.0)], [(101.01, 1.0)]), [], ts, "KRAKEN")
            c.record_snapshot("ETHUSDT", _book([(101.00, 1.0)], [(101.01, 1.0)]), [], ts, "KRAKEN")
        assert c.score_pending(T0 + 30_000) == 0  # horizonte ainda não venceu
        assert c.score_pending(T0 + 16 * 60_000) >= 6
        assert c.score_pending(T0 + 16 * 60_000) == 0  # idempotente
        st = c.status()
        for h in ("1m", "5m", "15m"):
            raw = st["evaluation"][h]["raw_obi_cvd_aligned"]
            assert raw["CALL"]["hits"] == 1 and raw["CALL"]["losses"] == 0
            assert raw["PUT"]["hits"] == 0 and raw["PUT"]["losses"] == 1
            assert raw["overall"]["hit_rate"] == pytest.approx(0.5)
            assert raw["CALL"]["ev_at_85_payout"] == pytest.approx(0.85)
        assert st["exit_price_sources"].get("MICROSTRUCTURE_MID", 0) >= 6 and set(st["exit_price_sources"]) == {"MICROSTRUCTURE_MID"}
        conn = sqlite3.connect(tmp_path / "m.db")
        assert conn.execute("SELECT COUNT(*) FROM microstructure_snapshots WHERE synthetic_data<>0").fetchone()[0] == 0
        conn.close()
    finally:
        c.close()


def test_scoring_prefers_real_closed_shadow_candles(tmp_path: Path):
    db = tmp_path / "m.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE shadow_candles (symbol TEXT, domain TEXT, interval TEXT, open_time_ms INTEGER, open REAL, high REAL, low REAL, close REAL, volume REAL, source TEXT, fetched_at_ms INTEGER)"
    )
    target = T0 + 60_000
    conn.execute(
        "INSERT INTO shadow_candles VALUES ('BTCUSDT','CRYPTO_SPOT','1m',?,99,99,99,98.0,1,'KRAKEN',?)",
        (target - 60_000, target),
    )
    conn.commit()
    conn.close()
    c = MicrostructureShadowCollector(db, enabled=False)
    try:
        assert c.record_snapshot("BTCUSDT", _strong_book("up"), _flow(T0, "up"), T0, "KRAKEN")["raw_signal"] == SHADOW_UP
        c.score_pending(T0 + 120_000)
        row = sqlite3.connect(db).execute("SELECT exit_price, exit_price_source, outcome, raw_hit FROM microstructure_outcomes WHERE horizon_min=1").fetchone()
        assert row == (98.0, "SHADOW_CANDLES_1M_CLOSE", "DOWN", 0)
    finally:
        c.close()


def test_metrics_58_target_and_breakeven():
    assert TARGET_PROFITABLE_HIT_RATE == 0.58
    assert BREAKEVEN_HIT_RATE == pytest.approx(1 / 1.85)
    m = metric_block(60, 40)
    assert m["hit_rate"] == pytest.approx(0.6) and m["meets_58_target"] is True
    assert m["CALL" if False else "total"] == 100
    assert metric_block(58, 42)["meets_58_target"] is True
    assert metric_block(6, 4)["meets_58_target"] is False  # amostra pequena
    assert metric_block(55, 45)["meets_58_target"] is False
    assert metric_block(0, 0)["hit_rate"] is None


def test_independent_directional_gating():
    strong_call = metric_block(30, 10)
    weak_put = metric_block(5, 25)
    gates = direction_gate_state(strong_call, weak_put)
    assert gates["CALL"]["released"] is True
    assert gates["PUT"]["released"] is False
    assert apply_direction_gate(SHADOW_DOWN, gates) == SHADOW_ABSTAIN
    assert apply_direction_gate(SHADOW_UP, gates) == SHADOW_UP
    small = direction_gate_state(metric_block(1, 9), metric_block(1, 9))
    assert small["CALL"]["released"] and small["PUT"]["released"]


def test_directional_gate_is_causal_in_collector(tmp_path: Path):
    c = MicrostructureShadowCollector(tmp_path / "m.db", enabled=False)
    try:
        # 25 PUTs perdedores já resolvidos antes de T0
        base = T0 - 9_000_000
        for i in range(25):
            ts = base + i * 20 * 60_000
            assert c.record_snapshot("SOLUSDT", _strong_book("down"), _flow(ts, "down"), ts, "KRAKEN")["raw_signal"] == SHADOW_DOWN
            for h in (1, 5, 15):
                # preço real posterior acima da entrada: o PUT erra
                c.record_snapshot("SOLUSDT", _book([(101.00, 1.0)], [(101.01, 1.0)]), [], ts + h * 60_000, "KRAKEN")
        c.score_pending(T0 - 1)
        st = c.status()
        assert st["by_direction_all_horizons_raw"]["PUT"]["losses"] >= 20
        assert st["direction_gates"]["PUT"]["released"] is False
        snap = c.record_snapshot("SOLUSDT", _strong_book("down"), _flow(T0, "down"), T0, "KRAKEN")
        assert snap["raw_signal"] == SHADOW_DOWN
        assert snap["gated_signal"] == SHADOW_ABSTAIN
        call = c.record_snapshot("XRPUSDT", _strong_book("up"), _flow(T0, "up"), T0, "KRAKEN")
        assert call["gated_signal"] == SHADOW_UP
    finally:
        c.close()


def test_collector_disabled_offline_in_tests_and_with_titan_connect_0(monkeypatch):
    import sys

    # pytest: sempre offline, mesmo com TITAN_CONNECT=0 ou coletor explicitamente ligado
    monkeypatch.setenv("TITAN_CONNECT", "0")
    assert collector_enabled() is False
    monkeypatch.setenv("TITAN_MICROSTRUCTURE_COLLECTOR", "1")
    assert collector_enabled() is False
    # modo produção X Global ONLY (sem pytest): coletor externo desligado por padrão (zero Binance)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delitem(sys.modules, "pytest", raising=False)
    monkeypatch.delenv("TITAN_MICROSTRUCTURE_COLLECTOR", raising=False)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    assert collector_enabled() is False
    monkeypatch.setenv("TITAN_MICROSTRUCTURE_COLLECTOR", "1")
    assert collector_enabled() is True
    monkeypatch.setenv("TITAN_MICROSTRUCTURE_COLLECTOR", "0")
    assert collector_enabled() is False


def _auth():
    token = base64.b64encode(b"user:test-secret-pass").decode()
    return {"Authorization": "Basic " + token}


def test_api_routes_auth_and_guardrails(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.http_auth import reset_lockouts
    from app.main import build_app

    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass")
    monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    reset_lockouts()
    app = build_app()
    with TestClient(app) as client:
        assert app.state.microstructure_shadow.enabled is False
        assert app.state.microstructure_task is None
        for path in ("/api/shadow/microstructure/status", "/api/shadow/microstructure/snapshots"):
            assert client.get(path).status_code == 401
        r = client.get("/api/shadow/microstructure/status", headers=_auth())
        assert r.status_code == 200
        data = r.json()
        assert data["DECISION"] == "AGUARDAR"
        assert data["REAL_ORDERS"] == 0
        assert data["synthetic_data"] is False
        assert data["cost"] == "R$ 0"
        assert data["shadow_only"] is True
        assert data["target_profitable_hit_rate"] == 0.58
        assert set(data["direction_gates"]) == {"CALL", "PUT"}
        assert set(data["by_direction_all_horizons_raw"]) >= {"CALL", "PUT"}
        assert "1m" in data["evaluation"] and "CALL" in data["evaluation"]["1m"]["raw_obi_cvd_aligned"]
        s = client.get("/api/shadow/microstructure/snapshots?limit=5", headers=_auth())
        assert s.status_code == 200 and s.json()["count"] == 0


def test_confluence_priority_high_normal_none_and_causal():
    from app.microstructure_shadow import confluence_priority

    full_up = {
        "obi_l1": 0.5, "obi_l5": 0.4, "aggressor_imbalance_60s": 0.3, "aggressor_imbalance_300s": 0.2,
        "microprice_offset_bps": 0.4, "spread_bps": 1.0, "mid_price": 100.0,
    }
    c = confluence_priority(full_up, SHADOW_UP)
    assert c["priority"] == "HIGH" and c["confluence_factors"] == 6 and c["confluence_score"] == 1.0
    assert c["confluence_direction"] == "CALL" and c["priority_signal"] == SHADOW_UP
    full_dn = {k: (-v if k not in ("spread_bps", "mid_price") else v) for k, v in full_up.items()}
    d = confluence_priority(full_dn, SHADOW_DOWN)
    assert d["priority"] == "HIGH" and d["confluence_direction"] == "PUT" and d["priority_signal"] == SHADOW_DOWN
    wide = confluence_priority({**full_up, "spread_bps": 40.0}, SHADOW_ABSTAIN)
    assert wide["priority"] == "NONE" and wide["confluence_factors"] == 5
    partial = confluence_priority({**full_up, "aggressor_imbalance_300s": -0.2}, SHADOW_UP)
    assert partial["priority"] == "NORMAL" and partial["confluence_factors"] == 5
    conflict = confluence_priority(full_up, SHADOW_DOWN)
    assert conflict["priority"] == "NORMAL"
    # causalidade: perturbar o futuro não altera features, logo não altera a confluência
    base = compute_features(BOOK, _trades(), T0)
    fut = compute_features(
        {"bids": BOOK["bids"] + [(100.05, 9999.0, T0 + 10)], "asks": BOOK["asks"]},
        _trades() + [{"price": 1.0, "qty": 999.0, "ts_ms": T0 + 1, "aggressor": "sell"}],
        T0,
    )
    assert confluence_priority(base, aligned_signal(base)) == confluence_priority(fut, aligned_signal(fut))


def test_status_tracks_empirical_hit_rate_by_priority_and_direction(tmp_path: Path):
    c = MicrostructureShadowCollector(tmp_path / "m.db", enabled=False)
    try:
        snap = c.record_snapshot("BTCUSDT", _strong_book("up"), _flow(T0, "up"), T0, "KRAKEN")
        assert snap["priority"] in {"HIGH", "NORMAL"}
        for h in (1, 5, 15):
            c.record_snapshot("BTCUSDT", _book([(101.00, 1.0)], [(101.01, 1.0)]), [], T0 + h * 60_000, "KRAKEN")
        c.score_pending(T0 + 16 * 60_000)
        st = c.status()
        conf = st["confluence"]
        assert len(conf["factors"]) == 6
        for h in ("1m", "5m", "15m"):
            for pr in ("HIGH", "NORMAL"):
                blk = conf["empirical_hit_rate_by_priority"][h][pr]
                assert {"overall", "CALL", "PUT"} <= set(blk)
                assert "meets_58_target" in blk["CALL"] and "wilson_lcb_95" in blk["PUT"]
        total_hits = sum(
            conf["empirical_hit_rate_by_priority"][h][pr]["overall"]["hits"]
            for h in ("1m", "5m", "15m") for pr in ("HIGH", "NORMAL")
        )
        assert total_hits == 3  # BTC subiu nos 3 horizontes
        assert st["target_profitable_hit_rate"] == 0.58
    finally:
        c.close()



_FULL_UP = {
    "obi_l1": 0.5, "obi_l5": 0.4, "aggressor_imbalance_60s": 0.3, "aggressor_imbalance_300s": 0.2,
    "microprice_offset_bps": 0.4, "spread_bps": 1.0, "mid_price": 100.0,
}


def test_sniper_requires_full_confluence_and_abstains_if_any_factor_disagrees():
    from app.microstructure_shadow import confluence_priority, sniper_signal

    assert sniper_signal(confluence_priority(_FULL_UP, SHADOW_UP)) == SHADOW_UP
    full_dn = {k: (-v if k not in ("spread_bps", "mid_price") else v) for k, v in _FULL_UP.items()}
    assert sniper_signal(confluence_priority(full_dn, SHADOW_ABSTAIN)) == SHADOW_DOWN
    disagreements = {
        "obi_l1": -0.1,
        "obi_l5": -0.1,
        "aggressor_imbalance_60s": -0.1,
        "aggressor_imbalance_300s": -0.1,
        "microprice_offset_bps": -0.1,
        "spread_bps": 25.0,
    }
    for factor, bad in disagreements.items():
        conf = confluence_priority({**_FULL_UP, factor: bad}, SHADOW_UP)
        assert conf["priority"] != "HIGH", factor
        assert sniper_signal(conf) == SHADOW_ABSTAIN, factor
    # conflito com o sinal bruto também impede o disparo
    assert sniper_signal(confluence_priority(_FULL_UP, SHADOW_DOWN)) == SHADOW_ABSTAIN


def test_sniper_58_shadow_gate():
    from app.microstructure_shadow import sniper_release_gate

    assert sniper_release_gate(metric_block(0, 0))["sniper_release_allowed"] is False
    assert sniper_release_gate(metric_block(19, 1))["reason"] == "INSUFFICIENT_SAMPLE"  # 95% mas n=20
    g = sniper_release_gate(metric_block(60, 40))  # 60% pontual, LCB < 58%
    assert g["sniper_release_allowed"] is False and g["point_estimate_meets_58_with_min_samples"] is True
    assert g["reason"] == "POINT_ESTIMATE_ABOVE_58_BUT_LCB_BELOW"
    strong = sniper_release_gate(metric_block(700, 300))
    assert strong["wilson_lcb_95"] >= 0.58 and strong["sniper_release_allowed"] is True
    assert strong["DECISION"] == "AGUARDAR" and strong["REAL_ORDERS"] == 0
    assert sniper_release_gate(metric_block(500, 500))["sniper_release_allowed"] is False


def test_sniper_status_block_cadence_and_causality(tmp_path: Path):
    from app.microstructure_shadow import confluence_priority, sniper_signal

    c = MicrostructureShadowCollector(tmp_path / "m.db", enabled=False)
    try:
        snap = c.record_snapshot("ETHUSDT", _strong_book("up"), _flow(T0, "up"), T0, "KRAKEN")
        assert snap["sniper_signal"] in {SHADOW_UP, SHADOW_ABSTAIN}
        if snap["priority"] != "HIGH":
            assert snap["sniper_signal"] == SHADOW_ABSTAIN
        st = c.status()
        assert st["modes"] == ["NORMAL", "SNIPER"]
        sn = st["sniper_mode"]
        assert sn["target_daily_cadence"] == 24
        assert sn["observed_signals_per_24h"] >= 0
        assert sn["sniper_release_allowed"] is False
        assert sn["forces_trade_for_volume"] is False
        assert sn["DECISION"] == "AGUARDAR" and sn["REAL_ORDERS"] == 0 and sn["cost"] == "R$ 0"
        for h in ("1m", "5m", "15m"):
            gate = sn["release_gate_by_horizon"][h]
            assert "hit_rate" in gate and "wilson_lcb_95" in gate
            assert set(sn["empirical_hit_rate"][h]) >= {"CALL", "PUT", "overall"}
    finally:
        c.close()
    base = compute_features(BOOK, _trades(), T0)
    fut = compute_features(
        {"bids": BOOK["bids"], "asks": BOOK["asks"] + [(100.15, 9999.0, T0 + 3)]},
        _trades() + [{"price": 1.0, "qty": 999.0, "ts_ms": T0 + 1, "aggressor": "buy"}],
        T0,
    )
    diffs = [abs(float(base[k]) - float(fut[k])) for k in base if isinstance(base[k], (int, float)) and base[k] is not None]
    assert max(diffs) == 0.0
    assert sniper_signal(confluence_priority(base, aligned_signal(base))) == sniper_signal(confluence_priority(fut, aligned_signal(fut)))



def test_sniper_isolated_simulation_ledger_daily_history(tmp_path: Path):
    c = MicrostructureShadowCollector(tmp_path / "m.db", enabled=False)
    try:
        day_ms = 86_400_000
        # Dia 1: SNIPER CALL vencedor; Dia 2: SNIPER PUT perdedor (preço sobe)
        d1 = T0
        d2 = T0 + day_ms
        s1 = c.record_snapshot("BTCUSDT", _strong_book("up"), _flow(d1, "up"), d1, "KRAKEN")
        s2 = c.record_snapshot("ETHUSDT", _strong_book("down"), _flow(d2, "down"), d2, "KRAKEN")
        assert s1["priority"] == "HIGH" and s1["sniper_signal"] == SHADOW_UP
        assert s2["priority"] == "HIGH" and s2["sniper_signal"] == SHADOW_DOWN
        # sinal NORMAL (não-HIGH) não pode entrar no ledger SNIPER
        c.record_snapshot("SOLUSDT", _book([(100.0, 1.0)], [(100.01, 1.0)]), [], d1 + 60_000, "KRAKEN")
        for base in (d1, d2):
            for sym in ("BTCUSDT", "ETHUSDT"):
                for h in (1, 5, 15):
                    c.record_snapshot(sym, _book([(101.00, 1.0)], [(101.01, 1.0)]), [], base + h * 60_000, "KRAKEN")
        c.score_pending(d2 + 16 * 60_000)
        sim = c.status()["sniper_mode"]["simulation"]
        assert sim["starting_bankroll"] == 20.0
        assert sim["stake"] == 1.0 and sim["MARTINGALE"] == "1.0x_HARD_BLOCKED"
        assert sim["isolated_from_normal_mode"] is True
        assert sim["wins"] == 1 and sim["losses"] == 1 and sim["trades"] == 2
        assert sim["current_simulated_bankroll"] == pytest.approx(20.0 + 0.85 - 1.0)
        assert sim["cumulative_pnl"] == pytest.approx(-0.15)
        hist = sim["daily_history"]
        assert [d["day_index"] for d in hist] == [1, 2]
        assert hist[0]["starting_bankroll"] == pytest.approx(20.0)
        assert hist[0]["ending_bankroll"] == pytest.approx(20.85)
        assert hist[0]["daily_pnl"] == pytest.approx(0.85) and hist[0]["wins"] == 1
        assert hist[1]["starting_bankroll"] == pytest.approx(20.85)
        assert hist[1]["ending_bankroll"] == pytest.approx(19.85)
        assert hist[1]["losses"] == 1 and hist[1]["max_drawdown"] == pytest.approx(1.0)
        assert hist[0]["date_brt"] != hist[1]["date_brt"]
        assert sim["DECISION"] == "AGUARDAR" and sim["REAL_ORDERS"] == 0
        conn = sqlite3.connect(tmp_path / "m.db")
        syms = {r[0] for r in conn.execute("SELECT symbol FROM sniper_sim_trades")}
        assert "SOLUSDT" not in syms
        conn.close()
        # idempotente
        c.rebuild_sniper_ledger()
        assert c.status()["sniper_mode"]["simulation"]["trades"] == 2
    finally:
        c.close()



def test_sniper_simulation_persists_trades_today_summary_and_recent_trades(tmp_path: Path):
    c = MicrostructureShadowCollector(tmp_path / "m.db", enabled=False)
    try:
        now = int(time.time() * 1000)
        base = now - 3_600_000
        a = c.record_snapshot("BTCUSDT", _strong_book("up"), _flow(base, "up"), base, "KRAKEN")
        b = c.record_snapshot("ETHUSDT", _strong_book("down"), _flow(base + 1000, "down"), base + 1000, "KRAKEN")
        assert a["sniper_signal"] == SHADOW_UP and b["sniper_signal"] == SHADOW_DOWN
        for sym in ("BTCUSDT", "ETHUSDT"):
            for h in (1, 5, 15):
                ts = base + (1000 if sym == "ETHUSDT" else 0) + h * 60_000
                c.record_snapshot(sym, _book([(101.00, 1.0)], [(101.01, 1.0)]), [], ts, "KRAKEN")
        c.score_pending(now)
        sim = c.status()["sniper_mode"]["simulation"]
        today = sim["today_summary"]
        assert today["trades"] == 2 and today["wins"] == 1 and today["losses"] == 1
        assert today["intraday_pnl"] == pytest.approx(-0.15)
        assert today["simulated_bankroll"] == pytest.approx(19.85)
        recent = sim["recent_trades"]
        assert len(recent) == 2
        for t in recent:
            assert {"symbol", "direction", "interval", "timestamp_ms", "entry_price", "exit_price", "outcome", "stake", "pnl", "bankroll_after"} <= set(t)
            assert t["interval"] == "5m" and t["stake"] == 1.0
            assert t["entry_price"] == pytest.approx(100.005)
            assert t["exit_price"] == pytest.approx(101.005)
        assert sim["highest_accuracy_asset"]["symbol"] == "BTCUSDT"
        assert recent[0]["symbol"] == "ETHUSDT"  # mais recente primeiro
        conn = sqlite3.connect(tmp_path / "m.db")
        rows = conn.execute("SELECT direction, interval, entry_price, exit_price, result FROM sniper_sim_trades ORDER BY timestamp_ms").fetchall()
        conn.close()
        assert rows[0][0] == "CALL" and rows[0][4] == "WIN"
        assert rows[1][0] == "PUT" and rows[1][4] == "LOSS"
        assert sim["REAL_ORDERS"] == 0 and sim["DECISION"] == "AGUARDAR"
    finally:
        c.close()


def _sniper_pair(c, base):
    a = c.record_snapshot("BTCUSDT", _strong_book("up"), _flow(base, "up"), base, "KRAKEN")
    b = c.record_snapshot("ETHUSDT", _strong_book("down"), _flow(base + 1000, "down"), base + 1000, "KRAKEN")
    assert a["sniper_signal"] == SHADOW_UP and b["sniper_signal"] == SHADOW_DOWN
    for sym in ("BTCUSDT", "ETHUSDT"):
        for h in (1, 5, 15):
            ts = base + (1000 if sym == "ETHUSDT" else 0) + h * 60_000
            c.record_snapshot(sym, _book([(101.00, 1.0)], [(101.01, 1.0)]), [], ts, "KRAKEN")


def test_sniper_risk_guard_wired_bootstrap_records_decision(tmp_path: Path):
    c = MicrostructureShadowCollector(tmp_path / "m.db", enabled=False)
    try:
        _sniper_pair(c, T0)
        c.score_pending(T0 + 16 * 60_000)
        sim = c.status()["sniper_mode"]["simulation"]
        rg = sim["risk_guard"]
        assert rg["wired"] is True and rg["scope"] == "SNIPER_ONLY"
        assert rg["evaluated_entries"] == 2
        # bootstrap: payout 85% < 88% e p_LCB indisponível bloqueariam execução REAL,
        # mas a simulação sombra isolada continua registrando a amostra.
        assert rg["risk_guard_blocked_count"] == 2
        assert sim["trades"] == 2
        assert sim["current_simulated_bankroll"] == pytest.approx(19.85)
        for t in sim["recent_trades"]:
            assert t["risk_guard_allowed"] == 0
            assert "PAYOUT_BELOW_MIN" in t["risk_guard_reasons"]
            assert 0.0 <= t["stake_multiplier"] <= 1.0
            assert t["stake"] <= 1.0
        assert sim["REAL_ORDERS"] == 0 and sim["DECISION"] == "AGUARDAR"
    finally:
        c.close()


def test_sniper_risk_guard_enforces_daily_loss_on_sim_bankroll(tmp_path: Path):
    c = MicrostructureShadowCollector(tmp_path / "m.db", enabled=False)
    try:
        # três sinais SNIPER PUT no mesmo dia; PUT perde quando o preço sobe.
        base = T0
        for k in range(3):
            t = base + k * 10 * 60_000
            s = c.record_snapshot("ETHUSDT", _strong_book("down"), _flow(t, "down"), t, "KRAKEN")
            assert s["sniper_signal"] == SHADOW_DOWN
            for h in (1, 5, 15):
                c.record_snapshot("ETHUSDT", _book([(101.00, 1.0)], [(101.01, 1.0)]), [], t + h * 60_000, "KRAKEN")
        c.score_pending(base + 60 * 60_000)
        sim = c.status()["sniper_mode"]["simulation"]
        conn = sqlite3.connect(tmp_path / "m.db")
        log = conn.execute("SELECT stake_multiplier, sim_executed, sim_skip_reasons FROM sniper_risk_guard_log ORDER BY captured_at_ms").fetchall()
        trades = conn.execute("SELECT stake, stake_multiplier, result FROM sniper_sim_trades ORDER BY timestamp_ms").fetchall()
        conn.close()
        assert len(log) == 3
        assert log[0][1] == 1 and log[0][0] == pytest.approx(1.0)
        # após a 1ª perda de $1 (> 3% de $20 = $0,60) a perda máxima diária bloqueia o resto do dia
        assert log[1][1] == 0 and "DAILY_MAX_LOSS_BREAKER" in log[1][2]
        assert log[2][1] == 0
        assert len(trades) == 1 and trades[0][0] == pytest.approx(1.0) and trades[0][2] == "LOSS"
        assert all(t[1] <= 1.0 for t in trades)
        assert sim["risk_guard"]["sim_skipped_by_capital_gates"] == 2
        assert sim["current_simulated_bankroll"] == pytest.approx(19.0)
        assert sim["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    finally:
        c.close()
