from app.meta_labeling import evaluate_certification_lock


def _rising_bars(count: int, start_at_ms: int, price_start: float = 100.0):
    rows = []
    price = price_start
    for index in range(count):
        open_price = price
        close_price = price + 0.1
        rows.append({
            "open_time_ms": start_at_ms + index * 300_000,
            "open": open_price,
            "high": close_price + 0.02,
            "low": open_price - 0.02,
            "close": close_price,
        })
        price = close_price
    return rows


def test_certification_does_not_join_samples_across_missing_candle_gap():
    start = 1_800_000_000_000
    first_segment = _rising_bars(20, start)
    # Lacuna deliberada de uma hora entre dois trechos individualmente curtos.
    second_segment = _rising_bars(20, start + 20 * 300_000 + 3_600_000, 102.0)
    disconnected = first_segment + second_segment

    result = evaluate_certification_lock(
        symbol="BTCUSDT.OTC",
        timeframe="5m",
        frames=disconnected,
    )

    assert result["certified_positive"] is False
    assert result["backtest_samples"] < result["min_samples"]
    assert "amostra" in result["veto_reason"]


def test_certification_still_works_with_sufficient_contiguous_history():
    start = 1_800_000_000_000
    contiguous = _rising_bars(40, start)

    result = evaluate_certification_lock(
        symbol="BTCUSDT.OTC",
        timeframe="5m",
        frames=contiguous,
    )

    assert result["certified_positive"] is True
    assert result["backtest_samples"] >= result["min_samples"]


def test_certification_does_not_join_samples_across_duplicate_timestamp():
    start = 1_800_000_000_000
    first_segment = _rising_bars(40, start)
    # O primeiro candle do trecho novo duplica o timestamp do candle anterior.
    second_segment = _rising_bars(20, start + 39 * 300_000, 104.0)

    result = evaluate_certification_lock(
        symbol="BTCUSDT.OTC",
        timeframe="5m",
        frames=first_segment + second_segment,
    )

    assert result["certified_positive"] is False
    assert result["backtest_samples"] < result["min_samples"]


def test_certification_does_not_join_samples_after_out_of_order_timestamp():
    start = 1_800_000_000_000
    first_segment = _rising_bars(40, start)
    # O trecho posterior começa deliberadamente antes do último timestamp anterior.
    second_segment = _rising_bars(20, start + 10 * 300_000, 104.0)

    result = evaluate_certification_lock(
        symbol="BTCUSDT.OTC",
        timeframe="5m",
        frames=first_segment + second_segment,
    )

    assert result["certified_positive"] is False
    assert result["backtest_samples"] < result["min_samples"]


def test_unsupported_timeframe_fails_closed_without_certification():
    result = evaluate_certification_lock(
        symbol="BTCUSDT.OTC",
        timeframe="2m",
        frames=_rising_bars(80, 1_800_000_000_000),
    )

    assert result["certified_positive"] is False
    assert result["backtest_samples"] == 0
    assert "não suportado" in result["veto_reason"]
