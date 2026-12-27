"""Features causais de microestrutura de candles (Ciclo 2 — TITAN VISION AI).

Cada linha t utiliza estritamente dados disponíveis até o fechamento do candle t.
Janelas nunca atravessam lacunas temporais nem candles inválidos.
"""

from __future__ import annotations

import numpy as np

MICROSTRUCTURE_NAMES = (
    "upper_rejection",
    "lower_rejection",
    "rejection_imbalance",
    "body_to_range",
    "wick_to_body",
    "close_pos_in_range",
    "false_breakout_up",
    "false_breakout_down",
    "impulse_decay",
    "candle_streak",
    "range_expansion",
)


def _rolling_mean_causal(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan, dtype=float)
    if n <= 0 or len(x) < n:
        return out
    c = np.cumsum(np.insert(x, 0, 0.0))
    out[n - 1 :] = (c[n:] - c[:-n]) / float(n)
    return out


def _rolling_median_causal(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan, dtype=float)
    if n <= 0 or len(x) < n:
        return out
    from numpy.lib.stride_tricks import sliding_window_view

    out[n - 1 :] = np.median(sliding_window_view(x, n), axis=1)
    return out


def _rolling_max_prior(x: np.ndarray, n: int) -> np.ndarray:
    """Máximo estritamente anterior [t-n, t-1] para barra t."""
    out = np.full(len(x), np.nan, dtype=float)
    if n <= 0 or len(x) <= n:
        return out
    from numpy.lib.stride_tricks import sliding_window_view

    out[n:] = sliding_window_view(x[:-1], n).max(axis=1)
    return out


def _rolling_min_prior(x: np.ndarray, n: int) -> np.ndarray:
    """Mínimo estritamente anterior [t-n, t-1] para barra t."""
    out = np.full(len(x), np.nan, dtype=float)
    if n <= 0 or len(x) <= n:
        return out
    from numpy.lib.stride_tricks import sliding_window_view

    out[n:] = sliding_window_view(x[:-1], n).min(axis=1)
    return out


def _microstructure_contiguous(
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
) -> np.ndarray:
    n = len(close)
    eps = 1e-12
    span = np.maximum(high - low, eps)
    body_signed = close - open_
    body_abs = np.abs(body_signed)
    upper_wick = np.maximum(high - np.maximum(open_, close), 0.0)
    lower_wick = np.maximum(np.minimum(open_, close) - low, 0.0)

    # Fechamento relativo à amplitude: [0, 1] (0.5 quando doji perfeito sem amplitude)
    close_pos = np.where((high - low) > eps, (close - low) / span, 0.5)
    close_pos = np.clip(close_pos, 0.0, 1.0)

    # Rejeição de preço: pavio ponderado pela posição de fechamento oposta
    upper_rej = (upper_wick / span) * (1.0 - close_pos)
    lower_rej = (lower_wick / span) * close_pos
    rej_imbalance = lower_rej - upper_rej

    # Relação corpo/amplitude e pavios/corpo
    body_to_range = np.clip(body_abs / span, 0.0, 1.0)
    wick_to_body = np.clip((upper_wick + lower_wick) / np.maximum(body_abs, 0.05 * span), 0.0, 20.0)

    # Rompimentos falsos (estritamente causais: compara candle t contra janela [t-10, t-1])
    prior_hi = _rolling_max_prior(high, 10)
    prior_lo = _rolling_min_prior(low, 10)
    false_bo_up = np.full(n, np.nan, dtype=float)
    false_bo_dn = np.full(n, np.nan, dtype=float)
    if n > 10:
        valid_bo = np.isfinite(prior_hi) & np.isfinite(prior_lo)
        false_bo_up[valid_bo] = ((high[valid_bo] > prior_hi[valid_bo]) & (close[valid_bo] < prior_hi[valid_bo])).astype(float)
        false_bo_dn[valid_bo] = ((low[valid_bo] < prior_lo[valid_bo]) & (close[valid_bo] > prior_lo[valid_bo])).astype(float)

    # Continuidade vs perda de força (impulse_decay: corpo assinado / média dos últimos 5 corpos absolutos)
    mean_body_5 = _rolling_mean_causal(body_abs, 5)
    impulse_decay = np.full(n, np.nan, dtype=float)
    valid_imp = np.isfinite(mean_body_5)
    impulse_decay[valid_imp] = np.clip(
        body_signed[valid_imp] / np.maximum(mean_body_5[valid_imp], eps),
        -5.0,
        5.0,
    )

    # Sequência assinada de candles (alta consecutiva > 0, baixa consecutiva < 0), limitada em [-10, 10]
    streak = np.zeros(n, dtype=float)
    cur = 0
    for i in range(n):
        if body_signed[i] > eps:
            cur = cur + 1 if cur > 0 else 1
        elif body_signed[i] < -eps:
            cur = cur - 1 if cur < 0 else -1
        else:
            cur = 0
        streak[i] = float(max(-10, min(10, cur)))

    # Expansão / compressão de amplitude (amplitude atual / mediana móvel de 20 candles)
    med_span_20 = _rolling_median_causal(span, 20)
    range_expansion = np.full(n, np.nan, dtype=float)
    valid_exp = np.isfinite(med_span_20)
    range_expansion[valid_exp] = np.clip(
        span[valid_exp] / np.maximum(med_span_20[valid_exp], eps),
        0.0,
        10.0,
    )

    return np.column_stack([
        upper_rej,
        lower_rej,
        rej_imbalance,
        body_to_range,
        wick_to_body,
        close_pos,
        false_bo_up,
        false_bo_dn,
        impulse_decay,
        streak,
        range_expansion,
    ])


def microstructure_matrix(
    open_time_ms: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    bar_ms: int = 60_000,
) -> np.ndarray:
    """Calcula features de microestrutura sem cruzar lacunas ou candles inválidos."""
    try:
        times = np.asarray(open_time_ms)
        if times.ndim != 1 or times.dtype.kind not in "iu" or times.dtype.kind == "b":
            raise ValueError("timestamps devem ser inteiros unidimensionais")
        o = np.asarray(open_, dtype=float)
        h = np.asarray(high, dtype=float)
        l = np.asarray(low, dtype=float)
        c = np.asarray(close, dtype=float)
        if any(arr.ndim != 1 or len(arr) != len(times) for arr in (o, h, l, c)):
            raise ValueError("OHLC deve ser alinhado aos timestamps")
        if isinstance(bar_ms, (bool, np.bool_)) or not isinstance(bar_ms, (int, np.integer)) or bar_ms <= 0:
            return np.full((len(times), len(MICROSTRUCTURE_NAMES)), np.nan, dtype=float)
        result = np.full((len(times), len(MICROSTRUCTURE_NAMES)), np.nan, dtype=float)
        if len(times) == 0:
            return result
        valid = (
            np.isfinite(o) & np.isfinite(h) & np.isfinite(l) & np.isfinite(c)
            & (o > 0.0) & (h > 0.0) & (l > 0.0) & (c > 0.0)
            & (l <= h) & (l <= o) & (o <= h) & (l <= c) & (c <= h)
        )
        if len(times) == 1:
            if valid[0]:
                result[:] = _microstructure_contiguous(o, h, l, c)
            return result
        delta = np.diff(times.astype(np.int64))
        if np.any(delta <= 0):
            return result
        expected = int(bar_ms)
        boundaries = {0, len(times)}
        boundaries.update((np.flatnonzero(delta != expected) + 1).tolist())
        boundaries.update((np.flatnonzero(~valid)).tolist())
        boundaries.update((np.flatnonzero(~valid) + 1).tolist())
        ordered = sorted(boundaries)
        for start, end in zip(ordered[:-1], ordered[1:]):
            if end > start and np.all(valid[start:end]):
                result[start:end] = _microstructure_contiguous(
                    o[start:end], h[start:end], l[start:end], c[start:end]
                )
        return result
    except (TypeError, ValueError, OverflowError):
        try:
            size = len(open_time_ms)
        except TypeError:
            size = 0
        return np.full((size, len(MICROSTRUCTURE_NAMES)), np.nan, dtype=float)
