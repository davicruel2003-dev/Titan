"""O /ws entrega cada tick real, sem esperar o snapshot de 2s."""

import base64
import time

from fastapi.testclient import TestClient

from app.main import build_app
from app.store import Store
from app.candles import MinuteBuilder
from app.xglobal import parse_ws_message


def test_ws_forwards_each_price_tick(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    app = build_app(Store(tmp_path / "ticks.db"))
    token = base64.b64encode(b"titan:titan-test-secret").decode()
    headers = {"Authorization": f"Basic {token}"}
    with TestClient(app) as client:
        with client.websocket_connect("/ws", headers=headers) as socket:
            hello = socket.receive_json()
            assert hello["selected"] == "BTCUSDT.OTC"
            received = int(time.time() * 1000)
            started = time.perf_counter()
            app.state.hub.on_price(
                {
                    "symbol": "BTCUSDT.OTC",
                    "time_ms": 1_700_000_040_000,
                    "open": 100.0,
                    "high": 101.0,
                    "low": 99.5,
                    "close": 100.4,
                    "volume": 2,
                },
                received,
            )
            msg = None
            for _ in range(5):
                msg = socket.receive_json()
                if msg.get("type") == "tick":
                    break
            elapsed = time.perf_counter() - started
            assert msg["type"] == "tick"
            assert msg["symbol"] == "BTCUSDT.OTC"
            assert msg["close"] == 100.4
            assert msg["received_at_ms"] == received
            assert msg["forming"]["close"] == 100.4
            assert msg["forming"]["forming"] is True
            assert elapsed < 1.0
            app.state.hub.on_price(
                {
                    "symbol": "BTCUSDT.OTC",
                    "time_ms": 1_700_000_050_000,
                    "open": 100.4,
                    "high": 102.0,
                    "low": 100.1,
                    "close": 101.2,
                    "volume": 1,
                },
                received + 10,
            )
            nxt = None
            for _ in range(5):
                nxt = socket.receive_json()
                if nxt.get("type") == "tick" and nxt.get("close") == 101.2:
                    break
            assert nxt["forming"]["high"] == 102.0
            assert nxt["forming"]["close"] == 101.2
        assert app.state.hub._tick_listeners == []


def test_chart_uses_xglobal_clock_and_direct_feed(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    app = build_app(Store(tmp_path / "chart.db"))
    token = base64.b64encode(b"titan:titan-test-secret").decode()
    with TestClient(app) as client:
        script = client.get("/static/app.js", headers={"Authorization": f"Basic {token}"}).text
    assert 'wss://symbol-ws.mybrokerdev.com/ws?slot=mybroker-8' in script
    assert "symbol.price.update" in script
    assert "Math.floor(Number(openMs) / 1000)" in script
    assert "EASE_MS = 200" in script
    assert '"USDJPY.OTC": 4' in script
    assert "function directFeedOpen" in script
    tick = script.split("function onTick", 1)[1].split("function paintLiveBadge", 1)[0]
    assert "scrollToRealTime" not in tick
    assert "syncOverlays" not in tick
    assert "if (directFeedOpen()) return;" in tick
    ease = script.split("function easeTo", 1)[1].split("function paintChartTick", 1)[0]
    assert "setData" not in ease
    assert "liveSeries.update" in script


def test_ws_missing_volume_remains_unknown_and_is_not_built_into_candle():
    import json

    parsed = parse_ws_message(json.dumps({
        "event": "symbol.price.update",
        "payload": {
            "pair": "BTCUSDT.OTC",
            "slot": "mybroker-8",
            "type": "crypto",
            "time": 1_700_000_040_000,
            "openPrice": 100,
            "highPrice": 101,
            "lowPrice": 99,
            "closePrice": 100.5,
        },
    }))
    assert parsed["kind"] == "price"
    assert parsed["volume"] is None
    assert parsed["volume_present"] is False

    builder = MinuteBuilder("BTCUSDT.OTC")
    accepted = builder.update(parsed, 1_700_000_040_100)
    assert accepted == []
    assert builder.last_update_accepted is False
    assert builder.current is None


def test_ws_present_zero_volume_is_distinct_from_missing_volume():
    import json

    parsed = parse_ws_message(json.dumps({
        "event": "symbol.price.update",
        "payload": {
            "pair": "BTCUSDT.OTC",
            "slot": "mybroker-8",
            "type": "crypto",
            "time": 1_700_000_040_000,
            "openPrice": 100,
            "highPrice": 101,
            "lowPrice": 99,
            "closePrice": 100.5,
            "volume": 0,
        },
    }))
    assert parsed["volume"] == 0.0
    assert parsed["volume_present"] is True
    builder = MinuteBuilder("BTCUSDT.OTC")
    builder.update(parsed, 1_700_000_040_100)
    assert builder.last_update_accepted is True
