"""O /ws entrega cada tick real, sem esperar o snapshot de 2s."""

import base64
import time

from fastapi.testclient import TestClient

from app.main import build_app
from app.store import Store
from app.candles import MinuteBuilder
from app.xglobal import parse_ws_message, rest_candle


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
    """Novo contrato: gráfico sem feed WebSocket externo; stream e chamadas somente same-origin."""
    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    app = build_app(Store(tmp_path / "chart.db"))
    token = base64.b64encode(b"titan:titan-test-secret").decode()
    with TestClient(app) as client:
        script = client.get("/static/app.js", headers={"Authorization": f"Basic {token}"}).text
    assert "mybrokerdev.com" not in script
    assert "XGLOBAL_WS" not in script
    assert "wss://symbol-ws" not in script
    feed_fn = script.split("function connectPriceFeed", 1)[1].split("\nfunction ", 1)[0]
    assert "new WebSocket" not in feed_fn
    assert "setTimeout" not in feed_fn  # nenhuma reconexão alternativa do feed externo
    assert "window.location.host" in script.split("function streamUrl", 1)[1].split("\n}", 1)[0]
    assert script.count("new WebSocket(") == 1
    assert "new WebSocket(streamUrl())" in script
    assert 'fetch("http' not in script and "fetch('http" not in script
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

def test_ws_missing_volume_is_rejected_before_candle_builder():
    import json

    parsed = parse_ws_message(json.dumps({
        "event": "symbol.price.update",
        "payload": {
            "pair": "BTCUSDT.OTC",
            "slot": "mybroker-8",
            "type": "otc",
            "time": 1_700_000_040_000,
            "openPrice": 100,
            "highPrice": 101,
            "lowPrice": 99,
            "closePrice": 100.5,
        },
    }))
    assert parsed["kind"] == "error"
    assert "sem volume" in parsed["message"]


def test_ws_present_zero_volume_is_distinct_from_missing_volume():
    import json

    parsed = parse_ws_message(json.dumps({
        "event": "symbol.price.update",
        "payload": {
            "pair": "BTCUSDT.OTC",
            "slot": "mybroker-8",
            "type": "otc",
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


def test_minute_builder_discards_pre_disconnect_forming_bucket_after_reconnect():
    builder = MinuteBuilder("BTCUSDT.OTC")
    first_bucket = 1_700_000_040_000
    first_tick = {
        "time_ms": first_bucket + 5_000,
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.5,
        "volume": 2.0,
    }

    assert builder.update(first_tick, first_bucket + 6_000) == []
    assert builder.current is not None
    builder.discard_forming_after_disconnect()
    assert builder.current is None

    # Um tick atrasado da mesma M1 não pode reabrir a vela descartada.
    delayed_tick = {**first_tick, "time_ms": first_bucket + 50_000, "close": 100.2}
    assert builder.update(delayed_tick, first_bucket + 51_000) == []
    assert builder.current is None

    # Só um novo minuto pode iniciar uma nova barra após a reconexão.
    next_tick = {
        **first_tick,
        "time_ms": first_bucket + 60_000,
        "open": 100.5,
        "high": 102.0,
        "low": 100.0,
        "close": 101.5,
    }
    assert builder.update(next_tick, first_bucket + 61_000) == []
    assert builder.current is not None
    assert builder.current["open_time_ms"] == first_bucket + 60_000
    assert first_bucket in builder.gaps


def test_ws_send_failure_removes_tick_listener(tmp_path, monkeypatch):
    from starlette.websockets import WebSocket, WebSocketDisconnect

    monkeypatch.setenv("APP_PASSWORD", "titan-test-secret")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    original_send_json = WebSocket.send_json

    async def fail_heartbeat(self, data, mode="text"):
        if data.get("type") == "heartbeat":
            raise OSError("simulated client disconnect during send")
        return await original_send_json(self, data, mode=mode)

    monkeypatch.setattr(WebSocket, "send_json", fail_heartbeat)
    app = build_app(Store(tmp_path / "ws-send-failure.db"))
    token = base64.b64encode(b"titan:titan-test-secret").decode()
    headers = {"Authorization": f"Basic {token}"}

    with TestClient(app) as client:
        with client.websocket_connect("/ws", headers=headers) as socket:
            hello = socket.receive_json()
            assert hello["type"] == "hello"
            try:
                socket.receive_json()
            except WebSocketDisconnect:
                pass

        assert app.state.hub._tick_listeners == []


def test_minute_builder_deduplicates_replayed_event_after_another_same_timestamp_event():
    builder = MinuteBuilder("BTCUSDT.OTC")
    event_a = {
        "time_ms": 1_700_000_040_500,
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.2,
        "volume": 2.0,
    }
    event_b = {
        **event_a,
        "high": 102.0,
        "close": 100.8,
        "volume": 3.0,
    }

    assert builder.update(event_a, 1_700_000_041_000) == []
    assert builder.update(event_b, 1_700_000_041_100) == []
    # A retransmissão de A chega depois de B, com timestamp idêntico.
    assert builder.update(event_a, 1_700_000_041_200) == []

    assert builder.current is not None
    assert builder.current["volume"] == 5.0
    assert builder.current["high"] == 102.0
    assert builder.current["close"] == 100.8
    assert builder.last_update_accepted is False



def test_minute_builder_rejects_boolean_and_fractional_event_timestamps():
    for invalid_time in (True, 1_700_000_040_000.5):
        builder = MinuteBuilder("BTCUSDT.OTC")
        event = {
            "time_ms": invalid_time,
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.5,
            "volume": 1.0,
        }
        assert builder.update(event, 1_700_000_041_000) == []
        assert builder.current is None
        assert builder.last_update_accepted is False



def test_ws_parser_rejects_boolean_and_fractional_timestamps():
    import json

    base = {
        "event": "symbol.price.update",
        "payload": {
            "pair": "BTCUSDT.OTC",
            "slot": "mybroker-8",
            "type": "otc",
            "time": 1_700_000_040_000,
            "openPrice": 100,
            "highPrice": 101,
            "lowPrice": 99,
            "closePrice": 100.5,
            "volume": 1,
        },
    }
    for invalid_time in (True, 1_700_000_040_000.5, "17000000400000.5", -1):
        message = {**base, "payload": {**base["payload"], "time": invalid_time}}
        parsed = parse_ws_message(json.dumps(message))
        assert parsed["kind"] == "error"
        assert parsed["message"] == "microbarra incompleta"

    valid_string_time = {**base, "payload": {**base["payload"], "time": "1700000040000"}}
    parsed = parse_ws_message(json.dumps(valid_string_time))
    assert parsed["kind"] == "price"
    assert parsed["time_ms"] == 1_700_000_040_000



def test_rest_historical_candle_rejects_non_integer_timestamps():
    import pytest

    row = {
        "time": 1_700_000_040_000.5,
        "openPrice": 100,
        "highPrice": 101,
        "lowPrice": 99,
        "closePrice": 100.5,
        "volume": 1,
    }
    with pytest.raises(ValueError, match="timestamp não inteiro"):
        rest_candle(row, "BTCUSDT.OTC", "1m", 1_700_000_101_000)

    valid_row = {**row, "time": "1700000040000"}
    candle = rest_candle(valid_row, "BTCUSDT.OTC", "1m", 1_700_000_101_000)
    assert candle.open_time_ms == 1_700_000_040_000
    assert candle.integrity_ok is True

def test_ws_parser_rejects_non_object_price_payloads_without_raising():
    import json

    for payload in (None, [], "not-an-object", 42):
        parsed = parse_ws_message(json.dumps({
            "event": "symbol.price.update",
            "payload": payload,
        }))
        assert parsed == {"kind": "error", "message": "payload de preço inválido"}

def test_ws_parser_rejects_numeric_overflow_without_raising():
    import json

    message = {
        "event": "symbol.price.update",
        "payload": {
            "pair": "BTCUSDT.OTC",
            "slot": "mybroker-8",
            "type": "otc",
            "time": 1_700_000_040_000,
            "openPrice": 10 ** 1000,
            "highPrice": 101,
            "lowPrice": 99,
            "closePrice": 100,
            "volume": 1,
        },
    }
    # JSON integer válido, mas grande demais para conversão float.
    parsed = parse_ws_message(json.dumps(message))
    assert parsed["kind"] == "error"
    assert parsed["message"] == "microbarra incompleta"


def test_rest_candle_rejects_non_object_rows():
    import pytest

    with pytest.raises(ValueError, match="linha histórica inválida"):
        rest_candle([], "BTCUSDT.OTC", "1m", 1_700_000_101_000)

def test_ws_parser_rejects_non_finite_or_impossible_market_values():
    import json

    base = {
        "event": "symbol.price.update",
        "payload": {
            "pair": "BTCUSDT.OTC",
            "slot": "mybroker-8",
            "type": "otc",
            "time": 1_700_000_040_000,
            "openPrice": 100,
            "highPrice": 101,
            "lowPrice": 99,
            "closePrice": 100.5,
            "volume": 1,
        },
    }
    invalid_payloads = [
        {"closePrice": float("nan")},
        {"highPrice": float("inf")},
        {"lowPrice": -1},
        {"highPrice": 100, "closePrice": 100.5},
        {"lowPrice": 100.6, "closePrice": 100.5},
        {"volume": -1},
        {"volume": float("inf")},
    ]
    for changes in invalid_payloads:
        message = {**base, "payload": {**base["payload"], **changes}}
        parsed = parse_ws_message(json.dumps(message))
        assert parsed["kind"] == "error", changes


def test_ws_parser_rejects_finite_ohlc_with_missing_volume():
    import json

    message = {
        "event": "symbol.price.update",
        "payload": {
            "pair": "BTCUSDT.OTC",
            "slot": "mybroker-8",
            "type": "otc",
            "time": 1_700_000_040_000,
            "openPrice": 100,
            "highPrice": 101,
            "lowPrice": 99,
            "closePrice": 100.5,
        },
    }
    parsed = parse_ws_message(json.dumps(message))
    assert parsed["kind"] == "error"
    assert "sem volume" in parsed["message"]

