"""Guardas específicos por timeframe (M1, M5, M15) e contexto de volatilidade.

Seções 5 e 6 do Prompt Mestre — TITAN VISION AI:
- M1: bloqueia candles incompletos/atrasados/fora de sequência, detecta ruído/chop
  lateral e evita entradas após impulsos já esgotados.
- M5: avalia continuidade de tendência, falsos rompimentos e coerência M1<->M5.
- M15: identifica regime macro (TREND/RANGE/HIGH_VOL_CHOP) e consistência.
- Volatilidade atua exclusivamente como CONTEXTO/FILTRO (nunca voto direcional duplicado).
- Em dados insuficientes ou conflito relevante, retorna AGUARDAR.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .protocol import INTERVAL_MS

MAX_FEED_LAG_MS = {
    "1m": 15_000,
    "5m": 45_000,
    "15m": 90_000,
}


def _extract_series(bars: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    t = np.asarray([int(b["open_time_ms"]) for b in bars], dtype=np.int64)
    o = np.asarray([float(b["open"]) for b in bars], dtype=float)
    h = np.asarray([float(b["high"]) for b in bars], dtype=float)
    l = np.asarray([float(b["low"]) for b in bars], dtype=float)
    c = np.asarray([float(b["close"]) for b in bars], dtype=float)
    return t, o, h, l, c


def _ema(values: np.ndarray, span: int) -> np.ndarray:
    alpha = 2.0 / (span + 1.0)
    out = np.empty_like(values, dtype=float)
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
    return out


def volatility_context(bars: list[dict[str, Any]]) -> dict[str, Any]:
    """Volatilidade como contexto/filtro não-direcional (sem voto direcional duplicado)."""
    if len(bars) < 20:
        return {"context_only": True, "directional_vote": None, "state": "INSUFFICIENT_DATA", "atr_ratio": None, "block": True}
    _t, _o, h, l, c = _extract_series(bars[-30:])
    tr = np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - c[:-1]), np.abs(l[1:] - c[:-1])))
    if len(tr) < 15 or not np.isfinite(tr).all():
        return {"context_only": True, "directional_vote": None, "state": "INVALID_SERIES", "atr_ratio": None, "block": True}
    atr_fast = float(np.mean(tr[-5:]))
    atr_slow = float(np.mean(tr[-15:]))
    if atr_slow <= 1e-12:
        return {"context_only": True, "directional_vote": None, "state": "DEAD_FLAT", "atr_ratio": 0.0, "block": True}
    ratio = atr_fast / atr_slow
    if ratio > 2.35:
        state = "VOL_SPIKE"
        block = True
    elif ratio < 0.38:
        state = "COMPRESSED_NOISE"
        block = True
    else:
        state = "NORMAL"
        block = False
    return {
        "context_only": True,
        "directional_vote": None,
        "state": state,
        "atr_ratio": round(ratio, 4),
        "block": block,
    }


def check_candle_integrity(
    bars: list[dict[str, Any]],
    timeframe: str,
    now_ms: int | None = None,
) -> tuple[bool, str]:
    """Valida completude, finitude, sequência estrita e frescor do feed."""
    bar_ms = INTERVAL_MS.get(timeframe)
    if bar_ms is None:
        return False, f"timeframe não suportado ({timeframe})"
    if len(bars) < 20:
        return False, f"dados insuficientes ({len(bars)} < 20)"

    last = bars[-1]
    if last.get("complete") is False or last.get("integrity_ok") is False:
        return False, "candle incompleto ou com falha de integridade"

    t, o, h, l, c = _extract_series(bars[-20:])
    if not (np.isfinite(o).all() and np.isfinite(h).all() and np.isfinite(l).all() and np.isfinite(c).all()):
        return False, "valores OHLC não finitos"
    if np.any(o <= 0) or np.any(h < np.maximum(o, c) - 1e-12) or np.any(l > np.minimum(o, c) + 1e-12):
        return False, "OHLC inconsistente"

    diffs = np.diff(t)
    if np.any(diffs <= 0):
        return False, "candles duplicados ou fora de sequência"
    if np.any(diffs[-5:] != bar_ms):
        return False, "lacuna recente na sequência de candles"

    if now_ms is not None:
        close_ms = int(t[-1]) + bar_ms
        lag_ms = int(now_ms) - close_ms
        max_lag = MAX_FEED_LAG_MS.get(timeframe, 30_000)
        if lag_ms > max_lag or lag_ms < -5_000:
            return False, f"feed atrasado ou fora de janela ({lag_ms}ms)"

    return True, "ok"


def evaluate_timeframe_guard(
    *,
    timeframe: str,
    direction: str,
    bars: list[dict[str, Any]],
    now_ms: int | None = None,
    m1_direction: str | None = None,
) -> dict[str, Any]:
    """Avalia guardas específicos de M1, M5 ou M15. Em conflito/falha retorna AGUARDAR."""
    if direction not in ("COMPRA", "VENDA"):
        return {"decision": "AGUARDAR", "allow": False, "reason": "sem direção ativa", "timeframe": timeframe}

    ok, reason = check_candle_integrity(bars, timeframe, now_ms=now_ms)
    if not ok:
        return {"decision": "AGUARDAR", "allow": False, "reason": f"INTEGRITY_GUARD: {reason}", "timeframe": timeframe}

    vol = volatility_context(bars)
    if vol["block"]:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": f"VOL_CONTEXT_FILTER: {vol['state']} (ratio={vol['atr_ratio']})",
            "timeframe": timeframe,
            "volatility_context": vol,
        }

    _t, o, h, l, c = _extract_series(bars[-30:])
    ranges = np.maximum(h - l, 1e-12)
    bodies = np.abs(c - o)
    body_ratios = bodies / ranges
    side = 1 if direction == "COMPRA" else -1

    if timeframe == "1m":
        # 1. Ruído / movimento lateral (eficiência de preço muito baixa nos últimos 8 candles)
        net_move = abs(float(c[-1] - c[-9]))
        path_len = float(np.sum(np.abs(np.diff(c[-9:]))))
        efficiency = net_move / max(path_len, 1e-12)
        if efficiency < 0.16 and float(np.mean(body_ratios[-5:])) < 0.35:
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": f"M1_CHOP_NOISE: eficiência lateral baixa ({efficiency:.2f})",
                "timeframe": timeframe,
                "volatility_context": vol,
            }
        # 2. Impulso esgotado: >= 4 velas seguidas na direção prevista + última vela esticada > 2.2x corpo médio
        last4_dirs = np.sign(c[-4:] - o[-4:])
        avg_body = float(np.mean(bodies[-15:-1])) if len(bodies) >= 15 else float(np.mean(bodies))
        if np.all(last4_dirs == side) and avg_body > 1e-12 and float(bodies[-1]) > 2.2 * avg_body:
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": "M1_EXHAUSTED_IMPULSE: 4 velas consecutivas com exaustão",
                "timeframe": timeframe,
                "volatility_context": vol,
            }
        return {"decision": direction, "allow": True, "reason": "M1_OK", "timeframe": timeframe, "volatility_context": vol}

    if timeframe == "5m":
        # 1. Coerência M1 <-> M5
        if m1_direction in ("COMPRA", "VENDA") and m1_direction != direction:
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": f"M5_M1_CONFLICT: M1={m1_direction} diverge de M5={direction}",
                "timeframe": timeframe,
                "volatility_context": vol,
            }
        # 2. Falso rompimento por rejeição de pavio extrema (> 65% do range contra a direção)
        last_rng = float(ranges[-1])
        upper_wick = float(h[-1] - max(o[-1], c[-1])) / last_rng
        lower_wick = float(min(o[-1], c[-1]) - l[-1]) / last_rng
        if (side == 1 and upper_wick > 0.65) or (side == -1 and lower_wick > 0.65):
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": "M5_FALSE_BREAKOUT_WICK: rejeição forte contra a direção",
                "timeframe": timeframe,
                "volatility_context": vol,
            }
        # 3. Continuidade de tendência (EMA5 vs EMA15 não pode divergir fortemente)
        ema5 = _ema(c, 5)
        ema15 = _ema(c, 15)
        trend_side = 1 if ema5[-1] > ema15[-1] else (-1 if ema5[-1] < ema15[-1] else 0)
        slope = float(ema5[-1] - ema5[-3])
        if trend_side != 0 and trend_side != side and (slope * side) < 0:
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": "M5_COUNTER_TREND_CONFLICT: tendência e inclinação contra o sinal",
                "timeframe": timeframe,
                "volatility_context": vol,
            }
        return {"decision": direction, "allow": True, "reason": "M5_OK", "timeframe": timeframe, "volatility_context": vol}

    if timeframe == "15m":
        ema8 = _ema(c, 8)
        ema21 = _ema(c, 21)
        net_move = abs(float(c[-1] - c[-12]))
        path_len = float(np.sum(np.abs(np.diff(c[-12:]))))
        efficiency = net_move / max(path_len, 1e-12)
        regime = "TREND" if efficiency >= 0.30 else "RANGE"
        trend_side = 1 if ema8[-1] > ema21[-1] else (-1 if ema8[-1] < ema21[-1] else 0)
        if regime == "RANGE" and float(body_ratios[-1]) < 0.25:
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": f"M15_RANGE_INDECISION: regime lateral sem força ({efficiency:.2f})",
                "timeframe": timeframe,
                "regime": regime,
                "volatility_context": vol,
            }
        if regime == "TREND" and trend_side != 0 and trend_side != side:
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": "M15_REGIME_CONFLICT: sinal contra tendência macro confirmada",
                "timeframe": timeframe,
                "regime": regime,
                "volatility_context": vol,
            }
        return {"decision": direction, "allow": True, "reason": "M15_OK", "timeframe": timeframe, "regime": regime, "volatility_context": vol}

    return {"decision": "AGUARDAR", "allow": False, "reason": f"timeframe não coberto ({timeframe})", "timeframe": timeframe}
