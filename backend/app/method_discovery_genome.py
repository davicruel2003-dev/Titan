"""Genomas abertos da descoberta em sombra."""
from __future__ import annotations

import json
from typing import Any

FAMILIES = (
    "sign_entropy",
    "autocorr_regime",
    "pattern_match",
    "round_number",
    "market_breadth",
    "candle_flow",
    "change_point",
    "online_logit",
    "move_speed",
    "move_acceleration",
    "exhaustion",
    "trend_vol_context",
    "cross_asset_lead",
    "pullback",
    "sr_breakout",
    "sr_bounce",
    "engulfing",
    "rsi",
    "ma_cross",
    "bollinger",
    "htf_confirm",
    "frozen_logit",
    "combined_tools",
    "swing_structure",
    "double_reversal",
)
PARAM_RANGE = {
    "sign_entropy": (6, 36),
    "autocorr_regime": (3, 30),
    "pattern_match": (3, 6),
    "round_number": (3, 40),
    "market_breadth": (55, 90),
    "candle_flow": (-1, 1),
    "change_point": (10, 60),
    "online_logit": (1, 4),
    "move_speed": (2, 8),
    "move_acceleration": (2, 6),
    "exhaustion": (3, 10),
    "trend_vol_context": (1, 4),
    "cross_asset_lead": (1, 2),
    "pullback": (5, 8),
    "sr_breakout": (10, 20),
    "sr_bounce": (10, 20),
    "engulfing": (1, 1),
    "rsi": (7, 14),
    "ma_cross": (5, 8),
    "bollinger": (1, 2),
    "htf_confirm": (1, 1),
    "frozen_logit": (1, 1),
    "combined_tools": (1, 1),
    "swing_structure": (2, 2),
    "double_reversal": (1, 1),
}
INTERVALS = ("5m", "15m", "30m")
DOMAINS = ("XGLOBAL_OTC", "XGLOBAL_REAL")
VOL_FILTERS = ("any", "high", "low")
SESSIONS = ("any", "asia", "london", "ny")
ASSET_SETS = ("all", "crypto", "fx")
VOTES = ("all", "majority")


def parse_genome(raw: str, family: str, domain: str, interval: str, param: int) -> dict[str, Any]:
    if isinstance(raw, str) and raw.startswith("{"):
        g = json.loads(raw)
    else:
        g = {
            "tools": [{"family": family, "param": int(param)}],
            "vote": "all",
            "invert": 0,
            "domain": domain,
            "interval": interval,
            "vol_filter": "any",
            "session": "any",
            "assets": "all",
        }
    g.setdefault("tools", [{"family": family, "param": int(param)}])
    g.setdefault("vote", "all")
    g.setdefault("invert", 0)
    g.setdefault("domain", domain)
    g.setdefault("interval", interval)
    g.setdefault("vol_filter", "any")
    g.setdefault("session", "any")
    g.setdefault("assets", "all")
    g["tools"] = g["tools"][:3]
    return g


def dump_genome(g: dict[str, Any]) -> str:
    return json.dumps(g, sort_keys=True, separators=(",", ":"))


def genome_key(g: dict[str, Any]) -> str:
    return dump_genome(g)


def clamp_param(family: str, param: int) -> int:
    lo, hi = PARAM_RANGE[family]
    if family == "candle_flow":
        return -1 if int(param) < 0 else 1
    return max(lo, min(hi, int(param)))


def asset_allowed(symbol: str, asset_set: str) -> bool:
    if asset_set == "all":
        return True
    fx_marks = ("EUR", "GBP", "USD", "JPY", "AUD", "CHF", "CAD", "NZD")
    is_fx = any(symbol.startswith(p) for p in ("EUR", "GBP", "USD", "AUD", "NZD")) and "USDT" not in symbol
    if asset_set == "fx":
        return is_fx
    if asset_set == "crypto":
        return not is_fx
    return True


def session_ok(hour_utc: int, session: str) -> bool:
    if session == "any":
        return True
    if session == "asia":
        return 0 <= hour_utc < 8
    if session == "london":
        return 7 <= hour_utc < 16
    if session == "ny":
        return 12 <= hour_utc < 21
    return True


def search_space_note() -> dict[str, Any]:
    # Espaço aberto: parâmetros em faixas, 1 a 3 ferramentas, voto, inversão e filtros.
    param_choices = 0
    for fam, (lo, hi) in PARAM_RANGE.items():
        param_choices += 2 if fam == "candle_flow" else (hi - lo + 1)
    combos_1 = param_choices
    combos_2 = param_choices * param_choices
    combos_3 = param_choices * param_choices * param_choices
    filters = len(VOL_FILTERS) * len(SESSIONS) * len(ASSET_SETS) * len(VOTES) * 2
    contexts = len(DOMAINS) * len(INTERVALS)
    total = (combos_1 + combos_2 + combos_3) * filters * contexts
    return {
        "open_ended": True,
        "approx_genomes": total,
        "previous_fixed": 132,
        "tools_per_genome": "1-3",
        "param_choices_across_families": param_choices,
    }
