"""Testes rigorosos da Rotação Dinâmica do Ativo Campeão, Seletor Multi-Ativo (1..20)
e Integração do Modo Sniper com o Motor Campeão (Exaustão Gráfica + Anti-Loss Nível 1).
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.all_assets_scanner import (
    MULTI_ASSET_MAX,
    MULTI_ASSET_MIN,
    parse_max_active_assets,
    reset_dynamic_champion_state,
    scan_shadow_opportunities,
    select_dynamic_champion_asset,
    select_multi_asset_ranking,
)
from app.main import build_app
from app.store import Store
from app.microstructure_shadow import (
    MicrostructureShadowCollector,
    SNIPER_SIM_START_BANKROLL,
    evaluate_sniper_champion_alignment,
)


def _opp(
    symbol: str,
    interval: str = "1m",
    direction: str = "PUT",
    *,
    n: int = 120,
    hit_rate: float = 0.62,
    lcb: float = 0.53,
    ev85: float = 0.147,
    above_be: bool = True,
    anti_loss_allowed: bool | None = True,
    htf_aligned: bool | None = True,
) -> dict:
    wins = int(round(n * hit_rate))
    return {
        "symbol": symbol,
        "interval": interval,
        "direction": direction,
        "settled_outcomes": n,
        "wins": wins,
        "losses": n - wins,
        "hit_rate": hit_rate,
        "wilson_lcb_95": lcb,
        "ev_85": ev85,
        "above_breakeven_85": above_be,
        "qualified": (n >= 20) and above_be,
        "score": lcb,
        "chart_exhaustion_shadow": {
            "supported": interval in ("1m", "15m"),
            "latest_direction": direction,
            "anti_loss_allowed": anti_loss_allowed,
            "htf_trend_aligned": htf_aligned,
            "level1_wilson_lcb_95": lcb if anti_loss_allowed else None,
        },
    }


def test_dynamic_champion_selection_hysteresis_and_automatic_switch():
    # 1) Seleção inicial escolhe ADAUSDT (maior wilson_lcb_95 e ev_85)
    ada = _opp("ADAUSDT", "1m", "PUT", n=150, hit_rate=0.68, lcb=0.60, ev85=0.258)
    eth = _opp("ETHUSDT", "1m", "PUT", n=150, hit_rate=0.62, lcb=0.54, ev85=0.147)
    s1 = select_dynamic_champion_asset([eth, ada], now_ms=1_000_000)

    assert s1["current_champion_asset"]["symbol"] == "ADAUSDT"
    assert s1["switched"] is False
    assert s1["switch_reason"] == "INITIAL_CHAMPION_SELECTED"
    assert s1["champion_switches"] == []
    assert s1["decision"] == "AGUARDAR"
    assert s1["real_orders"] == 0
    assert s1["martingale"] == "1.0x_HARD_BLOCKED"

    # 2) Histerese anti-ruído: ETH passa levemente (+0.005 LCB, +0.010 EV) -> mantém ADA
    ada_2 = _opp("ADAUSDT", "1m", "PUT", n=155, hit_rate=0.67, lcb=0.590, ev85=0.240)
    eth_2 = _opp("ETHUSDT", "1m", "PUT", n=155, hit_rate=0.675, lcb=0.595, ev85=0.249)
    s2 = select_dynamic_champion_asset([ada_2, eth_2], previous_state=s1, now_ms=1_060_000)

    assert s2["current_champion_asset"]["symbol"] == "ADAUSDT"
    assert s2["switched"] is False
    assert s2["switch_reason"] == "HYSTERESIS_HOLD_INCUMBENT"
    assert s2["champion_switches_count"] == 0
    assert s2["hysteresis_blocked_challenger"]["symbol"] == "ETHUSDT"

    # 3) Troca automática quando ETH assume vantagem clara (+0.04 LCB e +0.07 EV)
    eth_3 = _opp("ETHUSDT", "1m", "PUT", n=180, hit_rate=0.71, lcb=0.635, ev85=0.3135)
    s3 = select_dynamic_champion_asset([ada_2, eth_3], previous_state=s2, now_ms=1_120_000)

    assert s3["current_champion_asset"]["symbol"] == "ETHUSDT"
    assert s3["switched"] is True
    assert s3["switch_reason"] == "CHALLENGER_SUPERIOR_LCB_AND_EV"
    assert s3["champion_switches_count"] == 1
    sw = s3["champion_switches"][0]
    assert sw["from"]["symbol"] == "ADAUSDT"
    assert sw["to"]["symbol"] == "ETHUSDT"
    assert sw["lcb_delta"] >= 0.015
    assert sw["ev_85_delta"] >= 0.020


def test_dynamic_champion_switches_immediately_on_antiloss_level1_veto():
    ada = _opp("ADAUSDT", "1m", "PUT", n=140, hit_rate=0.68, lcb=0.60, ev85=0.258, anti_loss_allowed=True)
    xrp = _opp("XRPUSDT", "5m", "PUT", n=140, hit_rate=0.60, lcb=0.52, ev85=0.110, anti_loss_allowed=True)
    s1 = select_dynamic_champion_asset([ada, xrp], now_ms=2_000_000)
    assert s1["current_champion_asset"]["symbol"] == "ADAUSDT"

    # ADA sofre veto do Freio Anti-Loss Nível 1 -> troca imediata para XRP
    ada_vetoed = _opp("ADAUSDT", "1m", "PUT", n=140, hit_rate=0.68, lcb=0.60, ev85=0.258, anti_loss_allowed=False)
    s2 = select_dynamic_champion_asset([ada_vetoed, xrp], previous_state=s1, now_ms=2_060_000)
    assert s2["current_champion_asset"]["symbol"] == "XRPUSDT"
    assert s2["switched"] is True
    assert s2["switch_reason"] == "INCUMBENT_ANTI_LOSS_VETOED"
    assert s2["champion_switches_count"] == 1


def test_multi_asset_flexible_ranking_1_to_10_and_on_performance():
    assert parse_max_active_assets(None) is None
    assert parse_max_active_assets(1) == 1
    assert parse_max_active_assets("10") == 10
    assert parse_max_active_assets(10) == 10
    for bad in (0, -1, 11, 20, 21, "0", "11", "21", "abc", True):
        with pytest.raises(ValueError):
            parse_max_active_assets(bad)

    # 25 ativos distintos x 6 combinações = 150 combinações -> O(N) rápido, trava rígida Top 10
    opps = []
    for i in range(25):
        sym = f"ASSET{i:02d}.OTC"
        for iv in ("1m", "5m", "15m"):
            for d in ("CALL", "PUT"):
                lcb = round(0.45 + (25 - i) * 0.008 + (0.004 if d == "PUT" else 0.0), 6)
                hr = round(min(0.85, lcb + 0.07), 6)
                ev85 = round(hr * 0.85 - (1.0 - hr), 6)
                opps.append(_opp(sym, iv, d, n=100, hit_rate=hr, lcb=lcb, ev85=ev85, above_be=hr >= 0.540541))

    t0 = time.perf_counter()
    r1 = select_multi_asset_ranking(opps, max_active_assets=1)
    r5 = select_multi_asset_ranking(opps, max_active_assets=5)
    r10 = select_multi_asset_ranking(opps, max_active_assets=10)
    r_def = select_multi_asset_ranking(opps, max_active_assets=None)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert r1["min_active_assets"] == MULTI_ASSET_MIN == 1
    assert r1["max_active_assets_cap"] == MULTI_ASSET_MAX == 10
    assert r1["active_assets_count"] == 1
    assert r5["active_assets_count"] == 5
    assert r10["active_assets_count"] == 10
    assert r_def["active_assets_count"] == 10
    assert r10["total_qualified_assets"] >= 10
    assert len({a["symbol"] for a in r10["active_assets"]}) == 10
    assert r10["active_assets"][0]["symbol"] == "ASSET00.OTC"
    assert len(r10["live_asset_ranking"]) == 25
    assert sum(1 for x in r10["live_asset_ranking"] if x["selected_in_top_10"]) == 10
    assert len(r10["cut_underperforming_assets"]) == 15
    assert r10["xglobal_only_mode"] is True
    assert r10["binance_enabled"] is False
    assert r10["complexity"] == "O(N)"
    assert elapsed_ms < 100.0, f"O(N) multi-asset ranking lento demais: {elapsed_ms:.2f}ms"


def test_sniper_champion_engine_causal_integration_and_isolated_20usd_bankroll(tmp_path: Path):
    db_path = tmp_path / "shadow_learning.db"
    reset_dynamic_champion_state(str(db_path.resolve()))
    collector = MicrostructureShadowCollector(db_path, enabled=False)
    try:
        # Popula shadow_predictions com 2 ativos qualificados: ADAUSDT (campeão) e ETHUSDT
        with collector._lock:
            collector._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS shadow_predictions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT, interval TEXT, prediction TEXT, scored_at_ms INTEGER, hit INTEGER
                );
                CREATE TABLE IF NOT EXISTS chart_exhaustion_shadow_signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT, domain TEXT DEFAULT 'CRYPTO_SPOT', interval TEXT,
                    basis_open_time_ms INTEGER, target_open_time_ms INTEGER,
                    direction TEXT, settled_at_ms INTEGER, hit_close_to_close INTEGER,
                    anti_loss_allowed INTEGER, anti_loss_veto_reason TEXT, htf_trend_aligned INTEGER
                );
                """
            )
            # ADAUSDT 1m PUT: 35/50 = 70% (campeão)
            for i in range(50):
                collector._conn.execute(
                    "INSERT INTO shadow_predictions (symbol, interval, prediction, scored_at_ms, hit) VALUES (?, ?, ?, 1000000, ?)",
                    ("ADAUSDT", "1m", "SHADOW_DOWN", 1 if i < 35 else 0),
                )
            # ETHUSDT 5m PUT: 30/50 = 60% (2o qualificado)
            for i in range(50):
                collector._conn.execute(
                    "INSERT INTO shadow_predictions (symbol, interval, prediction, scored_at_ms, hit) VALUES (?, ?, ?, 1000000, ?)",
                    ("ETHUSDT", "5m", "SHADOW_DOWN", 1 if i < 30 else 0),
                )
            # Sinais causais de chart_exhaustion_shadow_signals (um antes, um futuro que NÃO pode vazar)
            collector._conn.execute(
                "INSERT INTO chart_exhaustion_shadow_signals "
                "(symbol, interval, basis_open_time_ms, target_open_time_ms, direction, settled_at_ms, hit_close_to_close, anti_loss_allowed, anti_loss_veto_reason, htf_trend_aligned) "
                "VALUES ('ADAUSDT', '1m', 940000, 1000000, 'PUT', 1060000, 1, 1, NULL, 1)"
            )
            collector._conn.execute(
                "INSERT INTO chart_exhaustion_shadow_signals "
                "(symbol, interval, basis_open_time_ms, target_open_time_ms, direction, settled_at_ms, hit_close_to_close, anti_loss_allowed, anti_loss_veto_reason, htf_trend_aligned) "
                "VALUES ('ETHUSDT', '1m', 4940000, 5000000, 'PUT', 5060000, 1, 1, NULL, 1)"  # futuro em relação ao trade em 1100000
            )
            # Trades simulados do Sniper: 2 em ADAUSDT (2W) e 2 em ETHUSDT (2L)
            trades = [
                (1, "ADAUSDT", "PUT", "5m", 5, 1_050_000, "2026-12-28", "2026-12-28", 1_050_000, 1_350_000, 0.5, 0.49, "DOWN", "WIN", 1.0, 0.85, 20.85, 1, "", 1.0, 0.85, "OBSERVED"),
                (2, "ETHUSDT", "PUT", "5m", 5, 1_100_000, "2026-12-28", "2026-12-28", 1_100_000, 1_400_000, 3000.0, 3010.0, "UP", "LOSS", 1.0, -1.0, 19.85, 1, "", 1.0, 0.85, "OBSERVED"),
                (3, "ADAUSDT", "PUT", "5m", 5, 1_500_000, "2026-12-28", "2026-12-28", 1_500_000, 1_800_000, 0.5, 0.48, "DOWN", "WIN", 1.0, 0.85, 20.70, 1, "", 1.0, 0.85, "OBSERVED"),
                (4, "ETHUSDT", "PUT", "5m", 5, 1_550_000, "2026-12-28", "2026-12-28", 1_550_000, 1_850_000, 3000.0, 3020.0, "UP", "LOSS", 1.0, -1.0, 19.70, 1, "", 1.0, 0.85, "OBSERVED"),
            ]
            for row in trades:
                collector._conn.execute(
                    "INSERT INTO sniper_sim_trades "
                    "(snapshot_id, symbol, direction, interval, horizon_min, captured_at_ms, date_brt, date_utc, timestamp_ms, settled_at_ms, entry_price, exit_price, "
                    "outcome, result, stake, pnl, bankroll_after, risk_guard_allowed, risk_guard_reasons, stake_multiplier, observed_payout, payout_source) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    row,
                )
            collector._conn.commit()

        st = collector.status(max_active_assets=2)
        sm = st["sniper_mode"]
        assert sm["dynamic_champion"]["current_champion_asset"]["symbol"] == "ADAUSDT"
        assert sm["qualified_multi_asset_ranking"]["active_assets_count"] == 2
        assert sm["qualified_multi_asset_ranking"]["requested_max_active_assets"] == 2

        eng = sm["sniper_champion_engine"]
        assert eng["strictly_causal"] is True
        assert eng["level2_inversion_enabled"] is False
        assert eng["DECISION"] == "AGUARDAR"
        assert eng["REAL_ORDERS"] == 0
        assert eng["MARTINGALE"] == "1.0x_HARD_BLOCKED"
        assert eng["isolated_bankroll_usd"] == SNIPER_SIM_START_BANKROLL == 20.0

        cmp = eng["simulation_comparison"]
        # Todos os ativos: 4 trades (2W/2L) -> $19.70
        assert cmp["all_assets"]["trades"] == 4
        assert cmp["all_assets"]["wins"] == 2
        assert cmp["all_assets"]["losses"] == 2
        assert cmp["all_assets"]["starting_bankroll"] == 20.0
        assert cmp["all_assets"]["simulated_bankroll"] == pytest.approx(19.70, abs=1e-4)

        # Foco no ativo campeão dinâmico (ADAUSDT): 2 trades (2W/0L) -> $21.70
        assert cmp["dynamic_champion_focused"]["trades"] == 2
        assert cmp["dynamic_champion_focused"]["wins"] == 2
        assert cmp["dynamic_champion_focused"]["losses"] == 0
        assert cmp["dynamic_champion_focused"]["simulated_bankroll"] == pytest.approx(21.70, abs=1e-4)

        # Causalidade: ETHUSDT só tinha sinal CES no futuro (5_000_000), então NÃO entra em level1_aligned
        assert cmp["champion_engine_level1_aligned"]["trades"] == 2
        assert cmp["champion_engine_level1_aligned"]["wins"] == 2
        assert cmp["champion_engine_htf_aligned"]["trades"] == 2
        assert cmp["champion_engine_htf_aligned"]["wins"] == 2
    finally:
        collector.close()


def test_evaluate_sniper_champion_alignment_strictly_causal_empty_safe():
    res = evaluate_sniper_champion_alignment([], [], "PUT", "ADAUSDT", 1_000_000)
    assert res["strictly_causal"] is True
    assert res["aligned"] is False
    assert "NO_CHART_EXHAUSTION_SIGNAL" in res["veto_reasons"]


def test_http_endpoints_expose_dynamic_champion_and_multi_asset_1_to_20(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_PASSWORD", "test-pass-123")
    app = build_app(store=Store(tmp_path / "titan.db"))
    auth = ("titan", "test-pass-123")
    with TestClient(app) as client:
        # /api/scanner/top-ranked aceita max_active_assets=1..20 e rejeita fora da faixa
        r_ok = client.get("/api/scanner/top-ranked?max_active_assets=5", auth=auth)
        assert r_ok.status_code == 200
        d_ok = r_ok.json()
        assert "dynamic_champion" in d_ok
        assert "qualified_multi_asset_ranking" in d_ok
        assert d_ok["qualified_multi_asset_ranking"]["requested_max_active_assets"] == 5
        assert d_ok["decision"] == "AGUARDAR"
        assert d_ok["real_orders"] == 0

        assert client.get("/api/scanner/top-ranked?max_active_assets=0", auth=auth).status_code == 400
        assert client.get("/api/scanner/top-ranked?max_active_assets=11", auth=auth).status_code == 400
        assert client.get("/api/scanner/top-ranked?max_active_assets=21", auth=auth).status_code == 400

        # /api/scanner/top-one preserva compatibilidade OTC e expõe dynamic_champion
        r_one = client.get("/api/scanner/top-one", auth=auth)
        assert r_one.status_code == 200
        d_one = r_one.json()
        assert "dynamic_champion" in d_one
        assert "qualified_multi_asset_ranking" in d_one
        assert "selected_asset" in d_one

        # /api/shadow/microstructure/status aceita max_active_assets=1..20 e rejeita fora da faixa
        r_ms = client.get("/api/shadow/microstructure/status?max_active_assets=10", auth=auth)
        assert r_ms.status_code == 200
        d_ms = r_ms.json()
        assert "dynamic_champion" in d_ms["sniper_mode"]
        assert "qualified_multi_asset_ranking" in d_ms["sniper_mode"]
        assert "sniper_champion_engine" in d_ms["sniper_mode"]
        assert d_ms["sniper_mode"]["qualified_multi_asset_ranking"]["requested_max_active_assets"] == 10
        assert client.get("/api/shadow/microstructure/status?max_active_assets=0", auth=auth).status_code == 422
        assert client.get("/api/shadow/microstructure/status?max_active_assets=11", auth=auth).status_code == 422
        assert client.get("/api/shadow/microstructure/status?max_active_assets=21", auth=auth).status_code == 422
