import numpy as np

from app.features import causal_matrix, vertical_labels


def test_causal_features_do_not_change_when_future_candles_change():
    rng = np.random.default_rng(2026)
    n = 240
    cut = 160
    times = 1_700_000_000_000 + np.arange(n, dtype=np.int64) * 60_000
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.002, n)))
    open_ = np.concatenate(([close[0]], close[:-1]))
    high = np.maximum(open_, close) * 1.001
    low = np.minimum(open_, close) * 0.999
    volume = rng.uniform(1.0, 10.0, n)

    baseline = causal_matrix(times, open_, high, low, close, volume)

    changed_open = open_.copy()
    changed_high = high.copy()
    changed_low = low.copy()
    changed_close = close.copy()
    changed_volume = volume.copy()
    changed_close[cut:] *= np.linspace(1.5, 3.0, n - cut)
    changed_open[cut:] *= np.linspace(1.4, 2.8, n - cut)
    changed_high[cut:] *= 3.5
    changed_low[cut:] *= 0.5
    changed_volume[cut:] *= 100.0

    changed = causal_matrix(
        times, changed_open, changed_high, changed_low, changed_close, changed_volume
    )

    assert np.allclose(
        baseline[:cut], changed[:cut], rtol=1e-12, atol=1e-12, equal_nan=True
    )



def test_vertical_labels_reject_non_finite_and_non_positive_prices():
    close = np.array([100.0, 101.0, np.nan, 103.0, 0.0, 105.0, np.inf, 107.0])
    labels = vertical_labels(close, horizon=1)

    assert labels[0] == 1.0
    assert np.isnan(labels[1])
    assert np.isnan(labels[2])
    assert np.isnan(labels[3])
    assert np.isnan(labels[4])
    assert np.isnan(labels[5])
    assert np.isnan(labels[6])
    assert np.isnan(labels[7])


def test_vertical_labels_fail_closed_on_invalid_horizons():
    close = np.array([100.0, 101.0, 102.0, 103.0])
    for horizon in (0, -1, 1.5, None, True):
        labels = vertical_labels(close, horizon=horizon)
        assert np.isnan(labels).all()


def test_vertical_labels_fail_closed_on_malformed_close_input():
    assert vertical_labels(np.array([[100.0, 101.0], [102.0, 103.0]]), 1).shape == (2,)
    assert np.isnan(vertical_labels(np.array([[100.0, 101.0], [102.0, 103.0]]), 1)).all()
    assert vertical_labels(np.array(["bad", "data"]), 1).size == 0


def test_causal_features_reset_rolling_windows_after_timestamp_gap():
    n = 180
    times = 1_700_000_000_000 + np.arange(n, dtype=np.int64) * 60_000
    times[90:] += 60_000
    close = 100.0 * np.exp(np.cumsum(np.full(n, 0.001)))
    open_ = np.concatenate(([close[0]], close[:-1]))
    high = np.maximum(open_, close) * 1.001
    low = np.minimum(open_, close) * 0.999
    volume = np.full(n, 5.0)

    matrix = causal_matrix(times, open_, high, low, close, volume)

    # The first bar after the gap has no valid cross-gap return or rolling history.
    assert np.isnan(matrix[90, 0])
    assert np.isnan(matrix[90, 5])
    assert np.isnan(matrix[90, 8])
    # Features become available again only after their own contiguous warm-up.
    assert np.isfinite(matrix[100, 5])
    assert np.isfinite(matrix[110, 8])


def test_causal_features_fail_closed_on_duplicate_or_unordered_timestamps():
    times = np.array([0, 60_000, 60_000, 180_000], dtype=np.int64)
    values = np.array([100.0, 101.0, 102.0, 103.0])
    matrix = causal_matrix(times, values, values, values, values, values)
    assert np.isnan(matrix).all()


def test_causal_features_reject_misaligned_ohlcv_arrays():
    times = np.array([0, 60_000, 120_000], dtype=np.int64)
    values = np.array([100.0, 101.0, 102.0])
    matrix = causal_matrix(times, values[:-1], values, values, values, values)
    assert matrix.shape == (3, len(__import__("app.features", fromlist=["NAMES"]).NAMES))
    assert np.isnan(matrix).all()



def test_causal_features_reset_after_invalid_ohlcv_bar():
    n = 80
    times = 1_700_000_000_000 + np.arange(n, dtype=np.int64) * 60_000
    close = 100.0 + np.arange(n, dtype=float) * 0.1
    open_ = close.copy()
    high = close + 0.2
    low = close - 0.2
    volume = np.full(n, 5.0)
    close[40] = np.nan

    matrix = causal_matrix(times, open_, high, low, close, volume)

    assert np.isnan(matrix[40]).all()
    # The candle after the invalid row starts a fresh feature segment.
    assert np.isnan(matrix[41, 0])
    assert np.isnan(matrix[41, 5])
    assert np.isnan(matrix[41, 8])
    assert np.isfinite(matrix[51, 5])


def test_causal_features_reject_impossible_ohlc_relationships():
    n = 30
    times = 1_700_000_000_000 + np.arange(n, dtype=np.int64) * 60_000
    close = np.full(n, 100.0)
    open_ = close.copy()
    high = close + 1.0
    low = close - 1.0
    volume = np.full(n, 5.0)
    high[12] = 99.0  # High below open/close.

    matrix = causal_matrix(times, open_, high, low, close, volume)

    assert np.isnan(matrix[12]).all()
    assert np.isnan(matrix[13, 0])
    assert np.isnan(matrix[13, 5])


def test_causal_features_reject_negative_volume_and_timestamp_overflow():
    n = 25
    times = 1_700_000_000_000 + np.arange(n, dtype=np.int64) * 60_000
    close = np.full(n, 100.0)
    open_ = close.copy()
    high = close + 1.0
    low = close - 1.0
    volume = np.full(n, 5.0)
    volume[10] = -1.0

    invalid_volume = causal_matrix(times, open_, high, low, close, volume)
    assert np.isnan(invalid_volume[10]).all()
    assert np.isnan(invalid_volume[11, 0])

    huge_times = times.astype(np.uint64)
    huge_times[0] = np.iinfo(np.uint64).max
    overflow = causal_matrix(huge_times, open_, high, low, close, volume * 0 + 5.0)
    assert np.isnan(overflow).all()



def test_causal_features_use_declared_timeframe_not_inferred_cadence():
    n = 35
    # Observações a cada 10 minutos, embora o timeframe esperado seja 5 minutos.
    times = 1_700_000_000_000 + np.arange(n, dtype=np.int64) * 600_000
    close = 100.0 + np.arange(n, dtype=float) * 0.1
    open_ = close.copy()
    high = close + 0.2
    low = close - 0.2
    volume = np.full(n, 5.0)

    matrix = causal_matrix(times, open_, high, low, close, volume, bar_ms=300_000)

    # Every interval is missing one 5-minute candle; no feature window may bridge it.
    assert np.isnan(matrix[:, 0]).all()
    assert np.isnan(matrix[:, 5]).all()


def test_causal_features_reject_invalid_declared_timeframe():
    times = np.array([0, 60_000, 120_000], dtype=np.int64)
    values = np.array([100.0, 101.0, 102.0])
    for bar_ms in (0, -1, 1.5, None, True):
        matrix = causal_matrix(times, values, values, values, values, values, bar_ms=bar_ms)
        assert np.isnan(matrix).all()
