"""Frente R — Camada Visual Preditiva, Overlays Inteligentes e Scanner Gráfico Interno.

Separação arquitetural rigorosa em 3 camadas:
1. Visualização (visualization): payload estruturado de overlays exclusivamente para o TITAN.
2. Extração de características causais (causal_features): cálculos estritamente sobre candles
   efetivamente fechados (zero lookahead, zero dados futuros, zero dependência da XGlobal).
3. Influência preditiva (predictive_influence): desabilitada por padrão
   (predictive_influence_authorized=False) até validação estatística independente com
   EV_LCB_95 > 0. Nunca contorna o contrato operacional nem altera DECISION = AGUARDAR.
"""

from __future__ import annotations

import math
import time
from typing import Any

import numpy as np

from .front_n_operational_domain_contract import (
    CONTRACT_VERSION,
    build_runtime_decision_contract,
    get_front_n_guardrails,
)

VISUAL_LAYER_VERSION = "front-r-visual-v1"
KNOWN_DOMAINS = ("CRYPTO_SPOT", "CRYPTO_FUTURES", "FX_SPOT", "CONVENTIONAL_OTHER", "XGLOBAL_OTC")
SUPPORTED_TIMEFRAMES = ("M1", "M5", "M15")
TF_ALIAS_TO_CANONICAL = {
    "M1": "M1",
    "1m": "M1",
    "1M": "M1",
    "60s": "M1",
    "M5": "M5",
    "5m": "M5",
    "5M": "M5",
    "300s": "M5",
    "M15": "M15",
    "15m": "M15",
    "15M": "M15",
    "900s": "M15",
}
TF_CANONICAL_TO_INTERVAL = {"M1": "1m", "M5": "5m", "M15": "15m"}
TF_CANONICAL_TO_MS = {"M1": 60_000, "M5": 300_000, "M15": 900_000}

FRONT_R_GUARDRAILS = {
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "XGLOBAL_DOM_INJECTION_ALLOWED": False,
    "XGLOBAL_OVERLAYS_ALLOWED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_COLLECTION_ENABLED": False,
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "PREDICTIVE_INFLUENCE_AUTHORIZED": False,
    "DECISION": "AGUARDAR",
    "TITAN_ONLY_RENDERING": True,
}


def normalize_timeframe(tf: str | None) -> tuple[str, str, int]:
    raw = str(tf or "M1").strip()
    canonical = TF_ALIAS_TO_CANONICAL.get(raw) or TF_ALIAS_TO_CANONICAL.get(raw.upper())
    if canonical is None:
        canonical = "M1"
    return canonical, TF_CANONICAL_TO_INTERVAL[canonical], TF_CANONICAL_TO_MS[canonical]


def _safe_float(value: Any) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num


def _safe_int(value: Any) -> int | None:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return None
    return num


def sanitize_closed_candles(
    candles: list[dict[str, Any]] | None,
    *,
    timeframe: str = "M1",
    reference_ts_ms: int | None = None,
    forming_candle: dict[str, Any] | None = None,
    expected_symbol: str | None = None,
    expected_interval: str | None = None,
) -> dict[str, Any]:
    """Filtra, valida e ordena estritamente candles fechados (zero uso de candles incompletos)."""
    tf_canonical, interval, tf_ms = normalize_timeframe(timeframe)
    raw_list = list(candles or [])
    issues: list[str] = []
    incomplete_excluded = 0
    invalid_excluded = 0
    duplicates_removed = 0
    symbol_mismatch_excluded = 0
    timeframe_mismatch_excluded = 0
    future_timestamp_excluded = 0
    out_of_order_detected = False
    gaps_detected = 0
    norm_expected_sym = str(expected_symbol).strip().upper() if expected_symbol else None
    norm_expected_int = str(expected_interval).strip().lower() if expected_interval else None

    if forming_candle is not None:
        incomplete_excluded += 1
        if "INCOMPLETE_CANDLE_EXCLUDED" not in issues:
            issues.append("INCOMPLETE_CANDLE_EXCLUDED")

    parsed: list[dict[str, Any]] = []
    prev_raw_ts: int | None = None
    for row in raw_list:
        if not isinstance(row, dict):
            invalid_excluded += 1
            continue
        if norm_expected_sym is not None and row.get("symbol") is not None:
            row_sym = str(row.get("symbol")).strip().upper()
            if row_sym and row_sym != norm_expected_sym:
                symbol_mismatch_excluded += 1
                if "SYMBOL_MISMATCH_EXCLUDED" not in issues:
                    issues.append("SYMBOL_MISMATCH_EXCLUDED")
                continue

        if norm_expected_int is not None and row.get("interval") is not None:
            row_int = str(row.get("interval")).strip().lower()
            if row_int and row_int != norm_expected_int:
                timeframe_mismatch_excluded += 1
                if "TIMEFRAME_MISMATCH_EXCLUDED" not in issues:
                    issues.append("TIMEFRAME_MISMATCH_EXCLUDED")
                continue

        if row.get("integrity_ok") is False:
            invalid_excluded += 1
            if "INTEGRITY_FAILED_EXCLUDED" not in issues:
                issues.append("INTEGRITY_FAILED_EXCLUDED")
            continue

        is_closed_flag = row.get("is_closed", row.get("closed", True))
        is_complete_flag = row.get("complete", True)
        if is_closed_flag is False or is_complete_flag is False:
            incomplete_excluded += 1
            if "INCOMPLETE_CANDLE_EXCLUDED" not in issues:
                issues.append("INCOMPLETE_CANDLE_EXCLUDED")
            continue

        ts = _safe_int(row.get("open_time_ms", row.get("t", row.get("time_ms"))))
        if ts is None and row.get("time") is not None:
            t_sec = _safe_int(row.get("time"))
            ts = t_sec * 1000 if t_sec is not None else None
        o = _safe_float(row.get("open", row.get("o")))
        h = _safe_float(row.get("high", row.get("h")))
        l = _safe_float(row.get("low", row.get("l")))
        c = _safe_float(row.get("close", row.get("c")))
        v = _safe_float(row.get("volume", row.get("v", 0.0)))
        close_ts = _safe_int(row.get("close_time_ms", row.get("close_ts")))
        if ts is None or ts <= 0 or o is None or h is None or l is None or c is None:
            invalid_excluded += 1
            continue
        if o <= 0 or h <= 0 or l <= 0 or c <= 0 or h < max(o, c) - 1e-12 or l > min(o, c) + 1e-12 or h < l:
            invalid_excluded += 1
            continue

        effective_close_ts = close_ts if close_ts is not None else (ts + tf_ms)
        if effective_close_ts <= ts:
            invalid_excluded += 1
            if "INVALID_TIMESTAMP_EXCLUDED" not in issues:
                issues.append("INVALID_TIMESTAMP_EXCLUDED")
            continue

        if reference_ts_ms is not None and ts > reference_ts_ms:
            future_timestamp_excluded += 1
            incomplete_excluded += 1
            if "FUTURE_TIMESTAMP_EXCLUDED" not in issues:
                issues.append("FUTURE_TIMESTAMP_EXCLUDED")
            continue

        if reference_ts_ms is not None and effective_close_ts > reference_ts_ms:
            incomplete_excluded += 1
            if "INCOMPLETE_CANDLE_EXCLUDED" not in issues:
                issues.append("INCOMPLETE_CANDLE_EXCLUDED")
            continue

        if prev_raw_ts is not None and ts < prev_raw_ts:
            out_of_order_detected = True
        prev_raw_ts = ts

        parsed.append(
            {
                "open_time_ms": ts,
                "close_time_ms": effective_close_ts,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": max(0.0, v or 0.0),
                "is_closed": True,
            }
        )

    if invalid_excluded > 0:
        issues.append("INVALID_OHLC_EXCLUDED")
    if out_of_order_detected:
        issues.append("OUT_OF_ORDER_TIMESTAMP")

    parsed.sort(key=lambda item: item["open_time_ms"])

    deduped: list[dict[str, Any]] = []
    seen_ts: set[int] = set()
    for item in parsed:
        ts = item["open_time_ms"]
        if ts in seen_ts:
            duplicates_removed += 1
            continue
        seen_ts.add(ts)
        deduped.append(item)

    if duplicates_removed > 0:
        issues.append("DUPLICATE_TIMESTAMP")

    for idx in range(1, len(deduped)):
        delta = deduped[idx]["open_time_ms"] - deduped[idx - 1]["open_time_ms"]
        if delta > tf_ms * 1.5:
            gaps_detected += 1
    if gaps_detected > 0:
        issues.append("MISSING_GAP")

    stale = False
    staleness_ms: int | None = None
    if deduped and reference_ts_ms is not None:
        staleness_ms = max(0, reference_ts_ms - deduped[-1]["close_time_ms"])
        if staleness_ms > tf_ms * 3:
            stale = True
            issues.append("STALE_DATA")

    if len(deduped) == 0:
        issues.append("MISSING_CANDLES")
    elif len(deduped) < 12:
        issues.append("INSUFFICIENT_DATA")

    if len(deduped) == 0:
        quality_status = "MISSING_DATA"
    elif len(deduped) < 12:
        quality_status = "INSUFFICIENT_DATA"
    elif stale:
        quality_status = "STALE"
    elif (
        out_of_order_detected
        or duplicates_removed > 0
        or gaps_detected > 0
        or invalid_excluded > 0
        or symbol_mismatch_excluded > 0
        or timeframe_mismatch_excluded > 0
        or future_timestamp_excluded > 0
    ):
        quality_status = "DEGRADED"
    else:
        quality_status = "OK"

    return {
        "timeframe": tf_canonical,
        "interval": interval,
        "tf_ms": tf_ms,
        "closed_candles": deduped,
        "closed_count": len(deduped),
        "raw_count": len(raw_list),
        "incomplete_excluded": incomplete_excluded,
        "invalid_excluded": invalid_excluded,
        "duplicates_removed": duplicates_removed,
        "symbol_mismatch_excluded": symbol_mismatch_excluded,
        "timeframe_mismatch_excluded": timeframe_mismatch_excluded,
        "future_timestamp_excluded": future_timestamp_excluded,
        "out_of_order_detected": out_of_order_detected,
        "gaps_detected": gaps_detected,
        "stale": stale,
        "staleness_ms": staleness_ms,
        "quality_status": quality_status,
        "issues": issues,
    }


def _ema_causal(values: np.ndarray, period: int) -> np.ndarray:
    n = len(values)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < period or period <= 0:
        return out
    alpha = 2.0 / (period + 1.0)
    out[period - 1] = float(np.mean(values[:period]))
    for i in range(period, n):
        out[i] = alpha * float(values[i]) + (1.0 - alpha) * out[i - 1]
    return out


def _sma_causal(values: np.ndarray, period: int) -> np.ndarray:
    n = len(values)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < period or period <= 0:
        return out
    csum = np.cumsum(values, dtype=np.float64)
    out[period - 1] = csum[period - 1] / period
    if n > period:
        out[period:] = (csum[period:] - csum[:-period]) / period
    return out


def _round_or_none(val: float | None, digits: int = 6) -> float | None:
    if val is None or not math.isfinite(val):
        return None
    return round(float(val), digits)


def compute_moving_averages_r1(closed_candles: list[dict[str, Any]]) -> dict[str, Any]:
    """R1 — Médias móveis visuais causais (EMA 9, EMA 21, SMA 50) sobre candles fechados."""
    n = len(closed_candles)
    if n < 10:
        return {
            "status": "INSUFFICIENT_DATA",
            "available": False,
            "reason": "Menos de 10 candles fechados para calcular médias móveis causais.",
            "selected": [],
            "series": {"ema_9": [], "ema_21": [], "sma_50": []},
            "metrics": {},
            "separation": {"spread_fast_mid_bps": None, "spread_mid_slow_bps": None},
            "crossovers": [],
            "alignment_state": "INSUFFICIENT_DATA",
            "isolated_crossover_warning": "Cruzamento isolado de médias móveis NÃO constitui previsão confiável.",
        }

    closes = np.array([c["close"] for c in closed_candles], dtype=np.float64)
    times = [c["open_time_ms"] for c in closed_candles]
    ema9 = _ema_causal(closes, 9)
    ema21 = _ema_causal(closes, 21)
    sma50 = _sma_causal(closes, 50)

    def _pack_series(arr: np.ndarray) -> list[dict[str, Any]]:
        pts = []
        for idx, val in enumerate(arr):
            if math.isfinite(val):
                pts.append({"index": idx, "open_time_ms": times[idx], "value": round(float(val), 8)})
        return pts

    last_close = float(closes[-1])
    metrics: dict[str, Any] = {}
    selected: list[str] = []

    for name, arr, period in (("ema_9", ema9, 9), ("ema_21", ema21, 21), ("sma_50", sma50, 50)):
        if math.isfinite(arr[-1]):
            selected.append(name)
            val = float(arr[-1])
            slope_bps = None
            direction = "FLAT"
            if n >= 2 and math.isfinite(arr[-2]) and arr[-2] > 0:
                slope_bps = ((val - float(arr[-2])) / float(arr[-2])) * 10_000.0
                if slope_bps > 0.35:
                    direction = "UP"
                elif slope_bps < -0.35:
                    direction = "DOWN"
            dist_bps = ((last_close - val) / val) * 10_000.0 if val > 0 else None
            metrics[name] = {
                "period": period,
                "value": _round_or_none(val, 8),
                "slope_bps": _round_or_none(slope_bps, 4),
                "direction": direction,
                "price_distance_bps": _round_or_none(dist_bps, 4),
            }

    spread_fast_mid_bps = None
    spread_mid_slow_bps = None
    if math.isfinite(ema9[-1]) and math.isfinite(ema21[-1]) and ema21[-1] > 0:
        spread_fast_mid_bps = ((float(ema9[-1]) - float(ema21[-1])) / float(ema21[-1])) * 10_000.0
    if math.isfinite(ema21[-1]) and math.isfinite(sma50[-1]) and sma50[-1] > 0:
        spread_mid_slow_bps = ((float(ema21[-1]) - float(sma50[-1])) / float(sma50[-1])) * 10_000.0

    crossovers: list[dict[str, Any]] = []
    for idx in range(1, n):
        if math.isfinite(ema9[idx - 1]) and math.isfinite(ema21[idx - 1]) and math.isfinite(ema9[idx]) and math.isfinite(ema21[idx]):
            prev_diff = float(ema9[idx - 1] - ema21[idx - 1])
            curr_diff = float(ema9[idx] - ema21[idx])
            if prev_diff <= 0.0 and curr_diff > 0.0:
                crossovers.append(
                    {
                        "type": "BULLISH_CROSS",
                        "pair": "ema_9/ema_21",
                        "index": idx,
                        "open_time_ms": times[idx],
                        "price": round(float(closes[idx]), 8),
                        "confirmed_closed_candle": True,
                        "reliable_standalone_forecast": False,
                    }
                )
            elif prev_diff >= 0.0 and curr_diff < 0.0:
                crossovers.append(
                    {
                        "type": "BEARISH_CROSS",
                        "pair": "ema_9/ema_21",
                        "index": idx,
                        "open_time_ms": times[idx],
                        "price": round(float(closes[idx]), 8),
                        "confirmed_closed_candle": True,
                        "reliable_standalone_forecast": False,
                    }
                )

    alignment_state = "CONFLICT"
    if math.isfinite(ema9[-1]) and math.isfinite(ema21[-1]):
        if math.isfinite(sma50[-1]):
            if last_close > ema9[-1] > ema21[-1] > sma50[-1] and metrics["ema_9"]["direction"] == "UP" and metrics["ema_21"]["direction"] == "UP":
                alignment_state = "ALIGNED_UP"
            elif last_close < ema9[-1] < ema21[-1] < sma50[-1] and metrics["ema_9"]["direction"] == "DOWN" and metrics["ema_21"]["direction"] == "DOWN":
                alignment_state = "ALIGNED_DOWN"
            else:
                alignment_state = "CONFLICT"
        else:
            if last_close > ema9[-1] > ema21[-1] and metrics["ema_9"]["direction"] == "UP":
                alignment_state = "ALIGNED_UP"
            elif last_close < ema9[-1] < ema21[-1] and metrics["ema_9"]["direction"] == "DOWN":
                alignment_state = "ALIGNED_DOWN"
            else:
                alignment_state = "CONFLICT"
    else:
        alignment_state = "PARTIAL_DATA"

    return {
        "status": "OK" if len(selected) >= 2 else "PARTIAL_DATA",
        "available": len(selected) >= 1,
        "selected": selected,
        "series": {
            "ema_9": _pack_series(ema9),
            "ema_21": _pack_series(ema21),
            "sma_50": _pack_series(sma50),
        },
        "metrics": metrics,
        "separation": {
            "spread_fast_mid_bps": _round_or_none(spread_fast_mid_bps, 4),
            "spread_mid_slow_bps": _round_or_none(spread_mid_slow_bps, 4),
        },
        "crossovers": crossovers[-5:],
        "alignment_state": alignment_state,
        "isolated_crossover_warning": "Cruzamento isolado de médias móveis NÃO constitui previsão confiável.",
    }


def _fit_causal_channel(closes: np.ndarray, highs: np.ndarray, lows: np.ndarray) -> dict[str, float]:
    w = len(closes)
    x = np.arange(w, dtype=np.float64)
    x_mean = float(np.mean(x))
    y_mean = float(np.mean(closes))
    denom = float(np.sum((x - x_mean) ** 2))
    slope = float(np.sum((x - x_mean) * (closes - y_mean)) / denom) if denom > 0 else 0.0
    intercept = y_mean - slope * x_mean
    mid_line = intercept + slope * x
    upper_dev = float(np.max(highs - mid_line))
    lower_dev = float(np.max(mid_line - lows))
    upper_dev = max(upper_dev, 1e-12)
    lower_dev = max(lower_dev, 1e-12)
    return {
        "slope": slope,
        "intercept": intercept,
        "upper_dev": upper_dev,
        "lower_dev": lower_dev,
        "w": float(w),
    }


def compute_trend_channel_r2(closed_candles: list[dict[str, Any]], window: int = 20) -> dict[str, Any]:
    """R2 — Canal de tendência estritamente causal sobre janela histórica fechada."""
    n = len(closed_candles)
    if n < 12:
        return {
            "status": "INSUFFICIENT_DATA",
            "available": False,
            "reason": "Menos de 12 candles fechados para construir canal de tendência causal.",
            "channel_type": "INSUFFICIENT_DATA",
            "slope_bps_per_bar": None,
            "width_bps": None,
            "price_position_in_channel": None,
            "confirmed_breakout": "NONE",
            "breakout_confirmed_by_closed_candle": False,
            "regime_shift_candidate": False,
            "uses_future_information": False,
            "lines": {"upper": [], "middle": [], "lower": []},
        }

    eff_w = min(window, n)
    start = n - eff_w
    seg = closed_candles[start:n]
    closes = np.array([c["close"] for c in seg], dtype=np.float64)
    highs = np.array([c["high"] for c in seg], dtype=np.float64)
    lows = np.array([c["low"] for c in seg], dtype=np.float64)

    fit = _fit_causal_channel(closes, highs, lows)
    slope = fit["slope"]
    intercept = fit["intercept"]
    upper_dev = fit["upper_dev"]
    lower_dev = fit["lower_dev"]

    upper_pts: list[dict[str, Any]] = []
    mid_pts: list[dict[str, Any]] = []
    lower_pts: list[dict[str, Any]] = []
    for k, candle in enumerate(seg):
        mid_val = intercept + slope * k
        idx = start + k
        ts = candle["open_time_ms"]
        upper_pts.append({"index": idx, "open_time_ms": ts, "value": round(float(mid_val + upper_dev), 8)})
        mid_pts.append({"index": idx, "open_time_ms": ts, "value": round(float(mid_val), 8)})
        lower_pts.append({"index": idx, "open_time_ms": ts, "value": round(float(mid_val - lower_dev), 8)})

    last_mid = float(intercept + slope * (eff_w - 1))
    last_upper = last_mid + upper_dev
    last_lower = last_mid - lower_dev
    width = max(last_upper - last_lower, 1e-12)
    last_close = float(closes[-1])

    slope_bps_per_bar = (slope / last_mid) * 10_000.0 if last_mid > 0 else 0.0
    width_bps = (width / last_mid) * 10_000.0 if last_mid > 0 else 0.0
    price_pos = (last_close - last_lower) / width

    if slope_bps_per_bar > 0.6:
        channel_type = "UP_CHANNEL"
    elif slope_bps_per_bar < -0.6:
        channel_type = "DOWN_CHANNEL"
    else:
        channel_type = "SIDEWAYS_CHANNEL"

    confirmed_breakout = "NONE"
    prev_channel_type = channel_type
    if n >= 13:
        prev_w = min(window, n - 1)
        prev_seg = closed_candles[n - 1 - prev_w : n - 1]
        p_closes = np.array([c["close"] for c in prev_seg], dtype=np.float64)
        p_highs = np.array([c["high"] for c in prev_seg], dtype=np.float64)
        p_lows = np.array([c["low"] for c in prev_seg], dtype=np.float64)
        prev_fit = _fit_causal_channel(p_closes, p_highs, p_lows)
        prev_last_mid = float(prev_fit["intercept"] + prev_fit["slope"] * (prev_w - 1))
        prev_slope_bps = (prev_fit["slope"] / prev_last_mid) * 10_000.0 if prev_last_mid > 0 else 0.0
        if prev_slope_bps > 0.6:
            prev_channel_type = "UP_CHANNEL"
        elif prev_slope_bps < -0.6:
            prev_channel_type = "DOWN_CHANNEL"
        else:
            prev_channel_type = "SIDEWAYS_CHANNEL"
        proj_mid = prev_fit["intercept"] + prev_fit["slope"] * prev_w
        proj_upper = proj_mid + prev_fit["upper_dev"]
        proj_lower = proj_mid - prev_fit["lower_dev"]
        if last_close > proj_upper:
            confirmed_breakout = "BULLISH_BREAKOUT"
        elif last_close < proj_lower:
            confirmed_breakout = "BEARISH_BREAKOUT"

    regime_shift_candidate = bool(
        (confirmed_breakout == "BULLISH_BREAKOUT" and prev_channel_type in ("DOWN_CHANNEL", "SIDEWAYS_CHANNEL"))
        or (confirmed_breakout == "BEARISH_BREAKOUT" and prev_channel_type in ("UP_CHANNEL", "SIDEWAYS_CHANNEL"))
    )

    return {
        "status": "OK",
        "available": True,
        "window_bars": eff_w,
        "channel_type": channel_type,
        "slope_bps_per_bar": _round_or_none(slope_bps_per_bar, 4),
        "width_bps": _round_or_none(width_bps, 4),
        "price_position_in_channel": _round_or_none(price_pos, 4),
        "current_levels": {
            "upper": round(last_upper, 8),
            "middle": round(last_mid, 8),
            "lower": round(last_lower, 8),
        },
        "confirmed_breakout": confirmed_breakout,
        "breakout_confirmed_by_closed_candle": confirmed_breakout != "NONE",
        "regime_shift_candidate": regime_shift_candidate,
        "uses_future_information": False,
        "lines": {
            "upper": upper_pts,
            "middle": mid_pts,
            "lower": lower_pts,
        },
    }


def compute_swings_r3(closed_candles: list[dict[str, Any]], confirm_bars: int = 2) -> dict[str, Any]:
    """R3 — Identificação estritamente causal de topos (swing highs) e fundos (swing lows).

    Um pivô no índice i somente é confirmado após confirm_bars candles fechados posteriores,
    ou seja, confirmed_at_index = i + confirm_bars <= len(closed_candles) - 1.
    """
    n = len(closed_candles)
    min_needed = 2 * confirm_bars + 3
    if n < min_needed:
        return {
            "status": "INSUFFICIENT_DATA",
            "available": False,
            "reason": f"Menos de {min_needed} candles fechados para confirmar topos e fundos causais.",
            "confirm_bars": confirm_bars,
            "swing_highs": [],
            "swing_lows": [],
            "structure": "INSUFFICIENT_DATA",
            "structural_break": "NONE",
            "support_levels": [],
            "resistance_levels": [],
            "causal_confirmation_enforced": True,
        }

    highs = [c["high"] for c in closed_candles]
    lows = [c["low"] for c in closed_candles]
    closes = [c["close"] for c in closed_candles]
    times = [c["open_time_ms"] for c in closed_candles]

    swing_highs: list[dict[str, Any]] = []
    swing_lows: list[dict[str, Any]] = []

    for i in range(confirm_bars, n - confirm_bars):
        win_h = highs[i - confirm_bars : i + confirm_bars + 1]
        win_l = lows[i - confirm_bars : i + confirm_bars + 1]
        h_val = highs[i]
        l_val = lows[i]
        if h_val >= max(win_h) and h_val > min(win_h):
            if not swing_highs or (i - swing_highs[-1]["pivot_index"]) >= confirm_bars:
                swing_highs.append(
                    {
                        "kind": "SWING_HIGH",
                        "pivot_index": i,
                        "confirmed_at_index": i + confirm_bars,
                        "open_time_ms": times[i],
                        "confirmed_open_time_ms": times[i + confirm_bars],
                        "price": round(float(h_val), 8),
                        "confirmed_closed_candle": True,
                    }
                )
        if l_val <= min(win_l) and l_val < max(win_l):
            if not swing_lows or (i - swing_lows[-1]["pivot_index"]) >= confirm_bars:
                swing_lows.append(
                    {
                        "kind": "SWING_LOW",
                        "pivot_index": i,
                        "confirmed_at_index": i + confirm_bars,
                        "open_time_ms": times[i],
                        "confirmed_open_time_ms": times[i + confirm_bars],
                        "price": round(float(l_val), 8),
                        "confirmed_closed_candle": True,
                    }
                )

    structure = "INSUFFICIENT_DATA"
    if len(swing_highs) >= 2 and len(swing_lows) >= 2:
        h1, h2 = swing_highs[-2]["price"], swing_highs[-1]["price"]
        l1, l2 = swing_lows[-2]["price"], swing_lows[-1]["price"]
        h_diff_bps = ((h2 - h1) / h1) * 10_000.0 if h1 > 0 else 0.0
        l_diff_bps = ((l2 - l1) / l1) * 10_000.0 if l1 > 0 else 0.0
        if h_diff_bps > 1.5 and l_diff_bps > 1.5:
            structure = "ASCENDING_HH_HL"
        elif h_diff_bps < -1.5 and l_diff_bps < -1.5:
            structure = "DESCENDING_LH_LL"
        elif abs(h_diff_bps) <= 3.0 and abs(l_diff_bps) <= 3.0:
            structure = "SIDEWAYS_RANGE"
        else:
            structure = "MIXED_STRUCTURE"

    last_close = closes[-1]
    structural_break = "NONE"
    if swing_highs and last_close > swing_highs[-1]["price"]:
        structural_break = "BOS_UP"
    elif swing_lows and last_close < swing_lows[-1]["price"]:
        structural_break = "BOS_DOWN"

    recent_lows = sorted({s["price"] for s in swing_lows[-4:]}, reverse=True)
    recent_highs = sorted({s["price"] for s in swing_highs[-4:]})

    support_levels = [
        {
            "price": px,
            "distance_bps": _round_or_none(((last_close - px) / last_close) * 10_000.0, 4) if last_close > 0 else None,
        }
        for px in recent_lows[:3]
    ]
    resistance_levels = [
        {
            "price": px,
            "distance_bps": _round_or_none(((px - last_close) / last_close) * 10_000.0, 4) if last_close > 0 else None,
        }
        for px in recent_highs[:3]
    ]

    return {
        "status": "OK" if (swing_highs or swing_lows) else "INSUFFICIENT_DATA",
        "available": bool(swing_highs or swing_lows),
        "confirm_bars": confirm_bars,
        "swing_highs": swing_highs[-8:],
        "swing_lows": swing_lows[-8:],
        "structure": structure,
        "structural_break": structural_break,
        "support_levels": support_levels,
        "resistance_levels": resistance_levels,
        "causal_confirmation_enforced": True,
    }


def build_internal_scanner_r4(
    sanitized: dict[str, Any],
    r1: dict[str, Any],
    r2: dict[str, Any],
    r3: dict[str, Any],
    contract: dict[str, Any],
) -> dict[str, Any]:
    """R4 — Scanner gráfico interno (não inventa padrões sem dados suficientes)."""
    closed_candles = sanitized["closed_candles"]
    quality_status = sanitized["quality_status"]
    issues = list(sanitized["issues"])

    if quality_status in ("MISSING_DATA", "INSUFFICIENT_DATA") or len(closed_candles) < 12:
        wait_conditions = [
            f"Qualidade de dados insuficiente ({quality_status}: {len(closed_candles)} candles fechados).",
            "Decisão operacional bloqueada em AGUARDAR pelo contrato backend-first.",
        ]
        return {
            "status": "INSUFFICIENT_DATA",
            "trend": "INSUFFICIENT_DATA",
            "market_regime": "INSUFFICIENT_DATA",
            "slope_bps_per_bar": None,
            "volatility_bps": None,
            "price_structure": "INSUFFICIENT_DATA",
            "nearest_support_bps": None,
            "nearest_resistance_bps": None,
            "alignment_status": "INSUFFICIENT_DATA",
            "data_quality": {
                "status": quality_status,
                "closed_candles": len(closed_candles),
                "staleness_ms": sanitized["staleness_ms"],
                "issues": issues,
            },
            "wait_conditions": wait_conditions,
            "recommends_aguardar": True,
        }

    closes = np.array([c["close"] for c in closed_candles], dtype=np.float64)
    log_rets = np.diff(np.log(closes))
    vol_bps = float(np.std(log_rets[-20:], ddof=1) * 10_000.0) if len(log_rets) >= 2 else 0.0

    votes: list[str] = []
    if r1["alignment_state"] == "ALIGNED_UP":
        votes.append("UP")
    elif r1["alignment_state"] == "ALIGNED_DOWN":
        votes.append("DOWN")
    else:
        votes.append("NEUTRAL")

    if r2["channel_type"] == "UP_CHANNEL":
        votes.append("UP")
    elif r2["channel_type"] == "DOWN_CHANNEL":
        votes.append("DOWN")
    else:
        votes.append("NEUTRAL")

    if r3["structure"] == "ASCENDING_HH_HL":
        votes.append("UP")
    elif r3["structure"] == "DESCENDING_LH_LL":
        votes.append("DOWN")
    else:
        votes.append("NEUTRAL")

    up_votes = votes.count("UP")
    down_votes = votes.count("DOWN")
    if up_votes >= 2 and down_votes == 0:
        trend = "UPTREND"
        alignment_status = "ALIGNED_BULLISH" if up_votes == 3 else "PARTIAL_ALIGNMENT"
    elif down_votes >= 2 and up_votes == 0:
        trend = "DOWNTREND"
        alignment_status = "ALIGNED_BEARISH" if down_votes == 3 else "PARTIAL_ALIGNMENT"
    elif up_votes > 0 and down_votes > 0:
        trend = "CONFLICTING"
        alignment_status = "CONFLICT"
    else:
        trend = "SIDEWAYS"
        alignment_status = "NEUTRAL_RANGE"

    if r2.get("regime_shift_candidate"):
        market_regime = "TRANSITION_BREAKOUT"
    elif trend in ("UPTREND", "DOWNTREND"):
        market_regime = "TRENDING"
    elif vol_bps > 25.0:
        market_regime = "HIGH_VOLATILITY_RANGE"
    else:
        market_regime = "RANGING"

    nearest_support_bps = None
    if r3["support_levels"]:
        dists = [abs(lv["distance_bps"]) for lv in r3["support_levels"] if lv.get("distance_bps") is not None]
        nearest_support_bps = min(dists) if dists else None
    nearest_resistance_bps = None
    if r3["resistance_levels"]:
        dists = [abs(lv["distance_bps"]) for lv in r3["resistance_levels"] if lv.get("distance_bps") is not None]
        nearest_resistance_bps = min(dists) if dists else None

    wait_conditions: list[str] = []
    if quality_status != "OK":
        wait_conditions.append(f"Qualidade de dados degradada ({quality_status}: {', '.join(issues)}).")
    if alignment_status in ("CONFLICT", "NEUTRAL_RANGE", "PARTIAL_ALIGNMENT"):
        wait_conditions.append(f"Elementos visuais sem alinhamento pleno ({alignment_status}).")
    if contract.get("cost_status") != "COMPLETE":
        wait_conditions.append(f"Custos de execução não comprovados ({contract.get('cost_status')}).")
    if contract.get("evidence_status") != "VALIDATED":
        wait_conditions.append(f"Sem evidência preditiva independente com EV_LCB_95 > 0 ({contract.get('evidence_status')}).")
    wait_conditions.append("Influência preditiva da camada visual desabilitada (predictive_influence_authorized=False).")

    return {
        "status": "OK" if quality_status == "OK" else quality_status,
        "trend": trend,
        "market_regime": market_regime,
        "slope_bps_per_bar": r2.get("slope_bps_per_bar"),
        "volatility_bps": _round_or_none(vol_bps, 4),
        "price_structure": r3.get("structure"),
        "nearest_support_bps": _round_or_none(nearest_support_bps, 4),
        "nearest_resistance_bps": _round_or_none(nearest_resistance_bps, 4),
        "alignment_status": alignment_status,
        "data_quality": {
            "status": quality_status,
            "closed_candles": len(closed_candles),
            "staleness_ms": sanitized["staleness_ms"],
            "issues": issues,
        },
        "wait_conditions": wait_conditions,
        "recommends_aguardar": True,
    }


def build_visual_explanation_r5(
    *,
    symbol: str,
    timeframe: str,
    contract: dict[str, Any],
    sanitized: dict[str, Any],
    r1: dict[str, Any],
    r2: dict[str, Any],
    r3: dict[str, Any],
    r4: dict[str, Any],
) -> dict[str, Any]:
    """R5 — Explicação visual rastreável vinculada ao timeframe, domínio e trace_id."""
    identified: list[str] = []
    agreeing: list[str] = []
    diverging: list[str] = []
    missing_data: list[str] = []
    blocking_conditions: list[str] = []

    if r1["available"]:
        identified.append(f"Médias móveis ({', '.join(r1['selected'])}) — estado {r1['alignment_state']}")
    else:
        missing_data.append("Candles fechados insuficientes para médias móveis (mínimo 10).")

    if r2["available"]:
        identified.append(
            f"Canal causal ({r2['channel_type']}, largura {r2['width_bps']} bps, rompimento {r2['confirmed_breakout']})"
        )
    else:
        missing_data.append("Candles fechados insuficientes para canal de tendência causal (mínimo 12).")

    if r3["available"]:
        identified.append(
            f"Topos/Fundos causais (k={r3['confirm_bars']}): {len(r3['swing_highs'])} SH, {len(r3['swing_lows'])} SL — estrutura {r3['structure']}"
        )
    else:
        missing_data.append("Candles fechados insuficientes para confirmação causal de topos e fundos.")

    dir_map = {
        "R1_MA": "UP" if r1["alignment_state"] == "ALIGNED_UP" else ("DOWN" if r1["alignment_state"] == "ALIGNED_DOWN" else "NEUTRAL"),
        "R2_CHANNEL": "UP" if r2["channel_type"] == "UP_CHANNEL" else ("DOWN" if r2["channel_type"] == "DOWN_CHANNEL" else "NEUTRAL"),
        "R3_SWINGS": "UP" if r3["structure"] == "ASCENDING_HH_HL" else ("DOWN" if r3["structure"] == "DESCENDING_LH_LL" else "NEUTRAL"),
    }
    ups = [k for k, v in dir_map.items() if v == "UP"]
    downs = [k for k, v in dir_map.items() if v == "DOWN"]
    neutrals = [k for k, v in dir_map.items() if v == "NEUTRAL"]

    if len(ups) >= 2:
        agreeing.append(f"Direção de alta concordante em {', '.join(ups)}.")
    if len(downs) >= 2:
        agreeing.append(f"Direção de baixa concordante em {', '.join(downs)}.")
    if ups and downs:
        diverging.append(f"Conflito direcional: {', '.join(ups)} (alta) vs {', '.join(downs)} (baixa).")
    if neutrals and (ups or downs):
        diverging.append(f"Elementos neutros/sem confirmação plena: {', '.join(neutrals)}.")
    if not agreeing and not diverging:
        diverging.append("Sem alinhamento direcional entre os elementos visuais disponíveis.")

    if sanitized["issues"]:
        missing_data.extend([f"Qualidade de dados: {issue}" for issue in sanitized["issues"]])

    if contract.get("cost_status") != "COMPLETE":
        blocking_conditions.append(f"Custos de execução ({contract.get('cost_status')}) impedem avaliação líquida confiável.")
    if contract.get("market_validation_status") != "VALIDATED":
        blocking_conditions.append(
            f"Domínio {contract.get('market_domain')} sem autorização operacional ({contract.get('market_validation_status')})."
        )
    if contract.get("evidence_status") != "VALIDATED":
        blocking_conditions.append(
            f"Evidência estatística insuficiente ({contract.get('evidence_status')}) — nenhum edge líquido comprovado."
        )
    blocking_conditions.append("Camada visual é estritamente descritiva/explicativa (influência preditiva bloqueada).")

    why_aguardar = (
        f"AGUARDAR em {symbol} ({timeframe} · {contract.get('market_domain')}): "
        f"contrato operacional backend-first mantém execução real desabilitada (REAL_ORDERS=0), "
        f"evidência={contract.get('evidence_status')}, custos={contract.get('cost_status')} e "
        f"scanner={r4.get('alignment_status')}."
    )

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "market_domain": contract.get("market_domain"),
        "contract_type": contract.get("contract_type"),
        "cost_status": contract.get("cost_status"),
        "evidence_status": contract.get("evidence_status"),
        "trace_id": contract.get("trace_id"),
        "identified_elements": identified,
        "agreeing_elements": agreeing,
        "diverging_elements": diverging,
        "missing_data": missing_data,
        "blocking_conditions": blocking_conditions,
        "why_aguardar": why_aguardar,
        "decision": "AGUARDAR",
    }


def build_visual_predictive_layer(
    *,
    symbol: str,
    timeframe: str = "M1",
    candles: list[dict[str, Any]] | None = None,
    forming_candle: dict[str, Any] | None = None,
    market_domain: str | None = None,
    data_source: str | None = None,
    reference_ts_ms: int | None = None,
    channel_window: int = 20,
    swing_confirm_bars: int = 2,
) -> dict[str, Any]:
    """Constrói o payload completo da Frente R com separação estrita em 3 camadas."""
    tf_canonical, interval, _ = normalize_timeframe(timeframe)
    now_ms = int(reference_ts_ms if reference_ts_ms is not None else time.time() * 1000)

    sanitized = sanitize_closed_candles(
        candles,
        timeframe=tf_canonical,
        reference_ts_ms=now_ms,
        forming_candle=forming_candle,
        expected_symbol=symbol,
        expected_interval=interval,
    )
    closed_candles = sanitized["closed_candles"]

    domain_default_sources = {
        "CRYPTO_SPOT": "BINANCE_PUBLIC_DATA_VISION_SPOT",
        "CRYPTO_FUTURES": "BINANCE_PUBLIC_DATA_VISION_FUTURES",
        "FX_SPOT": "PUBLIC_FX_OBSERVATION",
        "CONVENTIONAL_OTHER": "CONVENTIONAL_PUBLIC_OBSERVATION",
        "XGLOBAL_OTC": "XGLOBAL_OBSERVATION",
    }
    domain_default_contracts = {
        "CRYPTO_SPOT": "SPOT_ASSET",
        "CRYPTO_FUTURES": "PERPETUAL_FUTURES",
        "FX_SPOT": "FX_SPOT_PAIR",
        "CONVENTIONAL_OTHER": "CONVENTIONAL_INSTRUMENT",
        "XGLOBAL_OTC": "OTC_BINARY_OPTION",
    }
    resolved_domain = str(market_domain or "").strip().upper()
    if resolved_domain not in KNOWN_DOMAINS:
        resolved_domain = "XGLOBAL_OTC" if str(symbol).upper().endswith(".OTC") else ""
    resolved_source = str(data_source or "").strip() or domain_default_sources.get(resolved_domain, "XGLOBAL_OBSERVATION")
    resolved_contract_type = domain_default_contracts.get(resolved_domain)

    last_ts = closed_candles[-1]["open_time_ms"] if closed_candles else (now_ms - 60_000)
    runtime_bundle = build_runtime_decision_contract(
        symbol=symbol,
        timeframe=interval,
        horizon=1,
        data_source=resolved_source,
        source_timestamp=last_ts,
        available_timestamp=now_ms,
        decision_timestamp=now_ms,
        market_domain=resolved_domain or None,
        contract_type=resolved_contract_type,
        requested_decision="AGUARDAR",
        now_ms=now_ms,
        candles=closed_candles,
    )
    contract = dict(runtime_bundle["operational_contract"])
    contract["decision"] = "AGUARDAR"
    contract["signal"] = "AGUARDAR"
    contract["suggestion"] = "AGUARDAR"

    r1 = compute_moving_averages_r1(closed_candles)
    r2 = compute_trend_channel_r2(closed_candles, window=channel_window)
    r3 = compute_swings_r3(closed_candles, confirm_bars=swing_confirm_bars)
    r4 = build_internal_scanner_r4(sanitized, r1, r2, r3, contract)
    r5 = build_visual_explanation_r5(
        symbol=symbol,
        timeframe=tf_canonical,
        contract=contract,
        sanitized=sanitized,
        r1=r1,
        r2=r2,
        r3=r3,
        r4=r4,
    )

    display_candles = closed_candles[-120:]
    last_candle_open_ts = closed_candles[-1]["open_time_ms"] if closed_candles else None
    last_candle_close_ts = closed_candles[-1]["close_time_ms"] if closed_candles else None
    data_timestamp = last_candle_close_ts
    quality_status = sanitized["quality_status"]
    if quality_status in ("MISSING_DATA", "INSUFFICIENT_DATA"):
        update_status = "UNAVAILABLE"
        unavailable_reason = (
            f"{quality_status}: {sanitized['closed_count']} candles fechados disponíveis (mínimo 12)."
            if sanitized["closed_count"] > 0
            else "MISSING_DATA: nenhum candle fechado disponível para o ativo/timeframe selecionado."
        )
    elif quality_status == "STALE":
        update_status = "STALE"
        unavailable_reason = None
    elif quality_status == "DEGRADED":
        update_status = "DEGRADED"
        unavailable_reason = None
    else:
        update_status = "FRESH"
        unavailable_reason = None

    trace_id_val = contract.get("trace_id")
    analysis_id = f"vis-{trace_id_val}" if trace_id_val else f"vis-{symbol}-{tf_canonical}-{now_ms}"
    observability = {
        "analysis_id": analysis_id,
        "trace_id": trace_id_val,
        "trace_available": bool(trace_id_val),
        "trace_storage_mode": "IN_MEMORY_VOLATILE",
        "trace_persistent": False,
        "trace_limitation": "Registro de trace_id volátil em memória (sem persistência durável; descartado em restart).",
        "symbol": symbol,
        "timeframe": tf_canonical,
        "market_domain": contract["market_domain"],
        "contract_type": contract["contract_type"],
        "data_timestamp": data_timestamp,
        "last_candle_open_time_ms": last_candle_open_ts,
        "last_candle_close_time_ms": last_candle_close_ts,
        "analysis_timestamp_ms": now_ms,
        "candles_used": sanitized["closed_count"],
        "candles_displayed": len(display_candles),
        "data_quality_status": quality_status,
        "calculation_version": VISUAL_LAYER_VERSION,
        "update_status": update_status,
        "unavailable_reason": unavailable_reason,
    }

    return {
        "layer_version": VISUAL_LAYER_VERSION,
        "calculation_version": VISUAL_LAYER_VERSION,
        "contract_version": CONTRACT_VERSION,
        "analysis_id": analysis_id,
        "symbol": symbol,
        "timeframe": tf_canonical,
        "interval": interval,
        "market_domain": contract["market_domain"],
        "contract_type": contract["contract_type"],
        "trace_id": trace_id_val,
        "data_timestamp": data_timestamp,
        "candles_used": sanitized["closed_count"],
        "data_quality_status": quality_status,
        "update_status": update_status,
        "unavailable_reason": unavailable_reason,
        "observability": observability,
        "decision": "AGUARDAR",
        "render_target": "TITAN_INTERNAL_UI_ONLY",
        "xglobal_injection": False,
        "guardrails": {**get_front_n_guardrails(), **FRONT_R_GUARDRAILS},
        "operational_contract": contract,
        "visualization": {
            "render_target": "TITAN_INTERNAL_UI_ONLY",
            "candles": display_candles,
            "overlays": {
                "moving_averages": r1["series"],
                "trend_channel": r2["lines"],
                "swings": {
                    "swing_highs": r3["swing_highs"],
                    "swing_lows": r3["swing_lows"],
                    "support_levels": r3["support_levels"],
                    "resistance_levels": r3["resistance_levels"],
                },
            },
            "legend": [
                {"id": "ema_9", "label": "EMA 9", "color": "#38E8FF", "group": "moving_averages"},
                {"id": "ema_21", "label": "EMA 21", "color": "#F59E0B", "group": "moving_averages"},
                {"id": "sma_50", "label": "SMA 50", "color": "#A78BFA", "group": "moving_averages"},
                {"id": "trend_channel", "label": "Canal Causal", "color": "#36F2B3", "group": "trend_channel"},
                {"id": "swing_high", "label": "Topo Causal (SH)", "color": "#FF3366", "group": "swings"},
                {"id": "swing_low", "label": "Fundo Causal (SL)", "color": "#36F2B3", "group": "swings"},
            ],
            "default_toggles": {
                "moving_averages": True,
                "trend_channel": True,
                "swings": True,
            },
        },
        "causal_features": {
            "data_quality": {
                "status": sanitized["quality_status"],
                "closed_count": sanitized["closed_count"],
                "raw_count": sanitized["raw_count"],
                "incomplete_excluded": sanitized["incomplete_excluded"],
                "invalid_excluded": sanitized["invalid_excluded"],
                "duplicates_removed": sanitized["duplicates_removed"],
                "symbol_mismatch_excluded": sanitized["symbol_mismatch_excluded"],
                "timeframe_mismatch_excluded": sanitized["timeframe_mismatch_excluded"],
                "future_timestamp_excluded": sanitized["future_timestamp_excluded"],
                "out_of_order_detected": sanitized["out_of_order_detected"],
                "gaps_detected": sanitized["gaps_detected"],
                "stale": sanitized["stale"],
                "staleness_ms": sanitized["staleness_ms"],
                "issues": sanitized["issues"],
            },
            "r1_moving_averages": r1,
            "r2_trend_channel": r2,
            "r3_swings": r3,
            "r4_scanner": r4,
            "r5_explanation": r5,
        },
        "predictive_influence": {
            "predictive_influence_authorized": False,
            "can_override_operational_contract": False,
            "can_change_decision_from_aguardar": False,
            "calibrated_probability_from_indicators": False,
            "reason": "Requer validação estatística independente com EV_LCB_95 > 0 após custos completos e sem acesso ao holdout.",
        },
    }

def extract_causal_visual_feature_matrix(
    closes: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    *,
    channel_window: int = 20,
    swing_confirm_bars: int = 2,
) -> tuple[np.ndarray, list[str]]:
    """Extrai matriz de features visuais R1+R2+R3 100% causais em cada barra t (usa apenas 0..t)."""
    c = np.asarray(closes, dtype=np.float64)
    h = np.asarray(highs, dtype=np.float64)
    l = np.asarray(lows, dtype=np.float64)
    n = len(c)

    feature_names = [
        "r1_dist_ema9_bps",
        "r1_dist_ema21_bps",
        "r1_dist_sma50_bps",
        "r1_slope_ema9_bps",
        "r1_spread_9_21_bps",
        "r1_alignment_code",
        "r2_channel_slope_bps",
        "r2_channel_width_bps",
        "r2_channel_pos",
        "r2_causal_breakout",
        "r3_dist_last_sh_bps",
        "r3_dist_last_sl_bps",
        "r3_structure_code",
    ]
    mat = np.full((n, len(feature_names)), np.nan, dtype=np.float64)
    if n == 0:
        return mat, feature_names

    ema9 = _ema_causal(c, 9)
    ema21 = _ema_causal(c, 21)
    sma50 = _sma_causal(c, 50)

    w = max(5, int(channel_window))
    x = np.arange(w, dtype=np.float64)
    x_mean = float(np.mean(x))
    x_centered = x - x_mean
    x_denom = float(np.sum(x_centered ** 2))

    k = max(1, int(swing_confirm_bars))
    confirmed_sh: list[float] = []
    confirmed_sl: list[float] = []

    prev_proj_upper = np.nan
    prev_proj_lower = np.nan

    for t in range(n):
        px = c[t]
        if px <= 0:
            continue

        if math.isfinite(ema9[t]) and ema9[t] > 0:
            mat[t, 0] = ((px - ema9[t]) / ema9[t]) * 10_000.0
        if math.isfinite(ema21[t]) and ema21[t] > 0:
            mat[t, 1] = ((px - ema21[t]) / ema21[t]) * 10_000.0
        if math.isfinite(sma50[t]) and sma50[t] > 0:
            mat[t, 2] = ((px - sma50[t]) / sma50[t]) * 10_000.0
        if t >= 1 and math.isfinite(ema9[t]) and math.isfinite(ema9[t - 1]) and ema9[t - 1] > 0:
            mat[t, 3] = ((ema9[t] - ema9[t - 1]) / ema9[t - 1]) * 10_000.0
        if math.isfinite(ema9[t]) and math.isfinite(ema21[t]) and ema21[t] > 0:
            mat[t, 4] = ((ema9[t] - ema21[t]) / ema21[t]) * 10_000.0
            if math.isfinite(sma50[t]):
                if px > ema9[t] > ema21[t] > sma50[t]:
                    mat[t, 5] = 1.0
                elif px < ema9[t] < ema21[t] < sma50[t]:
                    mat[t, 5] = -1.0
                else:
                    mat[t, 5] = 0.0
            else:
                mat[t, 5] = 1.0 if px > ema9[t] > ema21[t] else (-1.0 if px < ema9[t] < ema21[t] else 0.0)

        if t >= w - 1:
            seg_c = c[t - w + 1 : t + 1]
            seg_h = h[t - w + 1 : t + 1]
            seg_l = l[t - w + 1 : t + 1]
            y_mean = float(np.mean(seg_c))
            slope = float(np.dot(x_centered, seg_c - y_mean) / x_denom)
            intercept = y_mean - slope * x_mean
            mid_line = intercept + slope * x
            up_dev = max(float(np.max(seg_h - mid_line)), 1e-12)
            lo_dev = max(float(np.max(mid_line - seg_l)), 1e-12)
            last_mid = float(mid_line[-1])
            width = max(up_dev + lo_dev, 1e-12)
            mat[t, 6] = (slope / last_mid) * 10_000.0 if last_mid > 0 else 0.0
            mat[t, 7] = (width / last_mid) * 10_000.0 if last_mid > 0 else 0.0
            mat[t, 8] = (px - (last_mid - lo_dev)) / width

            if math.isfinite(prev_proj_upper) and math.isfinite(prev_proj_lower):
                if px > prev_proj_upper:
                    mat[t, 9] = 1.0
                elif px < prev_proj_lower:
                    mat[t, 9] = -1.0
                else:
                    mat[t, 9] = 0.0
            else:
                mat[t, 9] = 0.0

            next_mid = intercept + slope * w
            prev_proj_upper = next_mid + up_dev
            prev_proj_lower = next_mid - lo_dev

        p = t - k
        if p >= k:
            win_h = h[p - k : p + k + 1]
            win_l = l[p - k : p + k + 1]
            if h[p] >= float(np.max(win_h)) and h[p] > float(np.min(win_h)):
                confirmed_sh.append(float(h[p]))
            if l[p] <= float(np.min(win_l)) and l[p] < float(np.max(win_l)):
                confirmed_sl.append(float(l[p]))

        if confirmed_sh:
            mat[t, 10] = ((confirmed_sh[-1] - px) / px) * 10_000.0
        if confirmed_sl:
            mat[t, 11] = ((px - confirmed_sl[-1]) / px) * 10_000.0
        if len(confirmed_sh) >= 2 and len(confirmed_sl) >= 2:
            if confirmed_sh[-1] > confirmed_sh[-2] and confirmed_sl[-1] > confirmed_sl[-2]:
                mat[t, 12] = 1.0
            elif confirmed_sh[-1] < confirmed_sh[-2] and confirmed_sl[-1] < confirmed_sl[-2]:
                mat[t, 12] = -1.0
            else:
                mat[t, 12] = 0.0

    return mat, feature_names
