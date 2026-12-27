"""Rotulagem Multi-Candle (H=1/2/3/5) e Triple Barrier causal (Ciclo 4 — TITAN VISION AI).

Garantias inegociaveis:
- Volatilidade de entrada calculada EXCLUSIVAMENTE com barras fechadas <= t (zero lookahead).
- Isolamento estrito de lacunas temporais, timestamps fora de ordem e candles OHLCV invalidos.
- Multi-Candle H=k avalia exatamente a expiracao em t + k sem misturar horizontes.
- Triple Barrier classifica 5 rotulos explicitos: WIN, LOSS, DRAW, TIMEOUT, AMBIGUOUS (mais INVALID).
- Regra conservadora intrabar: se upper e lower sao tocadas no mesmo candle OHLCV, classifica como AMBIGUOUS.
- Metricas de Triple Barrier e de expiracao binaria sao sempre separadas.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

LABEL_WIN = "WIN"
LABEL_LOSS = "LOSS"
LABEL_DRAW = "DRAW"
LABEL_TIMEOUT = "TIMEOUT"
LABEL_AMBIGUOUS = "AMBIGUOUS"
LABEL_INVALID = "INVALID"

TRIPLE_BARRIER_LABELS: tuple[str, ...] = (
    LABEL_WIN,
    LABEL_LOSS,
    LABEL_DRAW,
    LABEL_TIMEOUT,
    LABEL_AMBIGUOUS,
    LABEL_INVALID,
)

SUPPORTED_HORIZONS: tuple[int, ...] = (1, 2, 3, 5)


def valid_ohlc_mask(
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
) -> np.ndarray:
    """Retorna mascara booleana de candles OHLC finitos, positivos e geometricamente consistentes."""
    o = np.asarray(open_, dtype=float)
    h = np.asarray(high, dtype=float)
    l = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    n = len(c)
    if not (len(o) == len(h) == len(l) == n):
        raise ValueError("Arrays OHLC com tamanhos diferentes")
    if n == 0:
        return np.zeros(0, dtype=bool)
    finite = np.isfinite(o) & np.isfinite(h) & np.isfinite(l) & np.isfinite(c)
    positive = (o > 0.0) & (h > 0.0) & (l > 0.0) & (c > 0.0)
    geom = (h >= l) & (h >= o) & (h >= c) & (l <= o) & (l <= c)
    return finite & positive & geom


def causal_entry_volatility(
    open_time_ms: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    *,
    bar_ms: int,
    window: int = 20,
    min_periods: int = 5,
) -> np.ndarray:
    """Estima volatilidade relativa causal (ATR normalizado) usando apenas barras validas <= t.

    Reinicia o acumulador sempre que encontra lacuna temporal, timestamp fora de ordem ou candle invalido.
    """
    t = np.asarray(open_time_ms, dtype=np.int64)
    o = np.asarray(open_, dtype=float)
    h = np.asarray(high, dtype=float)
    l = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    n = len(c)
    if len(t) != n:
        raise ValueError("open_time_ms e close com tamanhos diferentes")
    if int(bar_ms) <= 0:
        raise ValueError("bar_ms deve ser positivo")

    w = int(max(2, window))
    mp = int(max(1, min(min_periods, w)))
    valid = valid_ohlc_mask(o, h, l, c)
    vol = np.full(n, np.nan, dtype=float)
    if n == 0:
        return vol

    tr_buf: list[float] = []
    prev_c: float | None = None
    prev_t: int | None = None

    for i in range(n):
        if not valid[i]:
            tr_buf.clear()
            prev_c = None
            prev_t = None
            continue

        ti = int(t[i])
        contiguous = prev_t is not None and (ti - prev_t) == int(bar_ms)
        if not contiguous:
            tr_buf.clear()
            rel_tr = (h[i] - l[i]) / c[i]
        else:
            assert prev_c is not None
            tr = max(h[i] - l[i], abs(h[i] - prev_c), abs(l[i] - prev_c))
            rel_tr = tr / prev_c

        tr_buf.append(float(rel_tr))
        if len(tr_buf) > w:
            tr_buf.pop(0)

        if len(tr_buf) >= mp:
            v_est = float(np.mean(tr_buf))
            if math.isfinite(v_est) and v_est > 0.0:
                vol[i] = v_est

        prev_c = float(c[i])
        prev_t = ti

    return vol


def _contiguous_horizon_mask(
    open_time_ms: np.ndarray,
    valid_bars: np.ndarray,
    *,
    horizon: int,
    bar_ms: int,
) -> np.ndarray:
    """True em i sse todas as barras i .. i+horizon sao validas e estritamente contiguas."""
    t = np.asarray(open_time_ms, dtype=np.int64)
    n = len(t)
    h = int(horizon)
    ok = np.zeros(n, dtype=bool)
    if h < 1 or n <= h:
        return ok
    step_ok = (t[1:] - t[:-1]) == int(bar_ms)
    for i in range(n - h):
        if not bool(np.all(valid_bars[i : i + h + 1])):
            continue
        if not bool(np.all(step_ok[i : i + h])):
            continue
        ok[i] = True
    return ok


def multi_candle_binary_labels(
    open_time_ms: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    *,
    horizon: int,
    bar_ms: int,
) -> dict[str, Any]:
    """Rotulagem binaria de expiracao exata em t + horizon (H=1, H=2, H=3, H=5).

    Nunca mistura horizontes nem atravessa lacunas, dados fora de ordem ou candles invalidos.
    """
    h = int(horizon)
    if h < 1:
        raise ValueError("horizon deve ser >= 1")
    t = np.asarray(open_time_ms, dtype=np.int64)
    c = np.asarray(close, dtype=float)
    n = len(c)
    valid_bars = valid_ohlc_mask(open_, high, low, close)
    win_ok = _contiguous_horizon_mask(t, valid_bars, horizon=h, bar_ms=bar_ms)

    labels = np.full(n, LABEL_INVALID, dtype=object)
    y = np.full(n, np.nan, dtype=float)
    rets = np.full(n, np.nan, dtype=float)

    for i in np.where(win_ok)[0]:
        ret = (c[i + h] - c[i]) / c[i]
        rets[i] = float(ret)
        if c[i + h] > c[i]:
            labels[i] = LABEL_WIN
            y[i] = 1.0
        elif c[i + h] < c[i]:
            labels[i] = LABEL_LOSS
            y[i] = 0.0
        else:
            labels[i] = LABEL_DRAW
            y[i] = -1.0

    counts = {
        LABEL_WIN: int(np.sum(labels == LABEL_WIN)),
        LABEL_LOSS: int(np.sum(labels == LABEL_LOSS)),
        LABEL_DRAW: int(np.sum(labels == LABEL_DRAW)),
        LABEL_INVALID: int(np.sum(labels == LABEL_INVALID)),
    }
    return {
        "horizon": h,
        "labels": labels,
        "y": y,
        "returns": rets,
        "valid_mask": win_ok,
        "counts": counts,
    }


def triple_barrier_labels(
    open_time_ms: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    *,
    horizon: int,
    bar_ms: int,
    upper_mult: float = 1.0,
    lower_mult: float = 1.0,
    vol_window: int = 20,
    vol_min_periods: int = 5,
    min_return_floor: float = 1e-5,
    direction: np.ndarray | None = None,
) -> dict[str, Any]:
    """Rotulagem Triple Barrier estritamente causal nas barreiras de entrada.

    Barreiras (dimensionadas pela volatilidade causal em t):
      - Upper: close[t] * (1 + max(min_return_floor, upper_mult * entry_vol[t]))
      - Lower: close[t] * (1 - max(min_return_floor, lower_mult * entry_vol[t]))
      - Vertical: encerramento exato em t + horizon

    Regra conservadora intrabar:
      Se high[t+k] >= upper E low[t+k] <= lower no mesmo candle OHLCV, a ordem intrabar
      nao pode ser comprovada -> classifica obrigatoriamente como AMBIGUOUS.

    Separa explicitamente:
      - y_tb: 1.0 (WIN), 0.0 (LOSS), -1.0 (DRAW), NaN (TIMEOUT / AMBIGUOUS / INVALID)
      - y_binary_expiry: rotulo binario exato em t + horizon (1.0 / 0.0 / -1.0 / NaN)
    """
    h = int(horizon)
    if h < 1:
        raise ValueError("horizon deve ser >= 1")
    if float(upper_mult) <= 0.0 or float(lower_mult) <= 0.0:
        raise ValueError("upper_mult e lower_mult devem ser positivos")

    t = np.asarray(open_time_ms, dtype=np.int64)
    hi = np.asarray(high, dtype=float)
    lo = np.asarray(low, dtype=float)
    c = np.asarray(close, dtype=float)
    n = len(c)

    if direction is not None and len(direction) != n:
        raise ValueError("direction com tamanho diferente de close")

    valid_bars = valid_ohlc_mask(open_, high, low, close)
    win_ok = _contiguous_horizon_mask(t, valid_bars, horizon=h, bar_ms=bar_ms)
    entry_vol = causal_entry_volatility(
        t, open_, hi, lo, c, bar_ms=bar_ms, window=vol_window, min_periods=vol_min_periods
    )

    labels = np.full(n, LABEL_INVALID, dtype=object)
    y_tb = np.full(n, np.nan, dtype=float)
    y_binary_expiry = np.full(n, np.nan, dtype=float)
    upper_price = np.full(n, np.nan, dtype=float)
    lower_price = np.full(n, np.nan, dtype=float)
    touch_offset = np.full(n, -1, dtype=np.int32)
    expiry_return = np.full(n, np.nan, dtype=float)
    vertical_dir = np.zeros(n, dtype=np.int8)

    u_m = float(upper_mult)
    l_m = float(lower_mult)
    floor = float(max(0.0, min_return_floor))

    for i in np.where(win_ok)[0]:
        ci = float(c[i])
        ret_h = (float(c[i + h]) - ci) / ci
        expiry_return[i] = ret_h
        if c[i + h] > ci:
            y_binary_expiry[i] = 1.0
        elif c[i + h] < ci:
            y_binary_expiry[i] = 0.0
        else:
            y_binary_expiry[i] = -1.0

        vi = float(entry_vol[i])
        if not math.isfinite(vi) or vi <= 0.0:
            continue

        dir_sign = 1
        if direction is not None:
            dv = float(direction[i])
            if not math.isfinite(dv) or dv == 0.0:
                continue
            dir_sign = 1 if dv > 0.0 else -1

        up_w = max(floor, u_m * vi)
        dn_w = max(floor, l_m * vi)
        up_p = ci * (1.0 + up_w)
        dn_p = ci * (1.0 - dn_w)
        upper_price[i] = up_p
        lower_price[i] = dn_p

        resolved = False
        for k in range(1, h + 1):
            hit_up = hi[i + k] >= up_p
            hit_dn = lo[i + k] <= dn_p
            if hit_up and hit_dn:
                # Regra conservadora: ordem intrabar desconhecida em dados OHLCV
                labels[i] = LABEL_AMBIGUOUS
                y_tb[i] = np.nan
                touch_offset[i] = k
                resolved = True
                break
            if hit_up:
                labels[i] = LABEL_WIN if dir_sign > 0 else LABEL_LOSS
                y_tb[i] = 1.0 if dir_sign > 0 else 0.0
                touch_offset[i] = k
                resolved = True
                break
            if hit_dn:
                labels[i] = LABEL_LOSS if dir_sign > 0 else LABEL_WIN
                y_tb[i] = 0.0 if dir_sign > 0 else 1.0
                touch_offset[i] = k
                resolved = True
                break

        if not resolved:
            touch_offset[i] = h
            if ret_h == 0.0:
                labels[i] = LABEL_DRAW
                y_tb[i] = -1.0
                vertical_dir[i] = 0
            else:
                labels[i] = LABEL_TIMEOUT
                y_tb[i] = np.nan
                vertical_dir[i] = 1 if ret_h > 0.0 else -1

    counts = {lbl: int(np.sum(labels == lbl)) for lbl in TRIPLE_BARRIER_LABELS}
    decided = counts[LABEL_WIN] + counts[LABEL_LOSS]
    tb_hit_rate = round(counts[LABEL_WIN] / decided, 6) if decided > 0 else None

    return {
        "horizon": h,
        "upper_mult": u_m,
        "lower_mult": l_m,
        "labels": labels,
        "y_tb": y_tb,
        "y_binary_expiry": y_binary_expiry,
        "entry_vol": entry_vol,
        "upper_price": upper_price,
        "lower_price": lower_price,
        "touch_offset": touch_offset,
        "expiry_return": expiry_return,
        "vertical_dir": vertical_dir,
        "valid_mask": labels != LABEL_INVALID,
        "counts": counts,
        "tb_decided_hit_rate": tb_hit_rate,
    }


def build_barrier_snapshot(
    *,
    entry_close: float,
    entry_vol: float | None,
    horizon: int,
    upper_mult: float = 1.0,
    lower_mult: float = 1.0,
    min_return_floor: float = 1e-5,
) -> dict[str, Any]:
    """Snapshot auditavel das barreiras conhecidas no instante da entrada (para pipeline/observation_only)."""
    if (
        not math.isfinite(float(entry_close))
        or float(entry_close) <= 0.0
        or entry_vol is None
        or not math.isfinite(float(entry_vol))
        or float(entry_vol) <= 0.0
    ):
        return {
            "horizon": int(horizon),
            "upper_mult": float(upper_mult),
            "lower_mult": float(lower_mult),
            "entry_vol": None,
            "upper_price": None,
            "lower_price": None,
            "valid": False,
        }
    c = float(entry_close)
    v = float(entry_vol)
    up_w = max(float(min_return_floor), float(upper_mult) * v)
    dn_w = max(float(min_return_floor), float(lower_mult) * v)
    return {
        "horizon": int(horizon),
        "upper_mult": float(upper_mult),
        "lower_mult": float(lower_mult),
        "entry_vol": round(v, 8),
        "upper_price": round(c * (1.0 + up_w), 8),
        "lower_price": round(c * (1.0 - dn_w), 8),
        "valid": True,
    }
