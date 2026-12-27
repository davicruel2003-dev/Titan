"""Motor causal de padrões de mercado — Ciclo 64 (TITAN VISION AI).

Constrói 9 features matemáticas estritamente causais a partir de candles OHLC
fechados, sem padrões visuais subjetivos e sem lookahead:
1. pat_trend_continuation — alinhamento de inclinação/EMA + retomada pós-pullback
2. pat_reversal           — sequência estendida + barra de reversão com fechamento oposto
3. pat_true_breakout      — fechamento além do canal Donchian prévio com expansão de range/corpo
4. pat_false_breakout     — violação intrabar do canal prévio com fechamento de volta ao interior
5. pat_compression        — razão de compressão de range/ATR curto vs longo
6. pat_expansion          — z-score causal de expansão de True Range / ATR
7. pat_retest             — proximidade/toque causal de nível rompido recentemente
8. pat_exhaustion         — sequência direcional + retorno esticado + pavio climáxico
9. pat_regime_change      — deslocamento causal entre eficiência/volatilidade curta e longa
"""

from __future__ import annotations

import numpy as np

MARKET_PATTERN_NAMES: tuple[str, ...] = (
    "pat_trend_continuation",
    "pat_reversal",
    "pat_true_breakout",
    "pat_false_breakout",
    "pat_compression",
    "pat_expansion",
    "pat_retest",
    "pat_exhaustion",
    "pat_regime_change",
)


def _ema_causal(x: np.ndarray, span: int) -> np.ndarray:
    n = len(x)
    out = np.full(n, np.nan, dtype=float)
    if n == 0:
        return out
    alpha = 2.0 / (float(span) + 1.0)
    acc = float(x[0])
    out[0] = acc
    for i in range(1, n):
        xi = float(x[i])
        if np.isfinite(xi):
            acc = alpha * xi + (1.0 - alpha) * acc if np.isfinite(acc) else xi
        out[i] = acc
    return out


def _rolling_mean(x: np.ndarray, w: int) -> np.ndarray:
    n = len(x)
    out = np.full(n, np.nan, dtype=float)
    if n < w or w <= 0:
        return out
    cs = np.cumsum(np.insert(x, 0, 0.0))
    out[w - 1 :] = (cs[w:] - cs[:-w]) / float(w)
    return out


def _rolling_std(x: np.ndarray, w: int) -> np.ndarray:
    n = len(x)
    out = np.full(n, np.nan, dtype=float)
    if n < w or w <= 1:
        return out
    c1 = np.cumsum(np.insert(x, 0, 0.0))
    c2 = np.cumsum(np.insert(x * x, 0, 0.0))
    m = (c1[w:] - c1[:-w]) / float(w)
    v = np.maximum((c2[w:] - c2[:-w]) / float(w) - m * m, 0.0)
    out[w - 1 :] = np.sqrt(v)
    return out


def _rolling_prior_max(x: np.ndarray, w: int) -> np.ndarray:
    """Máximo estritamente anterior [t-w, t-1] (exclui t para evitar auto-contaminação)."""
    n = len(x)
    out = np.full(n, np.nan, dtype=float)
    if n <= w or w <= 0:
        return out
    from numpy.lib.stride_tricks import sliding_window_view

    win = sliding_window_view(x[:-1], window_shape=w)
    out[w:] = np.max(win, axis=1)
    return out


def _rolling_prior_min(x: np.ndarray, w: int) -> np.ndarray:
    """Mínimo estritamente anterior [t-w, t-1]."""
    n = len(x)
    out = np.full(n, np.nan, dtype=float)
    if n <= w or w <= 0:
        return out
    from numpy.lib.stride_tricks import sliding_window_view

    win = sliding_window_view(x[:-1], window_shape=w)
    out[w:] = np.min(win, axis=1)
    return out


def market_pattern_matrix(
    open_time_ms: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    *,
    bar_ms: int = 60_000,
) -> np.ndarray:
    """Calcula matriz (N, 9) causal de padrões matemáticos de mercado.

    Invariante anti-leakage: perturbar quaisquer barras futuras k > t altera em 0.0
    todas as linhas <= t.
    """
    _ = np.asarray(open_time_ms, dtype=np.int64)
    _ = int(bar_ms)
    o = np.asarray(open_, dtype=float)
    h = np.asarray(high, dtype=float)
    l = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    n = len(c)
    out = np.full((n, len(MARKET_PATTERN_NAMES)), np.nan, dtype=float)
    if n < 30:
        return out

    eps = 1e-12
    prev_c = np.empty(n, dtype=float)
    prev_c[0] = c[0]
    prev_c[1:] = c[:-1]

    ret = c / np.maximum(prev_c, eps) - 1.0
    ret[0] = 0.0

    tr = np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
    bar_range = np.maximum(h - l, eps)
    body = c - o
    body_ratio = np.clip(body / bar_range, -1.0, 1.0)
    clv = np.clip(((c - l) - (h - c)) / bar_range, -1.0, 1.0)  # close location value in [-1, 1]
    upper_wick = np.maximum(h - np.maximum(o, c), 0.0) / bar_range
    lower_wick = np.maximum(np.minimum(o, c) - l, 0.0) / bar_range

    atr_5 = _rolling_mean(tr, 5)
    atr_14 = _rolling_mean(tr, 14)
    atr_30 = _rolling_mean(tr, 30)
    tr_std_20 = _rolling_std(tr, 20)

    ema_8 = _ema_causal(c, 8)
    ema_21 = _ema_causal(c, 21)
    trend_diff = (ema_8 - ema_21) / np.maximum(atr_14, eps)

    # 1. Continuação de tendência: tendência estabelecida + barra retoma na direção após leve recuo
    prev_ret = np.zeros(n, dtype=float)
    prev_ret[1:] = ret[:-1]
    pullback_recover = np.where(
        (trend_diff > 0.25) & (prev_ret < 0.0) & (body > 0.0),
        1.0,
        np.where((trend_diff < -0.25) & (prev_ret > 0.0) & (body < 0.0), -1.0, 0.0),
    )
    pat_trend_cont = np.tanh(0.5 * trend_diff) * (0.5 + 0.5 * np.abs(pullback_recover)) + 0.35 * pullback_recover
    pat_trend_cont = np.clip(pat_trend_cont, -1.0, 1.0)

    # 2. Reversão: soma de 4 retornos anteriores esticada + fechamento atual forte na direção oposta
    ret_sum4_prev = np.full(n, np.nan, dtype=float)
    cs_ret = np.cumsum(np.insert(ret, 0, 0.0))
    ret_sum4_prev[4:] = cs_ret[4:n] - cs_ret[0 : n - 4]  # estritamente [t-4, t-1]
    ret_vol20 = _rolling_std(ret, 20)
    z_run = ret_sum4_prev / np.maximum(2.0 * ret_vol20, 1e-6)
    pat_reversal = np.clip(-np.tanh(z_run) * np.where(z_run * clv < 0.0, np.abs(clv), 0.0), -1.0, 1.0)

    # 3 & 4. Rompimento verdadeiro vs falso rompimento (Donchian 15 barras anteriores)
    prior_hi = _rolling_prior_max(h, 15)
    prior_lo = _rolling_prior_min(l, 15)
    break_up_close = (c > prior_hi) & (tr > np.maximum(atr_14, eps))
    break_dn_close = (c < prior_lo) & (tr > np.maximum(atr_14, eps))
    pat_true_breakout = np.where(
        break_up_close,
        np.clip((c - prior_hi) / np.maximum(atr_14, eps) + 0.3 * np.maximum(body_ratio, 0.0), 0.0, 2.0) / 2.0,
        np.where(
            break_dn_close,
            -np.clip((prior_lo - c) / np.maximum(atr_14, eps) + 0.3 * np.maximum(-body_ratio, 0.0), 0.0, 2.0) / 2.0,
            0.0,
        ),
    )

    false_up = (h > prior_hi) & (c <= prior_hi)
    false_dn = (l < prior_lo) & (c >= prior_lo)
    pat_false_breakout = np.where(
        false_up,
        -np.clip(upper_wick + np.maximum((prior_hi - c) / np.maximum(atr_14, eps), 0.0), 0.0, 1.0),
        np.where(
            false_dn,
            np.clip(lower_wick + np.maximum((c - prior_lo) / np.maximum(atr_14, eps), 0.0), 0.0, 1.0),
            0.0,
        ),
    )

    # 5. Compressão: quanto menor ATR_5 / ATR_30, maior compressão (normalizado em [0, 1])
    vol_ratio = atr_5 / np.maximum(atr_30, eps)
    pat_compression = np.clip(1.0 - vol_ratio, -1.0, 1.0)

    # 6. Expansão: z-score causal de TR atual vs média 14 e desvio 20
    pat_expansion = np.tanh((tr - atr_14) / np.maximum(tr_std_20, eps))

    # 7. Reteste: distância normalizada após rompimento recente (nos últimos 5 candles)
    broke_hi_recent = np.zeros(n, dtype=float)
    broke_lo_recent = np.zeros(n, dtype=float)
    last_hi_level = np.nan
    last_lo_level = np.nan
    age_hi = 999
    age_lo = 999
    pat_retest = np.zeros(n, dtype=float)
    for i in range(16, n):
        if np.isfinite(prior_hi[i]) and c[i] > prior_hi[i]:
            last_hi_level = prior_hi[i]
            age_hi = 0
        else:
            age_hi += 1
        if np.isfinite(prior_lo[i]) and c[i] < prior_lo[i]:
            last_lo_level = prior_lo[i]
            age_lo = 0
        else:
            age_lo += 1
        a14 = atr_14[i] if np.isfinite(atr_14[i]) and atr_14[i] > eps else eps
        val = 0.0
        if 1 <= age_hi <= 6 and np.isfinite(last_hi_level):
            dist_hi = abs(l[i] - last_hi_level) / a14
            if dist_hi <= 0.35 and c[i] >= last_hi_level:
                val += float(max(0.0, 1.0 - dist_hi / 0.35))
        if 1 <= age_lo <= 6 and np.isfinite(last_lo_level):
            dist_lo = abs(h[i] - last_lo_level) / a14
            if dist_lo <= 0.35 and c[i] <= last_lo_level:
                val -= float(max(0.0, 1.0 - dist_lo / 0.35))
        pat_retest[i] = float(np.clip(val, -1.0, 1.0))

    # 8. Exaustão: contagem de barras consecutivas na mesma direção + esticamento + pavio adverso
    consec = np.zeros(n, dtype=float)
    for i in range(1, n):
        if ret[i] > 0.0:
            consec[i] = consec[i - 1] + 1.0 if consec[i - 1] > 0.0 else 1.0
        elif ret[i] < 0.0:
            consec[i] = consec[i - 1] - 1.0 if consec[i - 1] < 0.0 else -1.0
        else:
            consec[i] = 0.0
    z_ret = ret / np.maximum(ret_vol20, 1e-6)
    exh_up = np.where(consec >= 3.0, np.tanh(0.35 * (consec - 2.0) + 0.3 * np.maximum(z_ret, 0.0) + upper_wick), 0.0)
    exh_dn = np.where(consec <= -3.0, -np.tanh(0.35 * (-consec - 2.0) + 0.3 * np.maximum(-z_ret, 0.0) + lower_wick), 0.0)
    pat_exhaustion = np.clip(exh_up + exh_dn, -1.0, 1.0)

    # 9. Mudança de regime: variação causal entre eficiência direcional curta (8) e longa (24) + shift de volatilidade
    abs_dc = np.abs(c - prev_c)
    cs_abs = np.cumsum(np.insert(abs_dc, 0, 0.0))
    eff_8 = np.full(n, np.nan, dtype=float)
    eff_24 = np.full(n, np.nan, dtype=float)
    eff_8[8:] = np.abs(c[8:] - c[:-8]) / np.maximum(cs_abs[9:] - cs_abs[1 : n - 7], eps)
    eff_24[24:] = np.abs(c[24:] - c[:-24]) / np.maximum(cs_abs[25:] - cs_abs[1 : n - 23], eps)
    pat_regime_change = np.clip((eff_8 - eff_24) + 0.35 * np.tanh(vol_ratio - 1.0), -1.0, 1.0)

    out[:, 0] = pat_trend_cont
    out[:, 1] = pat_reversal
    out[:, 2] = pat_true_breakout
    out[:, 3] = pat_false_breakout
    out[:, 4] = pat_compression
    out[:, 5] = pat_expansion
    out[:, 6] = pat_retest
    out[:, 7] = pat_exhaustion
    out[:, 8] = pat_regime_change
    # Warm-up consistente de 30 barras
    out[:29, :] = np.nan
    return out
