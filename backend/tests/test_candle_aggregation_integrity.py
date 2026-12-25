"""Integridade de agregação: nunca combinar ativos numa mesma vela."""

from app.candles import Candle, aggregate


def _m1(symbol: str, minute: int, price: float) -> Candle:
    return Candle(
        symbol=symbol,
        interval="1m",
        open_time_ms=minute * 60_000,
        open=price,
        high=price + 1,
        low=price - 1,
        close=price + 0.5,
        volume=1.0,
        source="REST_HISTORICAL",
        received_at_ms=minute * 60_000 + 60_000,
        complete=True,
        integrity_ok=True,
    )


def test_contiguous_tail_revalidates_ohlcv_even_if_flags_are_true():
    from app.candles import has_contiguous_tail

    candles = [_m1("BTCUSDT.OTC", minute + 10, 100 + minute) for minute in range(3)]
    candles[1].high = 1.0
    candles[1].integrity_ok = True

    assert not has_contiguous_tail(candles, "1m", 3)


def test_contiguous_tail_rejects_candle_received_before_its_close():
    from app.candles import has_contiguous_tail

    candles = [_m1("BTCUSDT.OTC", minute + 20, 100 + minute) for minute in range(3)]
    candles[2].received_at_ms = candles[2].open_time_ms + 30_000
    candles[2].complete = True
    candles[2].integrity_ok = True

    assert not has_contiguous_tail(candles, "1m", 3)


def test_aggregate_rejects_bucket_mixing_different_symbols():
    candles = [_m1("BTCUSDT.OTC", minute, 100 + minute) for minute in range(5)]
    candles[2] = _m1("ETHUSDT.OTC", 2, 200)

    assert aggregate(candles, "5m") == []


def test_aggregate_keeps_a_complete_single_symbol_bucket():
    candles = [_m1("BTCUSDT.OTC", minute, 100 + minute) for minute in range(5)]

    result = aggregate(candles, "5m")

    assert len(result) == 1
    assert result[0].symbol == "BTCUSDT.OTC"
    assert result[0].open == 100
    assert result[0].close == 104.5
    assert result[0].volume == 5
    assert result[0].integrity_ok is True


def test_aggregate_revalidates_ohlcv_even_when_integrity_flag_is_true():
    candles = [_m1("BTCUSDT.OTC", minute, 100 + minute) for minute in range(5)]
    candles[2].high = 1.0
    candles[2].low = 99.0
    candles[2].integrity_ok = True

    assert aggregate(candles, "5m") == []


def test_aggregate_rejects_candle_claimed_complete_before_close_time():
    candles = [_m1("BTCUSDT.OTC", minute, 100 + minute) for minute in range(5)]
    candles[4].received_at_ms = candles[4].open_time_ms + 30_000
    candles[4].complete = True
    candles[4].integrity_ok = True

    assert aggregate(candles, "5m") == []


def test_aggregate_keeps_complete_buckets_separate_for_each_symbol():
    btc = [_m1("BTCUSDT.OTC", minute, 100 + minute) for minute in range(5)]
    eth = [_m1("ETHUSDT.OTC", minute, 200 + minute) for minute in range(5)]

    result = aggregate(btc + eth, "5m")

    assert {c.symbol for c in result} == {"BTCUSDT.OTC", "ETHUSDT.OTC"}
    assert len(result) == 2
    by_symbol = {c.symbol: c for c in result}
    assert by_symbol["BTCUSDT.OTC"].open == 100
    assert by_symbol["ETHUSDT.OTC"].open == 200


def test_aggregate_supports_every_protocol_timeframe_without_gaps():
    from app.protocol import INTERVAL_MS

    for target in ("5m", "15m", "30m", "1h"):
        minutes = INTERVAL_MS[target] // 60_000
        start = 60  # alinhado inclusive para o balde de 1h
        candles = [
            _m1("BTCUSDT.OTC", start + offset, 100 + offset)
            for offset in range(minutes)
        ]

        result = aggregate(candles, target)

        assert len(result) == 1, target
        assert result[0].interval == target
        assert result[0].open_time_ms == start * 60_000
        assert result[0].volume == float(minutes)


def test_aggregate_rejects_gaps_for_every_protocol_timeframe():
    from app.protocol import INTERVAL_MS

    for target in ("5m", "15m", "30m", "1h"):
        minutes = INTERVAL_MS[target] // 60_000
        start = 60
        candles = [
            _m1("BTCUSDT.OTC", start + offset, 100 + offset)
            for offset in range(minutes)
            if offset != minutes // 2
        ]

        assert aggregate(candles, target) == [], target


def test_aggregate_rejects_non_numeric_nan_and_infinite_prices():
    import math

    for field, invalid in (("open", "not-a-price"), ("close", math.nan), ("high", math.inf)):
        candles = [_m1("BTCUSDT.OTC", minute, 100 + minute) for minute in range(5)]
        setattr(candles[2], field, invalid)
        assert aggregate(candles, "5m") == [], field
