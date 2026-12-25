"""Features causais. Cada linha t usa apenas dados até t."""

from __future__ import annotations

import numpy as np

NAMES = (
    "ret_1", "ret_3", "ret_5", "ret_10", "ret_20",
    "vol_10", "vol_20", "vol_ratio",
    "rsi_14",
    "ema_dist_8", "ema_dist_21",
    "slope_10",
    "range_pct", "body_pct", "upper_wick", "lower_wick",
    "dist_high_20", "dist_low_20",
    "vol_z_20",
    "hour_sin", "hour_cos", "dow_sin", "dow_cos",
)
CHART_CHANNELS = ("log_return", "range_pct", "body_pct", "upper_wick", "lower_wick", "vol_z_20")


def _rolling_mean(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if n <= 0 or len(x) < n:
        return out
    c = np.cumsum(np.insert(x, 0, 0.0))
    out[n - 1 :] = (c[n:] - c[:-n]) / n
    return out


def _rolling_std(x: np.ndarray, n: int) -> np.ndarray:
    mean = _rolling_mean(x, n)
    mean_sq = _rolling_mean(x * x, n)
    var = np.maximum(mean_sq - mean * mean, 0.0)
    out = np.sqrt(var)
    out[: n - 1] = np.nan
    return out


def _ema(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) == 0:
        return out
    alpha = 2.0 / (n + 1.0)
    acc = x[0]
    out[0] = acc
    for i in range(1, len(x)):
        acc = alpha * x[i] + (1.0 - alpha) * acc
        out[i] = acc
    return out


def _rolling_slope(y: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(y), np.nan)
    if len(y) < n:
        return out
    x = np.arange(n, dtype=float)
    x = x - x.mean()
    var_x = float(np.dot(x, x))
    dots = np.convolve(y, x[::-1], mode="valid")
    out[n - 1 :] = dots / var_x
    return out


def _rolling_max(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    from numpy.lib.stride_tricks import sliding_window_view

    out[n - 1 :] = sliding_window_view(x, n).max(axis=1)
    return out


def _rolling_min(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    from numpy.lib.stride_tricks import sliding_window_view

    out[n - 1 :] = sliding_window_view(x, n).min(axis=1)
    return out


def causal_matrix(open_time_ms: np.ndarray, open_: np.ndarray, high: np.ndarray, low: np.ndarray, close: np.ndarray, volume: np.ndarray, bar_ms: int = 60_000) -> np.ndarray:
    """Calcula features sem permitir que janelas atravessem lacunas de candles."""
    arrays = []
    try:
        times = np.asarray(open_time_ms)
        if times.ndim != 1 or times.dtype.kind not in "iu" or times.dtype.kind == "b":
            raise ValueError("timestamps devem ser inteiros unidimensionais")
        for values in (open_, high, low, close, volume):
            arr = np.asarray(values, dtype=float)
            if arr.ndim != 1 or len(arr) != len(times):
                raise ValueError("OHLCV deve ser unidimensional e alinhado aos timestamps")
            arrays.append(arr)
        if isinstance(bar_ms, (bool, np.bool_)) or not isinstance(bar_ms, (int, np.integer)) or bar_ms <= 0:
            return np.full((len(times), len(NAMES)), np.nan)
        if len(times) and (np.any(times < 0) or np.any(times > np.iinfo(np.int64).max)):
            return np.full((len(times), len(NAMES)), np.nan)
        prices_open, prices_high, prices_low, prices_close, volumes = arrays
        valid = (
            np.isfinite(prices_open) & np.isfinite(prices_high)
            & np.isfinite(prices_low) & np.isfinite(prices_close)
            & np.isfinite(volumes)
            & (prices_open > 0.0) & (prices_high > 0.0)
            & (prices_low > 0.0) & (prices_close > 0.0)
            & (volumes >= 0.0)
            & (prices_low <= prices_high)
            & (prices_low <= prices_open) & (prices_open <= prices_high)
            & (prices_low <= prices_close) & (prices_close <= prices_high)
        )
        result = np.full((len(times), len(NAMES)), np.nan)
        if len(times) < 2:
            if len(times) == 1 and valid[0]:
                result[:] = _causal_matrix_contiguous(times, *arrays)
            return result
        delta = np.diff(times.astype(np.int64))
        if np.any(delta <= 0):
            return result
        # A cadência vem do timeframe do chamador; não inferir pelo padrão observado,
        # pois uma série com muitos candles ausentes poderia parecer regular.
        expected = int(bar_ms)
        # Cada candle inválido ou intervalo diferente do timeframe também é uma quebra.
        boundaries = {0, len(times)}
        boundaries.update((np.flatnonzero(delta != expected) + 1).tolist())
        boundaries.update((np.flatnonzero(~valid)).tolist())
        boundaries.update((np.flatnonzero(~valid) + 1).tolist())
        ordered = sorted(boundaries)
        for start, end in zip(ordered[:-1], ordered[1:]):
            if end > start and np.all(valid[start:end]):
                result[start:end] = _causal_matrix_contiguous(
                    times[start:end], *(arr[start:end] for arr in arrays)
                )
        return result
    except (TypeError, ValueError, OverflowError):
        try:
            size = len(open_time_ms)
        except TypeError:
            size = 0
        return np.full((size, len(NAMES)), np.nan)


def _causal_matrix_contiguous(open_time_ms: np.ndarray, open_: np.ndarray, high: np.ndarray, low: np.ndarray, close: np.ndarray, volume: np.ndarray) -> np.ndarray:
    close = np.asarray(close, dtype=float)
    high = np.asarray(high, dtype=float)
    low = np.asarray(low, dtype=float)
    open_ = np.asarray(open_, dtype=float)
    volume = np.asarray(volume, dtype=float)
    n = len(close)
    log_c = np.log(np.maximum(close, 1e-12))
    ret = np.full(n, np.nan)
    ret[1:] = close[1:] / close[:-1] - 1.0
    log_ret = np.full(n, np.nan)
    log_ret[1:] = log_c[1:] - log_c[:-1]
    vol10 = _rolling_std(np.nan_to_num(ret, nan=0.0), 10)
    vol20 = _rolling_std(np.nan_to_num(ret, nan=0.0), 20)
    vol10[:10] = np.nan
    vol20[:20] = np.nan
    gain = np.maximum(ret, 0.0)
    loss = np.maximum(-ret, 0.0)
    avg_gain = _rolling_mean(np.nan_to_num(gain, nan=0.0), 14)
    avg_loss = _rolling_mean(np.nan_to_num(loss, nan=0.0), 14)
    rs = avg_gain / np.maximum(avg_loss, 1e-12)
    rsi = 100.0 - 100.0 / (1.0 + rs)
    rsi[:14] = np.nan
    ema8 = _ema(close, 8)
    ema21 = _ema(close, 21)
    slope = _rolling_slope(log_c, 10)
    span = np.maximum(high - low, 1e-12)
    body = (close - open_) / close
    range_pct = span / close
    upper = (high - np.maximum(open_, close)) / span
    lower = (np.minimum(open_, close) - low) / span
    prior_high = _rolling_max(high, 20)
    prior_low = _rolling_min(low, 20)
    dist_high = np.full(n, np.nan)
    dist_low = np.full(n, np.nan)
    dist_high[20:] = (prior_high[19:-1] - close[20:]) / close[20:]
    dist_low[20:] = (close[20:] - prior_low[19:-1]) / close[20:]
    vol_mean = _rolling_mean(volume, 20)
    vol_std = _rolling_std(volume, 20)
    vol_z = (volume - vol_mean) / np.maximum(vol_std, 1e-12)
    vol_z[:20] = np.nan
    # Hora e dia em America/Sao_Paulo, conhecidos no fechamento da barra.
    from datetime import datetime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("America/Sao_Paulo")
    hours = np.array([datetime.fromtimestamp(int(t) / 1000, tz).hour for t in open_time_ms], dtype=float)
    dows = np.array([datetime.fromtimestamp(int(t) / 1000, tz).weekday() for t in open_time_ms], dtype=float)
    cols = [
        ret,
        np.concatenate([[np.nan] * 3, close[3:] / close[:-3] - 1.0]) if n > 3 else np.full(n, np.nan),
        np.concatenate([[np.nan] * 5, close[5:] / close[:-5] - 1.0]) if n > 5 else np.full(n, np.nan),
        np.concatenate([[np.nan] * 10, close[10:] / close[:-10] - 1.0]) if n > 10 else np.full(n, np.nan),
        np.concatenate([[np.nan] * 20, close[20:] / close[:-20] - 1.0]) if n > 20 else np.full(n, np.nan),
        vol10,
        vol20,
        vol10 / np.maximum(vol20, 1e-12),
        rsi,
        (close - ema8) / close,
        (close - ema21) / close,
        slope,
        range_pct,
        body,
        upper,
        lower,
        dist_high,
        dist_low,
        vol_z,
        np.sin(2 * np.pi * hours / 24.0),
        np.cos(2 * np.pi * hours / 24.0),
        np.sin(2 * np.pi * dows / 7.0),
        np.cos(2 * np.pi * dows / 7.0),
    ]
    matrix = np.column_stack(cols)
    matrix[~np.isfinite(matrix)] = np.nan
    return matrix


def chart_channels(matrix: np.ndarray) -> np.ndarray:
    index = {name: i for i, name in enumerate(NAMES)}
    # log return aproximado por ret_1; os demais canais já estão na matriz.
    cols = [index[name] if name != "log_return" else index["ret_1"] for name in CHART_CHANNELS]
    return matrix[:, cols]


def vertical_labels(close: np.ndarray, horizon: int) -> np.ndarray:
    """Barreira vertical: sinal do retorno até t+h. Empate = nan. Sem olhar além do rótulo."""
    try:
        close = np.asarray(close, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return np.array([], dtype=float)
    if close.ndim != 1:
        return np.full(close.shape[0] if close.ndim else 0, np.nan, dtype=float)
    y = np.full(len(close), np.nan)
    if isinstance(horizon, (bool, np.bool_)) or not isinstance(horizon, (int, np.integer)):
        return y
    if horizon <= 0 or len(close) <= horizon:
        return y
    future = close[horizon:]
    base = close[:-horizon]
    valid = np.isfinite(base) & np.isfinite(future) & (base > 0.0) & (future > 0.0)
    diff = future - base
    labels = np.where(diff > 0, 1.0, np.where(diff < 0, 0.0, np.nan))
    y[:-horizon] = np.where(valid, labels, np.nan)
    return y


def winsorize_fit(x: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    cols = x.shape[1]
    lo = np.zeros(cols)
    hi = np.ones(cols)
    for j in range(cols):
        col = x[mask, j]
        col = col[np.isfinite(col)]
        if len(col) < 20:
            lo[j], hi[j] = -np.inf, np.inf
        else:
            lo[j], hi[j] = np.quantile(col, [0.01, 0.99])
    return lo, hi


def winsorize_apply(x: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    return np.clip(x, lo, hi)
