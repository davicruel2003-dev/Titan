"""Testes de regressão para o horário nominal do fluxo experimental."""

from types import SimpleNamespace

from app.candles import Candle
from app.service import Hub


def _frames_5m(symbol: str, start: int) -> list[Candle]:
    return [
        Candle(
            symbol, "5m", start + index * 300_000,
            100.0, 101.0, 99.0, 100.5, 1.0,
            "LIVE_WS", start + (index + 1) * 300_000,
        )
        for index in range(30)
    ]


def test_touch_experimental_uses_nominal_m1_close_time():
    symbol = "BTCUSDT.OTC"
    start = 1_700_000_000_000
    start -= start % 300_000
    calls = {"settled": [], "opened": []}

    hub = object.__new__(Hub)
    hub.interval = "5m"
    hub.experimental = SimpleNamespace(
        settle_due_candle=lambda candle: calls["settled"].append(candle),
        try_open=lambda **kwargs: calls["opened"].append(kwargs),
    )
    hub._quality = lambda _symbol: (1.0, True)
    hub._frames = lambda _symbol, _interval: _frames_5m(symbol, start)
    hub.probability_panel = lambda _interval: {
        "rows": [{"symbol": symbol, "suggestion": "COMPRA", "horizon": 1}]
    }
    hub.store = SimpleNamespace(account=lambda: {"hypothetical_payout": 0.8})

    candle = Candle(
        symbol, "1m", start + 4 * 60_000,
        100.0, 101.0, 99.0, 100.5, 1.0,
        "LIVE_WS", start + 5 * 60_000 + 250,
    )

    # Executa o método real: antes da correção, isso lançava NameError.
    hub._touch_experimental(candle)

    assert calls["settled"] == [candle]
    assert len(calls["opened"]) == 1
    assert calls["opened"][0]["now_ms"] == start + 5 * 60_000
    assert calls["opened"][0]["now_ms"] != candle.received_at_ms


def test_touch_experimental_skips_non_boundary_m1_close():
    symbol = "BTCUSDT.OTC"
    start = 1_700_000_000_000
    start -= start % 300_000
    settled = []

    hub = object.__new__(Hub)
    hub.interval = "5m"
    hub.experimental = SimpleNamespace(
        settle_due_candle=lambda candle: settled.append(candle),
    )
    hub._quality = lambda _symbol: (_ for _ in ()).throw(
        AssertionError("não deve consultar qualidade fora do fechamento M5")
    )

    candle = Candle(
        symbol, "1m", start + 60_000,
        100.0, 101.0, 99.0, 100.5, 1.0,
        "LIVE_WS", start + 120_000,
    )

    hub._touch_experimental(candle)

    assert settled == [candle]
