"""Projeção só de leitura: banca paper de US$ 20 até US$ 1.000.

Não mexe na stake, no sinal, no Kelly, no martingale nem na meta de execução.
O payout digitado é hipotético e não autenticado.
"""

from __future__ import annotations

import math

from .safety import KELLY, MARTINGALE, MISSION_1000_UNLOCKED, REAL_ORDERS
from .stats import wilson_interval

START_BANK = 20.0
TARGET_BANK = 1000.0
DEFAULT_PAYOUT_PERCENT = 85.0
DEFAULT_FRACTION_PERCENT = 2.0
MIN_FRACTION = 0.01
MAX_FRACTION = 0.05
CERTIFY_CAP = 200_000
INVIABLE = "Meta inviável com o acerto atual"


def log_growth(win_rate: float, payout: float, fraction: float) -> float:
    """g = p*ln(1+f*payout) + (1-p)*ln(1-f). payout é o lucro sobre a stake."""
    if not 0 < fraction < 1 or payout < 0 or not 0 <= win_rate <= 1:
        return float("-inf")
    return win_rate * math.log(1.0 + fraction * payout) + (1.0 - win_rate) * math.log(1.0 - fraction)


def trades_from_start(growth: float) -> float | None:
    if growth <= 0 or not math.isfinite(growth):
        return None
    return math.log(TARGET_BANK / START_BANK) / growth


def _rate_clears(wins: int, n: int, total: int, win_rate: float, breakeven: float) -> bool:
    extra = total - n
    added = max(0, min(extra, int(round(win_rate * extra))))
    interval = wilson_interval(wins + added, total)
    return interval is not None and interval[0] > breakeven


def trades_to_certify(wins: int, n: int, breakeven: float, cap: int = CERTIFY_CAP) -> int | None:
    """Operações forward a mais, no ritmo observado, até o limite inferior passar do break-even.

    None quando o acerto observado está no break-even ou abaixo: mais operações nesse ritmo
    não empurram o limite inferior para o outro lado. 0 quando a amostra atual já passa.
    """
    if n <= 0:
        return None
    win_rate = wins / n
    if win_rate <= breakeven:
        return None
    if _rate_clears(wins, n, n, win_rate, breakeven):
        return 0
    for total in range(n + 1, n + cap + 1):
        if _rate_clears(wins, n, total, win_rate, breakeven):
            return total - n
    return None


def _side(win_rate: float, payout: float, fraction: float) -> dict:
    growth = log_growth(win_rate, payout, fraction)
    return {
        "win_rate": win_rate,
        "g": growth,
        "trades": trades_from_start(growth),
        "viable": growth > 0,
    }


def forward_counts(store) -> tuple[int, int]:
    rows = [
        row for row in store.auto_decisions()
        if row.get("action") == "SETTLE" and row.get("result") in ("WIN", "LOSS")
    ]
    wins = sum(1 for row in rows if row["result"] == "WIN")
    return wins, len(rows)


def _percent(value: float, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    if not math.isfinite(number):
        number = default
    return min(high, max(low, number))


def project_goal(wins: int, n: int, payout: float, fraction: float, bank: float) -> dict:
    if not 0 < payout <= 5:
        raise ValueError("payout hipotético inválido")
    fraction = min(MAX_FRACTION, max(MIN_FRACTION, fraction))
    breakeven = 1.0 / (1.0 + payout)
    stake = fraction * float(bank)
    interval = wilson_interval(wins, n) if n else None
    win_rate = None if n == 0 else wins / n
    point = None if win_rate is None else _side(win_rate, payout, fraction)
    lower_rate = None if interval is None else interval[0]
    lower = None if lower_rate is None else _side(lower_rate, payout, fraction)
    lower_below = lower_rate is None or lower_rate < breakeven
    point_dead = point is None or point["g"] <= 0
    lower_dead = lower is None or lower["g"] <= 0
    show_inviable = n > 0 and (lower_below or point_dead or lower_dead)
    more = trades_to_certify(wins, n, breakeven) if n and lower_below else (0 if n and not lower_below else None)
    if n == 0:
        certify = "O diário de decisões ainda não tem operações forward liquidadas."
    elif more is None and win_rate is not None and win_rate > breakeven:
        certify = "Dentro de 200000 operações forward o limite inferior ainda não passa do break-even."
    elif more is None:
        certify = "No ritmo atual o limite inferior não passa do break-even, por mais operações que entrem."
    elif more == 0:
        certify = "O limite inferior desta amostra já passa do break-even."
    else:
        certify = f"Faltam {more} operações forward, no mesmo ritmo, para o limite inferior passar do break-even."
    return {
        "wins": wins,
        "losses": (n - wins) if n else 0,
        "n": n,
        "win_rate": win_rate,
        "wilson95": None if interval is None else [interval[0], interval[1]],
        "payout": payout,
        "payout_percent": payout * 100.0,
        "payout_label": "informado manualmente",
        "payout_autenticado": "NÃO AUTENTICADO",
        "fraction": fraction,
        "fraction_percent": fraction * 100.0,
        "bank": float(bank),
        "stake": stake,
        "start": START_BANK,
        "target": TARGET_BANK,
        "breakeven": breakeven,
        "point": point,
        "lower": lower,
        "message": INVIABLE if show_inviable else None,
        "trades_to_certify": more,
        "certify_note": certify,
        "goal_1000_locked": True,
        "mission_1000_unlocked": MISSION_1000_UNLOCKED,
        "martingale": MARTINGALE,
        "kelly": KELLY,
        "real_orders": REAL_ORDERS,
        "note": "Projeção só de leitura, da banca de US$ 20 até US$ 1.000. A fração não é a stake do paper, que continua fixa em US$ 1. Kelly bloqueado. Sem martingale. Nenhuma ordem real. A meta de execução de US$ 1.000 continua bloqueada.",
    }


def build_goal(store, payout_percent: float = DEFAULT_PAYOUT_PERCENT, fraction_percent: float = DEFAULT_FRACTION_PERCENT) -> dict:
    payout_percent = _percent(payout_percent, DEFAULT_PAYOUT_PERCENT, 1.0, 500.0)
    fraction_percent = _percent(fraction_percent, DEFAULT_FRACTION_PERCENT, 1.0, 5.0)
    wins, n = forward_counts(store)
    bank = float(store.auto_account().get("balance") or START_BANK)
    return project_goal(wins, n, payout_percent / 100.0, fraction_percent / 100.0, bank)
