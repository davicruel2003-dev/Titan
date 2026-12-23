"""Varredura paper: limiar, pausa, stake fixa e auth."""

import base64

from fastapi.testclient import TestClient

from app.auto_paper import UNCERTIFIED_LABEL
from app.candles import Candle
from app.safety import LIVE_EXECUTION, PAPER_ONLY, REAL_ORDERS, safety_snapshot
from app.scanner import PAUSE_MS, _tick_evolution_safely, pause_until, trend_alignment
from app.service import Hub
from app.store import Store

PASSWORD = "titan-test-secret"


def _auth():
    token = base64.b64encode(f"titan:{PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _rising(store, symbol, n=120, end_at_ms=None):
    end_at_ms = int(end_at_ms or 1_700_000_000_000)
    end_at_ms -= end_at_ms % 60_000
    start = end_at_ms - n * 60_000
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


def _panel(high_symbol, p_high=0.72, p_low=0.40, threshold=0.55):
    from app.safety import ASSETS

    def panel(_interval):
        rows = []
        for symbol in ASSETS:
            p_up = p_high if symbol == high_symbol else p_low
            lower = max(0.01, p_up - 0.08)
            rows.append(
                {
                    "symbol": symbol,
                    "p_up": p_up,
                    "p_down": 1 - p_up,
                    "threshold": threshold,
                    "suggestion": "AGUARDAR",
                    "band": {"n": 80, "hit_rate": p_up, "wilson95": [lower, min(0.99, p_up + 0.08)]},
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
    hub.auto.set_enabled(True)
    now = 1_700_100_000_000 - (1_700_100_000_000 % 60_000)
    _rising(hub.store, "BTCUSDT.OTC", end_at_ms=now)
    hub.last_rx["BTCUSDT.OTC"] = now
    report = hub.scanner.scan(hub, now, force=True)
    opened = hub.store.open_auto_trades()
    assert len(opened) == 1
    assert opened[0]["stake"] == 1.0
    assert opened[0]["label"] == UNCERTIFIED_LABEL
    assert opened[0]["direction"] == "COMPRA"
    assert hub.auto.store.auto_account()["stake"] == 1.0
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["state"] == "OPERANDO"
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


def test_approved_evolution_veto_is_enforced_before_paper_open(tmp_path):
    hub = _hub(tmp_path)
    hub.auto.set_enabled(True)
    now = 1_700_100_000_000 - (1_700_100_000_000 % 60_000)
    _rising(hub.store, "BTCUSDT.OTC", end_at_ms=now)
    hub.last_rx["BTCUSDT.OTC"] = now
    calls = []

    def approved_veto(**kwargs):
        calls.append(kwargs)
        return "regra evolutiva aprovada bloqueou a entrada"

    hub.evolution.blocks = approved_veto
    report = hub.scanner.scan(hub, now, force=True)
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")

    assert calls, "o scanner deve consultar o portão evolutivo antes de abrir"
    assert calls[0]["symbol"] == "BTCUSDT.OTC"
    assert calls[0]["expiry"] in ("1m:1", "5m:1", "15m:1", "30m:1")
    assert btc["state"] == "ESPERANDO"
    assert btc["reason"] == "regra evolutiva aprovada bloqueou a entrada"
    assert hub.store.open_auto_trades() == []
    assert REAL_ORDERS == 0


def test_below_threshold_flat_trend_and_stale_feed_wait(tmp_path):
    hub = _hub(tmp_path)
    hub.auto.set_enabled(True)
    now = 1_700_100_000_000 - (1_700_100_000_000 % 60_000)
    _rising(hub.store, "BTCUSDT.OTC", end_at_ms=now)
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
    hub.auto.set_enabled(True)
    start = 1_700_000_000_000 - (1_700_000_000_000 % 60_000)
    for i in range(3):
        entry_at = start + i * 120_000
        hub.store.insert_candle(Candle(
            symbol="BTCUSDT.OTC", interval="1m", open_time_ms=entry_at - 60_000,
            open=100.0, high=100.2, low=99.8, close=100.0, volume=1.0,
            source="LIVE_WS", received_at_ms=entry_at,
        ))
        opened = hub.auto.on_candle(
            symbol="BTCUSDT.OTC",
            certified_signal="AGUARDAR",
            certified=False,
            suggestion="COMPRA",
            fresh=True,
            source="LIVE_WS",
            entry_close=100.0,
            now_ms=entry_at,
            interval="1m",
            horizon=1,
            complete=True,
            has_live_probability=True,
        )
        assert opened["opened"]["opened"] is True
        assert opened["opened"]["stake"] == 1.0
        due_at = entry_at + 60_000
        hub.store.insert_candle(Candle(
            symbol="BTCUSDT.OTC", interval="1m", open_time_ms=due_at - 60_000,
            open=90.0, high=90.2, low=89.8, close=90.0, volume=1.0,
            source="LIVE_WS", received_at_ms=due_at,
        ))
        settled = hub.auto.on_candle(
            symbol="BTCUSDT.OTC",
            certified_signal="AGUARDAR",
            certified=False,
            suggestion="AGUARDAR",
            fresh=True,
            source="LIVE_WS",
            entry_close=90.0,
            now_ms=due_at,
            has_live_probability=True,
        )
        assert settled["settled"][0]["result"] == "LOSS"
    assert hub.auto.store.auto_account()["stake"] == 1.0
    last_loss = start + 2 * 120_000 + 60_000
    _rising(hub.store, "BTCUSDT.OTC", end_at_ms=last_loss)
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



def test_shadow_tick_failure_is_logged_and_does_not_escape(caplog):
    class BrokenEvolution:
        def tick(self, hub, now_ms):
            raise RuntimeError("shadow database unavailable")

    with caplog.at_level("ERROR"):
        _tick_evolution_safely(BrokenEvolution(), object(), 123_000)

    assert "Falha no ciclo de evolução shadow" in caplog.text
    assert "shadow database unavailable" in caplog.text
