"""Confluência causal entre timeframes M1, M5 e M15 (Ciclo 2 — TITAN VISION AI).

Regra absoluta anti-lookahead:
Para qualquer barra alvo cujo fechamento ocorre em `target_close_ms = open_time_ms + bar_ms`,
apenas candles de timeframes superiores com `htf_close_ms <= target_close_ms`
(efetivamente fechados e completos) podem ser utilizados.
"""

from __future__ import annotations

import numpy as np

MTF_CONFLUENCE_NAMES = (
    "htf_m5_trend_dir",
    "htf_m5_trend_strength",
    "htf_m15_trend_dir",
    "htf_m15_trend_strength",
    "mtf_m1_m5_align",
    "mtf_m1_m15_align",
    "mtf_m5_m15_align",
    "mtf_divergence_score",
    "mtf_confluence_score",
)


def _ema_causal(x: np.ndarray, span: int) -> np.ndarray:
    out = np.full(len(x), np.nan, dtype=float)
    if len(x) == 0:
        return out
    alpha = 2.0 / (float(span) + 1.0)
    acc = float(x[0])
    out[0] = acc
    for i in range(1, len(x)):
        acc = alpha * float(x[i]) + (1.0 - alpha) * acc
        out[i] = acc
    return out


def _trend_dir_and_strength(close: np.ndarray, fast: int = 8, slow: int = 21) -> tuple[np.ndarray, np.ndarray]:
    """Calcula direção (-1, 0, +1) e força normalizada da tendência de forma causal."""
    n = len(close)
    direction = np.full(n, np.nan, dtype=float)
    strength = np.full(n, np.nan, dtype=float)
    if n < slow:
        return direction, strength
    ema_f = _ema_causal(close, fast)
    ema_s = _ema_causal(close, slow)
    ret = np.zeros(n, dtype=float)
    ret[1:] = close[1:] / np.maximum(close[:-1], 1e-12) - 1.0
    # Volatilidade móvel causal de 20 barras
    c1 = np.cumsum(np.insert(ret, 0, 0.0))
    c2 = np.cumsum(np.insert(ret * ret, 0, 0.0))
    vol = np.full(n, np.nan, dtype=float)
    if n >= 20:
        mean = (c1[20:] - c1[:-20]) / 20.0
        var = np.maximum((c2[20:] - c2[:-20]) / 20.0 - mean * mean, 0.0)
        vol[19:] = np.sqrt(var)
    diff_rel = (ema_f - ema_s) / np.maximum(close, 1e-12)
    denom = np.maximum(vol, 1e-5)
    raw_strength = np.tanh(diff_rel / (2.0 * denom))
    valid = np.isfinite(raw_strength)
    strength[valid] = raw_strength[valid]
    direction[valid] = np.where(raw_strength[valid] > 0.08, 1.0, np.where(raw_strength[valid] < -0.08, -1.0, 0.0))
    return direction, strength


def aggregate_closed_htf(
    m1_open_time_ms: np.ndarray,
    m1_open: np.ndarray,
    m1_high: np.ndarray,
    m1_low: np.ndarray,
    m1_close: np.ndarray,
    htf_minutes: int,
) -> dict[str, np.ndarray]:
    """Agrega candles M1 em candles superiores estritamente completos e contíguos."""
    times = np.asarray(m1_open_time_ms, dtype=np.int64)
    o = np.asarray(m1_open, dtype=float)
    h = np.asarray(m1_high, dtype=float)
    l = np.asarray(m1_low, dtype=float)
    c = np.asarray(m1_close, dtype=float)
    htf_ms = int(htf_minutes) * 60_000
    step_ms = 60_000

    empty = {
        "open_time_ms": np.empty(0, dtype=np.int64),
        "close_time_ms": np.empty(0, dtype=np.int64),
        "open": np.empty(0, dtype=float),
        "high": np.empty(0, dtype=float),
        "low": np.empty(0, dtype=float),
        "close": np.empty(0, dtype=float),
    }
    if len(times) < htf_minutes or htf_minutes <= 0:
        return empty

    buckets: dict[int, list[int]] = {}
    for idx, ts in enumerate(times):
        if not (np.isfinite(o[idx]) and np.isfinite(h[idx]) and np.isfinite(l[idx]) and np.isfinite(c[idx])):
            continue
        if o[idx] <= 0 or h[idx] <= 0 or l[idx] <= 0 or c[idx] <= 0 or l[idx] > h[idx]:
            continue
        bucket = (int(ts) // htf_ms) * htf_ms
        buckets.setdefault(bucket, []).append(idx)

    out_open_t: list[int] = []
    out_close_t: list[int] = []
    out_o: list[float] = []
    out_h: list[float] = []
    out_l: list[float] = []
    out_c: list[float] = []

    for bucket in sorted(buckets.keys()):
        idxs = buckets[bucket]
        if len(idxs) != htf_minutes:
            continue
        bucket_times = times[idxs]
        expected = bucket + np.arange(htf_minutes, dtype=np.int64) * step_ms
        if not np.array_equal(bucket_times, expected):
            continue
        out_open_t.append(bucket)
        out_close_t.append(bucket + htf_ms)
        out_o.append(float(o[idxs[0]]))
        out_h.append(float(np.max(h[idxs])))
        out_l.append(float(np.min(l[idxs])))
        out_c.append(float(c[idxs[-1]]))

    return {
        "open_time_ms": np.asarray(out_open_t, dtype=np.int64),
        "close_time_ms": np.asarray(out_close_t, dtype=np.int64),
        "open": np.asarray(out_o, dtype=float),
        "high": np.asarray(out_h, dtype=float),
        "low": np.asarray(out_l, dtype=float),
        "close": np.asarray(out_c, dtype=float),
    }


def _align_closed_htf_to_targets(
    target_close_ms: np.ndarray,
    htf_close_ms: np.ndarray,
    htf_dir: np.ndarray,
    htf_strength: np.ndarray,
    max_staleness_ms: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Mapeia para cada barra alvo o último candle HTF já fechado (htf_close_ms <= target_close_ms)."""
    n = len(target_close_ms)
    out_dir = np.full(n, np.nan, dtype=float)
    out_str = np.full(n, np.nan, dtype=float)
    if n == 0 or len(htf_close_ms) == 0:
        return out_dir, out_str

    # searchsorted(..., side="right") - 1 encontra o maior índice com htf_close_ms[j] <= target_close_ms[i]
    pos = np.searchsorted(htf_close_ms, target_close_ms, side="right") - 1
    valid = pos >= 0
    if not np.any(valid):
        return out_dir, out_str
    idx_valid = np.flatnonzero(valid)
    j = pos[idx_valid]
    age = target_close_ms[idx_valid] - htf_close_ms[j]
    fresh = age <= max_staleness_ms
    if np.any(fresh):
        iv = idx_valid[fresh]
        jv = j[fresh]
        out_dir[iv] = htf_dir[jv]
        out_str[iv] = htf_strength[jv]
    return out_dir, out_str


def mtf_confluence_matrix(
    m1_open_time_ms: np.ndarray,
    m1_open: np.ndarray,
    m1_high: np.ndarray,
    m1_low: np.ndarray,
    m1_close: np.ndarray,
    *,
    target_open_time_ms: np.ndarray | None = None,
    target_close: np.ndarray | None = None,
    target_bar_ms: int = 60_000,
) -> np.ndarray:
    """Gera matriz causal de confluência M1/M5/M15 alinhada às barras alvo.

    Garantia: nenhuma informação de candles HTF ainda abertos entra no cálculo.
    """
    m1_t = np.asarray(m1_open_time_ms, dtype=np.int64)
    m1_c = np.asarray(m1_close, dtype=float)

    if target_open_time_ms is None:
        t_open = m1_t
        t_close = m1_c
    else:
        t_open = np.asarray(target_open_time_ms, dtype=np.int64)
        t_close = np.asarray(target_close, dtype=float) if target_close is not None else np.full(len(t_open), np.nan)

    n = len(t_open)
    out = np.full((n, len(MTF_CONFLUENCE_NAMES)), np.nan, dtype=float)
    if n == 0 or len(m1_t) == 0:
        return out

    target_close_ms = t_open + int(target_bar_ms)

    # Tendência local da série alvo (ou M1 quando alvo=M1)
    local_dir, local_str = _trend_dir_and_strength(t_close)

    # Agregações HTF estritamente fechadas
    m5 = aggregate_closed_htf(m1_t, m1_open, m1_high, m1_low, m1_close, 5)
    m15 = aggregate_closed_htf(m1_t, m1_open, m1_high, m1_low, m1_close, 15)

    m5_dir_raw, m5_str_raw = _trend_dir_and_strength(m5["close"])
    m15_dir_raw, m15_str_raw = _trend_dir_and_strength(m15["close"])

    m5_dir, m5_str = _align_closed_htf_to_targets(
        target_close_ms, m5["close_time_ms"], m5_dir_raw, m5_str_raw, max_staleness_ms=15 * 60_000
    )
    m15_dir, m15_str = _align_closed_htf_to_targets(
        target_close_ms, m15["close_time_ms"], m15_dir_raw, m15_str_raw, max_staleness_ms=45 * 60_000
    )

    def _align_pair(d1: np.ndarray, d2: np.ndarray) -> np.ndarray:
        res = np.full(n, np.nan, dtype=float)
        ok = np.isfinite(d1) & np.isfinite(d2)
        res[ok] = d1[ok] * d2[ok]
        return res

    align_1_5 = _align_pair(local_dir, m5_dir)
    align_1_15 = _align_pair(local_dir, m15_dir)
    align_5_15 = _align_pair(m5_dir, m15_dir)

    # Divergência contínua: diferença entre força local e força macro ponderada
    divergence = np.full(n, np.nan, dtype=float)
    confluence = np.full(n, np.nan, dtype=float)
    ok_all = np.isfinite(local_str) & np.isfinite(m5_str) & np.isfinite(m15_str)
    if np.any(ok_all):
        macro = 0.5 * m5_str[ok_all] + 0.5 * m15_str[ok_all]
        divergence[ok_all] = local_str[ok_all] - macro
        # Confluência coerente em [-1, +1]: positiva quando os três prazos concordam em alta, negativa em baixa
        confluence[ok_all] = np.clip(
            0.35 * local_str[ok_all] + 0.35 * m5_str[ok_all] + 0.30 * m15_str[ok_all],
            -1.0,
            1.0,
        )

    out[:, 0] = m5_dir
    out[:, 1] = m5_str
    out[:, 2] = m15_dir
    out[:, 3] = m15_str
    out[:, 4] = align_1_5
    out[:, 5] = align_1_15
    out[:, 6] = align_5_15
    out[:, 7] = divergence
    out[:, 8] = confluence
    return out
