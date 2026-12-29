"""Testes da sombra 24/7 (Camada A) vs modo operacional Operar ON/OFF (Camada B)."""

from __future__ import annotations


import pytest


@pytest.fixture(autouse=True)
def _legacy_runtime_on_for_legacy_tests(monkeypatch):
    """Estes testes cobrem o preditor legado; em produção ele fica desligado."""
    monkeypatch.setattr("app.shadow_learning.LEGACY_SHADOW_PREDICTOR_RUNTIME", True)
    monkeypatch.setattr("app.shadow_learning.LEGACY_SHADOW_OPTIMIZER_RUNTIME", True)

import asyncio
import base64
import math
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.candles import Candle
from app.http_auth import reset_lockouts
from app.main import build_app
from app.shadow_learning import (
    DOMAIN_CRYPTO_SPOT,
    INTERVAL_MS,
    PUBLIC_SPOT_SYMBOLS,
    ShadowLearningEngine,
    fetch_public_spot_candles,
)
from app.store import Store

T0 = 1_790_000_000_000 - (1_790_000_000_000 % INTERVAL_MS)
NOW = T0 + 10_000 * INTERVAL_MS


def _auth() -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(b"titan:test-secret-pass").decode("ascii")}


def _price(i: int, seed: float = 0.0) -> float:
    return 100.0 + 2.0 * math.sin(i / 3.0 + seed) + 0.7 * math.sin(i / 1.7 + seed)


def _insert_store(store: Store, symbol: str, n: int, start: int = 0, seed: float = 0.0) -> None:
    for i in range(start, start + n):
        c = _price(i, seed)
        o = _price(i - 1, seed)
        assert store.insert_candle(
            Candle(
                symbol=symbol,
                interval="1m",
                open_time_ms=T0 + i * INTERVAL_MS,
                open=o,
                high=max(o, c) + 0.1,
                low=min(o, c) - 0.1,
                close=c,
                volume=10.0,
                source="REST_HISTORICAL",
                received_at_ms=T0 + (i + 1) * INTERVAL_MS,
            )
        )


def _kraken_payload(n: int = 40, seed: float = 0.0, now_ms: int = NOW) -> dict:
    rows = []
    base_s = (now_ms // INTERVAL_MS) * 60 - (n + 1) * 60
    for i in range(n + 2):  # último abre no minuto atual: candle em formação (deve ser descartado)
        c = _price(i, seed)
        o = _price(i - 1, seed)
        rows.append([base_s + i * 60, str(o), str(max(o, c) + 0.1), str(min(o, c) - 0.1), str(c), str(c), "5.0", 12])
    return {"error": [], "result": {"XXBTZUSD": rows, "last": base_s}}


def _main_accounts(store: Store) -> dict:
    with store._lock:
        out = {}
        for table in ("paper_account", "auto_account", "paper_trades", "auto_trades", "decisions"):
            out[table] = [tuple(r) for r in store._conn.execute(f"SELECT * FROM {table} ORDER BY 1")]
        return out


OPS = ("operational_wins", "operational_losses", "operational_pnl", "operational_bankroll")


def _ops(status: dict) -> tuple:
    return tuple(status[k] for k in OPS)


class _NoNet:
    def __call__(self, url: str):
        raise AssertionError("rede não deve ser usada neste teste: " + url)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    reset_lockouts()
    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass")
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow_learning.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    store = Store(tmp_path / "titan.db")
    app = build_app(store=store)
    with TestClient(app) as client:
        yield client, app, store, tmp_path
    store.close()
    reset_lockouts()


def test_unauthenticated_requests_are_rejected_401(env):
    client, *_ = env
    assert client.get("/api/shadow-learning/status").status_code == 401
    assert client.post("/api/shadow-learning/operar", json={"enabled": True}).status_code == 401


def test_startup_defaults_operar_off_and_shadow_loop_active(env):
    client, app, *_ = env
    s = client.get("/api/shadow-learning/status", headers=_auth()).json()
    assert s["shadow_learning_active"] is True
    assert s["operar_enabled"] is False
    assert s["operational_frozen"] is True
    assert s["operational_cycle_state"] == "IDLE_FROZEN"
    assert s["REAL_ORDERS"] == 0 and s["DECISION"] == "AGUARDAR"
    assert s["MARTINGALE"] == "1.0x_HARD_BLOCKED" and s["CLAUDE_USED"] is False
    assert s["shadow_db_journal_mode"].lower() == "wal"


def test_zero_candles_waits_and_fabricates_nothing(env):
    client, app, store, tmp = env
    eng = app.state.shadow_learning
    eng.run_cycle(NOW)
    s = client.get("/api/shadow-learning/status", headers=_auth()).json()
    assert s["status"] == "WAITING_FOR_REAL_CANDLES"
    assert s["real_closed_candles_available"] == 0
    assert s["shadow_metrics"]["shadow_predictions_total"] == 0
    assert s["synthetic_data"] is False


def test_operar_off_shadow_learns_while_operational_metrics_frozen(env):
    client, app, store, tmp = env
    eng = app.state.shadow_learning
    _insert_store(store, "EURUSD.OTC", 40)
    eng.run_cycle(NOW)
    before = client.get("/api/shadow-learning/status", headers=_auth()).json()
    accounts_before = _main_accounts(store)
    m = before["shadow_metrics"]
    assert m["shadow_predictions_total"] > 0
    assert m["shadow_scored_directional"] > 0
    assert m["brier_score"] is not None and m["ece"] is not None
    assert "anti_loss_max_streak" in m
    assert before["series"][0]["domain"] == "XGLOBAL_OTC"
    # novos candles reais fechados chegam com Operar OFF
    _insert_store(store, "EURUSD.OTC", 5, start=40)
    eng.run_cycle(NOW + 1)
    after = client.get("/api/shadow-learning/status", headers=_auth()).json()
    assert after["shadow_metrics"]["shadow_predictions_total"] > m["shadow_predictions_total"]
    assert after["shadow_scored_predictions"] > before["shadow_scored_predictions"]
    assert _ops(after) == _ops(before)
    assert after["operational_decisions_by_action"] == {}
    assert after["operational_cycle_state"] == "IDLE_FROZEN"
    assert _main_accounts(store) == accounts_before
    with sqlite3.connect(tmp / "shadow_learning.db") as c:
        preds = {r[0] for r in c.execute("SELECT DISTINCT prediction FROM shadow_predictions")}
        assert preds <= {"SHADOW_UP", "SHADOW_DOWN", "SHADOW_ABSTAIN"}
        assert c.execute("SELECT COUNT(*) FROM operational_decisions").fetchone()[0] == 0


def test_operar_on_counts_separately_and_off_refreezes(env):
    client, app, store, tmp = env
    eng = app.state.shadow_learning
    h = _auth()
    _insert_store(store, "EURUSD.OTC", 40)
    eng.run_cycle(NOW)
    on = client.post("/api/shadow-learning/operar", json={"enabled": True}, headers=h).json()
    assert on["operar_enabled"] is True and on["operational_frozen"] is False
    eng.run_cycle(NOW + 1)
    s1 = client.get("/api/shadow-learning/status", headers=h).json()
    assert s1["operational_cycle_state"] in {"AGUARDAR", "COMPRA", "VENDA"}
    assert sum(s1["operational_decisions_by_action"].values()) > 0
    _insert_store(store, "EURUSD.OTC", 6, start=40)
    eng.run_cycle(NOW + 2)
    s2 = client.get("/api/shadow-learning/status", headers=h).json()
    assert s2["operational_wins"] + s2["operational_losses"] + s2["operational_ties"] >= 1 or \
        s2["operational_decisions_by_action"].get("AGUARDAR", 0) >= 1
    with sqlite3.connect(tmp / "shadow_learning.db") as c:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"shadow_predictions", "shadow_learning_metrics", "operational_decisions"} <= tables
    off = client.post("/api/shadow-learning/operar", json={"enabled": False}, headers=h).json()
    assert off["operar_enabled"] is False and off["operational_frozen"] is True
    assert off["operational_cycle_state"] == "IDLE_FROZEN"
    frozen = _ops(off)
    shadow_before = off["shadow_metrics"]["shadow_predictions_total"]
    _insert_store(store, "EURUSD.OTC", 6, start=46)
    eng.run_cycle(NOW + 3)
    eng.run_cycle(NOW + 4)
    s3 = client.get("/api/shadow-learning/status", headers=h).json()
    assert _ops(s3) == frozen
    assert s3["shadow_metrics"]["shadow_predictions_total"] > shadow_before
    assert s3["shadow_learning_active"] is True
    assert s3["REAL_ORDERS"] == 0 and s3["DECISION"] == "AGUARDAR"


def test_operar_on_records_operational_win_or_loss(env):
    client, app, store, tmp = env
    eng = app.state.shadow_learning
    h = _auth()
    client.post("/api/shadow-learning/operar", json={"enabled": True}, headers=h)
    _insert_store(store, "GBPUSD.OTC", 30)
    eng.run_cycle(NOW)
    for k in range(30, 60):
        _insert_store(store, "GBPUSD.OTC", 1, start=k)
        eng.run_cycle(NOW + k)
    s = client.get("/api/shadow-learning/status", headers=h).json()
    with sqlite3.connect(tmp / "shadow_learning.db") as c:
        scored = c.execute(
            "SELECT COUNT(*) FROM operational_decisions WHERE result IN ('WIN','LOSS')"
        ).fetchone()[0]
    assert scored >= 1
    assert s["operational_wins"] + s["operational_losses"] == scored
    assert s["operational_bankroll"] == pytest.approx(20.0 + s["operational_pnl"])


def test_market_closed_symbols_are_excluded(env):
    client, app, store, tmp = env
    eng = app.state.shadow_learning
    _insert_store(store, "EURUSD.OTC", 30)
    _insert_store(store, "USDJPY.OTC", 30, seed=1.0)
    with store._lock:
        store._conn.execute(
            "CREATE TABLE IF NOT EXISTS bridge_asset_flags (symbol TEXT PRIMARY KEY, market_closed INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL)"
        )
        store._conn.execute("INSERT OR REPLACE INTO bridge_asset_flags VALUES ('USDJPY.OTC', 1, 1)")
        store._conn.commit()
    eng.run_cycle(NOW)
    s = client.get("/api/shadow-learning/status", headers=_auth()).json()
    assert s["market_closed_excluded"] == ["USDJPY.OTC"]
    assert {x["symbol"] for x in s["series"]} == {"EURUSD.OTC"}
    with sqlite3.connect(tmp / "shadow_learning.db") as c:
        assert c.execute("SELECT COUNT(*) FROM shadow_predictions WHERE symbol='USDJPY.OTC'").fetchone()[0] == 0


def test_public_fuel_domain_tagging_failover_and_dedup(tmp_path):
    calls: list[str] = []

    def http(url: str):
        calls.append(url)
        if "kraken" in url:
            raise OSError("kraken indisponível (mock)")
        if "coinbase" in url:
            p = _kraken_payload(30)["result"]["XXBTZUSD"][:-1]
            return [[r[0], float(r[3]), float(r[2]), float(r[1]), float(r[4]), float(r[6])] for r in p]
        raise AssertionError("binance não deveria ser chamada")

    rows, source, errors = fetch_public_spot_candles("BTCUSDT", http_get=http, now_ms=NOW)
    assert source == "coinbase" and errors[0]["source"] == "kraken"
    assert len(rows) == 31
    assert all(r["domain"] == DOMAIN_CRYPTO_SPOT for r in rows)
    assert all(not r["symbol"].endswith(".OTC") for r in rows)
    assert all(r["symbol"] in PUBLIC_SPOT_SYMBOLS for r in rows)
    with pytest.raises(ValueError):
        fetch_public_spot_candles("EURUSD.OTC", http_get=http, now_ms=NOW)

    eng = ShadowLearningEngine(tmp_path / "shadow_learning.db", None, http_get=http, fetch_enabled=False)
    first = eng.store_public_candles(rows, NOW)
    second = eng.store_public_candles(rows, NOW)
    assert first["inserted"] == 31 and second["inserted"] == 0 and second["duplicates_ignored"] == 31
    bad = eng.store_public_candles([{**rows[0], "domain": "XGLOBAL_OTC"}, {**rows[0], "symbol": "BTCUSDT.OTC"}], NOW)
    assert bad["rejected"] == 2
    eng.close()


def test_public_fuel_kraken_drops_forming_candle_and_scores_shadow(tmp_path):
    def http(url: str):
        assert "kraken" in url
        return _kraken_payload(50)

    eng = ShadowLearningEngine(tmp_path / "shadow_learning.db", None, http_get=http, fetch_enabled=True)
    rep = eng.fetch_fuel(NOW)
    assert rep["symbols"]["BTCUSDT"]["source"] == "kraken"
    assert rep["symbols"]["BTCUSDT"]["closed_candles_received"] == 51
    rep2 = eng.fetch_fuel(NOW)
    assert rep2["symbols"]["BTCUSDT"]["duplicates_ignored"] == 51
    m = eng.run_cycle(NOW)
    assert m["shadow_scored_directional"] > 0
    assert "CRYPTO_SPOT" in m["by_domain"]
    s = eng.status()
    assert s["status"] == "ACTIVE"
    assert s["public_fuel"]["stored_by_domain"]["CRYPTO_SPOT"]["symbols"] == len(PUBLIC_SPOT_SYMBOLS)
    assert all(x["domain"] == "CRYPTO_SPOT" for x in s["series"])
    assert s["operar_enabled"] is False and _ops(s) == (0, 0, 0.0, 20.0)
    eng.close()


def test_public_fuel_all_sources_fail_fabricates_nothing(tmp_path):
    def http(url: str):
        raise OSError("offline")

    eng = ShadowLearningEngine(tmp_path / "shadow_learning.db", None, http_get=http, fetch_enabled=True)
    rep = eng.fetch_fuel(NOW)
    assert all(v["source"] is None and len(v["errors"]) == 2 for v in rep["symbols"].values())
    eng.run_cycle(NOW)
    assert eng.status()["status"] == "WAITING_FOR_REAL_CANDLES"
    eng.close()


def test_background_loop_runs_and_is_cancellable(tmp_path):
    eng = ShadowLearningEngine(tmp_path / "shadow_learning.db", None, http_get=_NoNet(), fetch_enabled=False)

    async def run():
        task = asyncio.create_task(eng.loop(interval_s=0.05))
        await asyncio.sleep(0.2)
        assert eng.loop_running is True and eng.loop_iterations >= 1
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert eng.loop_running is False

    asyncio.run(run())
    eng.close()
