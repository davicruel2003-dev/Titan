"""3 modos sombra lado a lado + placar diário (00:00 BRT) + lucro simulado 1.0x + scanner lucratividade.

Guardrails: DECISION=AGUARDAR | REAL_ORDERS=0 | MARTINGALE=1.0x_HARD_BLOCKED | R$ 0.
Os registros inseridos aqui são fixtures de teste isoladas em tmp_path (nunca dados de produção).
"""

from __future__ import annotations

import base64
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.bridge_routes import STATE
from app.main import build_app
from app.shadow_learning import ShadowLearningEngine
from app.shadow_modes import (
    DEFAULT_SHADOW_MODE,
    MODE_1M_FAST,
    MODE_1M_SELECTIVE,
    MODE_CLASSIC,
    build_shadow_modes_report,
    daily_window_start_ms,
)

PASSWORD = "titan-test-secret"
BRT = ZoneInfo("America/Sao_Paulo")


def _auth(password: str = PASSWORD) -> dict[str, str]:
    token = base64.b64encode(f"titan:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _today_and_yesterday() -> tuple[int, int, int]:
    start = daily_window_start_ms()
    today = start + 3 * 3600_000  # 03:00 BRT de hoje
    yesterday = start - 2 * 3600_000  # 22:00 BRT de ontem
    return start, today, yesterday


def _ensure_db(path: Path) -> None:
    eng = ShadowLearningEngine(path, None, fetch_enabled=False)
    eng.close()


def _ces(conn, sym, iv, ts, hit, *, allowed=1, htf=0, direction="CALL", idx=[0]):
    idx[0] += 1
    conn.execute(
        """INSERT INTO chart_exhaustion_shadow_signals (
             symbol, domain, interval, basis_open_time_ms, target_open_time_ms, direction,
             p_up, confidence, tau, trained_samples, reason, anti_loss_veto_reason,
             anti_loss_allowed, htf_trend_aligned, close_price_t, hit_close_to_close,
             created_at_ms, settled_at_ms
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            sym, "CRYPTO_SPOT", iv, ts - 60_000 + idx[0], ts + idx[0], direction,
            0.6, 0.6, 0.55, 100, "TEST", None if allowed else "VETO_HIGH_OPEN_GAP_GT_2BP",
            allowed, htf, 100.0, hit, ts - 60_000, ts,
        ),
    )


def _pred(conn, sym, iv, ts, hit, idx=[0]):
    idx[0] += 1
    conn.execute(
        """INSERT INTO shadow_predictions (
             symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
             basis_close, prediction, raw_prediction, p_up, created_at_ms,
             outcome, target_close, hit, scored_at_ms
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            sym, "CRYPTO_SPOT", iv, ts + idx[0], ts + 300_000 + idx[0],
            100.0, "SHADOW_UP", "SHADOW_UP", 0.7, ts,
            "UP" if hit else "DOWN", 101.0 if hit else 99.0, hit, ts,
        ),
    )


@pytest.fixture()
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow_learning.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    STATE.reset()
    app = build_app()
    with TestClient(app) as client:
        yield app, client, tmp_path
    STATE.reset()


def test_daily_window_starts_at_midnight_brt():
    now = datetime(2026, 12, 28, 15, 30, tzinfo=BRT)
    start = daily_window_start_ms(int(now.timestamp() * 1000))
    got = datetime.fromtimestamp(start / 1000, tz=BRT)
    assert (got.hour, got.minute, got.second) == (0, 0, 0)
    assert got.date() == now.date()
    # 00:30 UTC = 21:30 BRT do dia anterior
    late_utc = datetime(2026, 12, 29, 0, 30, tzinfo=ZoneInfo("UTC"))
    s2 = datetime.fromtimestamp(daily_window_start_ms(int(late_utc.timestamp() * 1000)) / 1000, tz=BRT)
    assert s2.date() == datetime(2026, 12, 28).date()


def test_three_modes_daily_reset_preserves_history_and_profit(tmp_path):
    db = tmp_path / "shadow_learning.db"
    _ensure_db(db)
    start, today, yesterday = _today_and_yesterday()
    conn = sqlite3.connect(db)
    try:
        # 1m rápido: hoje 2 wins + 1 loss; ontem 1 loss
        _ces(conn, "ETHUSDT", "1m", today, 1, allowed=1, htf=1)
        _ces(conn, "ETHUSDT", "1m", today + 60_000, 1, allowed=1, htf=1)
        _ces(conn, "ETHUSDT", "1m", today + 120_000, 0, allowed=0, htf=0)
        _ces(conn, "ADAUSDT", "1m", yesterday, 0, allowed=1, htf=1)
        # clássico 15m
        _pred(conn, "BTCUSDT", "15m", today, 1)
        _pred(conn, "BTCUSDT", "5m", yesterday, 1)
        _ces(conn, "BTCUSDT", "15m", today + 1000, 0)
        before = conn.execute("SELECT COUNT(*) FROM chart_exhaustion_shadow_signals").fetchone()[0]
        conn.commit()
    finally:
        conn.close()

    rep = build_shadow_modes_report(db)
    assert set(rep["modes"]) == {MODE_1M_FAST, MODE_1M_SELECTIVE, MODE_CLASSIC}
    assert rep["daily_reset_timezone"] == "America/Sao_Paulo"
    assert rep["daily_window_start_ms"] == start
    assert rep["selected_shadow_mode"] == DEFAULT_SHADOW_MODE == MODE_1M_SELECTIVE

    fast = rep["modes"][MODE_1M_FAST]
    assert fast["daily"]["n"] == 3 and fast["daily"]["wins"] == 2 and fast["daily"]["losses"] == 1
    assert fast["all_time"]["n"] == 4  # ontem continua no histórico
    assert fast["daily"]["payout_source"] == "REFERENCE_85_PCT"
    assert fast["daily"]["simulated_profit_usd_1x"] == pytest.approx(2 * 0.85 - 1.0)
    assert fast["daily"]["stake_usd"] == 1.0

    sel = rep["modes"][MODE_1M_SELECTIVE]
    assert sel["daily"]["n"] == 2 and sel["daily"]["wins"] == 2
    assert sel["all_time"]["n"] == 3
    assert sel["daily"]["hit_rate"] == pytest.approx(1.0)

    classic = rep["modes"][MODE_CLASSIC]
    assert classic["daily"]["n"] == 2
    assert classic["all_time"]["n"] == 3

    assert rep["decision"] == "AGUARDAR" and rep["real_orders"] == 0
    assert rep["martingale"] == "1.0x_HARD_BLOCKED" and rep["cost"] == "R$ 0"

    conn = sqlite3.connect(db)
    try:
        after = conn.execute("SELECT COUNT(*) FROM chart_exhaustion_shadow_signals").fetchone()[0]
    finally:
        conn.close()
    assert after == before  # nada apagado


def test_highest_accuracy_vs_highest_profit_modes(tmp_path):
    db = tmp_path / "shadow_learning.db"
    _ensure_db(db)
    _, today, _ = _today_and_yesterday()
    conn = sqlite3.connect(db)
    try:
        # seletivo: 2/2 = 100%, payout referência 85% -> lucro 1.70
        _ces(conn, "ETHUSDT", "1m", today, 1, allowed=1, htf=1)
        _ces(conn, "ETHUSDT", "1m", today + 1, 1, allowed=1, htf=1)
        # rápido: inclui os 2 acima + 3 wins e 2 losses extras => 5/7 ~71%, lucro 5*0.85 - 2 = 2.25
        for i in range(3):
            _ces(conn, "XRPUSDT", "1m", today + 10 + i, 1, allowed=0, htf=0)
        for i in range(2):
            _ces(conn, "XRPUSDT", "1m", today + 20 + i, 0, allowed=0, htf=0)
        conn.commit()
    finally:
        conn.close()
    rep = build_shadow_modes_report(db)
    assert rep["highest_accuracy_mode"] == MODE_1M_SELECTIVE
    assert rep["highest_profit_mode"] == MODE_1M_FAST
    assert rep["leaders"]["daily"]["highest_accuracy_mode"] == MODE_1M_SELECTIVE
    assert rep["leaders"]["daily"]["highest_profit_mode"] == MODE_1M_FAST


def test_leaders_none_when_no_samples(tmp_path):
    db = tmp_path / "shadow_learning.db"
    _ensure_db(db)
    rep = build_shadow_modes_report(db)
    assert rep["highest_accuracy_mode"] is None
    assert rep["highest_profit_mode"] is None


def test_live_payout_used_when_observed(tmp_path):
    db = tmp_path / "shadow_learning.db"
    _ensure_db(db)
    _, today, _ = _today_and_yesterday()
    conn = sqlite3.connect(db)
    try:
        _ces(conn, "ETHUSDT", "1m", today, 1)
        conn.commit()
    finally:
        conn.close()
    rep = build_shadow_modes_report(db, payouts={"ETHUSDT": {"live_observed_payout_pct": 92.0}})
    d = rep["modes"][MODE_1M_FAST]["daily"]
    assert d["payout_source"] == "BRIDGE_OBSERVED"
    assert d["simulated_profit_usd_1x"] == pytest.approx(0.92)


def test_routes_auth_select_and_validation(app_client):
    app, client, tmp_path = app_client
    assert client.get("/api/shadow/modes").status_code == 401
    assert client.post("/api/shadow/modes/select", json={"mode": MODE_1M_FAST}).status_code == 401

    r = client.get("/api/shadow/modes", headers=_auth())
    assert r.status_code == 200
    body = r.json()
    assert body["selected_shadow_mode"] == MODE_1M_SELECTIVE
    assert len(body["modes"]) == 3
    assert body["DECISION"] == "AGUARDAR" and body["REAL_ORDERS"] == 0

    r2 = client.post("/api/shadow/modes/select", headers=_auth(), json={"mode": MODE_CLASSIC})
    assert r2.status_code == 200
    assert r2.json()["selected_shadow_mode"] == MODE_CLASSIC
    assert client.get("/api/shadow/modes", headers=_auth()).json()["selected_shadow_mode"] == MODE_CLASSIC

    bad = client.post("/api/shadow/modes/select", headers=_auth(), json={"mode": "mode_real_money"})
    assert bad.status_code == 400
    missing = client.post("/api/shadow/modes/select", headers=_auth(), json={})
    assert missing.status_code == 400
    assert client.get("/api/shadow/modes", headers=_auth()).json()["selected_shadow_mode"] == MODE_CLASSIC


def _seed_learning(store, symbol, results, ts_list):
    for i, (res, ts) in enumerate(zip(results, ts_list)):
        assert store.add_learning_sample({
            "trade_key": f"gb177-{symbol}-{ts}-{i}",
            "recorded_at_ms": ts,
            "symbol": symbol,
            "expiry": "1m",
            "method": "chart_exhaustion_l1",
            "direction": "COMPRA",
            "result": res,
            "regime": "TENDENCIA",
            "entry_close": 100.0,
            "exit_close": 101.0 if res == "WIN" else 99.0,
        })


def _candles(n=40, base_ms=1_760_000_040_000, base_price=100.0):
    out = []
    for i in range(n):
        t0 = base_ms + i * 60_000
        o = round(base_price + i * 0.05, 5)
        c = round(o + (0.03 if i % 2 == 0 else -0.02), 5)
        out.append({
            "open_time_ms": t0, "close_time_ms": t0 + 60_000, "open": o,
            "high": max(o, c) + 0.02, "low": min(o, c) - 0.02, "close": c, "volume": 10.0,
        })
    return out


def test_scanner_exposes_profit_and_daily_per_asset(app_client):
    app, client, tmp_path = app_client
    _, today, yesterday = _today_and_yesterday()
    store = app.state.hub.store
    blocks = [
        {"symbol": "EUR/USD", "category": "FOREX", "payout_pct": 90, "market_open": True, "candles": _candles()},
        {"symbol": "Bear Market", "category": "SYNTHETIC", "market_open": True, "candles": _candles(base_price=50.0)},
    ]
    assert client.post("/api/bridge/candles", headers=_auth(), json={"assets": blocks}).status_code == 200

    from app.all_assets_scanner import canonical_symbol
    eur = canonical_symbol("EUR/USD")
    bear = canonical_symbol("Bear Market")
    # EUR: ontem 10 losses; hoje 24 wins (34 liquidados, 70,6%)
    _seed_learning(store, eur, ["LOSS"] * 10 + ["WIN"] * 24,
                   [yesterday + i for i in range(10)] + [today + i for i in range(24)])
    # BEAR: ontem 24 wins; hoje 2 wins + 8 losses (34 liquidados, 76,5%)
    _seed_learning(store, bear, ["WIN"] * 24 + ["WIN"] * 2 + ["LOSS"] * 8,
                   [yesterday + i for i in range(24)] + [today + i for i in range(10)])

    for url in ("/api/scanner/top-ranked?limit=all", "/api/scanner/top-one"):
        r = client.get(url, headers=_auth())
        assert r.status_code == 200
        body = r.json()
        assert body["decision"] == "AGUARDAR" and body["real_orders"] == 0
        assert body["daily_reset_timezone"] == "America/Sao_Paulo"
        items = {it["symbol"]: it for it in body["qualified_assets"]}
        assert eur in items and bear in items
        e = items[eur]
        assert e["effective_payout_pct"] == 90.0
        assert e["effective_payout_source"] == "BRIDGE_OBSERVED"
        assert e["expected_profit_per_dollar"] == pytest.approx((24 / 34) * 0.90 - (10 / 34), abs=1e-5)
        assert e["simulated_profit_usd_1x"] == pytest.approx(24 * 0.90 - 10.0)
        assert e["daily_n"] == 24
        assert e["daily_hit_rate"] == pytest.approx(1.0)
        assert e["daily_simulated_profit_usd_1x"] == pytest.approx(24 * 0.90)
        b = items[bear]
        assert b["effective_payout_pct"] == 85.0
        assert b["effective_payout_source"] == "REFERENCE_85_PCT"
        assert b["daily_n"] == 10
        assert b["daily_hit_rate"] == pytest.approx(0.2)
        assert b["daily_simulated_profit_usd_1x"] == pytest.approx(2 * 0.85 - 8.0)
        assert b["simulated_profit_usd_1x"] == pytest.approx(26 * 0.85 - 8.0)
        assert "highest_accuracy_asset" in body and "highest_profit_asset" in body
        assert body["highest_accuracy_asset"]["symbol"] == bear
        assert body["highest_profit_asset"]["symbol"] == bear
        assert body["highest_daily_profit_asset"]["symbol"] == eur

    with store._lock:
        n = store._conn.execute("SELECT COUNT(*) FROM learning_samples").fetchone()[0]
    assert n == 68  # histórico intacto


def test_scanner_shadow_opportunities_daily_by_interval(app_client):
    app, client, tmp_path = app_client
    _, today, yesterday = _today_and_yesterday()
    db = Path(app.state.shadow_learning.path)
    conn = sqlite3.connect(db)
    try:
        for i in range(3):
            _pred(conn, "SOLUSDT", "5m", today + i, 1)
        _pred(conn, "SOLUSDT", "5m", yesterday, 0)
        _pred(conn, "SOLUSDT", "15m", today + 50, 0)
        conn.commit()
    finally:
        conn.close()
    body = client.get("/api/scanner/top-ranked?limit=all", headers=_auth()).json()
    opps = body["shadow_opportunities"]["all_ranked_opportunities"]
    by = {(o["symbol"], o["interval"]): o for o in opps}
    s5 = by[("SOLUSDT", "5m")]
    assert s5["daily_n"] == 3
    assert s5["daily_simulated_profit_usd_1x"] == pytest.approx(3 * 0.85)
    assert s5["simulated_profit_usd_1x"] == pytest.approx(3 * 0.85 - 1.0)
    assert s5["effective_payout_source"] == "REFERENCE_85_PCT"
    s15 = by[("SOLUSDT", "15m")]
    assert s15["daily_n"] == 1
    assert s15["daily_simulated_profit_usd_1x"] == pytest.approx(-1.0)
