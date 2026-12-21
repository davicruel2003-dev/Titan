"""Varredura paper: limiar, pausa, stake fixa e auth."""

import base64

from fastapi.testclient import TestClient

from app.auto_paper import UNCERTIFIED_LABEL
from app.candles import Candle
from app.safety import LIVE_EXECUTION, PAPER_ONLY, REAL_ORDERS, safety_snapshot
from app.scanner import PAUSE_MS, pause_until, select_primary_timeframe, trend_alignment
from app.service import Hub
from app.store import Store

PASSWORD = "titan-test-secret"


def _auth():
    token = base64.b64encode(f"titan:{PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _rising(store, symbol, n=120):
    start = 1_700_000_000_000 - (1_700_000_000_000 % 300_000)
    for i in range(n):
        close = 100 + i * 0.4
        store.insert_candle(
            Candle(
                symbol=symbol,
                interval="1m",
                open_time_ms=start + i * 60_000,
                open=close - 0.1,
                high=close + 0.2,
                low=close - 0.3,
                close=close,
                volume=1,
                source="REST_HISTORICAL",
                received_at_ms=start + (i + 1) * 60_000,
            )
        )


def _rising_with_fresh_impulse(store, symbol, n=120):
    start = 1_700_000_000_000 - (1_700_000_000_000 % 300_000)
    closes = [100.0 + i * 0.4 for i in range(n)]
    base = closes[-5]
    closes[-4:] = [base - 0.20, base - 0.15, base - 0.25, base - 0.15]
    for i, close in enumerate(closes):
        if i == n - 4:
            open_ = close + 0.05
        elif i == n - 3:
            open_ = close - 0.02
        elif i == n - 2:
            open_ = close + 0.02
        else:
            open_ = close - 0.10
        store.insert_candle(
            Candle(
                symbol=symbol,
                interval="1m",
                open_time_ms=start + i * 60_000,
                open=open_,
                high=max(open_, close) + 0.05,
                low=min(open_, close) - 0.05,
                close=close,
                volume=1.0,
                source="REST_HISTORICAL",
                received_at_ms=start + (i + 1) * 60_000,
            )
        )


def _panel(high_symbol, p_high=0.72, p_low=0.40, threshold=0.55):
    from app.safety import ASSETS

    def panel(_interval):
        rows = []
        for symbol in ASSETS:
            p_up = p_high if symbol == high_symbol else p_low
            lower = max(0.01, p_up - 0.04)
            rows.append(
                {
                    "symbol": symbol,
                    "p_up": p_up,
                    "p_down": 1 - p_up,
                    "threshold": threshold,
                    "suggestion": "AGUARDAR",
                    "live_probability": True,
                    "band": {"n": 1000, "hit_rate": p_up, "wilson95": [lower, min(0.99, p_up + 0.04)]},
                }
            )
        return {"rows": rows}

    return panel


def _hub(tmp_path):
    hub = Hub(Store(tmp_path / "scan.db"))
    hub.probability_panel = _panel("BTCUSDT.OTC")
    return hub


def test_trend_and_pause_rules():
    assert trend_alignment({"1m": list(range(1, 40)), "5m": list(range(1, 40))}) == "UP"
    assert trend_alignment({"1m": list(range(40, 1, -1)), "5m": list(range(40, 1, -1))}) == "DOWN"
    assert trend_alignment({"1m": [5.0] * 40, "5m": list(range(1, 40))}) == "FLAT"
    now = 10_000_000
    losses = [
        {"id": i + 1, "symbol": "ETHUSDT.OTC", "result": "LOSS", "closed_at_ms": now - 1000 * (3 - i)}
        for i in range(3)
    ]
    assert pause_until(losses, "ETHUSDT.OTC", now) == losses[-1]["closed_at_ms"] + PAUSE_MS
    assert pause_until(losses, "ETHUSDT.OTC", losses[-1]["closed_at_ms"] + PAUSE_MS + 1) is None
    mixed = losses[:2] + [{"id": 9, "symbol": "ETHUSDT.OTC", "result": "WIN", "closed_at_ms": now}]
    assert pause_until(mixed, "ETHUSDT.OTC", now) is None


def test_qualified_asset_opens_fixed_stake_and_logs(tmp_path):
    hub = _hub(tmp_path)
    _rising_with_fresh_impulse(hub.store, "BTCUSDT.OTC")
    hub.auto.set_enabled(True)
    now = 1_700_100_000_000
    hub.last_rx["BTCUSDT.OTC"] = now
    report = hub.scanner.scan(hub, now, force=True)
    opened = hub.store.open_auto_trades()
    assert len(opened) == 1, report["ranked"]
    assert opened[0]["stake"] == 1.0
    assert opened[0]["label"] == UNCERTIFIED_LABEL
    assert opened[0]["direction"] == "COMPRA"
    assert hub.auto.store.auto_account()["stake"] == 1.0
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["state"] == "OPERANDO"
    expectancy_stage = next(stage for stage in btc["trace"]["stages"] if stage["id"] == "h")
    assert expectancy_stage["pass"] is True
    assert not expectancy_stage["detail"].startswith("Modo Operação Liberada")
    assert btc["best_expiry"] in ("1m", "5m", "15m", "30m")
    assert report["global_state"] == "OPERANDO"
    assert report["real_orders"] == 0
    assert report["stake"] == 1.0
    entered = [row for row in hub.store.auto_decisions() if row["action"] == "ENTER"]
    assert len(entered) == 1
    assert entered[0]["p_up_1m"] == 0.72
    assert entered[0]["symbol"] == "BTCUSDT.OTC"
    again = hub.store.auto_decisions()
    hub.scanner.scan(hub, now + 5000, force=True)
    assert [row["id"] for row in again if row["action"] == "ENTER"] == [row["id"] for row in hub.store.auto_decisions() if row["action"] == "ENTER"]
    assert REAL_ORDERS == 0
    assert PAPER_ONLY == "ACTIVE"
    assert LIVE_EXECUTION == "DISABLED"


def test_below_threshold_flat_trend_and_stale_feed_wait(tmp_path):
    hub = _hub(tmp_path)
    _rising(hub.store, "BTCUSDT.OTC")
    hub.auto.set_enabled(True)
    now = 1_700_100_000_000
    hub.last_rx["BTCUSDT.OTC"] = now
    hub.probability_panel = _panel("BTCUSDT.OTC", p_high=0.40)
    report = hub.scanner.scan(hub, now, force=True)
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["state"] == "ESPERANDO"
    assert btc["reason"] in ("probabilidade abaixo do limite", "E<=0", "rede e consenso discordam", "sem consenso")
    assert hub.store.open_auto_trades() == []
    assert report["global_state"] == "ESPERANDO"
    ada = next(row for row in report["ranked"] if row["symbol"] == "ADAUSDT.OTC")
    assert ada["state"] == "ESPERANDO"
    assert ada["reason"] in ("tendência indefinida", "sem preço real", "feed atrasado")
    hub.last_rx["BTCUSDT.OTC"] = now - 20_000
    hub.scanner._signature.clear()
    stale = hub.scanner.scan(hub, now + 4000, force=True)
    assert next(row for row in stale["ranked"] if row["symbol"] == "BTCUSDT.OTC")["reason"] == "feed atrasado"
    assert hub.store.open_auto_trades() == []


def test_three_losses_pause_then_resume_without_raising_stake(tmp_path):
    hub = _hub(tmp_path)
    _rising(hub.store, "BTCUSDT.OTC")
    hub.auto.set_enabled(True)
    start = 1_700_000_000_000
    for i in range(3):
        opened = hub.auto.on_candle(
            symbol="BTCUSDT.OTC",
            certified_signal="AGUARDAR",
            certified=False,
            suggestion="COMPRA",
            fresh=True,
            source="LIVE_WS",
            entry_close=100.0,
            now_ms=start + i * 120_000,
            interval="1m",
            horizon=1,
            complete=True,
            has_live_probability=True,
        )
        assert opened["opened"]["opened"] is True
        assert opened["opened"]["stake"] == 1.0
        settled = hub.auto.on_candle(
            symbol="BTCUSDT.OTC",
            certified_signal="AGUARDAR",
            certified=False,
            suggestion="AGUARDAR",
            fresh=True,
            source="LIVE_WS",
            entry_close=90.0,
            now_ms=start + i * 120_000 + 60_000,
            has_live_probability=True,
        )
        assert settled["settled"][0]["result"] == "LOSS"
    assert hub.auto.store.auto_account()["stake"] == 1.0
    last_loss = start + 2 * 120_000 + 60_000
    hub.last_rx["BTCUSDT.OTC"] = last_loss + 1000
    paused = hub.scanner.scan(hub, last_loss + 1000, force=True)
    btc = next(row for row in paused["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["state"] == "PAUSADO"
    assert btc["reason"] == "pausa após 3 perdas seguidas"
    assert hub.store.open_auto_trades() == []
    hub.last_rx["BTCUSDT.OTC"] = last_loss + PAUSE_MS + 1000
    hub.scanner._signature.clear()
    resumed = hub.scanner.scan(hub, last_loss + PAUSE_MS + 1000, force=True)
    resumed_row = next(row for row in resumed["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert resumed_row["state"] == "ESPERANDO"
    assert resumed_row["reason"] == "stop diário 3%"
    assert hub.store.open_auto_trades() == []
    assert hub.auto.store.auto_account()["stake"] == 1.0


def test_scanner_endpoints_require_auth_and_csv_is_append_only(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    flags = safety_snapshot()
    app_store = Store(tmp_path / "api.db")
    from app.main import build_app

    app = build_app(app_store)
    with TestClient(app) as client:
        assert client.get("/api/scanner").status_code == 401
        assert client.get("/api/heartbeat").status_code == 401
        assert client.get("/api/auto/decisions.csv").status_code == 401
        assert client.get("/api/analysis").status_code == 401
        body = client.get("/api/scanner", headers=_auth()).json()
        assert body["global_state"] == "ESPERANDO"
        assert body["stake"] == 1.0
        assert body["real_orders"] == 0
        beat = client.get("/api/heartbeat", headers=_auth()).json()
        assert beat["ok"] is True and beat["paper_only"] is True
        analysis = client.get("/api/analysis", headers=_auth()).json()
        assert analysis["signal"] == "AGUARDAR"
        assert "não força COMPRA" in analysis["note"]
        csv_response = client.get("/api/auto/decisions.csv", headers=_auth())
        assert csv_response.status_code == 200
        assert csv_response.headers["content-type"].startswith("text/csv")
        assert csv_response.text.splitlines()[0].startswith("decided_at_ms,symbol,")
        assert client.get("/api/safety", headers=_auth()).json() == flags
        script = client.get("/static/app.js", headers=_auth()).text
        assert "Inteligência da IA" not in script
        assert "/api/heartbeat" in script
        assert "SUPOSITO" not in script
        assert "PAYOUT SUPOSTO 80%" in script

def test_primary_timeframe_requires_two_live_confirmations():
    interval, p_up, threshold, side = select_primary_timeframe(
        {"1m": 0.72, "5m": 0.51, "15m": 0.50},
        {"1m": 0.55, "5m": 0.55, "15m": 0.55},
        {"1m": True, "5m": True, "15m": True},
    )
    assert (interval, p_up, threshold, side) == (None, None, 0.55, None)


def test_primary_timeframe_uses_each_interval_threshold_and_live_flag():
    interval, p_up, threshold, side = select_primary_timeframe(
        {"1m": 0.62, "5m": 0.64, "15m": 0.62},
        {"1m": 0.60, "5m": 0.58, "15m": 0.61},
        {"1m": True, "5m": True, "15m": False},
    )
    assert interval == "5m"
    assert p_up == 0.64
    assert threshold == 0.58
    assert side == "COMPRA"


def test_primary_timeframe_blocks_conflicting_majority_and_stale_only():
    interval, p_up, threshold, side = select_primary_timeframe(
        {"1m": 0.70, "5m": 0.30, "15m": 0.52},
        {"1m": 0.55, "5m": 0.55, "15m": 0.55},
        {"1m": True, "5m": True, "15m": False},
    )
    assert (interval, p_up, threshold, side) == (None, None, 0.55, None)
    interval, p_up, threshold, side = select_primary_timeframe(
        {"1m": 0.70, "5m": 0.68, "15m": 0.66},
        {"1m": 0.55, "5m": 0.55, "15m": 0.55},
        {"1m": False, "5m": False, "15m": False},
    )
    assert (interval, p_up, threshold, side) == (None, None, 0.55, None)

def test_live_probability_is_scored_from_each_timeframe_closed_candles(tmp_path, monkeypatch):
    from app.safety import ASSETS

    hub = Hub(Store(tmp_path / "timeframes.db"))
    symbol = ASSETS[0]
    start = 1_700_000_000_000
    start -= start % 1_800_000
    for i in range(1200):
        close = 100.0 + i * 0.01
        hub.store.insert_candle(
            Candle(
                symbol=symbol,
                interval="1m",
                open_time_ms=start + i * 60_000,
                open=close - 0.005,
                high=close + 0.01,
                low=close - 0.01,
                close=close,
                volume=1.0,
                source="REST_HISTORICAL",
                received_at_ms=start + (i + 1) * 60_000,
            )
        )
    monkeypatch.setattr("app.service.latest_probability", lambda times, *_args: min(0.99, len(times) / 1500.0))
    hub._score_one_changed_asset()
    assert (symbol, "1m") in hub._live_p
    assert (symbol, "5m") in hub._live_p
    assert (symbol, "15m") in hub._live_p
    assert hub._live_p[(symbol, "1m")] != hub._live_p[(symbol, "5m")]
    assert hub._live_p[(symbol, "5m")] != hub._live_p[(symbol, "15m")]
    assert hub._live_p_at[(symbol, "1m")] > 0
    assert hub._live_p_at[(symbol, "5m")] > 0
    assert hub._live_p_at[(symbol, "15m")] > 0


def test_live_probability_refresh_runs_when_auto_trading_is_disabled(tmp_path, monkeypatch):
    hub = _hub(tmp_path)
    called = []
    monkeypatch.setattr(hub, "_score_one_changed_asset", lambda: called.append(True))
    monkeypatch.setattr(hub.auto.store, "auto_enabled", lambda: False)
    hub._scan_once()
    assert called == [True]

