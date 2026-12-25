"""Simulação com operações reais. Sem caminho inventado."""

import base64

from fastapi.testclient import TestClient

from app.auto_paper import UNCERTIFIED_LABEL, AutoPaper
from app.candles import Candle, check_integrity
from app.main import build_app
from app.probability import evaluate_frame, oos_trades
from app.safety import LIVE_EXECUTION, PAPER_ONLY, REAL_ORDERS, safety_snapshot
from app.simulation import build_simulation
from app.stats import wilson_interval
from app.store import Store

import numpy as np


def _auth():
    token = base64.b64encode(b"titan:titan-test-secret").decode()
    return {"Authorization": f"Basic {token}"}


def test_empty_simulation_does_not_invent_trades(tmp_path):
    store = Store(tmp_path / "empty.db")
    report = build_simulation(store, 0.80, {"assets": {}})
    assert report["payout_label"] == "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO"
    assert report["auto"]["n"] == 0
    assert report["walkforward"]["n"] == 0
    assert report["latest"] == []
    assert "Ainda não há" in report["auto"]["empty"]
    assert "não são promessa" in report["note"].lower() or "não são promessa" in report["note"]
    assert abs(report["break_even"] - (1 / 1.8)) < 1e-9
    assert report["auto"]["path"] == [{"time_ms": None, "balance": 20.0}]


def test_settled_auto_trade_replay_uses_the_real_close(tmp_path):
    store = Store(tmp_path / "auto.db")
    auto = AutoPaper(store)
    auto.set_enabled(True)
    start = 1_700_000_000_000 - (1_700_000_000_000 % 60_000)
    entry = check_integrity(Candle(
        "BTCUSDT.OTC", "1m", start - 60_000,
        100.0, 100.2, 99.8, 100.0, 1.0, "LIVE_WS", start,
    ))
    expiry = check_integrity(Candle(
        "BTCUSDT.OTC", "1m", start,
        110.0, 110.2, 109.8, 110.0, 1.0, "LIVE_WS", start + 60_000,
    ))
    assert store.insert_candle(entry)
    assert store.insert_candle(expiry)
    auto.on_candle(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="COMPRA",
        fresh=True,
        source="LIVE_WS",
        entry_close=100.0,
        now_ms=start,
        interval="1m",
        horizon=1,
        complete=True,
        has_live_probability=True,
    )
    auto.on_candle(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="AGUARDAR",
        fresh=True,
        source="LIVE_WS",
        entry_close=110.0,
        now_ms=start + 60_000,
        has_live_probability=True,
    )
    report = build_simulation(store, 0.80, {"assets": {}})
    book = report["auto"]
    assert book["n"] == 1
    assert book["acertos"] == 1
    assert book["erros"] == 0
    assert book["end_balance"] == 20.8
    wilson = wilson_interval(1, 1)
    assert book["wilson95"] == [wilson[0], wilson[1]]
    assert book["assets"][0]["symbol"] == "BTCUSDT.OTC"
    assert book["assets"][0]["end_balance"] == 20.8
    trade = report["latest"][0]
    assert trade["outcome"] == "ACERTO"
    assert trade["entry"] == 100.0
    assert trade["close"] == 110.0
    assert trade["direction"] == "COMPRA"
    assert trade["label"] == UNCERTIFIED_LABEL
    other = build_simulation(store, 0.5, {"assets": {}})
    assert other["auto"]["end_balance"] == 20.5
    assert other["payout_label"] == "PAYOUT SUPOSTO 50% — NÃO AUTENTICADO"


def test_short_candle_history_does_not_invent_walkforward(tmp_path):
    store = Store(tmp_path / "short.db")
    start = 1_700_000_000_000 - (1_700_000_000_000 % 60_000)
    for i in range(30):
        store.insert_candle(Candle(
            symbol="ETHUSDT.OTC",
            interval="1m",
            open_time_ms=start + i * 60_000,
            open=10 + i * 0.01,
            high=10.2 + i * 0.01,
            low=9.9 + i * 0.01,
            close=10.05 + i * 0.01,
            volume=1,
            source="REST_HISTORICAL",
            received_at_ms=start + (i + 1) * 60_000,
        ))
    report = build_simulation(store, 0.80, {"assets": {"ETHUSDT.OTC": {"1m": {"walkforward_suggestions": {"n": 649, "hits": 309}}}}})
    assert report["walkforward"]["n"] == 0
    assert report["walkforward"]["path"] == [{"time_ms": None, "balance": 20.0}]
    assert "649" in report["walkforward"]["empty"]
    assert "não vira um caminho" in report["walkforward"]["empty"]


def test_oos_trades_match_the_actual_next_close():
    n = 24 * 30
    start = 1_700_000_000_000 - (1_700_000_000_000 % 3_600_000)
    times = np.arange(n, dtype=np.int64) * 3_600_000 + start
    close = 100 * np.cumprod(1 + np.random.default_rng(1).normal(0, 0.002, n))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) * 1.001
    low = np.minimum(open_, close) * 0.999
    volume = np.full(n, 10.0)
    trades = oos_trades(times, open_, high, low, close, volume, "1h")
    study = evaluate_frame(times, open_, high, low, close, volume, "1h")["walkforward_suggestions"]
    assert trades
    assert sum(1 for trade in trades if trade["result"] != "EMPATE") == study["n"]
    assert sum(1 for trade in trades if trade["result"] == "WIN") == study["hits"]
    by_time = {int(t): i for i, t in enumerate(times.tolist())}
    for trade in trades:
        i = by_time[trade["time_ms"]]
        assert trade["entry"] == float(close[i])
        assert trade["close"] == float(close[i + 1])
        assert trade["direction"] in ("COMPRA", "VENDA")
        if trade["close"] == trade["entry"]:
            assert trade["result"] == "EMPATE"
        elif trade["direction"] == "COMPRA":
            assert trade["result"] == ("WIN" if trade["close"] > trade["entry"] else "LOSS")
        else:
            assert trade["result"] == ("WIN" if trade["close"] < trade["entry"] else "LOSS")


def test_simulation_route_is_behind_auth_and_keeps_safety(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    flags = safety_snapshot()
    app = build_app(Store(tmp_path / "sim.db"))
    with TestClient(app) as client:
        assert client.get("/api/simulation").status_code == 401
        body = client.get("/api/simulation", headers=_auth()).json()
        assert body["payout_label"] == "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO"
        assert body["auto"]["n"] == 0
        assert "SUPOSITO" not in str(body)
        assert client.get("/api/safety", headers=_auth()).json() == flags
        assert PAPER_ONLY == "ACTIVE"
        assert REAL_ORDERS == 0
        assert LIVE_EXECUTION == "DISABLED"
        script = client.get("/static/app.js", headers=_auth()).text
        assert "/api/simulation" in script
        assert "PAYOUT SUPOSTO 80%" in script
        assert "Informe o payout hipotético em Operar" not in script
        assert "SUPOSITO" not in script
        assert "AO VIVO" in script and "ATRASADO" in script
        assert "Banca XGlobal" in script and "informado manualmente" in script
        assert "Depositar" not in script and "Sacar" not in script
        page = client.get("/", headers=_auth()).text
        assert "/static/lightweight-charts.js" in page
        assert "jsdelivr" not in page and "unpkg" not in page
        library = client.get("/static/lightweight-charts.js", headers=_auth())
        assert library.status_code == 200
        assert "LightweightCharts" in library.text
