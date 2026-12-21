"""Ferramentas do gráfico para o aprendizado. Só lê velas reais. Não reajusta a rede congelada."""

from __future__ import annotations

import json
from pathlib import Path

from .stats import wilson_interval

REGISTRY_PATH = Path(__file__).with_name("tools_registry.json")
OOS_MIN = 20
WINDOW = 80


def registry() -> list[dict]:
    data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else []


def _ema(values: list[float], length: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (length + 1.0)
    out = [values[0]]
    for value in values[1:]:
        out.append(value * alpha + out[-1] * (1.0 - alpha))
    return out


def _sma(values: list[float], length: int) -> float | None:
    if len(values) < length:
        return None
    window = values[-length:]
    return sum(window) / length


def _atr(rows: list[dict], length: int = 14) -> float | None:
    if len(rows) < 2:
        return None
    trs = []
    for i in range(1, len(rows)):
        high = float(rows[i]["high"])
        low = float(rows[i]["low"])
        prev = float(rows[i - 1]["close"])
        trs.append(max(high - low, abs(high - prev), abs(low - prev)))
    if not trs:
        return None
    return sum(trs[-length:]) / min(length, len(trs))


def _rsi(values: list[float], length: int = 14) -> float | None:
    if len(values) <= length:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(1, length + 1):
        diff = values[i] - values[i - 1]
        gains += max(diff, 0.0)
        losses += max(-diff, 0.0)
    avg_gain = gains / length
    avg_loss = losses / length
    for i in range(length + 1, len(values)):
        diff = values[i] - values[i - 1]
        avg_gain = (avg_gain * (length - 1) + max(diff, 0.0)) / length
        avg_loss = (avg_loss * (length - 1) + max(-diff, 0.0)) / length
    if avg_loss <= 1e-12:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def _anatomy(row: dict) -> dict:
    open_ = float(row["open"])
    close = float(row["close"])
    high = float(row["high"])
    low = float(row["low"])
    span = high - low
    body = abs(close - open_)
    upper = high - max(open_, close)
    lower = min(open_, close) - low
    if span <= 1e-12:
        return {"body": body, "upper_wick": upper, "lower_wick": lower, "body_range": None, "upper_ratio": None, "lower_ratio": None}
    return {
        "body": body,
        "upper_wick": upper,
        "lower_wick": lower,
        "body_range": body / span,
        "upper_ratio": upper / span,
        "lower_ratio": lower / span,
    }


def _pattern(rows: list[dict]) -> str:
    if not rows:
        return "sem_candle"
    last = _anatomy(rows[-1])
    body_range = last["body_range"]
    if body_range is None:
        return "sem_amplitude"
    prev = rows[-2] if len(rows) > 1 else None
    bull = float(rows[-1]["close"]) >= float(rows[-1]["open"])
    if len(rows) >= 3:
        bodies = [float(rows[-i]["close"]) - float(rows[-i]["open"]) for i in (3, 2, 1)]
        if all(item > 0 for item in bodies) and bodies[0] < bodies[1] < bodies[2]:
            return "tres_soldados"
        if all(item < 0 for item in bodies) and bodies[0] > bodies[1] > bodies[2]:
            return "tres_corvos"
    if prev is not None:
        prev_high = max(float(prev["open"]), float(prev["close"]))
        prev_low = min(float(prev["open"]), float(prev["close"]))
        last_high = max(float(rows[-1]["open"]), float(rows[-1]["close"]))
        last_low = min(float(rows[-1]["open"]), float(rows[-1]["close"]))
        prev_bull = float(prev["close"]) >= float(prev["open"])
        if bull and not prev_bull and last_high >= prev_high and last_low <= prev_low:
            return "engolfo"
        if (not bull) and prev_bull and last_high >= prev_high and last_low <= prev_low:
            return "engolfo"
        if float(rows[-1]["high"]) <= float(prev["high"]) and float(rows[-1]["low"]) >= float(prev["low"]):
            return "inside_bar"
        if float(rows[-1]["high"]) > float(prev["high"]) and float(rows[-1]["low"]) < float(prev["low"]):
            return "outside_bar"
    body = last["body"]
    if last["lower_ratio"] is not None and body > 0 and last["lower_wick"] > body * 2 and last["upper_wick"] < body:
        return "martelo"
    if last["upper_ratio"] is not None and body > 0 and last["upper_wick"] > body * 2 and last["lower_wick"] < body:
        return "estrela_cadente"
    if body > 0 and max(last["upper_wick"], last["lower_wick"]) > body * 2:
        return "pin_bar"
    if body_range < 0.15:
        return "doji"
    if last["upper_ratio"] is not None and last["upper_ratio"] >= 0.6:
        return "pavio_superior"
    if last["lower_ratio"] is not None and last["lower_ratio"] >= 0.6:
        return "pavio_inferior"
    return "corpo"


def _regime(rows: list[dict]) -> str:
    if len(rows) < 5:
        return "desconhecido"
    ranges = [float(row["high"]) - float(row["low"]) for row in rows[-21:]]
    price = float(rows[-1]["close"])
    closes = [float(row["close"]) for row in rows[-20:]]
    median = sorted(ranges)[len(ranges) // 2] if ranges else 0.0
    last_range = ranges[-1] if ranges else 0.0
    if median > 0 and last_range > 2.5 * median:
        return "volatility"
    if price > 0 and closes and (max(closes) - min(closes)) / price < 0.0015:
        return "range"
    slope = closes[-1] - closes[0]
    if abs(slope) > (median or 0.0):
        return "trend"
    return "range"


def _features(rows: list[dict]) -> dict:
    closes = [float(row["close"]) for row in rows]
    volumes = [float(row.get("volume") or 0) for row in rows]
    last = rows[-1]
    anatomy = _anatomy(last)
    atr = _atr(rows)
    ema_fast = _ema(closes, 9)
    ema_slow = _ema(closes, 21)
    sma = _sma(closes, 20)
    rsi = _rsi(closes)
    high20 = max(float(row["high"]) for row in rows[-20:])
    low20 = min(float(row["low"]) for row in rows[-20:])
    span = high20 - low20
    close = closes[-1]
    fib_pos = None if span <= 1e-12 else (close - low20) / span
    prev = rows[-2] if len(rows) > 1 else last
    pivot = (float(prev["high"]) + float(prev["low"]) + float(prev["close"])) / 3.0
    slope = closes[-1] - closes[max(0, len(closes) - 10)]
    channel_high = max(float(row["high"]) for row in rows[-10:])
    channel_low = min(float(row["low"]) for row in rows[-10:])
    channel = channel_high - channel_low
    bb_pos = None
    if sma is not None and len(closes) >= 20:
        var = sum((value - sma) ** 2 for value in closes[-20:]) / 20.0
        std = var ** 0.5
        if std > 1e-12:
            bb_pos = (close - sma) / (2.0 * std)
    keltner_pos = None
    if ema_slow and atr:
        mid = ema_slow[-1]
        band = 1.5 * atr
        if band > 1e-12:
            keltner_pos = (close - mid) / band
    stoch = None
    if len(rows) >= 14:
        window = rows[-14:]
        hi = max(float(row["high"]) for row in window)
        lo = min(float(row["low"]) for row in window)
        if hi - lo > 1e-12:
            stoch = (close - lo) / (hi - lo)
    macd = None
    macd_signal = None
    if len(closes) >= 26:
        fast = _ema(closes, 12)
        slow = _ema(closes, 26)
        line = [a - b for a, b in zip(fast, slow)]
        signal = _ema(line, 9)
        macd = line[-1]
        macd_signal = signal[-1]
    up_move = 0.0
    down_move = 0.0
    for i in range(max(1, len(rows) - 14), len(rows)):
        up = float(rows[i]["high"]) - float(rows[i - 1]["high"])
        down = float(rows[i - 1]["low"]) - float(rows[i]["low"])
        up_move += max(up, 0.0)
        down_move += max(down, 0.0)
    di_spread = None
    adx = None
    if up_move + down_move > 1e-12:
        plus = up_move / (up_move + down_move)
        minus = down_move / (up_move + down_move)
        di_spread = plus - minus
        adx = abs(di_spread)
    typical = (float(last["high"]) + float(last["low"]) + close) / 3.0
    volume_sum = sum(volumes)
    vwap = None
    if volume_sum > 0:
        weighted = 0.0
        for row, volume in zip(rows, volumes):
            price = (float(row["high"]) + float(row["low"]) + float(row["close"])) / 3.0
            weighted += price * volume
        vwap = weighted / volume_sum
    vol_avg = _sma(volumes, 20)
    return {
        "close": close,
        "sr_high": high20,
        "sr_low": low20,
        "sr_distance": None if span <= 1e-12 else min(abs(close - high20), abs(close - low20)) / span,
        "trend_slope": slope,
        "channel_width": channel,
        "channel_pos": None if channel <= 1e-12 else (close - channel_low) / channel,
        "fib_pos": fib_pos,
        "pivot": pivot,
        "pivot_distance": close - pivot,
        "ema_fast": ema_fast[-1] if ema_fast else None,
        "ema_slow": ema_slow[-1] if ema_slow else None,
        "ema_spread": (ema_fast[-1] - ema_slow[-1]) if ema_fast and ema_slow else None,
        "sma": sma,
        "sma_distance": None if sma is None else close - sma,
        "bb_pos": bb_pos,
        "keltner_pos": keltner_pos,
        "atr": atr,
        "atr_ratio": None if not atr or close <= 0 else atr / close,
        "rsi": rsi,
        "stoch": stoch,
        "macd": macd,
        "macd_signal": macd_signal,
        "macd_hist": None if macd is None or macd_signal is None else macd - macd_signal,
        "adx": adx,
        "di_spread": di_spread,
        "donchian_pos": fib_pos,
        "vwap": vwap,
        "vwap_distance": None if vwap is None else close - vwap,
        "volume": volumes[-1] if volumes else 0.0,
        "volume_ratio": None if not vol_avg else volumes[-1] / vol_avg,
        "typical": typical,
        **anatomy,
        "size_atr": None if not atr or atr <= 1e-12 else (float(last["high"]) - float(last["low"])) / atr,
        "vwap_available": vwap is not None,
    }


def _agrees(tool_id: str, features: dict, direction: str, regime: str) -> bool | None:
    """True quando a ferramenta aponta o mesmo lado. None quando não tem leitura."""
    side = 1 if direction == "COMPRA" else -1
    if tool_id == "ema":
        spread = features.get("ema_spread")
        if spread is None or spread == 0:
            return None
        return (spread > 0) == (side > 0)
    if tool_id == "sma":
        dist = features.get("sma_distance")
        if dist is None or dist == 0:
            return None
        return (dist > 0) == (side > 0)
    if tool_id == "rsi":
        rsi = features.get("rsi")
        if rsi is None:
            return None
        if regime == "range":
            if rsi <= 30:
                return side > 0
            if rsi >= 70:
                return side < 0
            return None
        return (rsi >= 50) == (side > 0)
    if tool_id == "stoch":
        stoch = features.get("stoch")
        if stoch is None:
            return None
        if stoch <= 0.2:
            return side > 0
        if stoch >= 0.8:
            return side < 0
        return None
    if tool_id == "macd":
        hist = features.get("macd_hist")
        if hist is None or hist == 0:
            return None
        return (hist > 0) == (side > 0)
    if tool_id == "trendline":
        slope = features.get("trend_slope")
        if slope is None or slope == 0:
            return None
        return (slope > 0) == (side > 0)
    if tool_id in ("sr", "fibonacci", "donchian", "channel"):
        pos = features.get("fib_pos") if tool_id != "channel" else features.get("channel_pos")
        if pos is None:
            return None
        if pos <= 0.38:
            return side > 0
        if pos >= 0.62:
            return side < 0
        return None
    if tool_id == "bollinger":
        pos = features.get("bb_pos")
        if pos is None:
            return None
        if pos <= -1:
            return side > 0
        if pos >= 1:
            return side < 0
        return None
    if tool_id == "keltner":
        pos = features.get("keltner_pos")
        if pos is None:
            return None
        return (pos > 0) == (side > 0)
    if tool_id == "pivots":
        dist = features.get("pivot_distance")
        if dist is None or dist == 0:
            return None
        return (dist > 0) == (side > 0)
    if tool_id == "vwap":
        if not features.get("vwap_available"):
            return None
        dist = features.get("vwap_distance")
        if dist is None or dist == 0:
            return None
        return (dist > 0) == (side > 0)
    if tool_id == "adx":
        spread = features.get("di_spread")
        if spread is None or spread == 0:
            return None
        return (spread > 0) == (side > 0)
    if tool_id in ("hammer", "shooting_star", "pin_bar", "doji", "engulfing", "inside_bar", "outside_bar", "three_soldiers", "three_crows"):
        return None
    return None


def select_tools(regime: str, features: dict, stats: dict | None = None, expiry: str | None = None) -> list[dict]:
    """Cada ferramenta é avaliada no timeframe próprio; degradação recente veta o uso."""
    stats = stats or {}
    timeframe = str(expiry or "").split(":")[0] or None
    chosen = []
    for tool in registry():
        tool_id = tool["id"]
        if tool_id == "vwap" and not features.get("vwap_available"):
            chosen.append({"id": tool_id, "name": tool["name"], "state": "ignorada", "why": "sem volume real na janela; VWAP fica de lado"})
            continue
        if tool_id == "volume" and not features.get("volume"):
            chosen.append({"id": tool_id, "name": tool["name"], "state": "ignorada", "why": "volume ausente"})
            continue
        if tool_id == "anatomy" and features.get("body_range") is None:
            chosen.append({"id": tool_id, "name": tool["name"], "state": "ignorada", "why": "vela sem amplitude"})
            continue
        stat = stats.get((tool_id, regime, timeframe)) if timeframe else None
        if stat is None:
            stat = stats.get((tool_id, regime))
        if stat and stat.get("n_oos", 0) >= OOS_MIN and stat.get("drift_detected"):
            state, why = "ignorada", "degradação estatística recente detectada neste timeframe"
        elif stat and stat.get("n_oos", 0) >= OOS_MIN and stat.get("wilson_lb") is not None and stat["wilson_lb"] > 0.5:
            state, why = "usada", "limite inferior de Wilson OOS acima de 50%, sem degradação detectada"
        elif stat and stat.get("n_oos", 0) >= OOS_MIN and stat.get("wilson_ub") is not None and stat["wilson_ub"] < 0.5:
            state, why = "ignorada", "limite superior de Wilson OOS abaixo de 50%"
        elif regime in (tool.get("ignore_in") or []):
            state, why = "ignorada", f"neste regime ({regime}) o registro manda deixar de lado"
        elif regime in (tool.get("helps_in") or []):
            state, why = "usada", f"registro: ajuda em {regime}; amostra fora da amostra ainda curta"
        else:
            state, why = "em análise", "sem evidência OOS suficiente neste timeframe"
        chosen.append({"id": tool_id, "name": tool["name"], "state": state, "why": why})
    return chosen


def usefulness(samples: list[dict]) -> dict[tuple, dict]:
    """Mede o sinal próprio de cada ferramenta em split temporal 70/30, por timeframe e regime.

    Amostras antigas sem directional_signal são excluídas para não premiar apenas
    ferramentas que já concordavam com a decisão vencedora/perdedora.
    """
    buckets: dict[tuple, list[tuple[int, int]]] = {}
    ordered = sorted(samples, key=lambda item: int(item.get("recorded_at_ms") or 0))
    for sample in ordered:
        features = sample.get("features") or {}
        if isinstance(features, str):
            try:
                features = json.loads(features)
            except json.JSONDecodeError:
                features = {}
        result = sample.get("result")
        direction = sample.get("direction")
        if result not in ("WIN", "LOSS") or direction not in ("COMPRA", "VENDA"):
            continue
        regime = features.get("regime") or sample.get("regime") or "desconhecido"
        timeframe = str(sample.get("expiry") or "desconhecido").split(":")[0]
        at = int(sample.get("recorded_at_ms") or 0)
        for tool in features.get("tools") or []:
            tool_id = str(tool.get("id") or "")
            signal = tool.get("directional_signal")
            if not tool_id or signal not in ("COMPRA", "VENDA"):
                continue
            hit = int((result == "WIN") if signal == direction else (result == "LOSS"))
            row = (at, hit)
            buckets.setdefault((tool_id, regime, timeframe), []).append(row)
            buckets.setdefault((tool_id, regime), []).append(row)
    stats = {}
    for key, rows in buckets.items():
        rows.sort(key=lambda item: item[0])
        cut = max(1, int(len(rows) * 0.70))
        development = rows[:cut]
        oos = rows[cut:]
        dev_wins = sum(hit for _at, hit in development)
        wins = sum(hit for _at, hit in oos)
        dev_interval = wilson_interval(dev_wins, len(development)) if development else None
        interval = wilson_interval(wins, len(oos)) if oos else None
        drift = bool(
            len(oos) >= OOS_MIN
            and dev_interval is not None
            and interval is not None
            and dev_interval[0] > interval[1]
        )
        stats[key] = {
            "n": len(rows),
            "n_train": len(development),
            "n_oos": len(oos),
            "wins_oos": wins,
            "development_hit_rate": dev_wins / len(development) if development else None,
            "recent_hit_rate": wins / len(oos) if oos else None,
            "drift_detected": drift,
            "wilson_lb": None if interval is None else interval[0],
            "wilson_ub": None if interval is None else interval[1],
        }
    return stats


def describe(rows: list[dict], *, symbol: str, expiry: str, method: str, direction: str | None = None, stats: dict | None = None) -> dict:
    window = rows[-WINDOW:]
    if not window:
        return {
            "symbol": symbol,
            "expiry": expiry,
            "method": method,
            "regime": "desconhecido",
            "pattern": "sem_candle",
            "features": {},
            "tools": [],
            "tools_used": [],
            "context_key": f"{symbol}|{expiry}|{method}|desconhecido|sem_candle",
        }
    features = _features(window)
    regime = _regime(window)
    pattern = _pattern(window)
    features["regime"] = regime
    features["pattern"] = pattern
    tools = select_tools(regime, features, stats, expiry=expiry)
    used = []
    for tool in tools:
        buy_signal = _agrees(tool["id"], features, "COMPRA", regime)
        sell_signal = _agrees(tool["id"], features, "VENDA", regime)
        tool_signal = "COMPRA" if buy_signal is True else "VENDA" if sell_signal is True else None
        tool["directional_signal"] = tool_signal
        tool["agreed_with_model"] = None if direction not in ("COMPRA", "VENDA") or tool_signal is None else tool_signal == direction
        if direction in ("COMPRA", "VENDA") and tool["state"] == "usada" and tool["agreed_with_model"] is True:
            used.append(tool["id"])
    return {
        "symbol": symbol,
        "expiry": expiry,
        "method": method,
        "regime": regime,
        "pattern": pattern,
        "features": features,
        "tools": tools,
        "tools_used": used,
        "context_key": f"{symbol}|{expiry}|{method}|{regime}|{pattern}",
    }




def tool_attribution_report(samples: list[dict], *, loss_limit: int = 100, loss_offset: int = 0) -> dict:
    """Avalia o sinal direcional próprio de cada ferramenta; não infere causalidade."""
    buckets: dict[tuple[str, str, str, str, str], list[dict]] = {}
    loss_rows = []
    scored_samples = 0
    partial_samples = 0
    for sample in sorted(samples, key=lambda item: int(item.get("recorded_at_ms") or 0)):
        result = sample.get("result")
        if result not in ("WIN", "LOSS"):
            continue
        features = sample.get("features") or {}
        if isinstance(features, str):
            try:
                features = json.loads(features)
            except json.JSONDecodeError:
                features = {}
        tools = features.get("tools") or []
        directional = [tool for tool in tools if tool.get("directional_signal") in ("COMPRA", "VENDA")]
        if directional:
            scored_samples += 1
        else:
            partial_samples += 1
        aligned = []
        contrary = []
        for tool in tools:
            signal = tool.get("directional_signal")
            if signal not in ("COMPRA", "VENDA"):
                continue
            tool_id = str(tool.get("id") or "desconhecida")
            timeframe = str(sample.get("expiry") or "desconhecido")
            regime = str(features.get("regime") or sample.get("regime") or "desconhecido")
            key = (tool_id, timeframe, regime, str(sample.get("symbol") or "desconhecido"), signal)
            hit = (result == "WIN") if signal == sample.get("direction") else (result == "LOSS")
            buckets.setdefault(key, []).append({"hit": bool(hit), "result": result, "at": int(sample.get("recorded_at_ms") or 0)})
            if signal == sample.get("direction"):
                aligned.append(tool_id)
            else:
                contrary.append(tool_id)
        if result == "LOSS":
            legacy_aligned = features.get("tools_used") or []
            loss_rows.append({
                "recorded_at_ms": int(sample.get("recorded_at_ms") or 0),
                "trade_id": sample.get("trade_id") or features.get("trade_id"),
                "source": sample.get("source") or features.get("source") or "replay_historico",
                "symbol": sample.get("symbol"),
                "timeframe": sample.get("expiry"),
                "direction": sample.get("direction"),
                "regime": features.get("regime") or sample.get("regime"),
                "pattern": features.get("pattern") or sample.get("pattern"),
                "context_key": sample.get("context_key"),
                "entry_close": sample.get("entry_close"),
                "exit_close": sample.get("exit_close"),
                "aligned_tools": aligned or legacy_aligned,
                "opposing_tools": contrary,
                "reason": sample.get("reason"),
                "decision_trace": features.get("decision_trace"),
                "probabilities": features.get("probabilities"),
                "attribution_quality": "direcional_por_ferramenta" if directional else "parcial_legado",
                "causal_claim": False,
            })
    by_tool = []
    for (tool_id, timeframe, regime, symbol, tool_direction), rows in sorted(buckets.items()):
        n = len(rows)
        wins = sum(1 for row in rows if row["hit"])
        interval = wilson_interval(wins, n) if n else None
        recent_n = max(1, int(round(n * 0.30))) if n >= 10 else 0
        recent = rows[-recent_n:] if recent_n else []
        recent_wins = sum(1 for row in recent if row["hit"])
        recent_interval = wilson_interval(recent_wins, len(recent)) if recent else None
        by_tool.append({
            "tool": tool_id,
            "timeframe": timeframe,
            "regime": regime,
            "symbol": symbol,
            "direction": tool_direction,
            "samples": n,
            "wins": wins,
            "losses": n - wins,
            "hit_rate": round(wins / n, 4) if n else None,
            "wilson95": None if interval is None else [round(interval[0], 4), round(interval[1], 4)],
            "recent_samples": len(recent),
            "recent_hit_rate": round(recent_wins / len(recent), 4) if recent else None,
            "recent_wilson95": None if recent_interval is None else [round(recent_interval[0], 4), round(recent_interval[1], 4)],
            "status": "amostra_insuficiente" if n < OOS_MIN else "descritivo_nao_certificado",
        })
    loss_rows.sort(key=lambda row: row["recorded_at_ms"], reverse=True)
    return {
        "method": "sinal direcional individual vs resultado liquidado",
        "samples_with_directional_tool_signals": scored_samples,
        "legacy_or_unscored_samples": partial_samples,
        "by_tool": by_tool,
        "loss_audit_total": len(loss_rows),
        "loss_audit": loss_rows[max(0, int(loss_offset)):max(0, int(loss_offset)) + max(1, int(loss_limit))],
        "causality": "associação observacional; não identifica causa por si só",
    }

def tool_report(samples: list[dict], regime: str | None = None) -> list[dict]:
    stats = usefulness(samples)
    current = regime or "trend"
    if samples:
        last = samples[-1]
        features = last.get("features") or {}
        if isinstance(features, str):
            try:
                features = json.loads(features)
            except json.JSONDecodeError:
                features = {}
        current = features.get("regime") or last.get("regime") or current
    dummy = {"vwap_available": True, "volume": 1, "body_range": 0.5}
    return select_tools(current, dummy, stats)
